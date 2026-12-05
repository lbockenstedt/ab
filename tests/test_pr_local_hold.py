"""Behaviour and persistence order of the PR local-hold helper (pr_local_hold.py).

The helper reads ``app_state.state`` and calls ``app_state.save_pr_reviews``
at call time, so these tests monkeypatch both on the real ``app_state``
module. Each save is recorded as a deep copy, so a test can check what was on
disk at the moment of the save, not what the code holds afterwards.
"""
import copy

import pytest
from fastapi.testclient import TestClient

import main  # noqa: F401  (imported first to break the main <-> llm_client cycle, as sibling tests do)
import app_state
import auth
import fix_engine
import pr_local_hold as h

REPO, NUM = "o/r", 7
KEY = "o/r#7"


class Saves:
    """Fake save_pr_reviews: records a deep copy per successful save, raises when told to."""

    def __init__(self):
        self.calls = []
        self.fail = False

    def __call__(self, pr_reviews):
        """Record what would reach disk, or fail like a lost write."""
        if self.fail:
            raise OSError("disk full")
        self.calls.append(copy.deepcopy(pr_reviews))


@pytest.fixture
def store(monkeypatch):
    """Patch app_state with one PR record at head A and return (state, saves)."""
    st = {"pr_reviews": {KEY: {"head": "A", "approved": False}}}
    saves = Saves()
    monkeypatch.setattr(app_state, "state", st)
    monkeypatch.setattr(app_state, "save_pr_reviews", saves)
    return st, saves


def rec(st):
    """Return the live in-memory PR record."""
    return st["pr_reviews"][KEY]


def test_begin_refuses_a_missing_record(store):
    """A PR with no review record cannot start a fix, and nothing is saved."""
    st, saves = store
    st["pr_reviews"].clear()
    with pytest.raises(app_state.ReviewPersistenceError):
        h.begin_pr_fix(REPO, NUM, "B")
    assert saves.calls == []


@pytest.mark.parametrize("marker_key", ["local_hold", "local_in_flight"])
def test_begin_refuses_while_a_hold_or_fix_is_pending(store, marker_key):
    """A pending hold or in-flight fix blocks a second fix, and nothing is saved."""
    st, saves = store
    rec(st)[marker_key] = {"id": "x", "head": "A", "at": "t"}
    with pytest.raises(app_state.ReviewPersistenceError):
        h.begin_pr_fix(REPO, NUM, "B")
    assert saves.calls == []


def test_begin_persists_the_marker_before_returning_its_id(store):
    """The id is returned only after the marker is on disk, so both match."""
    st, saves = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    assert saves.calls[-1][KEY]["local_in_flight"]["id"] == marker_id


def test_begin_save_failure_keeps_marker_in_memory_and_returns_no_id(store):
    """A failed save raises with the original error chained, and still blocks a second begin."""
    st, saves = store
    saves.fail = True
    with pytest.raises(app_state.ReviewPersistenceError) as exc:
        h.begin_pr_fix(REPO, NUM, "B")
    assert isinstance(exc.value.__cause__, OSError)
    assert rec(st)["local_in_flight"]["head"] == "B"
    with pytest.raises(app_state.ReviewPersistenceError):
        h.begin_pr_fix(REPO, NUM, "B")


def test_begin_uses_the_explicit_head_not_the_stored_record(store):
    """The marker and deferred status carry the fetched head B, not the stored head A."""
    st, _ = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    assert rec(st)["local_in_flight"] == {"id": marker_id, "head": "B",
                                          "at": rec(st)["local_in_flight"]["at"]}
    h.finish_pr_fix(REPO, NUM, marker_id, status="awaiting_local")
    assert rec(st)["auto_remediate_local_head"] == "B"
    assert rec(st)["auto_remediate_status"] == "awaiting_local"


def test_begin_stores_empty_head_when_none_is_given(store):
    """A missing fetched head is stored as an empty string."""
    st, _ = store
    h.begin_pr_fix(REPO, NUM, None)
    assert rec(st)["local_in_flight"]["head"] == ""


def test_known_success_clears_the_marker_and_persists(store):
    """finish with status None removes the in-flight marker and saves the cleared state."""
    st, saves = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    h.finish_pr_fix(REPO, NUM, marker_id)
    assert "local_in_flight" not in rec(st)
    assert "local_hold" not in rec(st)
    assert "local_in_flight" not in saves.calls[-1][KEY]


def test_retry_replaces_old_capacity_wait_with_marker(store):
    """A completed retry must not leave the previous wait blocking the PR."""
    st, saves = store
    rec(st).update(auto_remediate_status="awaiting_local", auto_remediate_local_head="A")
    marker_id = h.begin_pr_fix(REPO, NUM, "A")
    assert saves.calls[-1][KEY]["auto_remediate_status"] is None
    assert saves.calls[-1][KEY]["local_in_flight"]["id"] == marker_id
    h.finish_pr_fix(REPO, NUM, marker_id)
    assert rec(st)["auto_remediate_status"] is None


def test_unknown_outcome_sets_a_hold_from_the_marker(store):
    """dispatch_outcome_unknown moves the marker into local_hold and clears in-flight."""
    st, _ = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    h.finish_pr_fix(REPO, NUM, marker_id, status="dispatch_outcome_unknown")
    hold = rec(st)["local_hold"]
    assert (hold["id"], hold["head"], hold["status"]) == (marker_id, "B", "dispatch_outcome_unknown")
    assert "local_in_flight" not in rec(st)


def test_unknown_outcome_survives_a_failed_save(store):
    """If the outcome save fails, the hold stays in memory and the marker is restored."""
    st, saves = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    saves.fail = True
    with pytest.raises(app_state.ReviewPersistenceError):
        h.finish_pr_fix(REPO, NUM, marker_id, status="dispatch_outcome_unknown")
    assert rec(st)["local_hold"]["id"] == marker_id
    assert rec(st)["local_in_flight"]["id"] == marker_id
    assert h.snapshot_pr_hold(REPO, NUM)["status"] == "dispatch_outcome_unknown"


def test_finish_with_a_wrong_id_changes_nothing(store):
    """A stale or foreign marker id cannot finish someone else's fix."""
    st, saves = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    before = copy.deepcopy(rec(st))
    saves.calls.clear()
    with pytest.raises(app_state.ReviewPersistenceError):
        h.finish_pr_fix(REPO, NUM, "not-the-token", status="local_unavailable")
    assert rec(st) == before
    assert saves.calls == []
    assert rec(st)["local_in_flight"]["id"] == marker_id


def test_finish_rejects_an_unknown_status_without_saving(store):
    """An unknown status is a plain ValueError and nothing is saved."""
    st, saves = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    saves.calls.clear()
    with pytest.raises(ValueError):
        h.finish_pr_fix(REPO, NUM, marker_id, status="made_up")
    assert saves.calls == []
    assert rec(st)["local_in_flight"]["id"] == marker_id


def test_acknowledge_clears_the_hold_and_persists(store):
    """Acknowledging the hold's own id clears both fields and saves the clean record."""
    st, saves = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    h.finish_pr_fix(REPO, NUM, marker_id, status="local_unavailable")
    h.acknowledge_pr_hold(REPO, NUM, marker_id)
    assert "local_hold" not in rec(st)
    assert "local_in_flight" not in rec(st)
    assert "local_hold" not in saves.calls[-1][KEY]


def test_acknowledge_with_a_wrong_id_changes_nothing(store):
    """A wrong id is refused and leaves the hold in place."""
    st, saves = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    h.finish_pr_fix(REPO, NUM, marker_id, status="dispatch_outcome_unknown")
    saves.calls.clear()
    with pytest.raises(app_state.ReviewPersistenceError):
        h.acknowledge_pr_hold(REPO, NUM, "wrong")
    assert rec(st)["local_hold"]["id"] == marker_id
    assert saves.calls == []


def test_acknowledge_refuses_conflicting_markers(store):
    """A stale acknowledgement must never clear a newer in-flight fix."""
    st, _ = store
    rec(st)["local_hold"] = {"id": "old"}
    rec(st)["local_in_flight"] = {"id": "new"}
    with pytest.raises(app_state.ReviewPersistenceError):
        h.acknowledge_pr_hold(REPO, NUM, "old")
    assert rec(st)["local_in_flight"]["id"] == "new"


def test_acknowledge_save_failure_restores_the_hold(store):
    """If the ack save fails, both hold and in-flight markers are restored and the error is raised."""
    st, saves = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    h.finish_pr_fix(REPO, NUM, marker_id, status="dispatch_outcome_unknown")
    hold = copy.deepcopy(rec(st)["local_hold"])
    saves.fail = True
    with pytest.raises(app_state.ReviewPersistenceError) as exc:
        h.acknowledge_pr_hold(REPO, NUM, marker_id)
    assert isinstance(exc.value.__cause__, OSError)
    assert rec(st)["local_hold"] == hold
    assert "local_in_flight" not in rec(st)


def test_snapshot_returns_a_copy_of_the_hold(store):
    """Mutating a snapshot of the hold cannot change the stored hold."""
    st, _ = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    h.finish_pr_fix(REPO, NUM, marker_id, status="local_unavailable")
    snap = h.snapshot_pr_hold(REPO, NUM)
    snap["status"] = "tampered"
    snap["id"] = "tampered"
    assert rec(st)["local_hold"]["status"] == "local_unavailable"
    assert rec(st)["local_hold"]["id"] == marker_id


def test_snapshot_of_an_in_flight_fix_is_a_copy_marked_unknown(store):
    """An in-flight fix reads back as unknown, and that copy cannot change the stored marker."""
    st, _ = store
    marker_id = h.begin_pr_fix(REPO, NUM, "B")
    snap = h.snapshot_pr_hold(REPO, NUM)
    assert snap["status"] == "dispatch_outcome_unknown"
    assert snap["id"] == marker_id
    snap["head"] = "tampered"
    assert rec(st)["local_in_flight"] == {"id": marker_id, "head": "B",
                                          "at": rec(st)["local_in_flight"]["at"]}


def test_snapshot_is_none_when_nothing_is_pending(store):
    """No record, or no hold and no in-flight fix, gives None."""
    st, _ = store
    assert h.snapshot_pr_hold(REPO, NUM) is None
    st["pr_reviews"].clear()
    assert h.snapshot_pr_hold(REPO, NUM) is None


@pytest.mark.parametrize("finish", [False, True])
def test_review_rebuild_and_trimming_keep_unresolved_marker(store, monkeypatch, finish):
    """A rescan or a saturated review list must not allow replay after restart."""
    st, saves = store
    marker_id = h.begin_pr_fix(REPO, NUM, "A")
    if finish:
        h.finish_pr_fix(REPO, NUM, marker_id, "dispatch_outcome_unknown")
    app_state.record_pr_review(REPO, NUM, "title", "url", [], "B")
    monkeypatch.setattr(app_state, "_PR_REVIEWS_MAX", 1)
    app_state.record_pr_review("o/other", 8, "title", "url", [], "C")
    assert h.snapshot_pr_hold(REPO, NUM)["id"] == marker_id
    assert KEY in saves.calls[-1]


def test_acknowledgement_api_requires_attestation_and_exact_uncontended_marker(store, monkeypatch):
    """Only an authenticated, explicit acknowledgement may clear the right hold."""
    st, _ = store
    monkeypatch.setattr(auth, "any_users", lambda: True)
    monkeypatch.setattr(auth, "verify_session", lambda token: "admin")
    marker_id = h.begin_pr_fix(REPO, NUM, "A")
    h.finish_pr_fix(REPO, NUM, marker_id, "dispatch_outcome_unknown")
    client = TestClient(main.app)
    url = "/api/pr-review/acknowledge-local-hold"
    payload = {"repo": REPO, "number": NUM, "marker_id": marker_id}
    assert client.post(url, json=payload).status_code == 400
    assert client.post(url, json={**payload, "request_stopped": True, "marker_id": "old"}).status_code == 409
    claim = f"pr-fix:{REPO}#{NUM}"
    assert fix_engine._claim_issue(claim)
    try:
        assert client.post(url, json={**payload, "request_stopped": True}).status_code == 409
        assert rec(st)["local_hold"]["id"] == marker_id
    finally:
        fix_engine._release_issue(claim)
    assert client.post(url, json={**payload, "request_stopped": True}).status_code == 200
    assert h.snapshot_pr_hold(REPO, NUM) is None


def test_acknowledgement_api_preserves_hold_on_save_failure(store, monkeypatch):
    """A failed disk write must not report success or drop the hold in memory."""
    st, saves = store
    monkeypatch.setattr(auth, "any_users", lambda: True)
    monkeypatch.setattr(auth, "verify_session", lambda token: "admin")
    marker_id = h.begin_pr_fix(REPO, NUM, "A")
    h.finish_pr_fix(REPO, NUM, marker_id, "dispatch_outcome_unknown")
    saves.fail = True
    response = TestClient(main.app).post("/api/pr-review/acknowledge-local-hold", json={
        "repo": REPO, "number": NUM, "marker_id": marker_id, "request_stopped": True})
    assert response.status_code == 409
    assert rec(st)["local_hold"]["id"] == marker_id


PROTECTED_FIELDS = ("auto_remediate_status", "panel_status", "panel2_status")
PROTECTED_STATUSES = ("awaiting_local", "dispatch_outcome_unknown", "local_unavailable")


@pytest.mark.parametrize("field", PROTECTED_FIELDS)
@pytest.mark.parametrize("status", PROTECTED_STATUSES)
def test_trim_keeps_unresolved_status_record_at_tiny_cap(store, monkeypatch, field, status):
    """At a tiny cap the oldest record with an unresolved status survives; an ordinary one is evicted."""
    st, saves = store
    rec(st)[field] = status
    monkeypatch.setattr(app_state, "_PR_REVIEWS_MAX", 2)
    app_state.record_pr_review("o/a", 1, "t", "u", [], "A")
    app_state.record_pr_review("o/b", 2, "t", "u", [], "A")
    saved = saves.calls[-1]
    assert KEY in saved
    assert saved[KEY][field] == status
    assert "o/a#1" not in saved
    assert set(saved) == {KEY, "o/b#2"}
    assert len(st["pr_reviews"]) == 2


def test_trim_evicts_ordinary_oldest_record_at_tiny_cap(store, monkeypatch):
    """Control: with no unresolved status, the oldest record is evicted as before."""
    st, saves = store
    monkeypatch.setattr(app_state, "_PR_REVIEWS_MAX", 2)
    app_state.record_pr_review("o/a", 1, "t", "u", [], "A")
    app_state.record_pr_review("o/b", 2, "t", "u", [], "A")
    saved = saves.calls[-1]
    assert KEY not in saved
    assert set(saved) == {"o/a#1", "o/b#2"}


def test_trim_keeps_all_protected_records_when_they_exceed_cap(store, monkeypatch, caplog):
    """Fail safe: protected records above the cap are all kept, and a warning is logged."""
    st, saves = store
    rec(st)["panel_status"] = "local_unavailable"
    st["pr_reviews"]["o/a#1"] = {"head": "A", "panel2_status": "awaiting_local"}
    monkeypatch.setattr(app_state, "_PR_REVIEWS_MAX", 1)
    app_state.record_pr_review("o/b", 2, "t", "u", [], "A")
    saved = saves.calls[-1]
    assert set(saved) == {KEY, "o/a#1"}
    assert saved[KEY]["panel_status"] == "local_unavailable"
    assert saved["o/a#1"]["panel2_status"] == "awaiting_local"
    assert "protected records" in caplog.text


def test_acknowledgement_api_requires_login(store, monkeypatch):
    """The hold cannot be cleared without the dashboard's authenticated session."""
    st, _ = store
    monkeypatch.setattr(auth, "any_users", lambda: True)
    monkeypatch.setattr(auth, "verify_session", lambda token: None)
    marker_id = h.begin_pr_fix(REPO, NUM, "A")
    h.finish_pr_fix(REPO, NUM, marker_id, "dispatch_outcome_unknown")
    response = TestClient(main.app).post("/api/pr-review/acknowledge-local-hold", json={
        "repo": REPO, "number": NUM, "marker_id": marker_id, "request_stopped": True})
    assert response.status_code == 401
    assert rec(st)["local_hold"]["id"] == marker_id
