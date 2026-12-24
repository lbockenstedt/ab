"""Remediation audit updates must not expose partial records to another writer."""
# ruff: noqa: I001 -- main initializes shared state before sibling imports.
import json
import threading
from types import SimpleNamespace

import pytest

import main  # noqa: F401
import app_state
import fix_failures
import fix_update_guard
import pr_remediate
import pr_state_owner
from test_pr_remediate import MockFile, MockPR, MockRepo


@pytest.fixture(autouse=True)
def runtime_review_store(monkeypatch):
    """Use the production state store regardless of test collection import order."""
    monkeypatch.setattr(pr_remediate, "state", app_state.state)
    monkeypatch.setattr(pr_remediate, "_task_state_lock", app_state._task_state_lock)
    monkeypatch.setattr(pr_remediate, "update_pr_review", app_state.update_pr_review)


def test_audit_record_is_consistent_during_other_pr_save(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    snapshots = []

    class PausingRecord(dict):
        def __setitem__(self, key, value):
            super().__setitem__(key, value)
            if key == "items" and not entered.is_set():
                entered.set()
                assert release.wait(5)

    record = PausingRecord(findings=0, items=[], warnings=0)
    monkeypatch.setitem(app_state.state, "pr_reviews", {
        "o/r#1": record, "o/r#2": {"head": "other"},
    })
    monkeypatch.setattr(pr_state_owner, "require_owner", lambda: None)
    monkeypatch.setattr(fix_update_guard, "_settings", lambda: {"MAX_CONCURRENT_FIXES": 1},
                        raising=False)
    monkeypatch.setattr(app_state, "save_pr_reviews",
                        lambda reviews, **kwargs: snapshots.append(json.loads(json.dumps(reviews))))
    monkeypatch.setattr(pr_remediate.contract_guard, "audit_wire_contract",
                        lambda files: [{"level": "warning", "title": "warning"}])
    monkeypatch.setattr(pr_remediate.perf_auditor, "audit_performance_hotpaths", lambda files: [])

    def remediate():
        pr_remediate.auto_remediate_pr(
            None, MockRepo("o/r"), MockPR(number=1, files=[MockFile("a.py", "+x")]),
            {}, fix_fn=lambda *args, **kwargs: (True, "fixed"))

    worker = threading.Thread(target=remediate)
    observer_done = threading.Event()
    observer = threading.Thread(target=lambda: (
        app_state.update_pr_review("o/r", 2, auto_remediate_status="observed"),
        observer_done.set()))
    worker.start()
    try:
        assert entered.wait(5)
        observer.start()
        observer_done.wait(1)
    finally:
        release.set()
        worker.join(5)
        if observer.ident:
            observer.join(5)
    assert not worker.is_alive() and not observer.is_alive()
    assert snapshots
    for snapshot in snapshots:
        saved = snapshot["o/r#1"]
        assert saved["findings"] == len(saved["items"]) == saved["warnings"]


def test_remediation_stops_when_review_is_replaced_during_audit(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    result, fixes = [], []
    monkeypatch.setitem(app_state.state, "pr_reviews", {
        "o/r#1": {"head": "old", "findings": 0, "items": [], "warnings": 0},
    })
    monkeypatch.setattr(pr_state_owner, "require_owner", lambda: None)
    monkeypatch.setattr(fix_update_guard, "_settings", lambda: {"MAX_CONCURRENT_FIXES": 1},
                        raising=False)
    monkeypatch.setattr(app_state, "save_pr_reviews", lambda *args, **kwargs: None)

    def audit(files):
        entered.set()
        assert release.wait(5)
        return [{"level": "warning", "title": "old head"}]

    monkeypatch.setattr(pr_remediate.contract_guard, "audit_wire_contract", audit)
    monkeypatch.setattr(pr_remediate.perf_auditor, "audit_performance_hotpaths", lambda files: [])
    worker = threading.Thread(target=lambda: result.append(pr_remediate.auto_remediate_pr(
        None, MockRepo("o/r"), MockPR(number=1, files=[MockFile("a.py", "+x")]), {},
        fix_fn=lambda *args, **kwargs: (fixes.append(True), "fixed"))))
    worker.start()
    try:
        assert entered.wait(5)
        app_state.record_pr_review("o/r", 1, "new review", "url", [], "new", strict=True)
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive() and not fixes
    assert result and result[0][0] is False and "review changed" in result[0][1]
    current = app_state.state["pr_reviews"]["o/r#1"]
    assert current["head"] == "new" and not current["items"]


def test_remediation_refuses_a_stale_pr_snapshot(monkeypatch):
    monkeypatch.setitem(app_state.state, "pr_reviews", {
        "o/r#1": {"head": "new", "items": []},
    })
    monkeypatch.setattr(pr_state_owner, "require_owner", lambda: None)
    monkeypatch.setattr(fix_update_guard, "_settings", lambda: {"MAX_CONCURRENT_FIXES": 1},
                        raising=False)
    pr = MockPR(number=1, files=[MockFile("a.py", "+x")])
    pr.head = SimpleNamespace(sha="old")
    fixes = []
    success, message = pr_remediate.auto_remediate_pr(
        None, MockRepo("o/r"), pr, {},
        fix_fn=lambda *args, **kwargs: (fixes.append(True), "fixed"))
    assert not success and "reviewed head" in message and not fixes


@pytest.mark.parametrize(("failure", "attempts"), [
    ("generation failed", 1),
    (fix_failures.NO_MODEL, 1),  # a changed head has no allowance of the old head to spend
])
def test_old_head_failure_does_not_charge_new_head(monkeypatch, failure, attempts):
    entered, release = threading.Event(), threading.Event()
    result = []
    monkeypatch.setitem(app_state.state, "pr_reviews", {
        "o/r#1": {"head": "old", "items": [], "remediation_fail_streak": 1,
                  "remediation_barren": 1},
    })
    monkeypatch.setattr(pr_state_owner, "require_owner", lambda: None)
    monkeypatch.setattr(fix_update_guard, "_settings", lambda: {"MAX_CONCURRENT_FIXES": 1},
                        raising=False)
    monkeypatch.setattr(app_state, "save_pr_reviews", lambda *args, **kwargs: None)
    pr = MockPR(number=1, files=[MockFile("a.py", "+x")])
    pr.head = SimpleNamespace(sha="old")

    def fix(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return False, failure

    worker = threading.Thread(target=lambda: result.append(pr_remediate.auto_remediate_pr(
        None, MockRepo("o/r"), pr, {"pr_remediate_fail_limit": 2}, fix_fn=fix)))
    worker.start()
    try:
        assert entered.wait(5)
        app_state.record_pr_review("o/r", 1, "new review", "url", [], "new", strict=True)
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive() and result
    current = app_state.state["pr_reviews"]["o/r#1"]
    assert current["remediation_attempts"] == attempts
    assert current["remediation_fail_streak"] == 0
    assert current["remediation_barren"] == 0
    assert current["auto_remediate_status"] not in ("exhausted_human_review", "no_model")
    assert not pr.comments


# --------------------------------------------------------------------------
# The fix outcome is one transaction on the CURRENT record: per-PR spend is a
# delta, and head-scoped state changes only at the head the attempt came from.
# --------------------------------------------------------------------------

def _setup(monkeypatch, **record):
    monkeypatch.setitem(app_state.state, "pr_reviews", {"o/r#1": {"head": "old", "items": [],
                                                                  "review_identity": "I1",
                                                                  **record}})
    monkeypatch.setattr(pr_state_owner, "require_owner", lambda: None)
    monkeypatch.setattr(app_state, "save_pr_reviews", lambda *args, **kwargs: None)
    pr = MockPR(number=1, files=[MockFile("a.py", "+x")])
    pr.head = SimpleNamespace(sha="old")
    return pr


def _run(pr, fix, **config):
    return pr_remediate.auto_remediate_pr(None, MockRepo("o/r"), pr,
                                          {"pr_remediate_fail_limit": 2, **config}, fix_fn=fix)


def _current():
    return app_state.state["pr_reviews"]["o/r#1"]


def _new_review():
    """A review of a newer head recorded while the fix ran."""
    app_state.record_pr_review("o/r", 1, "new review", "url", [], "new", strict=True)


def test_same_head_failure_counts_and_parks_at_the_limit(monkeypatch):
    pr = _setup(monkeypatch)
    assert _run(pr, lambda *a, **k: (False, "generation failed"))[0] is False
    rec = _current()
    assert (rec["remediation_attempts"], rec["remediation_fail_streak"],
            rec["auto_remediate_status"]) == (1, 1, "failed")
    _run(pr, lambda *a, **k: (False, "generation failed again"))
    assert (rec["remediation_attempts"], rec["remediation_fail_streak"],
            rec["auto_remediate_status"]) == (2, 2, "exhausted_human_review")
    assert rec["auto_remediate_notice"] == "failed_loop@old"
    assert len(pr.comments) == 1


def test_same_head_barren_reply_uses_the_allowance(monkeypatch):
    pr = _setup(monkeypatch)
    _run(pr, lambda *a, **k: (False, fix_failures.BARREN_EMPTY))
    rec = _current()
    assert (rec.get("remediation_attempts", 0), rec["remediation_barren"],
            rec["auto_remediate_status"]) == (0, 1, "barren")


def test_same_head_success_resets_the_streak(monkeypatch):
    pr = _setup(monkeypatch, remediation_fail_streak=1, remediation_attempts=1)
    assert _run(pr, lambda *a, **k: (True, "fixed"))[0] is True
    rec = _current()
    assert (rec["remediation_attempts"], rec["remediation_fail_streak"],
            rec["auto_remediate_status"]) == (2, 0, "success")


def test_success_after_its_own_re_review_is_kept_without_touching_the_new_head(monkeypatch):
    pr = _setup(monkeypatch, remediation_attempts=1)

    def fix(*args, **kwargs):
        _new_review()  # fix_one_pr re-reviews the head it pushed before returning
        app_state.update_pr_review("o/r", 1, remediation_fail_streak=1)
        return True, "fixed"

    assert _run(pr, fix)[0] is True
    rec = _current()
    assert rec["head"] == "new"
    # Spend is charged, but the new head's review is not stamped as a success.
    assert rec["remediation_attempts"] == 2
    assert rec.get("auto_remediate_status") != "success"
    assert rec["remediation_fail_streak"] == 1


def test_old_head_barren_past_its_own_allowance_is_charged_without_new_head_state(monkeypatch):
    pr = _setup(monkeypatch, remediation_barren=2)

    def fix(*args, **kwargs):
        _new_review()
        return False, fix_failures.BARREN_EMPTY

    _run(pr, fix)
    rec = _current()
    assert rec["remediation_attempts"] == 1
    assert (rec["remediation_barren"], rec["remediation_fail_streak"]) == (0, 0)
    assert rec.get("auto_remediate_status") != "failed"


def test_failure_with_an_unknown_origin_head_is_charged_but_changes_no_head_state(monkeypatch):
    pr = _setup(monkeypatch, remediation_fail_streak=1)
    pr.head = SimpleNamespace(sha=None)  # the scan could not read the PR's head

    def fix(*args, **kwargs):
        _new_review()
        app_state.update_pr_review("o/r", 1, remediation_fail_streak=1)
        return False, "generation failed"

    _run(pr, fix)
    rec = _current()
    assert rec["remediation_attempts"] == 1
    assert rec["remediation_fail_streak"] == 1
    assert rec.get("auto_remediate_status") != "exhausted_human_review"
    assert not pr.comments


def test_failure_never_replaces_a_local_status_or_the_latch(monkeypatch):
    pr = _setup(monkeypatch, auto_remediate_status="awaiting_local",
                auto_remediate_local_head="old")
    _run(pr, lambda *a, **k: (False, "generation failed"))
    assert _current()["auto_remediate_status"] == "awaiting_local"


def test_managed_local_hold_outcome_writes_nothing_after_acknowledgment(monkeypatch):
    pr = _setup(monkeypatch, remediation_attempts=1)

    def fix(*args, used_model_out, **kwargs):
        used_model_out.update(local_hold_managed=True, local_dispatch_head="old",
                              local_dispatch_status="dispatch_outcome_unknown")
        # The person acknowledged the hold before this outcome was applied.
        app_state.update_pr_review("o/r", 1, auto_remediate_status="acknowledged")
        return False, "local dispatch outcome unknown"

    _run(pr, fix)
    rec = _current()
    assert rec["auto_remediate_status"] == "acknowledged"
    assert rec["remediation_attempts"] == 1 and "local_hold" not in rec


def test_unmanaged_capacity_wait_for_an_old_head_is_not_recorded(monkeypatch):
    pr = _setup(monkeypatch)

    def fix(*args, used_model_out, **kwargs):
        used_model_out.update(local_dispatch_head="old", local_dispatch_status="awaiting_local")
        _new_review()
        return False, "waiting for local capacity"

    _run(pr, fix)
    assert _current().get("auto_remediate_status") != "awaiting_local"


def test_unmanaged_hold_is_recorded_even_after_a_newer_review(monkeypatch):
    pr = _setup(monkeypatch)

    def fix(*args, used_model_out, **kwargs):
        used_model_out.update(local_dispatch_head="old",
                              local_dispatch_status="dispatch_outcome_unknown")
        _new_review()
        return False, "local dispatch outcome unknown"

    _run(pr, fix)
    rec = _current()
    assert (rec["auto_remediate_status"], rec["auto_remediate_local_head"]) == (
        "dispatch_outcome_unknown", "old")


def test_head_admission_refusal_is_not_charged(monkeypatch):
    pr = _setup(monkeypatch, remediation_attempts=1, remediation_fail_streak=1)

    def fix(*args, used_model_out, **kwargs):
        used_model_out["head_admission_blocked"] = True
        return False, fix_failures.STALE_HEAD

    outcome = {}
    assert pr_remediate.auto_remediate_pr(
        None, MockRepo("o/r"), pr, {"pr_remediate_fail_limit": 2}, fix_fn=fix,
        outcome=outcome) == (False, fix_failures.STALE_HEAD)
    rec = _current()
    assert (rec["remediation_attempts"], rec["remediation_fail_streak"]) == (1, 1)
    assert "auto_remediate_status" not in rec
    # Uncharged, but the scan's review is stale, so the caller is told.
    assert outcome == {"review_invalidated": True}


def test_head_admission_refusal_defers_the_merge_but_is_not_charged(monkeypatch):
    pr = _setup(monkeypatch, remediation_attempts=1)

    def fix(*args, used_model_out=None, **kwargs):
        used_model_out["head_admission_blocked"] = True
        return False, fix_failures.STALE_HEAD

    assert _defer_with(monkeypatch, pr, fix) is True
    assert _current()["remediation_attempts"] == 1


def test_relation_needs_both_heads_or_an_unchanged_record():
    rel = pr_remediate._head_relation
    assert rel({"head": "a"}, "a") == "same"
    assert rel({"head": "b"}, "a") == "changed"
    assert rel({}, None) == "same"
    assert rel({}, "a") == "same"  # a legacy headless record, still headless
    assert rel({"head": "b"}, None, "a") == "unverified"
    assert rel({"head": "a"}, None, "a") == "same"


# --------------------------------------------------------------------------
# An outcome that cannot be saved is never reported as a success and posts
# nothing; its accounting stays in memory.
# --------------------------------------------------------------------------

def _failing_save(monkeypatch):
    def save(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(app_state, "save_pr_reviews", save)


def test_an_unsaved_success_is_not_reported_as_success(monkeypatch):
    pr = _setup(monkeypatch, remediation_attempts=1)
    _failing_save(monkeypatch)
    ok, msg = _run(pr, lambda *a, **k: (True, "fixed"))
    assert ok is False and "not saved" in msg and "fix was pushed" in msg
    rec = _current()
    assert (rec["remediation_attempts"], rec["auto_remediate_status"]) == (2, "success")


def test_an_unsaved_failed_loop_latch_posts_no_comment(monkeypatch):
    pr = _setup(monkeypatch, remediation_fail_streak=1)
    _failing_save(monkeypatch)
    ok, msg = _run(pr, lambda *a, **k: (False, "generation failed"))
    assert ok is False and "not saved" in msg
    assert not pr.comments
    rec = _current()
    assert (rec["remediation_attempts"], rec["auto_remediate_status"]) == (
        1, "exhausted_human_review")


def test_an_unsaved_local_hold_outcome_keeps_the_hold_in_memory(monkeypatch):
    pr = _setup(monkeypatch)

    def fix(*args, used_model_out, **kwargs):
        used_model_out.update(local_dispatch_head="old",
                              local_dispatch_status="dispatch_outcome_unknown")
        _failing_save(monkeypatch)
        return False, "local dispatch outcome unknown"

    ok, msg = _run(pr, fix)
    assert ok is False and "not saved" in msg
    assert _current()["auto_remediate_status"] == "dispatch_outcome_unknown"


# --------------------------------------------------------------------------
# A hold or override recorded while the fix ran owns the outcome fields; the
# late outcome still charges what it spent.
# --------------------------------------------------------------------------

_HOLD = {"id": "h", "head": "old", "status": "dispatch_outcome_unknown"}


@pytest.mark.parametrize("owner", [
    {"local_hold": _HOLD},
    {"local_in_flight": {"id": "m", "head": "old"}},
    {"human_override": {"by": "person"}},
    {"auto_remediate_status": "dispatch_outcome_unknown", "auto_remediate_failure": "held"},
])
@pytest.mark.parametrize("outcome", [
    (False, "generation failed"), (True, "fixed"), (False, fix_failures.BARREN_EMPTY),
    (False, fix_failures.CONTENDED_LOCK),
])
def test_a_late_outcome_never_replaces_a_newer_hold_or_override(monkeypatch, owner, outcome):
    pr = _setup(monkeypatch, remediation_attempts=1, remediation_fail_streak=1)

    def fix(*args, **kwargs):
        app_state.update_pr_review("o/r", 1, **owner)
        return outcome

    _run(pr, fix)
    rec = _current()
    for field, value in owner.items():
        assert rec[field] == value
    assert rec.get("auto_remediate_status") == owner.get("auto_remediate_status")
    assert rec.get("auto_remediate_failure") == owner.get("auto_remediate_failure")
    assert not pr.comments
    charged = outcome == (False, "generation failed") or outcome[0]
    assert rec["remediation_attempts"] == (2 if charged else 1)


def test_an_unmanaged_hold_outcome_does_not_replace_an_existing_hold(monkeypatch):
    pr = _setup(monkeypatch)

    def fix(*args, used_model_out, **kwargs):
        used_model_out.update(local_dispatch_head="old", local_dispatch_status="local_unavailable")
        app_state.update_pr_review("o/r", 1, local_hold=_HOLD)
        return False, "local model unavailable"

    _run(pr, fix)
    rec = _current()
    assert rec["local_hold"] == _HOLD and "auto_remediate_status" not in rec


# --------------------------------------------------------------------------
# The review record can be removed while the fix runs. Spent records are now
# protected from trim, so the fake fix removes it explicitly, as a trim of an
# unprotected record would. Its outcome then has nowhere to be charged: it is
# never reported as a recorded success, the record is not rebuilt from this
# run's stale snapshot, and the unrecorded spend is named.
# --------------------------------------------------------------------------

def _evict_during_fix(monkeypatch, result):
    def fix(*args, **kwargs):
        # The missing record was removed here, so the fallback below is exercised.
        app_state.state["pr_reviews"].pop("o/r#1")
        assert "o/r#1" not in app_state.state["pr_reviews"]
        return result

    return fix


def test_a_success_whose_record_was_evicted_is_not_reported_as_recorded(monkeypatch):
    pr = _setup(monkeypatch, remediation_attempts=2, premium_attempts=1)
    ok, msg = _run(pr, _evict_during_fix(monkeypatch, (True, "fixed")))
    assert ok is False
    assert "not recorded" in msg and "fix was pushed" in msg
    assert "1 paid" in msg
    assert "o/r#1" not in app_state.state["pr_reviews"]  # not rebuilt from stale data
    assert not pr.comments


def test_a_failure_whose_record_was_evicted_names_its_unrecorded_spend(monkeypatch):
    pr = _setup(monkeypatch, remediation_fail_streak=1)
    ok, msg = _run(pr, _evict_during_fix(monkeypatch, (False, "generation failed")))
    assert ok is False
    assert "not recorded" in msg and "attempt ran" in msg and "1 paid" in msg
    assert "o/r#1" not in app_state.state["pr_reviews"]
    assert not pr.comments  # no failed-loop notice without a record to stamp


def test_a_success_whose_record_was_removed_inside_the_fix_is_not_a_success(monkeypatch):
    pr = _setup(monkeypatch, remediation_attempts=1)

    def fix(*args, **kwargs):
        app_state.state["pr_reviews"].pop("o/r#1")
        return True, "fixed"

    ok, msg = _run(pr, fix)
    assert ok is False and "not recorded" in msg
    assert "o/r#1" not in app_state.state["pr_reviews"]


# --------------------------------------------------------------------------
# A fix that may have mutated the PR must defer the auto-merge (stale approval).
# --------------------------------------------------------------------------

def _defer(monkeypatch, fix):
    """pr_review._maybe_auto_remediate over the REAL remediation path with ``fix``."""
    import pr_review
    pr = _setup(monkeypatch)
    real = pr_remediate.auto_remediate_pr
    monkeypatch.setattr(pr_remediate, "maybe_auto_remediate",
                        lambda gh, repo, pr_, config=None, outcome=None:
                        real(None, MockRepo("o/r"), pr_, {"pr_remediate_fail_limit": 2},
                             fix_fn=fix, outcome=outcome))
    return pr_review._maybe_auto_remediate(None, MockRepo("o/r"), pr, {})


def test_marker_finish_failure_after_push_defers_the_merge(monkeypatch):
    """The REAL fix_one_pr pushes, its marker clear fails, and the merge is deferred."""
    from test_pr_fix_retry_feedback import APPROVE, Harness
    h = Harness(parse_results=[True], reviews=[APPROVE])
    h.hold.finish_error = OSError("disk full")
    out = {}
    ok, _msg = h.run(used_model_out=out)
    assert ok is False and out["mutation_possible"] is True
    assert [r for r in h.rec if r[0] == "push"], "the push really happened"
    assert _defer(monkeypatch, lambda *a, used_model_out=None, **k: (
        used_model_out.update(out), (False, _msg))[1]) is True


def test_confirmed_push_then_unsaved_accounting_defers_the_merge(monkeypatch):
    """A fix reports success, then the real _review_transaction save fails."""
    pr = _setup(monkeypatch)
    armed = []

    def fix(*args, used_model_out=None, **kwargs):
        used_model_out["mutation_possible"] = True
        armed.append(1)  # only the outcome save fails, not the earlier reservation
        return True, "fixed"

    def save(*args, **kwargs):
        if armed:
            raise OSError("disk full")
    monkeypatch.setattr(app_state, "save_pr_reviews", save)
    outcome = {}
    ok, _reason = pr_remediate.auto_remediate_pr(None, MockRepo("o/r"), pr, {}, fix_fn=fix,
                                                 outcome=outcome)
    assert ok is False, "the unsaved success must not be reported as success"
    assert outcome == {"mutation_possible": True}
    armed.clear()
    assert _defer_with(monkeypatch, pr, fix) is True


def test_confirmed_push_then_missing_record_defers_the_merge(monkeypatch):
    """The record vanishes while the fix ran: the outcome is unrecorded, yet deferred."""
    def fix(*args, used_model_out=None, **kwargs):
        used_model_out["mutation_possible"] = True
        app_state.state["pr_reviews"].pop("o/r#1")
        return True, "fixed"
    assert _defer(monkeypatch, fix) is True


def test_uncertain_push_or_description_edit_defers_the_merge(monkeypatch):
    def fix(*args, used_model_out=None, **kwargs):
        used_model_out["mutation_possible"] = True  # set before push/edit, which then raised
        return False, "push outcome unknown"
    assert _defer(monkeypatch, fix) is True


def test_fix_exception_defers_the_merge_without_a_marker(monkeypatch):
    def fix(*args, **kwargs):
        raise RuntimeError("boom")
    assert _defer(monkeypatch, fix) is True


def test_caught_wrapper_exception_defers_the_merge(monkeypatch):
    import pr_review
    monkeypatch.setattr(pr_remediate, "maybe_auto_remediate",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("wrapper")))
    assert pr_review._maybe_auto_remediate(None, MockRepo("o/r"), MockPR(number=1), {}) is True


def test_known_no_mutation_refusal_does_not_defer_the_merge(monkeypatch):
    assert _defer(monkeypatch, lambda *a, **k: (False, "no model available")) is False


def test_base_exception_propagates_but_still_reports_the_mutation(monkeypatch):
    pr = _setup(monkeypatch)
    outcome = {}

    def fix(*args, used_model_out=None, **kwargs):
        used_model_out["mutation_possible"] = True
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        pr_remediate.auto_remediate_pr(None, MockRepo("o/r"), pr, {}, fix_fn=fix,
                                       outcome=outcome)
    assert outcome == {"mutation_possible": True}


def _defer_with(monkeypatch, pr, fix):
    """pr_review._maybe_auto_remediate for ``pr`` with ``fix`` as the fix function."""
    import pr_review
    real = pr_remediate.auto_remediate_pr
    monkeypatch.setattr(pr_remediate, "maybe_auto_remediate",
                        lambda gh, repo, pr_, config=None, outcome=None:
                        real(None, MockRepo("o/r"), pr_, {"pr_remediate_fail_limit": 2},
                             fix_fn=fix, outcome=outcome))
    return pr_review._maybe_auto_remediate(None, MockRepo("o/r"), pr, {})


# --------------------------------------------------------------------------
# The real fix_one_pr / _fix_pr_description_locked set mutation_possible.
# --------------------------------------------------------------------------

def test_push_raising_after_invocation_keeps_mutation_possible():
    from test_pr_fix_retry_feedback import APPROVE, Harness
    h = Harness(parse_results=[True], reviews=[APPROVE])
    h.push_error = RuntimeError("connection reset after the remote accepted the push")
    out = {}
    with pytest.raises(RuntimeError):
        h.run(used_model_out=out)
    assert out["mutation_possible"] is True


def test_no_push_leaves_mutation_possible_unset():
    from test_pr_fix_retry_feedback import Harness, _reject
    h = Harness(parse_results=[True], reviews=[_reject()], max_attempts=1)
    out = {}
    ok, _msg = h.run(used_model_out=out)
    assert ok is False and "mutation_possible" not in out
    assert not [r for r in h.rec if r[0] == "push"]


def _description(monkeypatch, edit=None):
    """Real _fix_pr_description_locked around a fake regenerator; returns (call, pr)."""
    from test_pr_fix_local_admission import _locked_desc
    from test_pr_fix_retry_feedback import FakeHold
    call, pr = _locked_desc(monkeypatch, lambda *a, **k: "new description " * 20, FakeHold())
    if edit is not None:
        pr.edit = edit
    return call, pr


def test_description_edit_success_sets_mutation_possible(monkeypatch):
    call, _pr = _description(monkeypatch)
    out = {}
    ok, _msg = call("o/r", 7, config={"GITHUB_TOKEN": "tok"}, used_model_out=out)
    assert ok is True and out["mutation_possible"] is True


def test_description_edit_raising_keeps_mutation_possible(monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("edit outcome unknown")
    call, _pr = _description(monkeypatch, edit=boom)
    out = {}
    with pytest.raises(RuntimeError):
        call("o/r", 7, config={"GITHUB_TOKEN": "tok"}, used_model_out=out)
    assert out["mutation_possible"] is True


# --------------------------------------------------------------------------
# Same head, different review: outcomes are attributed by review identity too.
# --------------------------------------------------------------------------

def _swap_identity(identity="I2", **fields):
    """A re-review at the SAME head replaced the record with another identity."""
    app_state.update_pr_review("o/r", 1, review_identity=identity, **fields)


def test_same_head_other_identity_failure_is_charged_but_streak_untouched(monkeypatch):
    pr = _setup(monkeypatch, remediation_fail_streak=1)

    def fix(*args, **kwargs):
        _swap_identity(remediation_fail_streak=1)
        return False, "generation failed"

    _run(pr, fix)  # limit is 2: a wrongly attributed failure would park the new review
    rec = _current()
    assert rec["remediation_attempts"] == 1, "real spend is still charged"
    assert rec["remediation_fail_streak"] == 1
    assert rec.get("auto_remediate_status") not in ("failed", "exhausted_human_review")
    assert "auto_remediate_notice" not in rec and not pr.comments


@pytest.mark.parametrize("failure,status", [(fix_failures.BARREN_EMPTY, "barren"),
                                            (fix_failures.NO_MODEL, "no_model")])
def test_same_head_identity_changes_spend_the_current_heads_allowance(monkeypatch, failure, status):
    """The allowance is the head's: it counts across re-reviews at that head, so a
    flurry of identity changes cannot earn unlimited free retries."""
    pr = _setup(monkeypatch)
    for n, identity in enumerate(("I2", "I3"), start=1):
        def fix(*args, identity=identity, **kwargs):
            _swap_identity(identity)
            return False, failure
        _run(pr, fix)
        rec = _current()
        assert rec["remediation_barren"] == n and rec.get("remediation_attempts", 0) == 0
        assert rec.get("auto_remediate_status") != status, "another review's status is not written"

    def third(*args, **kwargs):
        _swap_identity("I4")
        return False, failure
    _run(pr, third)  # the allowance (2) is spent: now a real, charged attempt
    rec = _current()
    assert rec["remediation_attempts"] == 1 and rec["remediation_barren"] == 2


def test_same_identity_barren_writes_status_and_counts(monkeypatch):
    pr = _setup(monkeypatch)
    _run(pr, lambda *a, **k: (False, fix_failures.NO_MODEL))
    rec = _current()
    assert rec["remediation_barren"] == 1 and rec["auto_remediate_status"] == "no_model"


@pytest.mark.parametrize("failure", [fix_failures.BARREN_EMPTY, fix_failures.NO_MODEL])
def test_head_change_barren_is_charged_and_never_touches_the_new_allowance(monkeypatch, failure):
    pr = _setup(monkeypatch)

    def fix(*args, **kwargs):
        _new_review()
        app_state.update_pr_review("o/r", 1, remediation_barren=1)
        return False, failure

    _run(pr, fix)
    rec = _current()
    assert rec["head"] == "new" and rec["remediation_attempts"] == 1
    assert rec["remediation_barren"] == 1


@pytest.mark.parametrize("origin_unknown", [True, False])
def test_unknown_head_barren_is_charged_and_leaves_the_allowance(monkeypatch, origin_unknown):
    pr = _setup(monkeypatch, remediation_barren=1)
    if origin_unknown:
        pr.head = SimpleNamespace(sha=None)
    else:
        app_state.state["pr_reviews"]["o/r#1"]["head"] = ""

    _run(pr, lambda *a, **k: (False, fix_failures.BARREN_EMPTY))
    rec = _current()
    assert rec["remediation_attempts"] == 1 and rec["remediation_barren"] == 1


def test_same_head_other_identity_success_is_charged_but_not_stamped(monkeypatch):
    pr = _setup(monkeypatch, remediation_attempts=1)

    def fix(*args, **kwargs):
        _swap_identity(remediation_fail_streak=1)
        return True, "fixed"

    assert _run(pr, fix)[0] is True
    rec = _current()
    assert rec["remediation_attempts"] == 2
    assert rec["remediation_fail_streak"] == 1
    assert rec.get("auto_remediate_status") != "success"


def test_same_head_other_identity_capacity_wait_is_not_recorded(monkeypatch):
    pr = _setup(monkeypatch)

    def fix(*args, used_model_out, **kwargs):
        used_model_out.update(local_dispatch_head="old", local_dispatch_status="awaiting_local")
        _swap_identity()
        return False, "waiting for local capacity"

    _run(pr, fix)
    assert _current().get("auto_remediate_status") != "awaiting_local"


def test_same_head_other_identity_still_records_an_unknown_hold(monkeypatch):
    pr = _setup(monkeypatch)

    def fix(*args, used_model_out, **kwargs):
        used_model_out.update(local_dispatch_head="old",
                              local_dispatch_status="dispatch_outcome_unknown")
        _swap_identity()
        return False, "outcome unknown"

    _run(pr, fix)
    assert _current()["auto_remediate_status"] == "dispatch_outcome_unknown"


def test_same_identity_control_counts_the_failure(monkeypatch):
    pr = _setup(monkeypatch, remediation_fail_streak=1)
    _run(pr, lambda *a, **k: (False, "generation failed"))
    rec = _current()
    assert rec["remediation_fail_streak"] == 2
    assert rec["auto_remediate_status"] == "exhausted_human_review"


@pytest.mark.parametrize("start,now", [("", "I1"), ("I1", ""), ("", "")])
def test_missing_identity_fails_closed(monkeypatch, start, now):
    pr = _setup(monkeypatch, remediation_fail_streak=1, review_identity=start)

    def fix(*args, **kwargs):
        _swap_identity(now)
        return False, "generation failed"

    _run(pr, fix)
    rec = _current()
    assert rec["remediation_attempts"] == 1
    assert rec["remediation_fail_streak"] == 1
    assert rec.get("auto_remediate_status") != "exhausted_human_review"
    assert not pr.comments


def test_head_change_control_still_charges_without_streak(monkeypatch):
    pr = _setup(monkeypatch, remediation_fail_streak=1)

    def fix(*args, **kwargs):
        _new_review()
        return False, "generation failed"

    _run(pr, fix)
    rec = _current()
    assert rec["remediation_attempts"] == 1 and rec["remediation_fail_streak"] == 0
    assert not pr.comments


def test_success_then_different_head_charges_but_neither_stamps_nor_resets(monkeypatch):
    pr = _setup(monkeypatch, remediation_attempts=1, remediation_fail_streak=1)

    def fix(*args, **kwargs):
        _new_review()
        app_state.update_pr_review("o/r", 1, remediation_fail_streak=1)
        return True, "fixed"

    assert _run(pr, fix)[0] is True
    rec = _current()
    assert rec["head"] == "new" and rec["remediation_attempts"] == 2
    assert rec["remediation_fail_streak"] == 1
    assert rec.get("auto_remediate_status") != "success"


@pytest.mark.parametrize("origin,current_head,identity", [
    (None, "old", "I1"),   # no dispatch head reported
    ("old", "", "I1"),     # the record has no head
    ("old", "old", ""),    # the record has no identity
])
def test_unverified_capacity_wait_is_kept_conservatively(monkeypatch, origin, current_head,
                                                         identity):
    """No positive evidence the wait is stale, so it is written with the reported origin."""
    pr = _setup(monkeypatch)

    def fix(*args, used_model_out, **kwargs):
        used_model_out.update(local_dispatch_status="awaiting_local")
        if origin:
            used_model_out["local_dispatch_head"] = origin
        app_state.update_pr_review("o/r", 1, head=current_head, review_identity=identity)
        return False, "waiting for local capacity"

    _run(pr, fix)
    rec = _current()
    assert rec["auto_remediate_status"] == "awaiting_local"
    assert rec["auto_remediate_local_head"] == origin


@pytest.mark.parametrize("status", ["dispatch_outcome_unknown", "local_unavailable"])
def test_unproven_unknown_or_unavailable_outcomes_stay_held(monkeypatch, status):
    pr = _setup(monkeypatch)

    def fix(*args, used_model_out, **kwargs):
        used_model_out.update(local_dispatch_status=status)  # no origin head
        app_state.update_pr_review("o/r", 1, head="", review_identity="")
        return False, "held"

    _run(pr, fix)
    assert _current()["auto_remediate_status"] == status
