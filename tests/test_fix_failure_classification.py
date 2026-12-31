"""Complex-fix vs underspecified-issue classification before human escalation.

The fix loop used to hold every dead-ended run for human review with the same
"no configured model currently meets the requirements" note. It now classifies
the failure first (classify_fix_failure): an underspecified issue escalates with
a comment that asks for the missing detail, while a complex fix gets one more
autonomous attempt with a rotated candidate set (rotated_attempt_requirements)
and only escalates if that also fails.

Run: pytest tests/test_fix_failure_classification.py -q
"""
import ast
import os

import pytest

from test_review_ladder import _hold_issue, _run_issue_with_fake_pool
from pathlib import Path

from _paths import FIX_ENGINE


# ---------------------------------------------------------------------------
# classify_fix_failure — the pure classifier.
# ---------------------------------------------------------------------------
def test_classify_no_files_identified_is_underspecified():
    """Localization naming no file is underspecified whatever the failure kind:
    no candidate rotation can supply the detail the issue is missing."""
    import main  # noqa: F401  (import order: main before fix_engine)
    import fix_engine

    assert fix_engine.classify_fix_failure({"kind": "review_rejected"}, False) == "underspecified_issue"
    assert fix_engine.classify_fix_failure({"kind": "no_edits"}, False) == "underspecified_issue"
    assert fix_engine.classify_fix_failure({}, False) == "underspecified_issue"


def test_classify_merit_failure_on_localized_target_is_complex():
    """A fix attempted and failed on merit is complex, not underspecified."""
    import main  # noqa: F401
    import fix_engine

    for kind in ("review_rejected", "low_confidence", "qa_failed",
                 "partial_edit_rejected", "edit_anchor_miss"):
        assert fix_engine.classify_fix_failure({"kind": kind}, True) == "complex_fix"
    # Merit failures stay complex even when localization never ran: a
    # reviewable fix existed, so the issue was actionable.
    assert fix_engine.classify_fix_failure({"kind": "review_rejected"}, None) == "complex_fix"


def test_classify_diagnostic_failures_are_underspecified():
    """Provider errors and nothing-applicable replies are diagnostic gaps: the
    model never had enough to act on."""
    import main  # noqa: F401
    import fix_engine

    for kind in ("error", "no_edits", "empty_response", "no_json"):
        assert fix_engine.classify_fix_failure({"kind": kind}, True) == "underspecified_issue"


def test_classify_other_kinds_need_a_localization_signal():
    """Malformed-JSON and similar kinds are complex only with a localized
    target; without any signal the old escalate-for-human default stands."""
    import main  # noqa: F401
    import fix_engine

    assert fix_engine.classify_fix_failure({"kind": "invalid_json"}, True) == "complex_fix"
    assert fix_engine.classify_fix_failure({"kind": "invalid_json"}, None) == "underspecified_issue"
    assert fix_engine.classify_fix_failure({}, None) == "underspecified_issue"
    # A missing/malformed record must not raise.
    assert fix_engine.classify_fix_failure(None, None) == "underspecified_issue"


# ---------------------------------------------------------------------------
# rotated_attempt_requirements — the one-shot exclusion reset.
# ---------------------------------------------------------------------------
def test_rotated_requirements_reset_exclusions_and_keep_the_rest():
    """Rotation resets exclude_models only; every other requirement — including
    must_escalate_to_human — is preserved unchanged."""
    import main  # noqa: F401
    import fix_engine
    from model_selection import LlmRequirements

    prev = LlmRequirements(complexity="large", needs_structured_output=True,
                           min_context_tokens=1234, restrict="cloud",
                           must_escalate_to_human=True,
                           exclude_models=("a|b|c", "d|e|f"))
    rotated = fix_engine.rotated_attempt_requirements(prev)
    assert rotated.exclude_models == ()
    assert rotated.complexity == "large"
    assert rotated.needs_structured_output is True
    assert rotated.min_context_tokens == 1234
    assert rotated.restrict == "cloud"
    assert rotated.must_escalate_to_human is True


# ---------------------------------------------------------------------------
# apply_ai_fix — the localization outcome reaches the loop through
# used_model_out, and survives a picker dead-end with its type intact.
# ---------------------------------------------------------------------------
def _load_apply_ai_fix(identify_result, call_llm_stub):
    """Extract apply_ai_fix with the localization and LLM edges stubbed (the
    established extraction pattern — fix_engine's import chain is too heavy)."""
    src = Path(FIX_ENGINE).read_text(encoding="utf-8")
    seg = next(ast.get_source_segment(src, node)
               for node in ast.parse(src).body
               if isinstance(node, ast.FunctionDef) and node.name == "apply_ai_fix")

    class _NoLog:
        def __getattr__(self, _):
            return lambda *a, **k: None

    import llm_client  # real module: the typed signal must match the except clause

    ns = {
        "load_config": lambda: {},
        "CHAT_CONFIG_DEFAULTS": {"FIX_MAX_FILES": 10, "FIX_MAX_FILE_CHARS": 10000,
                                 "FIX_MAX_CONTEXT_CHARS": 50000},
        "identify_files_to_fix": lambda *a, **k: identify_result,
        "_issue_identifiers": lambda *a, **k: [],
        "_cap_fix_prompt_text": lambda config, issue, err: (issue, err),
        "_mask_line_values": lambda line: line,
        # Only reached when used_model_out is a dict (the passthrough test's
        # harness passes None and never hits this line).
        "_shown_in_prompt": lambda *a, **k: "",
        "_repo_grep_context": lambda *a, **k: "",
        "os": os,
        "logger": _NoLog(),
        "call_llm": call_llm_stub,
        "llm_client": llm_client,
        "ProcessedStoreError": type("ProcessedStoreError", (Exception,), {}),
        "_fix_model_exclusions": lambda config, existing=(): tuple(existing),
        "_ladder_exclusions": lambda config, existing=(): None,
        "_FIX_GENERATION_JSON_SCHEMA": {},
    }
    exec(compile(seg, "fix_engine.py:apply_ai_fix", "exec"), ns)
    return ns["apply_ai_fix"]


def test_apply_ai_fix_reports_localization_and_survives_the_dead_end(monkeypatch, tmp_path):
    """The files_identified signal is written before the LLM call, so a picker
    dead-end still carries it out with the typed exception intact."""
    import main  # noqa: F401
    import llm_client

    # The local-first routing edge: with no hub configured the real lm_complete
    # raises LmPoolDeferred, which would mask the dead-end under test. The
    # cloud picker (call_llm) is what the test drives.
    monkeypatch.setattr(llm_client, "lm_complete", lambda *a, **k: None)
    monkeypatch.setattr(llm_client, "try_openrouter_free", None)

    def dead_end(*a, **k):
        raise llm_client.LlmHumanEscalationNeeded("No candidate satisfies requirements")

    out_none = {}
    fn = _load_apply_ai_fix([], dead_end)
    with pytest.raises(llm_client.LlmHumanEscalationNeeded):
        fn(str(tmp_path), "some issue", used_model_out=out_none)
    assert out_none["files_identified"] is False

    out_some = {}
    fn = _load_apply_ai_fix(["a.py"], dead_end)
    with pytest.raises(llm_client.LlmHumanEscalationNeeded):
        fn(str(tmp_path), "some issue", used_model_out=out_some)
    assert out_some["files_identified"] is True


# ---------------------------------------------------------------------------
# End-to-end routing through process_single_issue.
# ---------------------------------------------------------------------------
def test_underspecified_issue_escalates_asking_for_detail(monkeypatch):
    """An issue that could not be localized escalates for the missing detail:
    no rotated attempt runs, and the comment asks for what is missing rather
    than blaming the model pool."""
    import main  # noqa: F401
    import llm_client

    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    issue = _hold_issue()
    calls = []

    def generate(*args, **kwargs):
        calls.append(True)
        # Localization named no file: the issue carries too little detail.
        kwargs["used_model_out"]["files_identified"] = False
        if len(calls) == 2:
            raise llm_client.LlmHumanEscalationNeeded("no candidate")
        return "{}"

    def parse(*args, feedback_out, **kw):
        feedback_out["last_reason"] = "no_edits"
        return False, {}, 0.0

    res = _run_issue_with_fake_pool(monkeypatch, records, issue, generate, parse=parse)
    assert res[0] is False and "lacks the detail" in res[1]
    # Underspecified never rotates: the dead-end on attempt 2 escalates at once.
    assert len(calls) == 2
    comment = issue.posted["comments"][0]
    assert "does not carry enough detail" in comment
    assert "Please add the missing detail" in comment
    assert "No configured model currently" not in comment
    assert "remove the ab-needs-human label" in comment and "Retry in AppBuilder" in comment
    assert issue.posted["labels"] == ["ab-needs-human"]
    assert records["o/r:1"]["status"] == "awaiting_human"
    assert records["o/r:1"]["reason"] == "issue lacks the detail needed to localize a fix"


def test_complex_fix_gets_one_rotated_attempt_before_escalating(monkeypatch):
    """A review-rejected (well-specified) fix that dead-ends the picker is not
    held for a human right away: one rotated autonomous attempt runs first, and
    only a second dead-end escalates — with the standing note."""
    import main  # noqa: F401
    import llm_client

    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    issue = _hold_issue()
    seen_reqs = []

    def generate(*args, **kwargs):
        seen_reqs.append(kwargs.get("requirements"))
        kwargs["used_model_out"].update(provider="lm", key=("lm_pool", "", "coding"))
        kwargs["used_model_out"]["files_identified"] = True
        if len(seen_reqs) >= 2:
            raise llm_client.LlmHumanEscalationNeeded("no candidate")
        return "{}"

    res = _run_issue_with_fake_pool(
        monkeypatch, records, issue, generate,
        review=lambda *a, **kw: {"verdict": "Reject", "confidence": 0.9, "critique": "bug"},
        parse=lambda *a, feedback_out, **kw: (True, {"a.py": "x"}, 0.9))
    assert res[0] is False and "no configured model meets" in res[1]
    # Attempt 1 (review-rejected) -> attempt 2 dead-ends and rotates ->
    # attempt 3 dead-ends again and escalates.
    assert len(seen_reqs) == 3
    # The rotated attempt reaches an untried candidate set, keeping the
    # escalation semantics and every other requirement.
    assert ("lm_pool", "", "coding") in seen_reqs[1].exclude_models
    assert seen_reqs[2].exclude_models == ()
    assert seen_reqs[2].must_escalate_to_human is True
    # The final hold uses the standing note, not the underspecified one.
    comment = issue.posted["comments"][0]
    assert "No configured model currently" in comment
    assert issue.posted["labels"] == ["ab-needs-human"]
    assert records["o/r:1"]["status"] == "awaiting_human"
    assert records["o/r:1"]["reason"] == "no configured model meets this fix's requirements"


def test_complex_fix_rotation_runs_even_when_the_gates_would_stop(monkeypatch):
    """The granted rotation attempt is not cut short by the normal loop gates:
    a stagnant free-only run still gets its one extra autonomous attempt."""
    import main  # noqa: F401
    import llm_client

    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    issue = _hold_issue()
    calls = []

    def generate(*args, **kwargs):
        calls.append(True)
        kwargs["used_model_out"].update(provider="lm", key=("lm_pool", "", "coding"))
        kwargs["used_model_out"]["files_identified"] = True
        if len(calls) >= 2:
            raise llm_client.LlmHumanEscalationNeeded("no candidate")
        return "{}"

    def parse(*args, feedback_out, **kw):
        # Every attempt is a review rejection: no gate improvement, the free
        # stall fuse would normally stop the loop before the rotated attempt.
        feedback_out["last_reason"] = "review_rejected"
        return True, {"a.py": "x"}, 0.9

    res = _run_issue_with_fake_pool(monkeypatch, records, issue, generate,
                                    review=lambda *a, **kw: {"verdict": "Reject",
                                                              "confidence": 0.9,
                                                              "critique": "bug"},
                                    parse=parse)
    assert res[0] is False
    # Attempts: 1 (rejected) -> 2 (dead-end, rotates) -> 3 (dead-end, holds).
    # Without the gate bypass the stagnant-free loop would have stopped at 2.
    assert len(calls) == 3
    assert records["o/r:1"]["status"] == "awaiting_human"