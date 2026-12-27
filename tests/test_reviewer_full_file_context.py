"""Tool-capable reviewers must be handed the touched files, like tools-blind ones.

_run_reviewer_turn has two context strategies. The tools-blind path proactively
embedded the FULL text of every file the diff touches. The tool-capable path
embedded nothing and made the reviewer spend fetch calls rediscovering it.

Measured on LM-AB across 98 reviewed PRs: 9 of 35 panel-1 Rejects (26%) cited
something the reviewer could not verify rather than an actual defect, and every
one of those PRs had zero findings, errors, warnings and advisories. On lm#1047
claude-opus-5.5 said so outright:

    "I could not verify two key dependencies before the tool budget ran out,
     and that is the main reason for the Reject."

Its two blockers were whether `ipaddress` was imported in threat_monitor.py and
whether `_console_creds_for_tenant` existed in console.py. Both files were
touched by the diff, so both were answerable from context that already existed —
and claude-opus-5, reviewing the SAME diff on the SAME panel, confirmed both
were fine.

Both paths now share _full_file_context.

fix_engine imports main (which boots workers), so this uses the codebase's
AST-extraction pattern rather than importing the module.
"""
import ast
import json
import re

import pytest


SRC_PATH = "fix_engine.py"


def _extract(names):
    src = open(SRC_PATH, encoding="utf-8").read()
    segs = []
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            segs.append(ast.get_source_segment(src, node))
    return "\n\n".join(segs)


class _Logger:
    def __getattr__(self, name):
        if name in ("debug", "info", "warning", "error", "exception"):
            return lambda *a, **k: None
        raise AttributeError(name)


VERDICT = '{"confidence": 0.9, "verdict": "Approve", "critique": "ok"}'

THREAT_MONITOR = "import ipaddress\nimport time\n\ndef block_manual(ip):\n    ...\n"
CONSOLE = "def _console_creds_for_tenant(t):\n    return set()\n"

DIFF = (
    "Review this diff.\n"
    "--- a/core/src/threat_monitor.py\n+++ b/core/src/threat_monitor.py\n"
    "@@\n+    ipaddress.ip_address(ip)\n"
    "--- a/core/src/console.py\n+++ b/core/src/console.py\n"
    "@@\n+    own = _console_creds_for_tenant(t)\n"
)

FILES = {
    "core/src/threat_monitor.py": THREAT_MONITOR,
    "core/src/console.py": CONSOLE,
}


def _build(dispatch_results, fetch=None, fetch_log=None, config=None,
           context_max_chars=24000, total_max_chars=72000):
    ns = {
        "json": json,
        "re": re,
        "logger": _Logger(),
        "load_config": lambda: config or {},
        "_REVIEW_TOOLS": [{"type": "function", "function": {"name": "fetch_repo_file"}}],
        "_REVIEW_TOOL_MAX_ITER": 7,
        "_REVIEW_TOOL_MAX_FILES": 5,
        "_REVIEW_FILE_MAX_CHARS": 20000,
        "_REVIEW_CONTEXT_MAX_CHARS": context_max_chars,
        "_REVIEW_TOTAL_MAX_CHARS": total_max_chars,
        "_REASONING_MODEL_CONTEXT_MAX_CHARS": 16000,
        "_REASONING_MODEL_TOTAL_MAX_CHARS": 20000,
        "_REVIEWER_JSON_SCHEMA": {},
        "_DIFF_FILE_HEADER_RE": re.compile(r"\+\+\+ b/(\S+)"),
        # _full_file_context now resolves paths via _diff_context_paths, which
        # reads BOTH module regexes. The stub above stays authoritative for this
        # harness's "+++ b/<path>" fixtures; the plain header is the real one so
        # pr_review's "--- <path>" style is exercised here too.
        "_PLAIN_FILE_HEADER_RE": re.compile(r"^--- (?!a/)([^\s/][^\s]*)$", re.MULTILINE),
        "_parse_review_text_tool_calls": lambda t: (t, []),
        "call_llm": lambda *a, **k: "",
    }

    def _default_fetch(repo, head_sha, path, **kw):
        if fetch_log is not None:
            fetch_log.append(path)
        if path in FILES:
            return {"content": FILES[path]}
        return {"error": "not found"}

    ns["_fetch_repo_file_for_review"] = fetch or _default_fetch

    calls = []

    class _FakeLlmClient:
        @staticmethod
        def _try_candidate(candidate, messages, tools, _f, task_id, config, **kw):
            calls.append({"messages": [dict(m) for m in messages], "tools": tools})
            nxt = dispatch_results[len(calls) - 1]
            if isinstance(nxt, Exception):
                return None, nxt
            return nxt, None

    ns["llm_client"] = _FakeLlmClient
    exec(_extract({"_run_reviewer_turn", "_full_file_context", "_diff_context_paths",
                   "_extract_reviewer_verdict", "_truncate_diff", "_cap_diff_per_file",
                   "_parse_reviewer_json", "_has_verdict_key", "_canon_verdict_keys",
                   "_balanced_brace_span", "_is_reasoning_model_with_low_threshold",
                   "_get_review_caps_for_model"}), ns)  # noqa: S102 — repo-standard test pattern
    return ns, calls


def _run_tool_capable(results, **kw):
    ns, calls = _build(results, **kw)
    out = ns["_run_reviewer_turn"](DIFF, "sys", {"provider": "copilot", "model": "claude-opus-5"},
                                   "task", object(), "abc123")
    return out, calls


def _first_user_prompt(calls):
    return [m for m in calls[0]["messages"] if m["role"] == "user"][0]["content"]


def test_tool_capable_reviewer_receives_the_touched_files():
    """The regression: this path used to send the diff and nothing else."""
    _, calls = _run_tool_capable([{"text": VERDICT, "tool_calls": []}])
    body = _first_user_prompt(calls)
    assert "import ipaddress" in body, "threat_monitor.py content missing"
    assert "_console_creds_for_tenant" in body, "console.py content missing"


def test_both_touched_files_are_labelled():
    _, calls = _run_tool_capable([{"text": VERDICT, "tool_calls": []}])
    body = _first_user_prompt(calls)
    assert "--- FULL FILE: core/src/threat_monitor.py ---" in body
    assert "--- FULL FILE: core/src/console.py ---" in body


def test_tool_capable_context_says_not_to_spend_budget_refetching():
    _, calls = _run_tool_capable([{"text": VERDICT, "tool_calls": []}])
    body = _first_user_prompt(calls)
    assert "do NOT need to spend your fetch budget" in body
    assert "unverifiable" in body


def test_the_tool_is_still_offered():
    """Up-front context supplements the tool, it does not replace it."""
    _, calls = _run_tool_capable([{"text": VERDICT, "tool_calls": []}])
    assert calls[0]["tools"] is not None
    assert "fetch_repo_file" in _first_user_prompt(calls)


def test_tools_blind_path_still_gets_context_with_its_own_wording():
    ns, calls = _build([VERDICT])
    ns["_run_reviewer_turn"](DIFF, "sys", {"provider": "groq", "model": "llama"},
                             "task", None, None)
    # repo/head_sha are None -> no context is fetchable at all
    assert calls[0]["tools"] is None

    ns2, calls2 = _build([VERDICT])
    ns2["_run_reviewer_turn"](DIFF, "sys", {"provider": "claude_cli", "model": "claude"},
                              "task", object(), "abc123")
    body = [m for m in calls2[0]["messages"] if m["role"] == "user"][0]["content"]
    assert "can't fetch files on its own" in body
    assert "import ipaddress" in body


def test_context_is_capped_at_the_file_budget():
    many = "Review.\n" + "".join(
        f"--- a/f{i}.py\n+++ b/f{i}.py\n@@\n+x\n" for i in range(12))
    log = []
    ns, calls = _build([{"text": VERDICT, "tool_calls": []}], fetch_log=log)
    ns["_run_reviewer_turn"](many, "sys", {"provider": "copilot", "model": "claude-opus-5"},
                             "task", object(), "abc123")
    assert len(log) == 5, f"fetched {len(log)} files; must stop at _REVIEW_TOOL_MAX_FILES"


def test_a_failing_fetch_never_breaks_the_review():
    def _boom(repo, head_sha, path, **kw):
        raise RuntimeError("github down")

    out, calls = _run_tool_capable([{"text": VERDICT, "tool_calls": []}], fetch=_boom)
    assert json.loads(out)["verdict"] == "Approve"
    body = _first_user_prompt(calls)
    assert "FULL FILE" not in body


def test_no_fetchable_files_adds_no_header():
    def _none(repo, head_sha, path, **kw):
        return {"error": "not found"}

    _, calls = _run_tool_capable([{"text": VERDICT, "tool_calls": []}], fetch=_none)
    assert "FULL FILE" not in _first_user_prompt(calls)


def test_missing_repo_or_head_yields_no_context():
    ns, _ = _build([VERDICT])
    assert ns["_full_file_context"](None, "abc", DIFF, True) == ""
    assert ns["_full_file_context"](object(), None, DIFF, True) == ""


def _run_lm(task, repo, head_sha, fetch=None, fetch_log=None):
    """Run the lm reviewer turn with a stub lm_complete; return (out, lm_calls, try_calls)."""
    ns, try_calls = _build([], fetch=fetch, fetch_log=fetch_log, config={"LM_REPO_TOOLS": False})
    lm_calls = []

    def _lm_complete(*args, **kwargs):
        """Capture the exact local role and bounded prompt."""
        lm_calls.append((args, kwargs))
        return VERDICT

    ns["llm_client"].lm_complete = _lm_complete
    out = ns["_run_reviewer_turn"](DIFF, "sys", {"provider": "lm", "model": "lm:" + task, "lm_task": task},
                                   task, repo, head_sha)
    return out, lm_calls, try_calls


def test_local_review_accepts_witnessed_file_request_shapes(tmp_path):
    """Flat function calls and path-only read_file use the bounded review fetch."""
    fetched = []
    ns, _ = _build([], config={"LM_REPO_TOOLS": True}, fetch_log=fetched)
    requests = []

    def complete(task, prompt, *args, **kwargs):
        """Return the two live response shapes before a final review verdict."""
        request = json.loads(prompt)
        requests.append(request)
        if len(requests) == 1:
            return json.dumps({"type": "function", "name": "fetch_repo_file",
                               "parameters": {"path": "core/src/console.py"}})
        assert request["conversation"][-1]["role"] == "tool"
        if len(requests) == 2:
            return json.dumps({"tool_calls": [{"function": {
                "name": "read_file", "arguments": {"path": "core/src/threat_monitor.py"},
            }}]})
        return VERDICT

    ns["llm_client"].lm_complete = complete
    result = ns["_run_reviewer_turn"](
        "Review the change", "Review", {"provider": "lm", "model": "local", "lm_task": "review"},
        "issue", None, None, repo_checkout_path=str(tmp_path))
    assert json.loads(result)["verdict"] == "Approve"
    assert fetched == ["core/src/console.py", "core/src/threat_monitor.py"]


@pytest.mark.parametrize("task", ["review", "review_deep"])
def test_lm_reviewer_receives_the_touched_files(task):
    """lm reviewers get the full touched files up front, deferred to local dispatch."""
    fetched = []
    out, lm_calls, try_calls = _run_lm(task, object(), "abc123", fetch_log=fetched)
    assert json.loads(out)["verdict"] == "Approve"
    assert len(lm_calls) == 1
    args, kwargs = lm_calls[0]
    assert args[0] == task
    body = json.dumps([args, kwargs], default=str)
    assert "--- FULL FILE: core/src/threat_monitor.py ---" in body
    assert "--- FULL FILE: core/src/console.py ---" in body
    assert "import ipaddress" in body
    assert "on its own" in body
    assert fetched == list(FILES)
    assert kwargs.get("defer_local") is True
    assert try_calls == []


@pytest.mark.parametrize("case", ["no_repo", "fetch_raises"])
def test_lm_reviewer_degrades_gracefully_without_context(case):
    """With no repo or a failing fetch, the unchanged diff is still reviewed locally."""
    def _boom(repo, head_sha, path, **kw):
        """Simulate an unavailable source fetch."""
        raise RuntimeError("github down")

    if case == "no_repo":
        repo, fetch = None, None
    else:
        repo, fetch = object(), _boom
    out, lm_calls, try_calls = _run_lm("review", repo, "abc123", fetch=fetch)
    assert json.loads(out)["verdict"] == "Approve"
    assert len(lm_calls) == 1
    body = json.dumps(lm_calls[0], default=str)
    assert "_console_creds_for_tenant" in body
    assert "FULL FILE" not in body
    assert try_calls == []


@pytest.mark.parametrize("task", ["review", "review_deep"])
def test_local_review_fetches_additional_source_through_existing_loop(task):
    """Local seats inspect out-of-diff files instead of guessing or using cloud."""
    fetched = []
    ns, cloud_calls = _build([], fetch_log=fetched)
    turns = []

    def complete(role, prompt, system, config, **kwargs):
        """Request one extra file, then use its result in an ordinary verdict."""
        request = json.loads(prompt)
        turns.append(request)
        assert role == task
        assert config["lm_llm_tasks"] == {task: task}
        assert config["lm_pool_only"] and config["lm_pool_wait_s"] == 0
        assert kwargs == {"defer_local": True, "response_format": "json", "request_scope": "t"}
        if len(turns) == 1:
            assert request["tools"][0]["function"]["name"] == "fetch_repo_file"
            assert "import ipaddress" in prompt
            return json.dumps({"tool_calls": [{"function": {
                "name": "fetch_repo_file", "arguments": {"path": "core/src/console.py"},
            }}]})
        assert request["conversation"][-1]["role"] == "tool"
        assert "_console_creds_for_tenant" in request["conversation"][-1]["content"]
        return VERDICT

    ns["llm_client"].lm_complete = complete
    result = ns["_run_reviewer_turn"](
        DIFF, "sys", {"provider": "lm", "lm_task": task}, "t", object(), "abc")
    assert json.loads(result)["verdict"] == "Approve"
    assert len(turns) == 2 and fetched == list(FILES) + ["core/src/console.py"]
    assert cloud_calls == []


def _run_lm_recording_config(config):
    """Run one lm reviewer tool turn; return the exact config lm_complete saw."""
    ns, _ = _build([], config=config)
    seen = []

    def complete(role, prompt, system, cfg, **kwargs):
        """Record the routing config and answer with a plain verdict."""
        seen.append(cfg)
        return VERDICT

    ns["llm_client"].lm_complete = complete
    out = ns["_run_reviewer_turn"](
        DIFF, "sys", {"provider": "lm", "lm_task": "review"}, "t", object(), "abc")
    assert json.loads(out)["verdict"] == "Approve"
    assert len(seen) == 1, "exactly one pinned local turn is expected"
    return seen[0]


def test_local_reviewer_turn_respects_lm_pool_only_false():
    """An operator's lm_pool_only=False must not be re-pinned to True on the
    reviewer tool path: a busy pool then spills over to the free cloud tiers
    (NVIDIA NIM / OpenRouter :free) instead of holding the turn."""
    cfg = _run_lm_recording_config({"LM_REPO_TOOLS": True, "lm_pool_only": False})
    assert cfg["lm_pool_only"] is False
    assert cfg["lm_pool_wait_s"] == 0


def test_local_reviewer_turn_defaults_to_pool_only():
    """Without an explicit pin the reviewer tool path stays pool-only."""
    cfg = _run_lm_recording_config({"LM_REPO_TOOLS": True})
    assert cfg["lm_pool_only"] is True
    assert cfg["lm_pool_wait_s"] == 0


def test_local_reviewer_turn_keeps_pool_only_when_set_true():
    """An explicit True pin is honored unchanged."""
    cfg = _run_lm_recording_config({"LM_REPO_TOOLS": True, "lm_pool_only": True})
    assert cfg["lm_pool_only"] is True
    assert cfg["lm_pool_wait_s"] == 0


def test_local_review_includes_proposed_checkout_without_github_ref(tmp_path):
    """Issue reviews must read the working tree, not require a GitHub commit."""
    ns, cloud_calls = _build([], config={"LM_REPO_TOOLS": False})
    seen = []

    def fetch(repo, head_sha, path, checkout_path=None, **kwargs):
        """Require the actual proposed checkout as the source."""
        assert repo is None and head_sha is None
        assert checkout_path == str(tmp_path)
        seen.append(path)
        return {"content": "PROPOSED_SOURCE"}

    def complete(task, prompt, *args, **kwargs):
        """Verify the context passed to a prompt-only local reviewer."""
        assert "PROPOSED_SOURCE" in prompt
        return VERDICT

    ns["_fetch_repo_file_for_review"] = fetch
    ns["llm_client"].lm_complete = complete
    assert ns["_run_reviewer_turn"](
        DIFF, "sys", {"provider": "lm", "lm_task": "review"}, "t", None, None,
        repo_checkout_path=str(tmp_path)) == VERDICT
    assert seen == list(FILES) and cloud_calls == []


@pytest.mark.parametrize("fail_at_wrapup", [False, True])
def test_local_review_dispatch_signal_is_never_swallowed(fail_at_wrapup):
    """An uncertain or busy final turn must not become stale success-shaped text."""
    ns, cloud_calls = _build([])
    marker = RuntimeError("local dispatch signal")
    turns = []

    def complete(task, prompt, *args, **kwargs):
        """Fail before inspection or at the forced no-tools conclusion."""
        request = json.loads(prompt)
        turns.append(request)
        if not fail_at_wrapup or not request["tools"]:
            raise marker
        return json.dumps({"tool_calls": [{"function": {
            "name": "fetch_repo_file", "arguments": {"path": "core/src/console.py"},
        }}]})

    ns["llm_client"].lm_complete = complete
    with pytest.raises(RuntimeError) as err:
        ns["_run_reviewer_turn"](
            DIFF, "sys", {"provider": "lm", "lm_task": "review"}, "t", None, None,
            repo_checkout_path="/checkout")
    assert err.value is marker
    assert len(turns) == (ns["_REVIEW_TOOL_MAX_ITER"] + 1 if fail_at_wrapup else 1)
    assert cloud_calls == []


# --- Review-conversation scoping (qwen4 stub regression) -------------------
# Measured 2026-12-13: the local pool model (qwen4) degenerates into 18-140
# char stub replies on review conversations of ~28-40k tokens, even though its
# num_ctx is 65536 and it physically processes 70k+ token prompts. The strict
# envelope correctly rejects those stubs, so the failure surfaced as
# "invalid tool-call envelope" (lm:2463) and "input budget exceeded" (lm:2477).
# The fix keeps the review conversation inside the model's working envelope:
# the inline FULL-FILE context is budgeted, and the per-file diff is capped so
# one large file cannot starve the rest. These tests pin that scoping.


def _big_diff(n_files=4, per_file=30000):
    """A unified diff where each file's section is large (exercises the cap)."""
    parts = ["diff --git a/f%d.py b/f%d.py\n" % (i, i) for i in range(n_files)]
    body = []
    for i in range(n_files):
        body.append("diff --git a/f%d.py b/f%d.py\n" % (i, i))
        body.append("--- a/f%d.py\n+++ b/f%d.py\n@@\n" % (i, i))
        body.append("+" + ("x" * per_file) + "\n")
    return "".join(body)


def test_inline_file_context_is_budgeted_not_unbounded():
    """Whole files are embedded only up to _REVIEW_CONTEXT_MAX_CHARS."""
    big = "y" * 15000  # each file's content is 15k chars
    files = {"a.py": big, "b.py": big, "c.py": big}
    diff = ("Review.\n" + "".join(
        "--- a/%s\n+++ b/%s\n@@\n+x\n" % (p, p) for p in files))

    def fetch(repo, head_sha, path, **kw):
        if path in files:
            return {"content": files[path]}
        return {"error": "not found"}

    ns, _ = _build([{"text": VERDICT, "tool_calls": []}], fetch=fetch,
                   context_max_chars=24000)
    ctx = ns["_full_file_context"](object(), "abc", diff, True)
    embedded = ctx.count("--- FULL FILE:")
    # 24000 budget / 15000 per file => at most 1 whole file embedded (2 would be 30k).
    assert embedded <= 1, f"embedded {embedded} whole files; budget should cap at 1"
    assert len(ctx) < 24000 + 2000, "context addendum exceeds its budget"


def test_omitted_files_are_flagged_for_the_fetch_tool():
    """A file dropped by the budget is named so the reviewer fetches it, not guesses."""
    big = "y" * 15000
    files = {"a.py": big, "b.py": big}
    diff = ("Review.\n" + "".join(
        "--- a/%s\n+++ b/%s\n@@\n+x\n" % (p, p) for p in files))

    def fetch(repo, head_sha, path, **kw):
        if path in files:
            return {"content": files[path]}
        return {"error": "not found"}

    ns, _ = _build([{"text": VERDICT, "tool_calls": []}], fetch=fetch,
                   context_max_chars=24000)
    ctx = ns["_full_file_context"](object(), "abc", diff, True)
    # One file fits (15k <= 24k); the second (30k total) is omitted and named.
    assert "--- FULL FILE: a.py ---" in ctx
    assert "b.py" in ctx and "omitted" in ctx, "omitted file must be named for fetch_repo_file"


def test_per_file_diff_capping_keeps_every_changed_file():
    """One huge file's diff cannot consume the whole diff budget."""
    ns, _ = _build([{"text": VERDICT, "tool_calls": []}])
    diff = _big_diff(n_files=4, per_file=30000)
    capped = ns["_cap_diff_per_file"](diff, 20000)
    # Every file header survives, and no single section exceeds the per-file cap.
    assert capped.count("diff --git") == 4, "per-file capping dropped a file's section"
    for i in range(4):
        seg = capped.split("diff --git a/f%d.py" % i)[1].split("diff --git")[0]
        assert len(seg) <= 20000 + 200, f"file f{i} section not capped"


def test_per_file_capping_leaves_small_diffs_untouched():
    ns, _ = _build([{"text": VERDICT, "tool_calls": []}])
    small = _big_diff(n_files=2, per_file=100)
    assert ns["_cap_diff_per_file"](small, 20000) == small


def test_context_budget_tightens_the_inline_cap():
    """A caller-supplied context_budget shrinks the cap below the flat budget."""
    big = "y" * 15000
    files = {"a.py": big, "b.py": big}
    diff = ("Review.\n" + "".join(
        "--- a/%s\n+++ b/%s\n@@\n+x\n" % (p, p) for p in files))

    def fetch(repo, head_sha, path, **kw):
        if path in files:
            return {"content": files[path]}
        return {"error": "not found"}

    ns, _ = _build([{"text": VERDICT, "tool_calls": []}], fetch=fetch)
    # Flat 24000 budget: the first 15k file fits, the second (30k) is omitted.
    assert ns["_full_file_context"](object(), "abc", diff, True).count("--- FULL FILE:") == 1
    # Tight 10000 budget (< 15000 per file): even the first file is dropped.
    assert ns["_full_file_context"](object(), "abc", diff, True,
                                    context_budget=10000) == ""


def test_lm_reviewer_sizes_inline_context_to_the_total_budget():
    """LM inline context is what's left of the total budget after the prompt.

    With a tight total budget, a 15k-char touched file cannot fit after the
    diff, so the reviewer receives the diff with NO inline context — the whole
    prompt stays inside the local model's working envelope instead of stacking
    diff + context into the ~24k-token stub zone that wedged lm:2463/2477.
    """
    big = "y" * 15000
    files = {"core/src/a.py": big, "core/src/b.py": big}
    diff = ("Review this diff.\n" + "".join(
        "--- a/%s\n+++ b/%s\n@@\n+x\n" % (p, p) for p in files))

    def fetch(repo, head_sha, path, **kw):
        if path in files:
            return {"content": files[path]}
        return {"error": "not found"}

    # total_max_chars=10000 leaves context_budget = 10000 - len(diff) < 15000.
    ns, _ = _build([], config={"LM_REPO_TOOLS": False}, fetch=fetch,
                   total_max_chars=10000)
    lm_calls = []

    def _lm_complete(*args, **kwargs):
        lm_calls.append((args, kwargs))
        return VERDICT

    ns["llm_client"].lm_complete = _lm_complete
    out = ns["_run_reviewer_turn"](diff, "sys",
                                   {"provider": "lm", "model": "lm:review",
                                    "lm_task": "review"},
                                   "t", object(), "abc123")
    assert json.loads(out)["verdict"] == "Approve"
    body = json.dumps(lm_calls[0], default=str)
    assert "FULL FILE" not in body, "tight total budget should drop inline context"


def test_review_caps_are_seat_aware_for_lm_aliases():
    """An LM seat's "model" is an alias (lm:<task>) that never names the serving
    model, so the seat task/label — not the alias — decide the working envelope.

    The review_deep seat is DeepSeek-backed (see _LM_REVIEW_PASSES) and stubs at
    ~5K tokens, but its alias "lm:review_deep" contains no "deepseek" substring, so
    keying off the alias alone handed it the loose qwen4 caps. That is the wedge
    behind lm:2203: the prompt overshot the envelope, the reviewer stubbed, and the
    panel looped on local_reviewer_failed. A bare model-name call still classifies
    cloud/claude reviewers directly (backward compatible).
    """
    ns, _ = _build([])
    caps = ns["_get_review_caps_for_model"]
    # review_deep seat -> DeepSeek-backed -> tight envelope.
    assert caps("lm:review_deep", {"lm_task": "review_deep",
                                   "label": "DeepSeek"}) == (16000, 20000)
    # review seat -> qwen4-backed -> loose envelope.
    assert caps("lm:review", {"lm_task": "review",
                              "label": "Qwen"}) == (24000, 72000)
    # The label alone also carries the vendor (belt-and-braces signal).
    assert caps("lm:whatever", {"lm_task": "",
                                "label": "DeepSeek"}) == (16000, 20000)
    # Bare model-name calls are unchanged (no candidate given).
    assert caps("deepseek-r1:70b") == (16000, 20000)
    assert caps("qwen4:35b-a3b") == (24000, 72000)
    assert caps("claude-opus-5.5") == (24000, 72000)


def test_review_deep_seat_truncates_oversized_prompt_to_the_tight_envelope():
    """The inline-context cap cannot shrink a base prompt that is ALREADY over the
    envelope, so the whole prompt is cut on a line boundary with a marker.

    Issue + diff alone can exceed the tight total cap; an over-large prompt is what
    drives the ~5K-token stub. The cut must keep the WHOLE prompt inside the
    reviewer's working envelope and tell the reviewer the cut is a size limit, not a
    syntax error, so it does not misread the truncation as a defect.
    """
    # A prompt with newlines so the line-boundary cut lands near (not far below) the cap.
    big_prompt = "Review this diff.\n" + ("line of diff context that is fairly long\n" * 700)
    assert len(big_prompt) > 20000
    ns, _ = _build([], config={"LM_REPO_TOOLS": False})
    lm_calls = []

    def _lm_complete(*args, **kwargs):
        lm_calls.append((args, kwargs))
        return VERDICT

    ns["llm_client"].lm_complete = _lm_complete
    seat = {"provider": "lm", "model": "lm:review_deep", "lm_task": "review_deep",
            "label": "DeepSeek", "available": True}
    out = ns["_run_reviewer_turn"](big_prompt, "sys", seat, "t", object(), "abc123")
    assert json.loads(out)["verdict"] == "Approve"
    sent_prompt = lm_calls[0][0][1]  # lm_complete(lm_task, full_prompt, ...)
    assert len(sent_prompt) <= 20000, "review_deep seat must stay in the tight envelope"
    assert "truncated" in sent_prompt, "oversized prompt must carry the size-limit marker"
