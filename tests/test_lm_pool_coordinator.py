"""Unit tests for lm_pool_coordinator.LmPoolCoordinator.

The llm_client module is injected as a fake (importing the real one boots
`main`), so these tests verify session persistence, slicing, fan-out and
re-slice-on-failure without any network or hub access. model_registry and
model_selection are the real pure modules — the role tags under test are the
shipped DEFAULT_MODEL_RULES ones."""
import os
import sys

# Standalone-run support: put the repo root (where lm_pool_coordinator.py
# lives) on the path so `python3 tests/test_lm_pool_coordinator.py` works
# without pytest (the convention test_attr_definition_lookup.py follows).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json

import lm_pool_coordinator as lpc


# --- fakes --------------------------------------------------------------------

class FakeLLM:
    """Stands in for llm_client: records lm_complete/call_llm traffic and
    replays scripted replies / candidates."""

    def __init__(self, lm_replies=None, candidates=None):
        self.lm_calls = []          # (task, prompt, system_prompt)
        self.call_calls = []        # kwargs of each call_llm
        self.lm_replies = list(lm_replies or [])
        self.candidates = list(candidates or [])
        self.call_llm_side_effects = []  # per-call exception or None

    def lm_complete(self, task, prompt, system_prompt, config, **kwargs):
        self.lm_calls.append((task, prompt, system_prompt))
        if self.lm_replies:
            return self.lm_replies.pop(0)
        return "{}"

    def _enumerate_candidates(self, config):
        return list(self.candidates)

    def call_llm(self, prompt, **kwargs):
        self.call_calls.append({"prompt": prompt, **kwargs})
        if self.call_llm_side_effects:
            effect = self.call_llm_side_effects.pop(0)
            if isinstance(effect, Exception):
                raise effect
        return "output for: %s" % prompt[:40]


def candidate(provider, model, role=None, available=True, rank=70, base_url=""):
    """One _enumerate_candidates-style entry with a registry-matched role tag."""
    caps = {"cost_tier": "free" if provider == "openrouter" and model.endswith(":free")
            else ("free" if provider == "ollama" else "cheap"),
            "capability_rank": rank, "max_complexity": "medium"}
    return {"provider": provider, "model": model, "base_url": base_url,
            "available": available, "caps": caps, "role": role}


SLICE_REPLY = json.dumps([
    {"id": "part-1", "title": "Scan the repo", "role": "scout",
     "spec": "List every file that touches auth."},
    {"id": "part-2", "title": "Write the fix", "role": "coder",
     "spec": "Patch the token refresh path."},
])

WORKERS = [
    # NIM: laguna is the tagged fast coder, bolt the tagged scout.
    candidate("nvidia", "poolside/laguna-xs-2.1", rank=84),
    candidate("nvidia", "nvidia/nemotron-3.5-bolt-e4b", rank=55),
    # OpenRouter: a :free reviewer and a PAID model that must be excluded.
    candidate("openrouter", "nvidia/nemotron-3.5-super-vl-120b-a12b:free", rank=80),
    candidate("openrouter", "anthropic/claude-sonnet-5.6", rank=95),
    # An unavailable NIM seat that must be excluded.
    candidate("nvidia", "nvidia/nemotron-3-ultra-550b-a55b", available=False, rank=88),
]


def make_coordinator(lm_replies=None, candidates=None):
    llm = FakeLLM(lm_replies=lm_replies, candidates=candidates if candidates is not None else WORKERS)
    return lpc.LmPoolCoordinator(config={}, llm_client=llm), llm


# --- session persistence -------------------------------------------------------

def test_session_persistence_across_turns():
    coord, llm = make_coordinator(lm_replies=["first reply", "second reply"])
    assert coord.session == []
    coord.ask("hello")
    coord.ask("again")
    # Two user + two assistant turns recorded, in order.
    assert [m["role"] for m in coord.session] == ["user", "assistant"] * 2
    # The second pool prompt replays the FIRST exchange (session stays open).
    second_prompt = llm.lm_calls[1][1]
    assert "hello" in second_prompt and "first reply" in second_prompt
    # Both turns went to the orchestrator pool task.
    assert all(task == "orchestrator" for task, _, _ in llm.lm_calls)
    coord.reset_session()
    assert coord.session == []


def test_session_property_is_a_copy():
    coord, _ = make_coordinator(lm_replies=["r"])
    coord.ask("hi")
    coord.session.append({"role": "user", "content": "injected"})
    assert len(coord.session) == 2  # external mutation does not leak in


def test_ask_raises_on_empty_reply():
    coord, _ = make_coordinator(lm_replies=[""])
    try:
        coord.ask("hi")
        assert False, "expected LmPoolCoordinatorError"
    except lpc.LmPoolCoordinatorError:
        pass


# --- slicing --------------------------------------------------------------------

def test_slice_issue_parses_subtasks():
    coord, llm = make_coordinator(lm_replies=["```json\n" + SLICE_REPLY + "\n```"])
    subtasks = coord.slice_issue("Big refactor of the auth layer")
    assert [s.id for s in subtasks] == ["part-1", "part-2"]
    assert [s.role for s in subtasks] == ["scout", "coder"]
    # The slicing prompt carries the char bound and the role vocabulary.
    prompt = llm.lm_calls[0][1]
    assert "6000" in prompt and "scout" in prompt and "coder" in prompt
    assert "Big refactor of the auth layer" in prompt


def test_slice_issue_rejects_unparseable_reply():
    coord, _ = make_coordinator(lm_replies=["I think we should do it in one go."])
    try:
        coord.slice_issue("whatever")
        assert False, "expected LmPoolCoordinatorError"
    except lpc.LmPoolCoordinatorError as e:
        assert "slicing failed" in str(e)


def test_slice_issue_coerces_bad_role_and_missing_id():
    coord, _ = make_coordinator(lm_replies=[json.dumps(
        [{"title": "no id, weird role", "role": "wizard", "spec": "do the thing"}])])
    subtasks = coord.slice_issue("x")
    assert subtasks[0].id == "part-1"
    assert subtasks[0].role == "coder"  # invalid role falls back to coder


# --- worker selection by role tag -------------------------------------------------

def test_worker_candidates_filter_by_provider_and_role():
    coord, _ = make_coordinator()
    # Coder role: only the laguna rule carries role=coder on a fan-out provider.
    coders = coord.worker_candidates("coder")
    assert [c["model"] for c in coders] == ["poolside/laguna-xs-2.1"]
    # Scout role: bolt (tagged scout); ultra is unavailable, paid OpenRouter excluded.
    scouts = coord.worker_candidates("scout")
    assert [c["model"] for c in scouts] == ["nvidia/nemotron-3.5-bolt-e4b"]
    # Reviewer role: the :free Nemotron Super on OpenRouter.
    reviewers = coord.worker_candidates("reviewer")
    assert [c["model"] for c in reviewers] == [
        "nvidia/nemotron-3.5-super-vl-120b-a12b:free"]


def test_worker_candidates_exclude_paid_openrouter_and_unavailable():
    coord, _ = make_coordinator()
    models = {c["model"] for c in coord.worker_candidates()}
    assert "anthropic/claude-sonnet-5.6" not in models       # paid OpenRouter
    assert "nvidia/nemotron-3-ultra-550b-a55b" not in models  # unavailable


# --- fan-out ------------------------------------------------------------------------

def test_run_subtask_pins_the_chosen_worker():
    coord, llm = make_coordinator()
    sub = lpc.Subtask(id="p1", title="t", role="coder", spec="patch it")
    result = coord.run_subtask(sub)
    assert result["output"].startswith("output for:")
    assert result["provider"] == "nvidia"
    call = llm.call_calls[0]
    assert call["prompt"] == "patch it"
    # The pin names the exact provider|base_url|model of the selected seat.
    assert call["requirements"].pin_key == "nvidia||poolside/laguna-xs-2.1"
    assert sub.attempts == 1


def test_run_subtask_raises_when_no_idle_worker():
    coord, _ = make_coordinator(candidates=[])
    sub = lpc.Subtask(id="p1", title="t", role="coder", spec="patch it")
    try:
        coord.run_subtask(sub)
        assert False, "expected LmPoolCoordinatorError"
    except lpc.LmPoolCoordinatorError as e:
        assert "no idle" in str(e)


def test_run_issue_fans_out_and_assembles():
    replies = [SLICE_REPLY, "assembled deliverable"]
    coord, llm = make_coordinator(lm_replies=replies)
    out = coord.run_issue("Big refactor of the auth layer")
    # Two slices were dispatched to workers.
    assert len(llm.call_calls) == 2
    prompts = [c["prompt"] for c in llm.call_calls]
    assert "List every file that touches auth." in prompts
    assert "Patch the token refresh path." in prompts
    # Both outputs went back through the open session for assembly.
    assemble_prompt = llm.lm_calls[-1][1]
    assert "part-1" in assemble_prompt and "output for:" in assemble_prompt
    assert out["assembled"] == "assembled deliverable"
    assert len(out["results"]) == 2
    assert not any(r.get("escalated") for r in out["results"])


# --- re-slice on failure -------------------------------------------------------------

def test_reslice_on_failure_then_dispatch_replacement():
    slice_reply = json.dumps([
        {"id": "part-1", "title": "only part", "role": "coder", "spec": "do everything"},
    ])
    replan_reply = json.dumps([
        {"id": "part-1a", "title": "first half", "role": "coder", "spec": "do half A"},
        {"id": "part-1b", "title": "second half", "role": "coder", "spec": "do half B"},
    ])
    coord, llm = make_coordinator(
        lm_replies=[slice_reply, replan_reply, "assembled after reslice"])
    # The first worker call fails; the replacements succeed.
    llm.call_llm_side_effects = [RuntimeError("worker exploded")]
    out = coord.run_issue("do everything", )
    # Calls: original fail, then the two replacements.
    assert len(llm.call_calls) == 3
    assert llm.call_calls[0]["prompt"] == "do everything"
    assert llm.call_calls[1]["prompt"] == "do half A"
    assert llm.call_calls[2]["prompt"] == "do half B"
    # The re-slice turn quoted the failure back to the coordinator.
    replan_prompt = llm.lm_calls[1][1]
    assert "worker exploded" in replan_prompt and "do everything" in replan_prompt
    assert len(out["results"]) == 2
    assert not any(r.get("escalated") for r in out["results"])
    assert out["assembled"] == "assembled after reslice"


def test_two_failure_rule_escalates_without_endless_retry():
    slice_reply = json.dumps([
        {"id": "part-1", "title": "doomed", "role": "coder", "spec": "impossible"},
    ])
    retry_reply = json.dumps([
        {"id": "part-1a", "title": "retry", "role": "coder", "spec": "impossible again"},
    ])
    coord, llm = make_coordinator(
        lm_replies=[slice_reply, retry_reply, retry_reply,
                    "assembled with an escalated part"])
    # Every worker call fails.
    llm.call_llm_side_effects = [RuntimeError("boom")] * 10
    out = coord.run_issue("impossible")
    # part-1 fails -> re-slice -> part-1a fails -> re-slice -> part-1a-r1
    # fails -> the re-slice budget (3 slices off 1 original) escalates it.
    # The doomed lineage never gets a fourth dispatch.
    assert len(llm.call_calls) == 3
    escalated = [r for r in out["results"] if r.get("escalated")]
    assert len(escalated) == 1
    assert escalated[0]["subtask"].id == "part-1a-r1"
    assert "re-slice budget exhausted" in escalated[0]["error"]
    assert out["assembled"] == "assembled with an escalated part"


if __name__ == "__main__":
    # Standalone runner (no pytest): run every test_* function, report, exit.
    _failures = 0
    for _name in sorted(k for k in list(globals()) if k.startswith("test_")):
        try:
            globals()[_name]()
            print("PASS", _name)
        except Exception as _e:  # noqa: BLE001
            _failures += 1
            print("FAIL", _name, "-", type(_e).__name__, _e)
    print("%d failure(s)" % _failures)
    sys.exit(1 if _failures else 0)