"""Tracked fix inference is checked without trusting stale processing records."""
import json
import sys
import time
from types import SimpleNamespace

import pytest

import main  # noqa: F401 - initialise the application's existing import cycle
import local_requests


@pytest.fixture
def receipts(tmp_path, monkeypatch):
    """Keep the request journal and hub status fake entirely private to the test."""
    path = tmp_path / "requests.json"
    monkeypatch.setattr(local_requests, "PATH", str(path))
    client = SimpleNamespace(request_sync=lambda *args, **kwargs: {"request_state": "done"})
    monkeypatch.setitem(sys.modules, "workers",
                        SimpleNamespace(_get_hub_agent_client=lambda: client))
    return path, client


def _row(scope, number=1, age_s=0, **extra):
    """Construct a valid tracked request without an actual dispatch."""
    epoch = int(time.time()) - age_s
    return {"scope": scope, "task": "fix", "request_id": f"{epoch}-" + f"{number:032x}", **extra}


def _write(path, *rows):
    """Publish a valid journal snapshot."""
    path.write_text(json.dumps({f"{index:064x}": row for index, row in enumerate(rows)}))


def test_empty_completed_and_non_fix_receipts_do_not_hold_update(receipts):
    """Old results and unrelated PR panel activity are not running fixes."""
    path, _ = receipts
    _write(path, _row("a/b:1", result={"request_state": "done"}),
           _row("pr-review:a/b#1:panel1", 2))
    assert local_requests.unresolved_fix_status() == "clear"


@pytest.mark.parametrize("reply,expected", [
    ({"request_state": "running"}, "running"),
    ({"request_state": "unknown"}, "unknown"),
    ({}, "unknown"),
    (None, "unknown"),
])
def test_unresolved_fix_status_fails_closed(receipts, reply, expected):
    """Within the grace window, missing and unknown status never become idle."""
    path, client = receipts
    _write(path, _row("pr-fix:a/b#7"))
    client.request_sync = lambda *args, **kwargs: reply
    assert local_requests.unresolved_fix_status() == expected


def test_stale_unknown_receipt_is_filed_and_retired(receipts, monkeypatch):
    """A hub-unknown receipt past the grace window is filed and retired, not deferred."""
    path, client = receipts
    _write(path, _row("a/b:7", age_s=49 * 3600))
    client.request_sync = lambda *args, **kwargs: {"request_state": "unknown"}
    import log_scan
    filed = []
    monkeypatch.setattr(
        log_scan, "file_escalated_issue",
        lambda module, log_slice, analysis, verdict="escalate", config=None:
        filed.append((module, log_slice)) or (True, "filed"))
    assert local_requests.unresolved_fix_status() == "clear"
    assert json.loads(path.read_text()) == {}
    assert len(filed) == 1 and "a/b:7" in filed[0][1]


def test_stale_running_receipt_is_not_retired(receipts):
    """Age alone never retires: a running request keeps the fail-closed deferral."""
    path, client = receipts
    _write(path, _row("a/b:7", age_s=49 * 3600))
    client.request_sync = lambda *args, **kwargs: {"request_state": "running"}
    assert local_requests.unresolved_fix_status() == "running"
    assert len(json.loads(path.read_text())) == 1


def test_filing_outage_does_not_recreate_the_deadlock(receipts, monkeypatch):
    """A GitHub outage is logged, never allowed to block the update gate forever."""
    path, client = receipts
    _write(path, _row("a/b:7", age_s=49 * 3600))
    client.request_sync = lambda *args, **kwargs: {"request_state": "unknown"}
    import log_scan
    def boom(*args, **kwargs):
        """Simulate a filing outage."""
        raise RuntimeError("github down")
    monkeypatch.setattr(log_scan, "file_escalated_issue", boom)
    assert local_requests.unresolved_fix_status() == "clear"
    assert json.loads(path.read_text()) == {}


def test_status_exception_and_disconnected_hub_fail_closed(receipts, monkeypatch):
    """Transport failure and no client remain uncertain."""
    path, client = receipts
    _write(path, _row("a/b:7"))
    def broken(*args, **kwargs):
        """Simulate a status lookup failure."""
        raise TimeoutError("offline")
    client.request_sync = broken
    assert local_requests.unresolved_fix_status() == "unavailable"
    monkeypatch.setitem(sys.modules, "workers",
                        SimpleNamespace(_get_hub_agent_client=lambda: None))
    assert local_requests.unresolved_fix_status() == "unavailable"


def test_completed_receipts_are_cached_one_per_check(receipts):
    """Bound each check and converge without re-querying an already completed turn."""
    path, client = receipts
    _write(path, _row("a/b:1"), _row("pr-fix:a/b#2", 2))
    calls = []
    def done(*args, **kwargs):
        """Count status requests, never dispatch new inference."""
        calls.append(args[1]["operation"])
        return {"request_state": "done", "status": "SUCCESS"}
    client.request_sync = done
    assert local_requests.unresolved_fix_status() == "checking"
    assert local_requests.unresolved_fix_status() == "clear"
    assert local_requests.unresolved_fix_status() == "clear"
    assert calls == ["status", "status"]


def test_corrupt_journal_raises_instead_of_reporting_idle(receipts):
    """The updater must catch this and defer, not restart."""
    path, _ = receipts
    path.write_text("invalid json")
    with pytest.raises(local_requests.ProcessedStoreError):
        local_requests.unresolved_fix_status()


def test_wrapped_unknown_done_reply_never_clears_the_update(receipts):
    """The hub's "done" wrapper around dispatch_outcome_unknown is not proof a fix stopped."""
    path, client = receipts
    _write(path, _row("pr-fix:a/b#7"))
    client.request_sync = lambda *args, **kwargs: {
        "status": "ERROR", "code": "dispatch_outcome_unknown", "request_state": "done"}
    assert local_requests.unresolved_fix_status() == "unknown"
    assert local_requests.unresolved_fix_status() == "unknown"
    assert "result" not in next(iter(json.loads(path.read_text()).values()))


def test_legacy_cached_unknown_fix_result_still_defers_the_update(receipts):
    """An older build's cached unknown envelope reads as unresolved, so self-update waits."""
    path, client = receipts
    _write(path, _row("a/b:7", result={"status": "ERROR", "code": "dispatch_outcome_unknown",
                                       "request_state": "done"}))
    client.request_sync = lambda *args, **kwargs: {"request_state": "unknown"}
    assert local_requests.unresolved_fix_status() == "unknown"
    client.request_sync = lambda *args, **kwargs: {"status": "SUCCESS", "request_state": "done"}
    assert local_requests.unresolved_fix_status() == "clear"
