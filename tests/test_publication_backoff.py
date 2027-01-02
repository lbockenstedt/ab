"""Unit tests for the publication backoff and hard stop added by the #1003 fix.

A publisher that keeps failing must back off exponentially — 120, 240, 480,
then 960 seconds between attempts — and must hard-stop after 5 consecutive
failures by dropping ``publication_retry_at`` and setting an operator message,
so a broken GitHub connection cannot spin forever. A later success clears the
failure counter entirely. Tracked as review follow-up #1151 (source #1003).
"""

import hashlib
import secrets
from types import SimpleNamespace

import pytest

import submission_publish
import submission_store
from submission_store import SubmissionStore

HARD_STOP_MESSAGE = (
    "Publication quarantined after 5 consecutive failures; "
    "verify GitHub connectivity and repository access before retrying"
)


@pytest.fixture
def submission(tmp_path):
    """Create a key and one publish-enabled quarantined submission."""
    store = SubmissionStore(str(tmp_path / "submissions.json"))
    token = "absub_" + secrets.token_urlsafe(32)
    store.create_key("Test", ["example/repo"], hashlib.sha256(token.encode()).hexdigest(), "admin")
    submission_id, _, _ = store.submit(token, "example/repo", "Fix", "Explain the change",
                                       "patch", "one", "a" * 40)
    store.set_publication_enabled(True, "admin")
    return store, submission_id


def test_five_consecutive_failures_back_off_exponentially_then_hard_stop(submission, monkeypatch):
    """A fake that raises 5 times: each failure doubles the wait, the 5th
    removes publication_retry_at and sets the hard-stop message."""
    store, submission_id = submission
    clock = {"now": 1_000_000}
    monkeypatch.setattr(submission_store, "time", SimpleNamespace(time=lambda: clock["now"]))
    raises = {"count": 0}

    def always_fails(_store, _claim):
        """Simulate a dead GitHub connection: every attempt raises."""
        raises["count"] += 1
        raise submission_publish.PublicationError(
            "GitHub publication could not be confirmed: OSError", "quarantined")

    monkeypatch.setattr(submission_publish, "publish", always_fails)
    backoffs = [120, 240, 480, 960]
    for attempt, delay in enumerate(backoffs, start=1):
        assert submission_publish.process_one(store)
        record = store.admin_get(submission_id)
        assert record["status"] == "quarantined"
        assert record["publication_failures"] == attempt
        assert record["publication_retry_at"] == clock["now"] + delay
        assert record["publication_message"] == (
            "Publication attempt %d of 5 failed: GitHub publication could not be confirmed: OSError"
            % attempt)
        clock["now"] += delay  # wait out the backoff so the next claim is allowed

    assert submission_publish.process_one(store)  # 5th failure: hard stop
    assert raises["count"] == 5
    record = store.admin_get(submission_id)
    assert record["publication_failures"] == 5
    assert "publication_retry_at" not in record
    assert record["publication_message"] == HARD_STOP_MESSAGE


def test_quarantine_counter_is_capped_at_the_hard_stop_threshold(submission):
    """Follow-up #1150 (source #1003): the failure counter is capped at 5, so
    quarantining a record again after the hard stop cannot grow
    ``publication_failures`` without bound; the hard-stop message stands."""
    store, submission_id = submission
    now = 1_000_000
    for delay in (120, 240, 480, 960):
        claim = store.claim_publication(now=now)
        assert claim
        assert store.finish_publication(submission_id, claim["publication_attempt"],
                                        "quarantined", message="boom", now=now)
        now += delay  # wait out the backoff so the next claim is allowed
    claim = store.claim_publication(now=now)  # 5th failure: hard stop
    assert claim
    assert store.finish_publication(submission_id, claim["publication_attempt"],
                                    "quarantined", message="boom", now=now)
    record = store.admin_get(submission_id)
    assert record["publication_failures"] == 5
    assert "publication_retry_at" not in record

    # A further quarantine (the hard stop dropped the retry gate) must not
    # push the counter past the cap.
    claim = store.claim_publication(now=now)
    assert claim
    assert store.finish_publication(submission_id, claim["publication_attempt"],
                                    "quarantined", message="boom", now=now)
    record = store.admin_get(submission_id)
    assert record["publication_failures"] == 5
    assert record["publication_message"] == HARD_STOP_MESSAGE


def test_success_resets_failures_and_clears_the_retry_gate(submission):
    """A published result clears publication_failures and publication_retry_at
    so stale failure state never leaks into the record's future."""
    store, submission_id = submission
    now = 1_000_000
    for delay in (120, 240):
        claim = store.claim_publication(now=now)
        assert claim
        assert store.finish_publication(submission_id, claim["publication_attempt"],
                                        "quarantined", message="boom", now=now)
        assert store.admin_get(submission_id)["publication_retry_at"] == now + delay
        now += delay
    claim = store.claim_publication(now=now)
    assert claim
    assert store.finish_publication(submission_id, claim["publication_attempt"], "published",
                                    pr_url="https://github.com/example/repo/pull/1", now=now)
    record = store.admin_get(submission_id)
    assert record["status"] == "published"
    assert "publication_failures" not in record
    assert "publication_retry_at" not in record


def test_reject_clears_the_failure_counter(submission):
    """Follow-up #1075 (source #1003): rejecting a quarantined patch must drop the
    accumulated ``publication_failures`` counter, so a rejected record never carries
    stale failure state into a later audit or retry."""
    store, submission_id = submission
    now = 1_000_000
    for delay in (120, 240):
        claim = store.claim_publication(now=now)
        assert claim
        assert store.finish_publication(submission_id, claim["publication_attempt"],
                                        "quarantined", message="boom", now=now)
        now += delay
    record = store.admin_get(submission_id)
    assert record["status"] == "quarantined"
    assert record["publication_failures"] == 2

    assert store.reject(submission_id, "admin") == "rejected"
    record = store.admin_get(submission_id)
    assert record["status"] == "rejected"
    assert "publication_failures" not in record
