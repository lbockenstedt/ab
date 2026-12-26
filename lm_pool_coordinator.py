"""lm_pool_coordinator.py — persistent lm_pool coordinator / slicer for AB.

Keeps ONE long-lived conversation open against the LM worker pool (qwen4, via
the hub's ``orchestrator`` pool task) so AppBuilder can:

1. ask the pool how to break a large issue/feature into small, self-contained
   sub-tasks (each ``< SUBTASK_CHAR_LIMIT`` chars — workers are one-shot with
   zero conversation context),
2. fan the slices out to idle NVIDIA NIM / OpenRouter ``:free`` worker models,
   picked by the ``role`` tags (scout / coder / reviewer) carried on
   model_registry rules,
3. feed the worker outputs back into the SAME open session for
   verification/assembly, and
4. re-slice a sub-task that failed instead of replaying the same prompt (the
   two-failure rule: after ``MAX_ATTEMPTS_PER_SUBTASK`` failures a part is
   marked escalated rather than retried forever).

Import discipline: model_registry and model_selection are pure/standalone and
imported at module load; llm_client imports ``main`` (which boots the live
app — see model_registry's docstring), so it is resolved LAZILY and can be
injected via the constructor for tests. Nothing here is wired into
llm_client.py or fix_engine.py — this module is additive and backward-
compatible by construction.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field

import model_registry
import model_selection

#: Hard ceiling on one sub-task spec. Free-tier workers (and the anti-ramble
#: guardrail) choke on long prompts; every slice must fit under this.
SUBTASK_CHAR_LIMIT = 6000

#: The lm_pool task the coordinator session runs on (LM_POOL_TASKS includes
#: "orchestrator"; the hub routes it to the qwen4 worker).
COORDINATOR_TASK = "orchestrator"

#: The two fan-out worker providers. OpenRouter contributes ONLY :free models
#: (strict ``:free`` suffix gating, per the routing policy).
WORKER_PROVIDERS = ("nvidia", "openrouter")

#: Roles a sub-task may declare (the `role` tags on model_registry rules).
VALID_ROLES = ("scout", "coder", "reviewer")

#: Two-failure rule per part: after this many failed attempts a sub-task is
#: escalated (reported back through the session) instead of re-sliced again.
MAX_ATTEMPTS_PER_SUBTASK = 2

#: Sanity cap on total slices produced by re-slicing, so a coordinator that
#: keeps proposing replacements cannot loop forever.
MAX_TOTAL_SLICES_FACTOR = 3

COORDINATOR_SYSTEM_PROMPT = (
    "You are the AppBuilder pool coordinator. You break large issues into small, "
    "self-contained sub-tasks, review worker output, and decide what to do next. "
    "Reply with concise, machine-parseable JSON when asked for a plan."
)

WORKER_SYSTEM_PROMPTS = {
    "scout": "You are a repository scout. Only inspect and report; make no changes. "
             "Return a compact, evidence-cited answer.",
    "coder": "You are a production coder. Only return the requested code or a "
             "compact JSON object. No stream-of-consciousness filler.",
    "reviewer": "You are a strict skeptical reviewer. Only return a JSON object "
                "with a verdict and cited concerns.",
}

# --- prompts sent to the open coordinator session ---------------------------

_SLICE_TEMPLATE = """Break the issue below into small, SELF-CONTAINED sub-tasks.

Rules:
- Each sub-task spec must be under {limit} characters and must not rely on any
  other sub-task's context (workers see only their own spec).
- Each sub-task gets exactly one `role`: one of {roles}.
- Return ONLY a JSON array, no prose, shaped:
  [{{"id": "part-1", "title": "...", "role": "coder", "spec": "..."}}]

ISSUE:
{issue}"""

_REPLAN_TEMPLATE = """Sub-task "{title}" failed after {attempts} attempt(s).

Original spec:
{spec}

Worker error:
{error}

Re-slice the remaining work: return ONLY a JSON array (same shape as before) of
replacement sub-tasks, each spec under {limit} characters and self-contained.
If the work cannot be split further, return one sub-task covering it.

ISSUE CONTEXT:
{issue}"""

_ASSEMBLE_TEMPLATE = """All sub-tasks have run. Verify and assemble the results.

Sub-task outputs (JSON):
{results}

Reply with the combined result: what was produced, any part that needs follow-up,
and the assembled deliverable. Keep it under 1000 words."""


class LmPoolCoordinatorError(Exception):
    """Raised when the coordinator session or a fan-out step cannot proceed."""


@dataclass
class Subtask:
    """One self-contained slice of a larger issue, ready to fan out."""
    id: str
    title: str
    role: str = "coder"
    spec: str = ""
    attempts: int = 0
    replans: int = 0
    escalated: bool = False
    meta: dict = field(default_factory=dict)

    def as_dict(self):
        return {"id": self.id, "title": self.title, "role": self.role,
                "spec": self.spec, "attempts": self.attempts,
                "escalated": self.escalated}


def _extract_json_block(text):
    """Pull the first JSON array/object out of a model reply (fences, prose
    around it, trailing chatter all tolerated). Returns the parsed value or
    raises ValueError when nothing JSON-shaped is present."""
    if not text:
        raise ValueError("empty coordinator reply")
    # Strip markdown code fences if the reply wrapped the JSON in them.
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    body = fenced.group(1) if fenced else text
    # Find the first '[' or '{' and take the longest balanced run from there.
    start = min((i for i in (body.find("["), body.find("{")) if i != -1), default=-1)
    if start == -1:
        raise ValueError("no JSON block in coordinator reply: %r" % text[:200])
    open_ch = body[start]
    close_ch = "]" if open_ch == "[" else "}"
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(body)):
        ch = body[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return json.loads(body[start:i + 1])
    raise ValueError("unbalanced JSON block in coordinator reply: %r" % text[:200])


class LmPoolCoordinator:
    """Persistent lm_pool conversation + NIM/OpenRouter fan-out slicer.

    The session is a plain list of {role, content} turns kept in memory; every
    ``ask`` replays the transcript into the pool prompt (the hub endpoint is a
    completion, so persistence lives here, in the session object).
    """

    def __init__(self, config=None, coordinator_task=COORDINATOR_TASK,
                 llm_client=None):
        self._config = config if config is not None else {}
        self._coordinator_task = coordinator_task
        self._llm = llm_client          # injected in tests; lazy-imported otherwise
        self._session = []              # [{"role": "user"|"assistant", "content": ...}]
        self._lock = threading.Lock()

    # -- dependencies ---------------------------------------------------------

    @property
    def llm(self):
        """The llm_client module (lazily imported — it boots `main`)."""
        if self._llm is None:
            import llm_client  # lazy: importing it starts the live app
            self._llm = llm_client
        return self._llm

    @property
    def session(self):
        """A copy of the open coordinator conversation."""
        with self._lock:
            return list(self._session)

    def reset_session(self):
        """Close the current conversation and start a fresh one."""
        with self._lock:
            self._session = []

    # -- the persistent session -------------------------------------------------

    def ask(self, message):
        """One turn of the persistent lm_pool session. Appends the user message
        and the pool's reply to the session, and returns the reply text."""
        with self._lock:
            self._session.append({"role": "user", "content": message})
            transcript = "\n\n".join(
                "%s: %s" % (m["role"], m["content"]) for m in self._session)
        prompt = (
            "CONVERSATION SO FAR (this session stays open across turns):\n"
            "%s\n\nCURRENT REQUEST:\n%s" % (transcript, message))
        reply = self.llm.lm_complete(
            self._coordinator_task, prompt, COORDINATOR_SYSTEM_PROMPT,
            self._config)
        if reply is None or not str(reply).strip():
            raise LmPoolCoordinatorError(
                "lm_pool coordinator (%s) returned no reply" % self._coordinator_task)
        reply = str(reply)
        with self._lock:
            self._session.append({"role": "assistant", "content": reply})
        return reply

    # -- slicing -------------------------------------------------------------

    def slice_issue(self, issue):
        """Ask the open session to break `issue` into self-contained sub-tasks.

        Returns the list of Subtask; raises LmPoolCoordinatorError when the
        coordinator's reply is not parseable as a sub-task array."""
        prompt = _SLICE_TEMPLATE.format(limit=SUBTASK_CHAR_LIMIT,
                                        roles="/".join(VALID_ROLES),
                                        issue=issue)
        reply = self.ask(prompt)
        try:
            parsed = _extract_json_block(reply)
        except ValueError as e:
            raise LmPoolCoordinatorError("coordinator slicing failed: %s" % e) from e
        if not isinstance(parsed, list):
            parsed = [parsed]
        return [self._coerce_subtask(item, i) for i, item in enumerate(parsed)]

    def replan(self, failed, error, issue=""):
        """Ask the session how to re-slice a failed sub-task.

        Returns the replacement sub-tasks (usually one). The failed part's
        attempt/replan counters are updated by the caller (run_issue)."""
        prompt = _REPLAN_TEMPLATE.format(
            title=failed.title or failed.id, attempts=failed.attempts,
            spec=(failed.spec or "")[:2000], error=str(error)[:1000],
            limit=SUBTASK_CHAR_LIMIT, issue=(issue or failed.title)[:2000])
        reply = self.ask(prompt)
        try:
            parsed = _extract_json_block(reply)
        except ValueError as e:
            raise LmPoolCoordinatorError("coordinator re-slice failed: %s" % e) from e
        if not isinstance(parsed, list):
            parsed = [parsed]
        return [self._coerce_subtask(item, i) for i, item in enumerate(parsed)]

    @staticmethod
    def _coerce_subtask(item, index):
        """Validate/normalize one parsed sub-task entry into a Subtask."""
        if not isinstance(item, dict):
            raise LmPoolCoordinatorError(
                "sub-task #%d is not an object: %r" % (index, item))
        spec = str(item.get("spec") or "").strip()
        if not spec:
            raise LmPoolCoordinatorError("sub-task #%d has no spec" % index)
        role = str(item.get("role") or "coder").strip().lower()
        if role not in VALID_ROLES:
            role = "coder"
        return Subtask(
            id=str(item.get("id") or ("part-%d" % (index + 1))),
            title=str(item.get("title") or "").strip(),
            role=role, spec=spec)

    # -- worker selection -------------------------------------------------------

    def worker_candidates(self, role=None, config=None):
        """Idle NIM / OpenRouter :free candidates, best-capability first.

        A candidate qualifies when its provider is `nvidia` or `openrouter`,
        it is currently available, and (for openrouter) it is a :free model.
        When `role` is given, only candidates whose most-matched model_registry
        rule carries that `role` tag qualify. Returns [] when nothing is idle —
        the caller decides whether to wait or escalate."""
        cfg = config if config is not None else self._config
        try:
            candidates = self.llm._enumerate_candidates(cfg)
        except Exception:  # noqa: BLE001 - discovery failure == no idle workers
            return []
        out = []
        for c in candidates or []:
            provider = (c.get("provider") or "").lower().strip()
            if provider not in WORKER_PROVIDERS:
                continue
            if not c.get("available", True):
                continue
            model = c.get("model") or ""
            if provider == "openrouter":
                caps = c.get("caps") or {}
                if not (model.endswith(":free") or caps.get("cost_tier") == "free"):
                    continue  # strict :free gating for OpenRouter
            if role:
                rules = model_registry.find_matching_rules(provider, model, cfg)
                rule_roles = {str(r.get("role") or "").lower() for r in rules}
                if role not in rule_roles:
                    continue
            out.append(c)
        out.sort(key=lambda c: -model_registry.capability_rank(c.get("caps") or {}))
        return out

    def _worker_requirements(self, candidate):
        """LlmRequirements pinning one exact worker candidate."""
        return model_selection.LlmRequirements(
            complexity="medium",
            pin_key="%s|%s|%s" % (candidate.get("provider"),
                                  candidate.get("base_url") or "",
                                  candidate.get("model") or ""),
            prefer_capable_within_tier=True)

    # -- fan-out ---------------------------------------------------------------

    def run_subtask(self, subtask, candidate=None, config=None):
        """Dispatch ONE sub-task to an idle worker; returns a result dict.

        Raises LmPoolCoordinatorError when no candidate matches the sub-task's
        role, and re-raises worker errors after bumping subtask.attempts."""
        cfg = config if config is not None else self._config
        if candidate is None:
            cands = self.worker_candidates(subtask.role, config=cfg)
            candidate = cands[0] if cands else None
        if candidate is None:
            raise LmPoolCoordinatorError(
                "no idle %s worker for role %r (sub-task %s)"
                % ("/".join(WORKER_PROVIDERS), subtask.role, subtask.id))
        subtask.attempts += 1
        used = {}
        try:
            text = self.llm.call_llm(
                subtask.spec,
                system_prompt=WORKER_SYSTEM_PROMPTS.get(subtask.role,
                                                        WORKER_SYSTEM_PROMPTS["coder"]),
                task_id="lm_pool_coord:%s" % subtask.id,
                requirements=self._worker_requirements(candidate),
                used_model_out=used,
                config=cfg)
        except Exception as e:
            raise LmPoolCoordinatorError(
                "sub-task %s failed on %s/%s: %s"
                % (subtask.id, candidate.get("provider"), candidate.get("model"), e)) from e
        return {
            "subtask": subtask,
            "output": text,
            "provider": used.get("provider") or candidate.get("provider"),
            "model": used.get("model") or candidate.get("model"),
        }

    def run_issue(self, issue, config=None):
        """Full flow: slice -> fan out (re-slicing failures) -> assemble.

        Returns {"subtasks", "results", "assembled"} where each result is
        run_subtask's dict (plus ``escalated``/``error`` for parts that hit
        the two-failure rule)."""
        cfg = config if config is not None else self._config
        subtasks = self.slice_issue(issue)
        original_count = len(subtasks)
        results = []
        pending = list(subtasks)
        seen_ids = {s.id for s in subtasks}
        while pending:
            st = pending.pop(0)
            try:
                results.append(self.run_subtask(st, config=cfg))
            except LmPoolCoordinatorError as e:
                if st.attempts >= MAX_ATTEMPTS_PER_SUBTASK:
                    st.escalated = True
                    results.append({"subtask": st, "output": None,
                                    "error": str(e), "escalated": True})
                    continue
                # Two-failure rule aside, ask the open session to re-slice.
                if len(seen_ids) >= original_count * MAX_TOTAL_SLICES_FACTOR:
                    st.escalated = True
                    results.append({"subtask": st, "output": None,
                                    "error": "re-slice budget exhausted: %s" % e,
                                    "escalated": True})
                    continue
                st.replans += 1
                try:
                    replacements = self.replan(st, e, issue=issue)
                except LmPoolCoordinatorError:
                    st.escalated = True
                    results.append({"subtask": st, "output": None,
                                    "error": "re-slice failed: %s" % e,
                                    "escalated": True})
                    continue
                fresh = []
                for rep in replacements:
                    if rep.id in seen_ids:
                        rep.id = "%s-r%d" % (st.id, st.replans)
                    seen_ids.add(rep.id)
                    fresh.append(rep)
                # Queue the replacements in the coordinator's listed order,
                # ahead of anything still pending.
                pending[0:0] = fresh
        assembled = self.assemble(results, issue=issue)
        return {"subtasks": subtasks, "results": results, "assembled": assembled}

    def assemble(self, results, issue=""):
        """Feed worker outputs back into the open session for verification."""
        digest = json.dumps(
            [{"id": r["subtask"].id, "title": r["subtask"].title,
              "role": r["subtask"].role, "provider": r.get("provider"),
              "model": r.get("model"), "output": (r.get("output") or "")[:4000],
              "error": r.get("error")} for r in results],
            indent=1)[:16000]
        return self.ask(_ASSEMBLE_TEMPLATE.format(results=digest))