"""Remediation audit updates are consistent with concurrent review-state writes."""
# ruff: noqa: I001 -- main initializes shared state before sibling imports.
import json
import threading
from types import SimpleNamespace

import pytest

import main  # noqa: F401
import app_state
import fix_update_guard
import pr_remediate
from test_pr_remediate import MockFile, MockPR, MockRepo


@pytest.fixture(autouse=True)
def shared_review_state(monkeypatch):
    """Keep remediation and the review writer on the same state after other tests."""
    monkeypatch.setattr(pr_remediate, "state", app_state.state)
    monkeypatch.setattr(pr_remediate, "_task_state_lock", app_state._task_state_lock)
    monkeypatch.setattr(pr_remediate, "update_pr_review", app_state.update_pr_review)


def test_audit_record_is_consistent_during_other_pr_save(monkeypatch):
    """A concurrent save cannot observe an audit's partially updated counts."""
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
    monkeypatch.setattr(fix_update_guard, "_settings", lambda: {"MAX_CONCURRENT_FIXES": 1},
                        raising=False)
    monkeypatch.setattr(app_state, "save_pr_reviews",
                        lambda reviews, **kwargs: snapshots.append(json.loads(json.dumps(reviews))))
    monkeypatch.setattr(pr_remediate.contract_guard, "audit_wire_contract",
                        lambda files: [{"level": "warning", "title": "warning"}])
    monkeypatch.setattr(pr_remediate.perf_auditor, "audit_performance_hotpaths", lambda files: [])

    worker = threading.Thread(target=lambda: pr_remediate.auto_remediate_pr(
        None, MockRepo("o/r"), MockPR(number=1, files=[MockFile("a.py", "+x")]),
        {}, fix_fn=lambda *args, **kwargs: (True, "fixed")))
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
    assert observer_done.is_set() and snapshots
    for snapshot in snapshots:
        saved = snapshot["o/r#1"]
        assert saved["findings"] == len(saved["items"]) == saved["warnings"]


def test_remediation_stops_when_review_is_replaced_during_audit(monkeypatch):
    """A replacement review must not receive the old audit or start its fix."""
    entered, release = threading.Event(), threading.Event()
    result, fixes = [], []
    monkeypatch.setitem(app_state.state, "pr_reviews", {
        "o/r#1": {"head": "old", "findings": 0, "items": [], "warnings": 0},
    })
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
    """A PR snapshot from a different head must not start a fix."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {
        "o/r#1": {"head": "new", "items": []},
    })
    monkeypatch.setattr(fix_update_guard, "_settings", lambda: {"MAX_CONCURRENT_FIXES": 1},
                        raising=False)
    pr = MockPR(number=1, files=[MockFile("a.py", "+x")])
    pr.head = SimpleNamespace(sha="old")
    fixes = []
    success, message = pr_remediate.auto_remediate_pr(
        None, MockRepo("o/r"), pr, {},
        fix_fn=lambda *args, **kwargs: (fixes.append(True), "fixed"))
    assert not success and "reviewed head" in message and not fixes
