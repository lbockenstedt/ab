"""Clearing local history: claim outside the history callback, and refuse any change in the gap.

Lock order matches workers.sync_github_issue_state: claim lock, then receipt lock, then the
processed lock. The clear never claims or releases inside an update_processed callback.
"""
import threading
from types import SimpleNamespace as N

import pytest

import main  # noqa: F401 -- preserve production import order (circular with llm_client)
import app_state as app
import config_store as storage
import fix_engine
import routes
from test_issue_admission import history  # noqa: F401 -- real store fixture

EVIDENCE = {"branch": "ai-fix/1", "commit": "a" * 40, "commit_type": "Published branch (PR unconfirmed)",
            "run": "earlier-run", "phase": "pushed", "recorded_at": "2026-12-22T10:00:00"}
WAIT = 5  # seconds: a bound that turns a deadlock into a failed assertion instead of a hang


def rows():
    """The committed history as plain data."""
    return storage.load_processed()


def assert_no_claims():
    """No claim may leak: every pre-transfer or completed outcome must leave the claim set empty."""
    assert fix_engine._inflight_issues == set()


def count_releases(monkeypatch):
    """Count how many times the clear releases claims: each owned claim must be released exactly once."""
    real_release = routes._release_issues
    calls = []

    def release(issue_ids):
        """Record the release, then do it for real."""
        calls.append(list(issue_ids))
        return real_release(issue_ids)

    monkeypatch.setattr(routes, "_release_issues", release)
    return calls


class InlineThread:
    """Run the background target synchronously so the close path finishes inside the test."""

    def __init__(self, target, daemon=False):
        """Keep the target; the thread runs when started."""
        self._target = target

    def start(self):
        """Run the target to completion now."""
        self._target()


def test_clear_and_sync_finish_without_lock_inversion(history, monkeypatch):
    """Sync holds the claim lock and writes the store while a clear waits for its claim: both finish."""
    storage.save_processed({"o/r:1": {"status": "failed"}})
    clear_at_claim, sync_written = threading.Event(), threading.Event()
    real_claim = routes._claim_issues

    def claim_and_signal(issue_ids):
        """Announce the clear is about to claim, then take the real claim (which waits for the sync)."""
        clear_at_claim.set()
        return real_claim(issue_ids)

    monkeypatch.setattr(routes, "_claim_issues", claim_and_signal)
    result = {}
    clear = threading.Thread(target=lambda: result.update(response=routes._clear_issue_history(False)))

    fix_engine._inflight_lock.acquire()  # sync holds the claim lock first, as workers.py does
    try:
        clear.start()
        assert clear_at_claim.wait(WAIT)
        # The sync's processed-store write must not wait on the blocked clear (old order: deadlock).
        write = threading.Thread(target=lambda: (app.update_processed(
            lambda current: current["o/r:1"].update(github_checked_at="2026-12-22T10:00:00")),
            sync_written.set()))
        write.start()
        write.join(WAIT)
        assert not write.is_alive() and sync_written.is_set()
    finally:
        fix_engine._inflight_lock.release()
    clear.join(WAIT)
    assert not clear.is_alive()
    assert result["response"]["status"] == "success"
    assert rows() == {}
    assert_no_claims()


def test_row_added_between_snapshot_and_claim_is_refused_with_no_partial_change(history, monkeypatch):
    """A row added in the gap after the snapshot aborts the whole clear: nothing removed, claims released."""
    storage.save_processed({"o/r:1": {"status": "failed"}})
    real_claim = routes._claim_issues

    def claim_then_add(issue_ids):
        """Take the real claim, then let another operation add a row before the clear."""
        acquired = real_claim(issue_ids)
        app.update_processed(lambda current: current.update({"o/r:9": {"status": "failed"}}))
        return acquired

    monkeypatch.setattr(routes, "_claim_issues", claim_then_add)
    response = routes._clear_issue_history(False)
    assert response.status_code == 409 and b"History changed" in response.body
    assert set(rows()) == {"o/r:1", "o/r:9"}
    assert_no_claims()


def test_evidence_added_during_the_gap_is_refused_with_no_partial_change(history, monkeypatch):
    """Publication evidence written after the snapshot refuses the clear before any row is removed."""
    storage.save_processed({"o/r:1": {"status": "failed"}, "o/r:2": {"status": "failed"}})
    real_claim = routes._claim_issues

    def claim_then_evidence(issue_ids):
        """Take the real claim, then record evidence on one row."""
        acquired = real_claim(issue_ids)
        app.update_processed(lambda current: current["o/r:2"].update(publication_evidence=dict(EVIDENCE)))
        return acquired

    monkeypatch.setattr(routes, "_claim_issues", claim_then_evidence)
    response = routes._clear_issue_history(True)
    assert response.status_code == 409 and b"unreconciled publication evidence" in response.body
    assert set(rows()) == {"o/r:1", "o/r:2"} and rows()["o/r:2"]["publication_evidence"] == EVIDENCE
    assert_no_claims()


def test_evidence_present_before_the_clear_refuses_before_any_claim(history, monkeypatch):
    """Evidence already committed refuses the clear before a claim is even attempted."""
    storage.save_processed({"o/r:1": {"status": "awaiting_human", "publication_evidence": dict(EVIDENCE)}})
    claims = []
    monkeypatch.setattr(routes, "_claim_issues", lambda ids: claims.append(ids) or (True, []))
    response = routes._clear_issue_history(False)
    assert response.status_code == 409 and claims == []
    assert set(rows()) == {"o/r:1"}


def test_busy_claim_refuses_and_leaves_the_other_owners_claim_alone(history, monkeypatch):
    """A claim held by another operation refuses the clear and is never released by it."""
    storage.save_processed({"o/r:1": {"status": "failed"}})
    key = fix_engine._issue_claim_key("o/r:1")
    assert fix_engine._claim_issue("o/r:1")
    try:
        response = routes._clear_issue_history(False)
        assert response.status_code == 409 and b"still being processed" in response.body
        assert set(rows()) == {"o/r:1"}
        assert fix_engine._inflight_issues == {key}
    finally:
        fix_engine._release_issue("o/r:1")
    assert_no_claims()


def test_store_failure_during_the_clear_is_reported_and_releases_claims(history, monkeypatch):
    """A failed write during the clear fails closed: the store is unchanged and every claim is released."""
    storage.save_processed({"o/r:1": {"status": "failed"}})
    before = history.read_bytes()
    releases = count_releases(monkeypatch)

    def broken_write(path, data, **kwargs):
        """Simulate a disk failure on the processed history."""
        raise OSError("history disk full")

    monkeypatch.setattr(storage, "_atomic_write_json", broken_write)
    response = routes._clear_issue_history(False)
    assert response.status_code == 500 and b"History persistence failed" in response.body
    assert history.read_bytes() == before
    assert releases == [["o/r:1"]]
    assert_no_claims()


def test_unreadable_store_fails_closed_before_any_claim(history, monkeypatch):
    """An unreadable store is a history failure, never an empty history that clears nothing."""
    history.write_text("{")
    claims = []
    monkeypatch.setattr(routes, "_claim_issues", lambda ids: claims.append(ids) or (True, []))
    response = routes._clear_issue_history(True)
    assert response.status_code == 500 and claims == []
    assert history.read_text() == "{"


def test_successful_local_clear_releases_its_claims_exactly_once(history, monkeypatch):
    """A clear without GitHub closes releases its claims once, in its own finally."""
    storage.save_processed({"o/r:1": {"status": "failed"}, "o/r:2": {"status": "failed"}})
    releases = count_releases(monkeypatch)
    response = routes._clear_issue_history(False)
    assert response["status"] == "success" and rows() == {}
    assert releases == [["o/r:1", "o/r:2"]]
    assert_no_claims()


def test_successful_close_transfers_claims_then_releases_them_exactly_once(history, monkeypatch):
    """With GitHub closes, the claims move to the close job and are released once when it finishes."""
    storage.save_processed({"o/r:1": {"status": "failed"}, "o/r:2": {"status": "failed"}})
    closed = []
    monkeypatch.setattr(routes, "_close_issue_on_github", lambda issue_id: closed.append(issue_id) or (True, "ok"))
    monkeypatch.setattr(routes, "threading", N(Thread=InlineThread))
    releases = count_releases(monkeypatch)
    response = routes._clear_issue_history(True)
    assert response["status"] == "success" and rows() == {}
    assert closed == ["o/r:1", "o/r:2"]
    assert releases == [["o/r:1", "o/r:2"]]
    assert_no_claims()


def test_thread_start_failure_releases_claims_once_and_says_history_was_cleared(history, monkeypatch):
    """If the close job cannot start, the claims are released once and the answer says the clear happened."""
    storage.save_processed({"o/r:1": {"status": "failed"}})

    def cannot_start(target, daemon=False):
        """Simulate the thread system refusing to start a worker."""
        raise RuntimeError("no threads left")

    monkeypatch.setattr(routes, "threading", N(Thread=cannot_start))
    releases = count_releases(monkeypatch)
    response = routes._clear_issue_history(True)
    assert response.status_code == 500 and b"History cleared" in response.body
    assert rows() == {}
    assert releases == [["o/r:1"]]
    assert_no_claims()


def test_empty_history_clear_succeeds_without_claims(history, monkeypatch):
    """Nothing to clear: no claim is taken and the answer is still a success."""
    storage.save_processed({})
    releases = count_releases(monkeypatch)
    response = routes._clear_issue_history(False)
    assert response["status"] == "success"
    assert releases == [[]]
    assert_no_claims()
