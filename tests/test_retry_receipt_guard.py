"""Unknown local receipts and publication evidence block automatic retry, handoff and requeue.

Uses an isolated real receipt journal and the real isolated history store. The guards are
point-in-time under in-process locks; nothing here claims cross-process atomicity."""
import copy
import json
from types import SimpleNamespace as N

import pytest

import main  # noqa: F401 - loads workers in import order
import local_requests
import workers
from _history import patch_history

CFG = {"failed_retry_hours": 24, "failed_retry_max": 2}
ID = "o/lm:1"
OTHER = "o/lm:2"
KEY = "a" * 64


def _rid(n):
    return f"1700000000-{n:032x}"


@pytest.fixture(autouse=True)
def journal(monkeypatch, tmp_path):
    """Empty temp receipt journal: no receipts unless a test adds one."""
    monkeypatch.setattr(local_requests, "PATH", str(tmp_path / "local_requests.json"))


def _receipt(scope, completed=False, key=KEY):
    """Add a pending (or completed but unconsumed) receipt row for ``scope``."""
    row = {"scope": scope, "task": "fix", "request_id": _rid(int(key[:2], 16))}
    if completed:
        row["result"] = {"ok": True}
    local_requests._change(lambda rows: rows.__setitem__(key, row))


def _rec(**kw):
    rec = {"status": "failed", "timestamp": "2000-01-01 00:00:00",
           "last_recurrence_at": "2000-01-02T00:00:00"}
    rec.update(kw)
    return rec


class _Issue:
    def __init__(self):
        self.labels, self.comments = [], []
        self.repository, self.number = N(), 1

    def add_to_labels(self, name):
        self.labels.append(name)

    def create_comment(self, body):
        self.comments.append(body)


def _store(monkeypatch, records):
    ns = patch_history(monkeypatch, workers, records)
    monkeypatch.setattr(main, "_ensure_label", lambda repo, name: None)
    return ns


def _corrupt():
    with open(local_requests.PATH, "w", encoding="utf-8") as f:
        f.write("{not json")


BLOCKERS = ["pending", "completed", "evidence", "empty_evidence", "corrupt"]


def _apply(blocker):
    """Set up one blocking condition; returns record extras."""
    if blocker == "pending":
        _receipt(ID)
    elif blocker == "completed":
        _receipt(ID, completed=True)
    elif blocker == "corrupt":
        _corrupt()
    elif blocker == "evidence":
        return {"publication_evidence": {"branch": "b", "phase": "pushed"}}
    elif blocker == "empty_evidence":
        return {"publication_evidence": {}}
    return {}


@pytest.mark.parametrize("blocker", BLOCKERS)
def test_handoff_and_retry_are_blocked(monkeypatch, blocker):
    extra = _apply(blocker)
    ns = _store(monkeypatch, {ID: _rec(auto_retries=2, **extra)})
    before = copy.deepcopy(ns["load_processed"]())
    issue = _Issue()
    assert workers._retry_failed_issue(issue, ID, {}, CFG) is False
    assert issue.comments == [] and issue.labels == []
    assert ns["load_processed"]() == before
    # A retry-due record is blocked too.
    ns["save_processed"]({ID: _rec(**extra)})
    assert workers._retry_failed_issue(_Issue(), ID, {}, CFG) is False


def test_corrupt_primary_history_with_valid_fallback_fails_closed(monkeypatch, tmp_path):
    """load_processed() would fall back to the cwd file; the transaction read must not."""
    ns = _store(monkeypatch, {})
    cwd = tmp_path / "cwd"  # not the lock root, where the history lives
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    (cwd / "processed_issues.json").write_text(json.dumps({ID: _rec(auto_retries=2)}))
    with open(ns["STATE_FILE"], "w", encoding="utf-8") as f:
        f.write("{corrupt")
    issue = _Issue()
    assert workers._retry_failed_issue(issue, ID, {}, CFG) is False
    assert issue.comments == [] and issue.labels == []
    assert open(ns["STATE_FILE"], encoding="utf-8").read() == "{corrupt"
    assert json.loads((cwd / "processed_issues.json").read_text())[ID].get("needs_human_at") is None


def test_requeue_reads_the_journal_outside_the_store_callback(monkeypatch):
    """The store callback does local dictionary work only: no journal file read inside it."""
    ns = _store(monkeypatch, {ID: _held()})
    inside = []
    real_update, real_read = workers.update_processed, local_requests._read

    def update(fn):
        inside.append(True)
        try:
            return real_update(fn)
        finally:
            inside.pop()

    def read():
        assert not inside, "journal read inside a store callback"
        return real_read()

    monkeypatch.setattr(workers, "update_processed", update)
    monkeypatch.setattr(local_requests, "_read", read)
    assert workers.requeue_stale_holds(copy.deepcopy(ns["load_processed"]()), True, {}) == [ID]


def test_absent_receipt_allows_normal_retry_and_handoff(monkeypatch):
    ns = _store(monkeypatch, {ID: _rec(), OTHER: _rec(auto_retries=2)})
    assert workers._retry_failed_issue(_Issue(), ID, {}, CFG) is True
    issue = _Issue()
    assert workers._retry_failed_issue(issue, OTHER, {}, CFG) is False
    assert issue.labels == ["ab-needs-human"] and len(issue.comments) == 1
    assert ns["load_processed"]()[OTHER].get("needs_human_at")


def test_another_issues_receipt_does_not_block(monkeypatch):
    _receipt(OTHER)
    ns = _store(monkeypatch, {ID: _rec(), OTHER: _rec()})
    processed = copy.deepcopy(ns["load_processed"]())
    assert workers._retry_failed_issue(_Issue(), ID, processed, CFG) is True
    assert workers._count_retry(ID, processed, CFG) is True
    assert ns["load_processed"]()[ID]["auto_retries"] == 1


@pytest.mark.parametrize("blocker", BLOCKERS)
def test_count_retry_refuses_without_changing_anything(monkeypatch, blocker):
    extra = _apply(blocker)
    ns = _store(monkeypatch, {ID: _rec(**extra)})
    cached = copy.deepcopy(ns["load_processed"]())
    saved = copy.deepcopy(cached)
    assert workers._count_retry(ID, cached, CFG) is False
    assert ns["load_processed"]() == saved
    assert cached == saved and "auto_retries" not in cached[ID]


def test_late_receipt_between_decision_and_charge_blocks_the_charge(monkeypatch):
    ns = _store(monkeypatch, {ID: _rec()})
    processed = copy.deepcopy(ns["load_processed"]())
    assert workers._retry_failed_issue(_Issue(), ID, processed, CFG) is True
    _receipt(ID)  # appears after the decision
    assert workers._count_retry(ID, processed, CFG) is False
    assert "auto_retries" not in ns["load_processed"]()[ID]
    assert "auto_retries" not in processed[ID]


def _held(**kw):
    rec = {"status": "awaiting_human", "reason": workers.HELD_NO_MODEL_REASON,
           "timestamp": "2026-05-01T10:00:00"}
    rec.update(kw)
    return rec


@pytest.mark.parametrize("blocker", BLOCKERS)
def test_hold_requeue_keeps_blocked_record_unchanged(monkeypatch, blocker):
    extra = _apply(blocker)
    ns = _store(monkeypatch, {ID: _held(**extra)})
    before = copy.deepcopy(ns["load_processed"]())
    cycle = copy.deepcopy(before)
    assert workers.requeue_stale_holds(cycle, True, {}) == []
    assert ns["load_processed"]() == before and cycle == before


def test_hold_requeue_ignores_other_issues_receipt_and_still_requeues(monkeypatch):
    _receipt(OTHER)
    ns = _store(monkeypatch, {ID: _held(), OTHER: _held()})
    cycle = copy.deepcopy(ns["load_processed"]())
    assert workers.requeue_stale_holds(cycle, True, {}) == [ID]
    saved = ns["load_processed"]()
    assert saved[ID]["status"] == "failed" and saved[OTHER]["status"] == "awaiting_human"
