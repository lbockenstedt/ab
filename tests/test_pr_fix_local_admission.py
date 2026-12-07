"""fix_one_pr and the description fix admit a PR fix through the shared claim and
a durable in-flight marker (pr_local_hold), and report local outcomes.

Reuses the AST-extraction harness of test_pr_fix_retry_feedback, with a fake
pr_local_hold that records begin/finish calls.
"""
import ast
import re
import sys
import types

import pytest

import llm_client
from test_pr_fix_retry_feedback import APPROVE, Harness, _extract

DESC_CRITIQUE = "The PR description does not match the diff; it needs a PR-body edit."


def _run(h, **kw):
    """Run the harness fix_one_pr, returning (ok, msg, used_model_out)."""
    out = kw.pop("used_model_out", {})
    ok, msg = h.run(used_model_out=out, **kw)
    return ok, msg, out


class RaisingHarness(Harness):
    """apply_ai_fix raises ``exc`` instead of returning a fix."""

    def __init__(self, exc, **kw):
        super().__init__(parse_results=[True], reviews=[APPROVE], **kw)
        self.exc = exc

    def apply_ai_fix(self, *a, **kw):
        self.error_contexts.append(None)
        raise self.exc


def test_manual_unknown_dispatch_holds_the_pr_and_reports_the_fresh_head():
    h = RaisingHarness(llm_client.LmPoolDispatchUnknown("may be running"))
    ok, msg, out = _run(h)
    assert ok is False
    assert h.hold.calls == [("begin", "deadbeef"), ("finish", "dispatch_outcome_unknown")]
    assert out["local_dispatch_status"] == "dispatch_outcome_unknown"
    assert out["local_dispatch_head"] == "deadbeef"
    assert out["local_hold_managed"] is True
    assert h.claims == [("claim", "pr-fix:o/r#7"), ("release", "pr-fix:o/r#7")]


def test_unavailable_pool_holds_and_deferred_waits():
    h = RaisingHarness(llm_client.LmPoolUnavailable("down"))
    _, _, out = _run(h)
    assert h.hold.calls[-1] == ("finish", "local_unavailable") and out["local_hold_managed"]
    h = RaisingHarness(llm_client.LmPoolDeferred("no capacity"))
    _, _, out = _run(h)
    assert h.hold.calls[-1] == ("finish", "awaiting_local")
    assert out["local_dispatch_status"] == "awaiting_local" and out["local_hold_managed"]


def test_fresh_head_is_used_not_the_saved_record_head():
    h = RaisingHarness(llm_client.LmPoolDeferred("no capacity"))
    h.pr.head.sha = "freshsha"
    _, _, out = _run(h)
    assert h.hold.calls[0] == ("begin", "freshsha")
    assert out["local_dispatch_head"] == "freshsha"


def test_head_moved_before_checkout_refuses_without_dispatch():
    h = RaisingHarness(llm_client.LmPoolDeferred("no capacity"))
    h.checkout_head = "different"
    ok, msg, out = _run(h)
    assert not ok and "head changed" in msg
    assert out["local_admission_blocked"] is True
    assert h.hold.calls == [] and h.error_contexts == []
    assert h.claims[-1] == ("release", "pr-fix:o/r#7")


def test_known_success_clears_the_marker_before_the_push():
    h = Harness(parse_results=[True], reviews=[APPROVE])
    ok, _, out = _run(h)
    assert ok is True
    assert h.hold.calls == [("begin", "deadbeef"), ("finish", None)]
    assert "local_hold_managed" not in out
    # Cleared before the push, so the re-review is not blocked by our own marker.
    assert any(r[0] == "push" for r in h.rec)


def test_a_known_failure_clears_the_marker():
    h = Harness(parse_results=[False], reviews=[APPROVE], max_attempts=1)
    ok, _, _ = _run(h)
    assert ok is False
    assert h.hold.calls == [("begin", "deadbeef"), ("finish", None)]


def test_an_exception_of_unknown_outcome_leaves_the_marker_intact():
    h = Harness(parse_results=[True], reviews=[APPROVE])

    def boom(*a, **kw):
        raise RuntimeError("panel crashed mid-call")
    h.review_fix = boom
    with pytest.raises(RuntimeError):
        h.run(used_model_out={})
    assert h.hold.calls == [("begin", "deadbeef")]          # never finished
    assert h.claims[-1] == ("release", "pr-fix:o/r#7")       # claim still released


def test_an_existing_hold_refuses_and_nothing_is_dispatched():
    h = Harness(parse_results=[True], reviews=[APPROVE])
    h.hold.refuse = RuntimeError("PR already has a local fix marker")
    ok, msg, out = _run(h)
    assert ok is False and "prevents this fix" in msg
    assert out["local_admission_blocked"] is True            # not an attempt
    assert h.error_contexts == []                            # apply_ai_fix never ran
    assert h.hold.calls == []
    assert h.claims[-1] == ("release", "pr-fix:o/r#7")


def test_marker_save_failure_never_dispatches():
    """begin_pr_fix raises when its save fails (it returns no id)."""
    h = Harness(parse_results=[True], reviews=[APPROVE])
    h.hold.refuse = OSError("disk full")
    ok, _, out = _run(h)
    assert ok is False and h.error_contexts == []
    assert out["local_admission_blocked"] is True


def test_a_failed_finish_save_keeps_the_hold_managed_but_not_a_deferred_wait():
    """The begin marker is durable, so an unknown hold is still represented; a
    deferred wait is not, so the caller's legacy write must still run."""
    h = RaisingHarness(llm_client.LmPoolDispatchUnknown("x"))
    h.hold.finish_error = OSError("disk full")
    _, _, out = _run(h)
    assert out["local_hold_managed"] is True
    h = RaisingHarness(llm_client.LmPoolDeferred("x"))
    h.hold.finish_error = OSError("disk full")
    _, _, out = _run(h)
    assert "local_hold_managed" not in out


def test_a_contended_claim_does_not_touch_the_marker():
    h = Harness(parse_results=[True], reviews=[APPROVE])
    real = h._namespace

    def ns():
        out = real()
        sys.modules["fix_engine"]._claim_issue = lambda i: False
        return out
    h._namespace = ns
    ok, msg, _ = _run(h)
    assert ok is False and h.hold.calls == [] and h.error_contexts == []


@pytest.mark.parametrize("automatic", [True, False])
def test_override_arriving_before_fix_claim_blocks_only_automatic_fix(monkeypatch, automatic):
    monkeypatch.setitem(sys.modules, "fix_outcomes", types.SimpleNamespace(record=lambda *a, **k: None))
    h = Harness(parse_results=[True], reviews=[APPROVE])
    real = h._namespace

    def ns():
        out = real()
        claim = sys.modules["fix_engine"]._claim_issue
        def claim_after_override(key):
            out["state"]["pr_reviews"]["o/r#7"]["human_override"] = {"fingerprint": "review"}
            return claim(key)
        sys.modules["fix_engine"]._claim_issue = claim_after_override
        return out
    h._namespace = ns
    ok, msg, out = _run(h, automatic=automatic)
    if automatic:
        assert not ok and "override" in msg and out["override_admission_blocked"]
        assert not h.hold.calls and not h.error_contexts
    else:
        assert ok and h.hold.calls and h.error_contexts
    assert h.claims[-1] == ("release", "pr-fix:o/r#7")


def test_an_ordinary_run_does_not_report_admission_blocked():
    """A stale flag from a caller's reused dict is cleared, and a clean run never sets it."""
    h = RaisingHarness(llm_client.LmPoolDispatchUnknown("x"))
    _, _, out = _run(h, used_model_out={"local_admission_blocked": True})
    assert "local_admission_blocked" not in out


# --- description path ------------------------------------------------------

class DescHarness(Harness):
    """The locked description fix reports a scripted outcome."""

    def __init__(self, status=None, result=(False, "desc msg"), exc=None, **kw):
        super().__init__(parse_results=[True], reviews=[APPROVE],
                         panel_critique=DESC_CRITIQUE, **kw)
        self.status, self.result, self.exc = status, result, exc

    def _fix_pr_description(self, *a, **kw):
        self.desc_fix_calls.append((a, kw))
        if self.exc:
            kw["used_model_out"]["local_dispatch_head"] = "deadbeef"   # marker had begun
            raise self.exc
        if self.status:
            kw["used_model_out"]["local_dispatch_status"] = self.status
            kw["used_model_out"]["local_dispatch_head"] = "deadbeef"
        return self.result


@pytest.mark.parametrize("status", ["awaiting_local", "dispatch_outcome_unknown", "local_unavailable"])
def test_a_description_local_outcome_does_not_fall_through_to_code_generation(status):
    h = DescHarness(status=status)
    ok, msg, out = _run(h)
    assert ok is False and msg == "desc msg"
    assert h.error_contexts == []                            # no code generation
    assert out["local_dispatch_status"] == status
    assert out["local_dispatch_head"] == "deadbeef"
    assert h.claims == [("claim", "pr-fix:o/r#7"), ("release", "pr-fix:o/r#7")]


def test_a_description_call_uses_the_held_claim_once():
    """fix_one_pr calls the locked variant: no second claim, so no recursion."""
    h = DescHarness(result=(False, "refused"))
    _run(h)
    assert [c for c in h.claims if c[0] == "claim"] == [("claim", "pr-fix:o/r#7")]
    assert len(h.error_contexts) == 1                        # ordinary refusal: code fix runs


def test_a_description_admission_refusal_does_not_fall_through_to_code():
    """The locked description fix could not begin its marker: report it, run no code fix."""
    class Blocked(DescHarness):
        def _fix_pr_description(self, *a, **kw):
            self.desc_fix_calls.append((a, kw))
            kw["used_model_out"]["local_admission_blocked"] = True
            return False, "A local fix hold or marker prevents a description fix: held"
    h = Blocked()
    ok, msg, out = _run(h)
    assert ok is False and "prevents a description fix" in msg
    assert h.error_contexts == [] and h.hold.calls == []     # no code generation, no marker
    assert out["local_admission_blocked"] is True
    assert h.claims[-1] == ("release", "pr-fix:o/r#7")


def test_a_description_exception_after_the_marker_does_not_start_code_generation():
    """The locked fix raised after its marker began (outcome unknown): stop."""
    h = DescHarness(exc=RuntimeError("indeterminate"))
    ok, msg, _ = _run(h)
    assert ok is False and "indeterminate" in msg
    assert h.error_contexts == []
    assert h.claims[-1] == ("release", "pr-fix:o/r#7")


# --- _regenerate_pr_description and the locked function ---------------------

def _regenerate(exc, monkeypatch):
    """Build the real _regenerate_pr_description with a call_llm that raises ``exc``."""
    llm = types.ModuleType("llm_client")
    llm.LmPoolUnavailable = llm_client.LmPoolUnavailable

    def call_llm(*a, **kw):
        raise exc
    llm.call_llm = call_llm
    ms = types.ModuleType("model_selection")
    ms.LlmRequirements = lambda **kw: kw
    monkeypatch.setitem(sys.modules, "llm_client", llm)
    monkeypatch.setitem(sys.modules, "model_selection", ms)
    ns = {"logger": types.SimpleNamespace(info=lambda *a: None), "re": re,
          "_SUMMARY_MAX_FILES": 5, "_SUMMARY_PATCH_CHARS": 500, "_SUMMARY_PROMPT_CHARS": 5000}
    exec(_extract("pr_review.py", {"_regenerate_pr_description"}), ns)
    pr = types.SimpleNamespace(title="t", body="b")
    files = [types.SimpleNamespace(filename="a.py", status="modified", additions=1,
                                   deletions=0, patch="@@ x")]
    return lambda: ns["_regenerate_pr_description"](pr, files, "bad description", {})


@pytest.mark.parametrize("exc", [llm_client.LmPoolDeferred("a"), llm_client.LmPoolDispatchUnknown("b"),
                                 llm_client.LmPoolUnavailable("c")])
def test_regenerate_does_not_swallow_local_pool_outcomes(exc, monkeypatch):
    call = _regenerate(exc, monkeypatch)
    with pytest.raises(type(exc)):
        call()


def test_regenerate_still_swallows_ordinary_errors(monkeypatch):
    assert _regenerate(RuntimeError("cloud down"), monkeypatch)() == ""


def _locked_desc(monkeypatch, regenerate, hold):
    """Build the real _fix_pr_description_locked around a fake regenerator."""
    gh_mod = types.ModuleType("github")
    pr = types.SimpleNamespace(
        merged=False, state="open", body="b", title="t",
        head=types.SimpleNamespace(sha="freshsha"), get_files=lambda: [],
        edit=lambda **kw: None)
    gh_mod.Github = lambda tok: types.SimpleNamespace(
        get_repo=lambda n: types.SimpleNamespace(get_pull=lambda i: pr))
    monkeypatch.setitem(sys.modules, "github", gh_mod)
    monkeypatch.setitem(sys.modules, "pr_local_hold", hold.module())
    ns = {"os": __import__("os"), "logger": types.SimpleNamespace(
        info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None),
        "state": {"pr_reviews": {"o/r#7": {"panel_critique": DESC_CRITIQUE}}},
        "load_config": lambda: {}, "_panel_objects_to_description": lambda c: True,
        "_MAX_DESC_FIXES": 2, "_LOCAL_REVIEW_RE": re.compile("x^"),
        "_regenerate_pr_description": regenerate, "update_pr_review": lambda *a, **kw: None}
    exec(_extract("pr_review.py", {"_FixMarker", "_pool_status", "_fix_pr_description_locked"}), ns)
    exec("_LOCAL_OUTCOME_STATUSES = ('awaiting_local', 'dispatch_outcome_unknown', 'local_unavailable')", ns)
    return ns["_fix_pr_description_locked"], pr


def test_description_unknown_outcome_holds_and_reports(monkeypatch):
    from test_pr_fix_retry_feedback import FakeHold
    hold = FakeHold()

    def regen(*a, **kw):
        raise llm_client.LmPoolDispatchUnknown("may be running")
    fn, _ = _locked_desc(monkeypatch, regen, hold)
    out = {}
    ok, msg = fn("o/r", 7, {"GITHUB_TOKEN": "t"}, out)
    assert ok is False
    assert hold.calls == [("begin", "freshsha"), ("finish", "dispatch_outcome_unknown")]
    assert out["local_dispatch_status"] == "dispatch_outcome_unknown"
    assert out["local_dispatch_head"] == "freshsha" and out["local_hold_managed"] is True


def test_description_refused_by_an_existing_hold_never_calls_the_llm(monkeypatch):
    from test_pr_fix_retry_feedback import FakeHold
    hold = FakeHold()
    hold.refuse = RuntimeError("held")
    called = []
    fn, _ = _locked_desc(monkeypatch, lambda *a, **kw: called.append(1) or "", hold)
    out = {}
    ok, msg = fn("o/r", 7, {"GITHUB_TOKEN": "t"}, out)
    assert ok is False and called == [] and hold.calls == []
    assert out["local_admission_blocked"] is True


def test_description_ordinary_exception_leaves_the_marker(monkeypatch):
    from test_pr_fix_retry_feedback import FakeHold
    hold = FakeHold()

    def regen(*a, **kw):
        raise RuntimeError("unknown")
    fn, _ = _locked_desc(monkeypatch, regen, hold)
    with pytest.raises(RuntimeError):
        fn("o/r", 7, {"GITHUB_TOKEN": "t"}, {})
    assert hold.calls == [("begin", "freshsha")]


def test_description_known_outcome_clears_the_marker(monkeypatch):
    from test_pr_fix_retry_feedback import FakeHold
    hold = FakeHold()
    fn, pr = _locked_desc(monkeypatch, lambda *a, **kw: "", hold)
    ok, _ = fn("o/r", 7, {"GITHUB_TOKEN": "t"}, {})
    assert ok is False and hold.calls == [("begin", "freshsha"), ("finish", None)]
