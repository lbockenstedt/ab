"""The review tool loop must not grow its conversation without bound.

The PoolToolAdapter (local_repo_agent) refuses a serialized conversation over
156 KB, and _compact_history can only elide TOOL-role messages — so assistant
replies were the one unbounded growth axis left in _run_reviewer_turn. A
reasoning model (deepseek-r1 at num_predict=8192) emits ~25-33 KB of narration
per turn, and up to _REVIEW_TOOL_MAX_ITER of those plus the prompt tripped
"Local repository-tool conversation exceeds its input budget" (seen twice in
24h on LM-AB, killing the whole review).

The loop now caps the assistant copy fed back to the model at
_REVIEW_CONTEXT_MAX_CHARS // 4. These tests pin: (1) a long turn is truncated
in the conversation copy, (2) a short turn passes through untouched, (3) the
FULL text still reaches the return path (verdict fallback and verdict
bearing turns), so capping the conversation never costs the panel a verdict.

fix_engine imports main (which boots workers), so this uses the codebase's
AST-extraction pattern rather than importing the module.
"""
import ast
import json
import re
from pathlib import Path

SRC_PATH = "fix_engine.py"

# Mirrors the nested _cap_assistant in _run_reviewer_turn.
MARKER = "\n[... earlier reasoning truncated for conversation budget ...]"


def _extract(names):
    src = Path(SRC_PATH).read_text(encoding="utf-8")
    segs = []
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            segs.append(ast.get_source_segment(src, node))
    return "\n\n".join(segs)


def _constant(name):
    """Read an int module constant without importing fix_engine."""
    src = Path(SRC_PATH).read_text(encoding="utf-8")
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


def _build(dispatch_results):
    """Exec _run_reviewer_turn in a synthetic namespace.

    dispatch_results: list consumed one per _dispatch call. Each entry is either
    an Exception (raised) or the value returned.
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
        "_fetch_repo_file_for_review": lambda *a, **k: {"content": "x = 1"},
        "call_llm": lambda *a, **k: "",
    }
    calls = []

    class _FakeLlmClient:
        @staticmethod
        def _try_candidate(candidate, messages, tools, _flag, task_id, config, **kwargs):
            calls.append({"messages": [dict(m) for m in messages], "tools": tools})
            nxt = dispatch_results[len(calls) - 1]
            if isinstance(nxt, Exception):
                return None, nxt
            return nxt, None

    ns["llm_client"] = _FakeLlmClient
    exec(_extract({"_run_reviewer_turn", "_full_file_context", "_diff_context_paths",
                   "_extract_reviewer_verdict",
                   "_parse_reviewer_json", "_has_verdict_key", "_canon_verdict_keys",
                   "_balanced_brace_span",
                   "_is_reasoning_model_with_low_threshold", "_get_review_caps_for_model"}),
         ns)  # noqa: S102 — repo-standard test pattern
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


def _cap():
    return _constant("_REVIEW_CONTEXT_MAX_CHARS") // 4


def _assistant_msgs(calls, which=-1):
    return [m for m in calls[which]["messages"] if m["role"] == "assistant"]


def test_long_assistant_turn_is_capped_in_the_conversation():
    """The exact live failure shape: a reasoning model rambles per turn and the
    conversation overflows the pool adapter's input budget."""
    huge = "reasoning " * 5000  # 50k chars, well past the cap
    out, calls = _run([_tool_turn(huge), {"text": VERDICT, "tool_calls": []}])
    assert json.loads(out)["verdict"] == "Reject"
    (assistant,) = _assistant_msgs(calls)  # the wrap-up call sees the loop's turns
    assert assistant["content"] == huge[:_cap()] + MARKER
    assert len(assistant["content"]) <= _cap() + len(MARKER)


def test_text_at_or_below_the_cap_passes_through_unchanged():
    exact = "x" * _cap()
    _, calls = _run([_tool_turn(exact), {"text": VERDICT, "tool_calls": []}])
    (assistant,) = _assistant_msgs(calls)
    assert assistant["content"] == exact


def test_tool_calls_are_not_truncated():
    """Only the prose copy is capped — the structured calls must survive
    intact or the tool results below them lose their tool_call_id anchor."""
    huge = "reasoning " * 5000
    _, calls = _run([_tool_turn(huge), {"text": VERDICT, "tool_calls": []}])
    (assistant,) = _assistant_msgs(calls)
    assert assistant["tool_calls"] == [{"id": "c1", "function": {
        "name": "fetch_repo_file", "arguments": json.dumps({"path": "a.py"})}}]


def test_wrapup_fallback_returns_the_full_text_not_the_capped_copy():
    """last_text feeds the verdict fallback — the cap must not leak into it.

    Shape mirrors test_wrapup_exception_falls_back_to_last_text: exhaust the
    loop with tool turns so the exception lands on the wrap-up _dispatch,
    which falls back to last_text (the FULL text, never the capped copy)."""
    iters = _constant("_REVIEW_TOOL_MAX_ITER")
    huge = "reasoning " * 5000
    results = [_tool_turn(huge)] * iters + [RuntimeError("provider down")]
    out, _ = _run(results)
    assert out == huge


def test_verdict_in_a_long_narration_turn_returns_in_full():
    """A verdict is parsed from the FULL text before any cap applies."""
    filler = "The diff touches several endpoints. " * 400  # ~14.8k chars > cap
    text = filler + VERDICT
    out, calls = _run([{"text": text, "tool_calls": []}])
    assert out == text
    assert len(calls) == 1, "a parseable verdict must return immediately"