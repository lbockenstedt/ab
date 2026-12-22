"""Private preliminary-review queue and execution safety tests."""

import hashlib
import importlib
import json
import secrets
import time

import pytest

import main
import submission_review
import submission_routes
import submission_store
from submission_store import SubmissionStore

fix_engine = importlib.import_module("fix_engine")
llm_client = importlib.import_module("llm_client")

BASE = "a" * 40
PATCH = """diff --git a/example.py b/example.py
new file mode 100644
--- /dev/null
+++ b/example.py
@@ -0,0 +1 @@
+raise RuntimeError("must not execute")
"""


@pytest.fixture
def queued(tmp_path, monkeypatch):
    """Create an enabled, authorized quarantined submission."""
    store = SubmissionStore(str(tmp_path / "submissions.json"))
    token = "absub_" + secrets.token_urlsafe(32)
    key_id = store.create_key("Alice", ["example/lm"], hashlib.sha256(token.encode()).hexdigest(), "admin")
    submission_id, _, _ = store.submit(token, "example/lm", "Test", "Intent", PATCH, "one", BASE)
    store.set_review_enabled(True, "admin")
    monkeypatch.setattr(submission_routes, "_managed_repo", lambda repo: repo)
    monkeypatch.setattr(submission_routes, "_dev_head", lambda repo: BASE)
    monkeypatch.setattr(main, "load_config", dict)
    monkeypatch.setattr(fix_engine, "_lm_review_filters", lambda config: [
        {"lm_task": "review", "label": "First"}, {"lm_task": "review_deep", "label": "Second"}
    ])
    return store, token, key_id, submission_id


def test_private_preliminary_review_never_executes_patch(queued, monkeypatch):
    """Both local roles review the exact patch; approval never publishes it."""
    store, token, _, submission_id = queued
    calls = []

    def complete(task, prompt, system, config, **kwargs):
        """Record routing without contacting a model."""
        calls.append((task, prompt, config, kwargs))
        return json.dumps({"verdict": "Approve", "confidence": 0.95, "critique": "Looks good"})

    monkeypatch.setattr(llm_client, "lm_complete", complete)
    assert submission_review.process_one(store)
    result = store.admin_get(submission_id)
    assert result["status"] == "quarantined" and result["review_status"] == "complete"
    assert len(result["preliminary_reviews"]) == 2
    assert [call[0] for call in calls] == ["review", "review_deep"]
    assert all(PATCH in call[1] and call[2]["lm_pool_only"] and call[3]["defer_local"]
               and call[3]["response_format"] == "json" for call in calls)
    assert store.status(token, submission_id)["review_status"] == "complete"


def test_disabled_and_stale_dev_never_dispatch_review(queued, monkeypatch):
    """The off switch and changed dev head hold work before model dispatch."""
    store, token, _, submission_id = queued
    monkeypatch.setattr(llm_client, "lm_complete", lambda *a, **k: pytest.fail("unexpected model dispatch"))
    store.set_review_enabled(False, "admin")
    assert not submission_review.process_one(store)
    store.set_review_enabled(True, "admin")
    monkeypatch.setattr(submission_routes, "_dev_head", lambda repo: "b" * 40)
    assert submission_review.process_one(store)
    assert store.admin_get(submission_id)["review_status"] == "failed"
    assert store.status(token, submission_id)["review_message"] == "The dev branch moved; submit a fresh patch"


def test_review_deferral_retries_but_unknown_dispatch_does_not(queued, monkeypatch):
    """Capacity waits are retryable, but ambiguous dispatches must not replay."""
    store, _, _, submission_id = queued
    monkeypatch.setattr(llm_client, "lm_complete",
                        lambda *a, **k: (_ for _ in ()).throw(llm_client.LmPoolDeferred("busy")))
    assert submission_review.process_one(store)
    assert store.admin_get(submission_id)["review_status"] == "pending"
    assert store.claim_review(now=int(time.time()) + 10) is None
    claim = store.claim_review(now=int(time.time()) + 121)
    assert claim
    assert store.finish_review(submission_id, claim["review_attempt"], "pending", now=0)
    monkeypatch.setattr(llm_client, "lm_complete",
                        lambda *a, **k: (_ for _ in ()).throw(llm_client.LmPoolDispatchUnknown("unknown")))
    assert submission_review.process_one(store)
    assert store.admin_get(submission_id)["review_status"] == "unknown"
    assert store.claim_review(now=int(time.time()) + 1000) is None


def test_completed_seat_is_not_replayed_when_next_seat_waits(queued, monkeypatch):
    """Persist completed local votes before deferring the next seat."""
    store, _, _, submission_id = queued
    clock = [1000]
    monkeypatch.setattr(submission_store.time, "time", lambda: clock[0])
    calls = []

    def complete(task, *args, **kwargs):
        """Defer only the first attempt at the second seat."""
        calls.append(task)
        if task == "review_deep" and calls.count(task) == 1:
            raise llm_client.LmPoolDeferred("busy")
        return json.dumps({"verdict": "Approve", "confidence": 0.95, "critique": "ok"})

    monkeypatch.setattr(llm_client, "lm_complete", complete)
    assert submission_review.process_one(store)
    assert store.admin_get(submission_id)["review_status"] == "pending"
    clock[0] += 121
    assert submission_review.process_one(store)
    assert calls == ["review", "review_deep", "review_deep"]
    assert store.admin_get(submission_id)["review_status"] == "complete"


def test_invalid_reviewer_verdict_does_not_complete(queued, monkeypatch):
    """Malformed or contradictory model output cannot become a completed review."""
    store, _, _, submission_id = queued
    monkeypatch.setattr(llm_client, "lm_complete", lambda *a, **k: json.dumps({
        "verdict": "Approve", "confidence": 0.2, "critique": "unsafe"
    }))
    assert submission_review.process_one(store)
    assert store.admin_get(submission_id)["review_status"] == "failed"


def test_rejection_fences_inflight_review(queued, monkeypatch):
    """A rejected patch cannot receive a stale review result."""
    store, _, _, submission_id = queued

    def complete(*args, **kwargs):
        """Reject while the first local review is in flight."""
        store.reject(submission_id, "admin")
        return json.dumps({"verdict": "Approve", "confidence": 0.95, "critique": "ok"})

    monkeypatch.setattr(llm_client, "lm_complete", complete)
    assert submission_review.process_one(store)
    result = store.admin_get(submission_id)
    assert result["status"] == "rejected" and result["review_status"] == "cancelled"
    assert "preliminary_reviews" not in result


def test_interrupted_and_stale_attempts_are_held(queued):
    """Restart holds uncertain work and fences its old result."""
    store, _, _, submission_id = queued
    claim = store.claim_review()
    store.interrupt_reviews()
    assert store.admin_get(submission_id)["review_status"] == "unknown"
    assert not store.finish_review(submission_id, claim["review_attempt"], "complete", reviews=[])


def test_invalid_or_binary_patch_never_reaches_a_model():
    """Only parseable, text-only Git patches are eligible for preliminary review."""
    with pytest.raises(submission_review.ReviewUnavailable):
        submission_review._validate_patch("not a patch")
    with pytest.raises(submission_review.ReviewUnavailable):
        submission_review._validate_patch("GIT binary patch\n")
