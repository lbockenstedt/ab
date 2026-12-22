"""A reviewer that spends its whole tool budget must still be asked for a verdict.

_run_reviewer_turn drives a bounded tool-calling loop (fetch_repo_file). The loop
returned `last_text` when it ran out of iterations — but `last_text` is the
narration that came ALONGSIDE the model's final tool call, not an answer. The
model was still mid-investigation; it had never been asked to conclude.

Live on LM-AB this produced exactly two shapes, both logged as "returned no
parseable verdict after retry":

    Reviewer (copilot/claude-opus-5.5) ... raw response: "Key uncertainties: whether `_console...
    Reviewer (copilot/claude-opus-5)   ... raw response: ''

Those reviewers were then dropped from the panel, which pushed the panel's
verdict/confidence around and kept auto-remediation cycling on PRs whose diffs
were big enough to need several file fetches (cs#143, lm#1047, qa#16). A direct
probe of the same models with a small prompt returned clean JSON every time, so
the models were never the problem — the loop just never let them answer.

The loop now makes one final tools-free turn telling the reviewer its budget is
gone and it must answer from what it has seen.

Also pins the two budgets against drifting back apart: _REVIEW_TOOL_MAX_ITER was
3 while _REVIEW_TOOL_MAX_FILES was 5, so a reviewer fetching one file per turn
ran out of TURNS after 2 files and could never reach the file budget it was told
it had.

fix_engine imports main (which boots workers), so this uses the codebase's
AST-extraction pattern rather than importing the module.
"""
import ast
import json
import re
import sys
import types

import pytest


SRC_PATH = "fix_engine.py"


def _extract(names):
    src = open(SRC_PATH, encoding="utf-8").read()
    segs = []
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            segs.append(ast.get_source_segment(src, node))
    return "\n\n".join(segs)


def _constant(name):
    """Read an int module constant without importing fix_engine."""
    src = open(SRC_PATH, encoding="utf-8").read()
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found")


class _Logger:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if name in ("debug", "info", "warning", "error", "exception"):
            return lambda msg, *a: self.calls.append(msg % a if a else msg)
        raise AttributeError(name)


def _build_ns(dispatch_results, fetch=None, monkeypatch=None):
    """Exec _run_reviewer_turn in a synthetic namespace and return (ns, calls).

    dispatch_results: list consumed one per _dispatch call. Each entry is either
    an Exception (raised) or the value returned. With ``monkeypatch`` the
    private pool path is used: a fake local_repo_agent.PoolToolAdapter consumes
    the same list, and ``fetch`` stubs _fetch_repo_file_for_review.
    """
    ns = {
        "json": json,
        "re": re,
        "logger": _Logger(),
        "load_config": lambda: {},
        "_REVIEW_TOOLS": [{"type": "function", "function": {"name": "fetch_repo_file"}}],
        "_REVIEW_TOOL_MAX_ITER": _constant("_REVIEW_TOOL_MAX_ITER"),
        "_REVIEW_TOOL_MAX_FILES": _constant("_REVIEW_TOOL_MAX_FILES"),
        "_REVIEW_FILE_MAX_CHARS": 20000,
        "_REVIEW_CONTEXT_MAX_CHARS": _constant("_REVIEW_CONTEXT_MAX_CHARS"),
        "_REVIEW_TOTAL_MAX_CHARS": _constant("_REVIEW_TOTAL_MAX_CHARS"),
        "_REASONING_MODEL_CONTEXT_MAX_CHARS": _constant("_REASONING_MODEL_CONTEXT_MAX_CHARS"),
        "_REASONING_MODEL_TOTAL_MAX_CHARS": _constant("_REASONING_MODEL_TOTAL_MAX_CHARS"),
        "_REVIEWER_JSON_SCHEMA": {},
        "_DIFF_FILE_HEADER_RE": re.compile(r"\+\+\+ b/(\S+)"),
        # See test_reviewer_full_file_context: _full_file_context resolves paths
        # through _diff_context_paths, which reads BOTH module regexes.
        "_PLAIN_FILE_HEADER_RE": re.compile(r"^--- (?!a/)([^\s/][^\s]*)$", re.MULTILINE),
        "_parse_review_text_tool_calls": lambda t: (t, []),
        "_fetch_repo_file_for_review": fetch or (lambda *a, **k: {"content": "x = 1"}),
        "call_llm": lambda *a, **k: "",
    }
    calls = []

    class _FakeLlmClient:
        LmPoolDeferred = type("LmPoolDeferred", (Exception,), {})
        LmPoolDispatchUnknown = type("LmPoolDispatchUnknown", (Exception,), {})
        LmPoolUnavailable = type("LmPoolUnavailable", (Exception,), {})

        @staticmethod
        def _try_candidate(candidate, messages, tools, _flag, task_id, config, **kwargs):
            calls.append({"messages": [dict(m) for m in messages], "tools": tools})
            nxt = dispatch_results[len(calls) - 1]
            if isinstance(nxt, Exception):
                return None, nxt
            return nxt, None

    ns["llm_client"] = _FakeLlmClient
    if monkeypatch is not None:
        # The pool path imports PoolToolAdapter at call time; fake it so each turn
        # is one entry of dispatch_results, exactly as in the non-local tests.
        class _FakePoolAdapter:
            def __init__(self, complete, **kwargs):
                pass

            def __call__(self, messages, tools):
                calls.append({"messages": [dict(m) for m in messages], "tools": tools})
                nxt = dispatch_results[len(calls) - 1]
                if isinstance(nxt, Exception):
                    raise nxt
                return nxt

        from local_repo_agent import LocalAgentResponseError
        fake = types.ModuleType("local_repo_agent")
        fake.POOL_TOOL_SYSTEM = "system"
        fake.PoolToolAdapter = _FakePoolAdapter
        fake.LocalAgentResponseError = LocalAgentResponseError
        monkeypatch.setitem(sys.modules, "local_repo_agent", fake)
    exec(_extract({"_run_reviewer_turn", "_full_file_context", "_diff_context_paths",
                   "_extract_reviewer_verdict",
                   "_parse_reviewer_json", "_has_verdict_key", "_canon_verdict_keys",
                   "_balanced_brace_span", "_is_reasoning_model_with_low_threshold",
                   "_get_review_caps_for_model"}),
         ns)  # noqa: S102 — repo-standard test pattern
    return ns, calls


def _build(dispatch_results, fetch=None, monkeypatch=None):
    """Return just _run_reviewer_turn and its call log (see _build_ns)."""
    ns, calls = _build_ns(dispatch_results, fetch=fetch, monkeypatch=monkeypatch)
    return ns["_run_reviewer_turn"], calls


def _tool_turn(text):
    """A turn that narrates and then asks for a file — never a verdict."""
    return {"text": text, "tool_calls": [
        {"id": "c1", "function": {"name": "fetch_repo_file",
                                  "arguments": json.dumps({"path": "a.py"})}}]}


VERDICT = '{"confidence": 0.82, "verdict": "Reject", "critique": "unverified path"}'


def _run(dispatch_results):
    fn, calls = _build(dispatch_results)
    out = fn("diff", "sys", {"provider": "copilot", "model": "claude-opus-5.5"},
             "task", object(), "abc123")
    return out, calls


def test_budget_exhausted_still_returns_a_verdict():
    """The exact live failure: every turn wants another file, budget runs out."""
    iters = _constant("_REVIEW_TOOL_MAX_ITER")
    results = [_tool_turn("Key uncertainties: whether `_console_probe` exists")] * iters
    results.append({"text": VERDICT, "tool_calls": []})
    out, calls = _run(results)
    assert json.loads(out)["verdict"] == "Reject"
    assert len(calls) == iters + 1, "expected one extra tools-free wrap-up turn"


def test_wrapup_turn_is_sent_without_tools():
    """It must be tools-free, or the model can just ask for another file again."""
    iters = _constant("_REVIEW_TOOL_MAX_ITER")
    results = [_tool_turn("narration")] * iters + [{"text": VERDICT, "tool_calls": []}]
    _, calls = _run(results)
    assert calls[-1]["tools"] is None
    assert all(c["tools"] is not None for c in calls[:-1])


def test_wrapup_prompt_demands_json_and_forbids_more_files():
    iters = _constant("_REVIEW_TOOL_MAX_ITER")
    results = [_tool_turn("narration")] * iters + [{"text": VERDICT, "tool_calls": []}]
    _, calls = _run(results)
    last = calls[-1]["messages"][-1]
    assert last["role"] == "user"
    body = last["content"].lower()
    assert "verdict" in body and "confidence" in body
    assert "do not ask for more files" in body


def test_empty_wrapup_falls_back_to_last_text():
    """claude-opus-5 returned '' live — never return None/blow up."""
    iters = _constant("_REVIEW_TOOL_MAX_ITER")
    results = [_tool_turn("narration")] * iters + [{"text": "", "tool_calls": []}]
    out, _ = _run(results)
    assert out == "narration"


def test_wrapup_missing_text_key_does_not_raise():
    """A dict without 'text' must not hit None.strip() — the defect in the
    first generated version of this fix."""
    iters = _constant("_REVIEW_TOOL_MAX_ITER")
    results = [_tool_turn("narration")] * iters + [{"tool_calls": []}]
    out, _ = _run(results)
    assert out == "narration"


def test_wrapup_exception_falls_back_to_last_text():
    iters = _constant("_REVIEW_TOOL_MAX_ITER")
    results = [_tool_turn("narration")] * iters + [RuntimeError("provider down")]
    out, _ = _run(results)
    assert out == "narration"


def test_early_verdict_makes_no_extra_call():
    """The common case must not pay for the wrap-up turn."""
    out, calls = _run([{"text": VERDICT, "tool_calls": []}])
    assert json.loads(out)["verdict"] == "Reject"
    assert len(calls) == 1


def test_verdict_after_one_fetch_makes_no_extra_call():
    out, calls = _run([_tool_turn("let me check"), {"text": VERDICT, "tool_calls": []}])
    assert json.loads(out)["verdict"] == "Reject"
    assert len(calls) == 2


def test_iteration_budget_can_reach_the_file_budget():
    """A reviewer told it may fetch N files must get enough turns to fetch them
    AND still answer. At ITER=3 / FILES=5 it ran out of turns after 2 files."""
    iters = _constant("_REVIEW_TOOL_MAX_ITER")
    files = _constant("_REVIEW_TOOL_MAX_FILES")
    assert iters >= files + 1, (
        f"_REVIEW_TOOL_MAX_ITER ({iters}) must allow _REVIEW_TOOL_MAX_FILES "
        f"({files}) one-file-per-turn fetches plus a final answer turn")


def test_non_dict_dispatch_result_short_circuits():
    """Providers that return a bare string (no tools support) are unaffected."""
    out, calls = _run([VERDICT])
    assert json.loads(out)["verdict"] == "Reject"
    assert len(calls) == 1


# --- narration-only stop -------------------------------------------------
#
# The second half of the live defect. These turns make NO tool call, so the
# loop's `if not tool_calls: return text` returned the prose immediately and
# never reached the wrap-up. Observed on LM-AB after the first fix shipped:
#
#   raw response: 'Need to verify the endpoints and port in api_server.py.'
#   raw response: 'Key uncertainties: `_console_creds_for_tenant` exists? ...'

NARRATION = "Need to verify the endpoints and port in api_server.py."


def test_narration_without_tool_call_still_returns_a_verdict():
    out, calls = _run([{"text": NARRATION, "tool_calls": []},
                       {"text": VERDICT, "tool_calls": []}])
    assert json.loads(out)["verdict"] == "Reject"
    assert len(calls) == 2
    assert calls[-1]["tools"] is None, "wrap-up must be tools-free"


def test_narration_stop_asks_for_the_verdict():
    _, calls = _run([{"text": NARRATION, "tool_calls": []},
                     {"text": VERDICT, "tool_calls": []}])
    body = calls[-1]["messages"][-1]["content"].lower()
    assert "do not ask for more files" in body
    assert "verdict" in body


def test_narration_is_kept_in_context_for_the_wrapup():
    """The model should see its own half-finished reasoning when concluding."""
    _, calls = _run([{"text": NARRATION, "tool_calls": []},
                     {"text": VERDICT, "tool_calls": []}])
    roles = [(m["role"], m.get("content")) for m in calls[-1]["messages"]]
    assert ("assistant", NARRATION) in roles


def test_empty_stop_with_no_tool_call_reaches_wrapup():
    """The '' case must not be mistaken for a finished answer."""
    out, calls = _run([{"text": "", "tool_calls": []},
                       {"text": VERDICT, "tool_calls": []}])
    assert json.loads(out)["verdict"] == "Reject"
    assert len(calls) == 2


def test_narration_wrapup_failure_falls_back_to_narration():
    out, _ = _run([{"text": NARRATION, "tool_calls": []}, RuntimeError("down")])
    assert out == NARRATION


def test_verdict_with_surrounding_prose_is_accepted_without_a_wrapup():
    """Don't burn an extra call when the verdict is merely wrapped in commentary."""
    wrapped = f"Here is my assessment:\n```json\n{VERDICT}\n```\nHappy to expand."
    out, calls = _run([{"text": wrapped, "tool_calls": []}])
    assert len(calls) == 1, "a parseable verdict must return immediately"
    assert out == wrapped


def test_tool_protocol_error_degrades_to_wrapup_verdict():
    """The live deepseek-r1:70b review_deep failure: the tool dispatch raises an
    invalid tool-call envelope (the model cannot emit the protocol at all). The
    seat must NOT die here — it breaks to the tools-free wrap-up and returns the
    verdict the model gives there. Before this fix the exception propagated, the
    seat was counted failed, and every fix queued for retry hourly forever."""
    from local_repo_agent import LocalAgentResponseError
    results = [
        LocalAgentResponseError(
            "Local repository agent returned an invalid tool-call envelope"),
        {"text": VERDICT, "tool_calls": []},
    ]
    out, calls = _run(results)
    assert json.loads(out)["verdict"] == "Reject"
    # One failed tool turn + one tools-free wrap-up turn.
    assert len(calls) == 2
    assert calls[-1]["tools"] is None


# --- pool-only repeat guard ----------------------------------------------
#
# The private pool reviewer repeated the same sole fetch_repo_file request
# verbatim (copied from a prompt example) for two hours. The guard runs only on
# the pool path (local_adapter is not None). A repeat of the previous successful
# fetch gets an "already fetched" tool result and one more normal turn; a second
# identical repeat goes to the tools-free wrap-up. Other calls keep the old budget.

FETCH_A = {"path": "a.py"}


def _fetch_turn(args, call_id="c1"):
    """A turn whose only tool call is fetch_repo_file with these arguments."""
    return {"text": "", "tool_calls": [
        {"id": call_id, "function": {"name": "fetch_repo_file",
                                     "arguments": json.dumps(args)}}]}


def _counting_fetch(results=None):
    """A fetch stub that records each (path, pattern) it is asked for."""
    fetched = []

    def fetch(repo, head_sha, path, checkout_path=None, pattern=None):
        fetched.append((path, pattern))
        if results is not None:
            return results.pop(0)
        return {"content": "x = 1"}
    return fetch, fetched


def _run_local(dispatch_results, monkeypatch, fetch=None):
    """Run the reviewer loop on the pool path (provider lm with a local adapter)."""
    fn, calls = _build(dispatch_results, fetch=fetch, monkeypatch=monkeypatch)
    out = fn("diff", "sys", {"provider": "lm", "model": "lm:review_deep",
                             "lm_task": "review_deep"},
             "task", object(), "abc123")
    return out, calls


def _tool_results(messages):
    """The content of every tool message in a conversation snapshot."""
    return [m["content"] for m in messages if m.get("role") == "tool"]


def test_repeated_fetch_gets_already_fetched_result_then_one_more_turn(monkeypatch):
    """Fetch A, repeat A: the repeat is not fetched again and the model gets one more turn."""
    fetch, fetched = _counting_fetch()
    out, calls = _run_local([_fetch_turn(FETCH_A), _fetch_turn(FETCH_A), {"text": VERDICT, "tool_calls": []}],
                            monkeypatch, fetch=fetch)
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("a.py", None)], "the repeated call must not spend a fetch"
    assert len(calls) == 3, "one normal model turn after the repeat, no extra wrap-up"
    assert any("already fetched" in c for c in _tool_results(calls[-1]["messages"]))
    assert calls[-1]["tools"] is not None, "the model keeps its tools for that turn"


def test_second_identical_repeat_goes_to_tools_free_wrapup(monkeypatch):
    """A model that asks for A a third time is moved to the verdict wrap-up."""
    fetch, fetched = _counting_fetch()
    results = [_fetch_turn(FETCH_A), _fetch_turn(FETCH_A), _fetch_turn(FETCH_A),
               {"text": VERDICT, "tool_calls": []}]
    out, calls = _run_local(results, monkeypatch, fetch=fetch)
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("a.py", None)]
    assert calls[-1]["tools"] is None, "wrap-up must be tools-free"
    assert "do not ask for more files" in calls[-1]["messages"][-1]["content"].lower()


def test_pattern_not_found_is_completed_evidence_not_a_failure(monkeypatch):
    """A valid missing-pattern result (real helper shape) is guarded like content."""
    args = {"path": "a.py", "pattern": "missing"}
    not_found = {"path": "a.py", "pattern": "missing", "total_lines": 10, "matches": 0,
                 "error": "pattern 'missing' not found in a.py (10 lines)"}
    fetch, fetched = _counting_fetch(results=[not_found])
    results = [_fetch_turn(args), _fetch_turn(args), _fetch_turn(args),
               {"text": VERDICT, "tool_calls": []}]
    out, calls = _run_local(results, monkeypatch, fetch=fetch)
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("a.py", "missing")], "the repeats must not spend a fetch"
    assert calls[-1]["tools"] is None, "next repeat leads to the tools-free wrap-up"


def test_wrapup_history_answers_every_assistant_tool_call(monkeypatch):
    """Each assistant tool call in the history must have a tool response."""
    fetch, _ = _counting_fetch()
    results = [_fetch_turn(FETCH_A), _fetch_turn(FETCH_A), _fetch_turn(FETCH_A),
               {"text": VERDICT, "tool_calls": []}]
    _, calls = _run_local(results, monkeypatch, fetch=fetch)
    history = calls[-1]["messages"]
    asked = [c["id"] for m in history if m.get("role") == "assistant"
             for c in (m.get("tool_calls") or [])]
    answered = [m["tool_call_id"] for m in history if m.get("role") == "tool"]
    assert asked and sorted(asked) == sorted(answered)


def test_distinct_pattern_is_not_a_repeat(monkeypatch):
    """Same path with a different pattern is new evidence and is fetched."""
    fetch, fetched = _counting_fetch()
    results = [_fetch_turn(FETCH_A), _fetch_turn({"path": "a.py", "pattern": "foo"}),
               {"text": VERDICT, "tool_calls": []}]
    out, _ = _run_local(results, monkeypatch, fetch=fetch)
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("a.py", None), ("a.py", "foo")]


def test_distinct_path_is_not_a_repeat(monkeypatch):
    fetch, fetched = _counting_fetch()
    results = [_fetch_turn(FETCH_A), _fetch_turn({"path": "b.py"}),
               {"text": VERDICT, "tool_calls": []}]
    _run_local(results, monkeypatch, fetch=fetch)
    assert fetched == [("a.py", None), ("b.py", None)]


def test_multi_call_response_is_not_guarded(monkeypatch):
    """Two identical calls in one turn keep the existing behavior: both run."""
    fetch, fetched = _counting_fetch()
    double = {"text": "", "tool_calls": [
        {"id": "c1", "function": {"name": "fetch_repo_file", "arguments": json.dumps(FETCH_A)}},
        {"id": "c2", "function": {"name": "fetch_repo_file", "arguments": json.dumps(FETCH_A)}}]}
    results = [_fetch_turn(FETCH_A), double, {"text": VERDICT, "tool_calls": []}]
    _, calls = _run_local(results, monkeypatch, fetch=fetch)
    assert fetched == [("a.py", None), ("a.py", None), ("a.py", None)]
    assert not any("already fetched" in c for c in _tool_results(calls[-1]["messages"]))


def test_failed_fetch_retry_is_not_guarded(monkeypatch):
    """A failed fetch is not a completed one, so retrying it is not a repeat."""
    fetch, fetched = _counting_fetch(results=[{"error": "could not fetch a.py: timeout"},
                                              {"content": "x = 1"}])
    results = [_fetch_turn(FETCH_A), _fetch_turn(FETCH_A), {"text": VERDICT, "tool_calls": []}]
    out, calls = _run_local(results, monkeypatch, fetch=fetch)
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("a.py", None), ("a.py", None)]
    assert not any("already fetched" in c for c in _tool_results(calls[-1]["messages"]))


def test_nonlocal_repeat_keeps_existing_budget(monkeypatch):
    """A non-pool reviewer repeating a fetch is not guarded: each call is fetched."""
    fetch, fetched = _counting_fetch()
    results = [_tool_turn("narration")] * 3 + [{"text": VERDICT, "tool_calls": []}]
    fn, calls = _build(results, fetch=fetch)
    out = fn("diff", "sys", {"provider": "copilot", "model": "claude-opus-5.5"},
             "task", object(), "abc123")
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("a.py", None)] * 3
    assert not any("already fetched" in c for m in calls for c in _tool_results(m["messages"]))


def test_pool_repeat_loop_never_fabricates_a_verdict(monkeypatch):
    """If the tools-free wrap-up is not a valid verdict, the error propagates
    instead of an approval being invented."""
    from local_repo_agent import LocalAgentResponseError
    fetch, _ = _counting_fetch()
    results = [_fetch_turn(FETCH_A), _fetch_turn(FETCH_A), _fetch_turn(FETCH_A),
               LocalAgentResponseError("Local repository agent returned an invalid tool-call envelope")]
    with pytest.raises(LocalAgentResponseError):
        _run_local(results, monkeypatch, fetch=fetch)


# --- pool-only failed-fetch retry ----------------------------------------
#
# The live case is a MISSING file: every fetch of it fails, so the success-only
# guard above never fires. For a pool reviewer, the one identical retry after a
# failure is allowed (a transient error may clear). After a second failure the
# tool result says so explicitly, and a third identical request fails the seat
# with LocalAgentResponseError: no evidence, so no approval.

MISSING = {"error": "could not fetch a.py@abc123: 404 Not Found"}


def test_two_transient_failures_then_a_different_request_succeeds(monkeypatch):
    """Fail, one real retry that fails again, then a different file: the review goes on."""
    fetch, fetched = _counting_fetch(results=[dict(MISSING), dict(MISSING), {"content": "y = 2"}])
    results = [_fetch_turn(FETCH_A), _fetch_turn(FETCH_A),
               _fetch_turn({"path": "b.py"}), {"text": VERDICT, "tool_calls": []}]
    out, calls = _run_local(results, monkeypatch, fetch=fetch)
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("a.py", None), ("a.py", None), ("b.py", None)]
    tool_text = _tool_results(calls[2]["messages"])
    assert any("failed twice" in c and "another file" in c for c in tool_text)


def test_two_transient_failures_then_a_legitimate_verdict(monkeypatch):
    """Two failed fetches of the same file, then the model returns its verdict."""
    fetch, fetched = _counting_fetch(results=[dict(MISSING), dict(MISSING)])
    results = [_fetch_turn(FETCH_A), _fetch_turn(FETCH_A), {"text": VERDICT, "tool_calls": []}]
    out, calls = _run_local(results, monkeypatch, fetch=fetch)
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("a.py", None), ("a.py", None)]
    assert len(calls) == 3


def test_persistent_repeat_after_two_failures_fails_the_seat(monkeypatch):
    """A third identical request after two failures raises instead of accepting a verdict."""
    from local_repo_agent import LocalAgentResponseError
    fetch, fetched = _counting_fetch(results=[dict(MISSING), dict(MISSING)])
    results = [_fetch_turn(FETCH_A), _fetch_turn(FETCH_A), _fetch_turn(FETCH_A),
               {"text": VERDICT, "tool_calls": []}]
    with pytest.raises(LocalAgentResponseError, match="failed twice"):
        _run_local(results, monkeypatch, fetch=fetch)
    assert fetched == [("a.py", None), ("a.py", None)], "no third fetch of a failed file"


def test_failed_retry_with_different_pattern_is_not_a_repeat(monkeypatch):
    """A failure followed by the same path with a new pattern is a new request."""
    fetch, fetched = _counting_fetch(results=[dict(MISSING), {"content": "def foo(): pass"}])
    results = [_fetch_turn(FETCH_A), _fetch_turn({"path": "a.py", "pattern": "foo"}),
               {"text": VERDICT, "tool_calls": []}]
    out, _ = _run_local(results, monkeypatch, fetch=fetch)
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("a.py", None), ("a.py", "foo")]


def test_nonlocal_repeated_failure_keeps_existing_budget(monkeypatch):
    """A non-pool reviewer is never failed by the repeat rule: each call is fetched."""
    fetch, fetched = _counting_fetch(results=[dict(MISSING)] * 3)
    results = [_tool_turn("narration")] * 3 + [{"text": VERDICT, "tool_calls": []}]
    fn, _ = _build(results, fetch=fetch)
    out = fn("diff", "sys", {"provider": "copilot", "model": "claude-opus-5.5"},
             "task", object(), "abc123")
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("a.py", None)] * 3


def test_multi_call_failed_repeat_is_not_guarded(monkeypatch):
    """Identical calls in one turn keep the existing behavior: both run, nothing raises."""
    fetch, fetched = _counting_fetch(results=[dict(MISSING)] * 3)
    double = {"text": "", "tool_calls": [
        {"id": "c1", "function": {"name": "fetch_repo_file", "arguments": json.dumps(FETCH_A)}},
        {"id": "c2", "function": {"name": "fetch_repo_file", "arguments": json.dumps(FETCH_A)}}]}
    results = [_fetch_turn(FETCH_A), double, {"text": VERDICT, "tool_calls": []}]
    out, _ = _run_local(results, monkeypatch, fetch=fetch)
    assert json.loads(out)["verdict"] == "Reject"
    assert len(fetched) == 3


def test_multi_call_then_sole_call_is_not_a_repeat(monkeypatch):
    """A multi-call turn that fetched A must not prime the sole-call guard: the
    next sole call for A is a new request, so it is fetched and not answered
    "already fetched"."""
    fetch, fetched = _counting_fetch()
    double = {"text": "", "tool_calls": [
        {"id": "c1", "function": {"name": "fetch_repo_file", "arguments": json.dumps({"path": "b.py"})}},
        {"id": "c2", "function": {"name": "fetch_repo_file", "arguments": json.dumps(FETCH_A)}}]}
    results = [double, _fetch_turn(FETCH_A), {"text": VERDICT, "tool_calls": []}]
    out, calls = _run_local(results, monkeypatch, fetch=fetch)
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("b.py", None), ("a.py", None), ("a.py", None)]
    assert not any("already fetched" in c for c in _tool_results(calls[-1]["messages"]))


def test_failed_multi_call_then_sole_call_is_not_a_failed_repeat(monkeypatch):
    """Two failed fetches of A inside one multi-call turn must not count toward
    the sole-call failure streak: the next sole call for A gets its own fetch
    and no LocalAgentResponseError."""
    fetch, fetched = _counting_fetch(results=[dict(MISSING), dict(MISSING), {"content": "x = 1"}])
    double = {"text": "", "tool_calls": [
        {"id": "c1", "function": {"name": "fetch_repo_file", "arguments": json.dumps(FETCH_A)}},
        {"id": "c2", "function": {"name": "fetch_repo_file", "arguments": json.dumps(FETCH_A)}}]}
    results = [double, _fetch_turn(FETCH_A), {"text": VERDICT, "tool_calls": []}]
    out, _ = _run_local(results, monkeypatch, fetch=fetch)
    assert json.loads(out)["verdict"] == "Reject"
    assert fetched == [("a.py", None)] * 3


# --- a failed pool seat can never approve ----------------------------------

def _vote_ns(dispatch_results, fetch, monkeypatch):
    """Namespace with the real _run_reviewer_turn (pool path), plus the real
    _reviewer_vote and _run_review_filters extracted from fix_engine."""
    import time
    monkeypatch.setattr(time, "sleep", lambda s: None)
    ns, calls = _build_ns(dispatch_results, fetch=fetch, monkeypatch=monkeypatch)
    ns.update({
        "is_llm_cooldown_error": lambda e: False,
        "is_llm_auth_error": lambda e: False,
        "_is_local_provider": lambda p: p == "lm",
        "_cloud_frontier_fallback": lambda keys, config: None,
        "_panel_allowlist": lambda config: None,
        "_is_openrouter_candidate": lambda c: False,
        "_reviewer_name": lambda c: c.get("key"),
        "_ladder_result": lambda *a, **k: {"status": "Reject"},
        "_REVIEWER_RETRY_NOTE": "",
        "_confidence_valid": lambda v: True,
        "_norm_confidence": lambda v: float(v or 0),
    })
    exec(_extract({"_reviewer_vote", "_run_review_filters"}), ns)  # noqa: S102
    return ns, calls


def test_persistent_failed_fetch_cannot_count_as_approval(monkeypatch):
    """A pool seat whose file keeps failing raises LocalAgentResponseError. Through
    _reviewer_vote and _run_review_filters with allow_fallback=False it queues for
    retry: no vote, no Approve, and the frontier seat is never reached."""
    fetch, fetched = _counting_fetch(results=[dict(MISSING)] * 4)
    # Each attempt: fetch, one retry, then a third identical call raises. Two attempts.
    dispatch = [_fetch_turn(FETCH_A)] * 6
    ns, calls = _vote_ns(dispatch, fetch, monkeypatch)
    seat = {"name": "lm-review", "candidate": {"key": "lm:review_deep", "provider": "lm",
                                               "model": "lm:review_deep", "lm_task": "review_deep"}}

    def review_one(r):
        """One seat, exactly as the ladder runs it (no fallback)."""
        return ns["_reviewer_vote"](r, "diff", "/checkout", "t", object(), "abc123", {},
                                    panel_keys=set(), panel_candidates=[], allow_fallback=False)

    votes, failed, early = ns["_run_review_filters"]([seat], [seat], review_one, 0.9)
    assert votes == []
    assert failed == ["lm-review"]
    assert early["status"] == "queue_for_retry"
    assert fetched == [("a.py", None)] * 4, "no fetch after the second failure in either attempt"
    assert len(calls) == 6
