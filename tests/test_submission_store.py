"""Security and persistence tests for quarantined code submissions."""

import hashlib
import json
import os
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import submission_store
from submission_store import SubmissionStore

BASE = "a" * 40


@pytest.fixture
def store(tmp_path):
    """Use a private throwaway store."""
    return SubmissionStore(str(tmp_path / "submissions.json"))


def issue(store, name, repositories):
    """Generate a high-entropy test key before registering its verifier."""
    token = "absub_" + secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    return store.create_key(name, repositories, digest, "admin"), token


def test_key_is_one_time_and_scope_is_enforced(store):
    """The verifier is never returned, and a key cannot submit elsewhere."""
    key_id, token = issue(store, "Alice", ["Example/LM"])
    on_disk = Path(store.key_path).read_text(encoding="utf-8")
    assert token not in on_disk
    assert os.stat(store.key_path).st_mode & 0o777 == 0o600
    assert store.list_keys()[0]["id"] == key_id
    assert "digest" not in store.list_keys()[0]
    with pytest.raises(PermissionError):
        store.submit(token, "example/ab", "Change", "Intent", "patch", "request", BASE)
    submission_id, created, status = store.submit(token, "example/lm", "Change", "Intent", "patch", "request", BASE)
    assert created and status == "quarantined"
    assert store.status(token, submission_id)["base"] == "dev"
    assert "patch" not in store.status(token, submission_id)


def test_revocation_and_submission_ownership(store):
    """Only the current valid key may read its own submissions."""
    key_id, token = issue(store, "Alice", ["example/lm"])
    _, other = issue(store, "Bob", ["example/lm"])
    submission_id, _, _ = store.submit(token, "example/lm", "Change", "Intent", "patch", "request", BASE)
    assert store.status(other, submission_id) is None
    assert store.revoke_key(key_id, "admin")
    with pytest.raises(PermissionError):
        store.status(token, submission_id)
    with pytest.raises(PermissionError):
        store.submit(token, "example/lm", "Change", "Intent", "patch", "another", BASE)
    assert store.status(other, submission_id) is None


def test_retry_is_idempotent_and_conflicting_reuse_rejected(store):
    """A retry cannot replace the content previously associated with an ID."""
    _, token = issue(store, "Alice", ["example/lm"])
    first = store.submit(token, "example/lm", "Change", "Intent", "patch", "request", BASE)
    assert store.submit(token, "EXAMPLE/LM", "Change", "Intent", "patch", "request", BASE) == (first[0], False, "quarantined")
    with pytest.raises(ValueError):
        store.submit(token, "example/lm", "Change", "Intent", "different", "request", BASE)
    with pytest.raises(ValueError):
        store.submit(token, "example/lm", "Different", "Intent", "patch", "request", BASE)
    with pytest.raises(ValueError):
        store.submit(token, "example/lm", "Change", "Different intent", "patch", "request", BASE)
    with pytest.raises(ValueError):
        store.submit(token, "example/lm", "Change", "Intent", "patch", "request", "b" * 40)


def test_corrupt_store_never_creates_a_new_key(store):
    """Unreadable state cannot be replaced with an empty store."""
    with open(store.key_path, "w", encoding="utf-8") as target:
        target.write("{")
    with pytest.raises(json.JSONDecodeError):
        issue(store, "Alice", ["example/lm"])
    assert Path(store.key_path).read_text(encoding="utf-8") == "{"


def test_corrupt_scope_cannot_authorize_substring_matches(store):
    """A malformed scope cannot become a substring-based allowlist."""
    key_id, token = issue(store, "Alice", ["example/lm"])
    data = json.loads(Path(store.key_path).read_text(encoding="utf-8"))
    data["keys"][key_id]["repositories"] = "example/lm-other"
    Path(store.key_path).write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        store.submit(token, "example/lm", "Change", "Intent", "patch", "request", BASE)


def test_unauthenticated_lookup_does_not_read_patch_store(store):
    """Untrusted requests cannot force the patch store to be parsed."""
    issue(store, "Alice", ["example/lm"])
    Path(store.path).write_text("{", encoding="utf-8")
    assert not store.authenticate("absub_" + secrets.token_urlsafe(32))


def test_pending_quota_is_per_key_and_rejection_frees_capacity(store, monkeypatch):
    """A key cannot fill the whole quarantine and rejection releases a slot."""
    monkeypatch.setattr("submission_store._MAX_PENDING_PER_KEY", 1)
    _, first = issue(store, "Alice", ["example/lm"])
    _, second = issue(store, "Bob", ["example/lm"])
    submission_id, _, _ = store.submit(first, "example/lm", "Change", "Intent", "patch", "one", BASE)
    with pytest.raises(OverflowError):
        store.submit(first, "example/lm", "Change", "Intent", "patch", "two", BASE)
    assert store.submit(second, "example/lm", "Change", "Intent", "patch", "one", BASE)[1]
    assert store.reject(submission_id, "admin") == "rejected"
    assert store.submit(first, "example/lm", "Change", "Intent", "patch", "two", BASE)[1]


def test_total_patch_size_is_bounded(store, monkeypatch):
    """A bounded queue cannot accumulate arbitrary amounts of patch data."""
    monkeypatch.setattr("submission_store._MAX_PENDING_BYTES", 5)
    _, token = issue(store, "Alice", ["example/lm"])
    store.submit(token, "example/lm", "Change", "Intent", "123", "one", BASE)
    with pytest.raises(OverflowError):
        store.submit(token, "example/lm", "Change", "Intent", "456", "two", BASE)


def test_invalid_input_and_unknown_keys_fail_closed(store):
    """Reject malformed scopes, requests, and credentials."""
    for repositories in ([], ["../lm"], ["example/lm", ""], "example/lm"):
        with pytest.raises(ValueError):
            issue(store, "Alice", repositories)
    _, token = issue(store, "Alice", ["example/lm"])
    with pytest.raises(PermissionError):
        store.submit(token[:-1] + ("A" if token[-1] != "A" else "B"),
                     "example/lm", "Change", "Intent", "patch", "request", BASE)
    with pytest.raises(ValueError):
        store.submit(token, "example/lm", "Change", "Intent", "x" * 1_000_001, "request", BASE)
    with pytest.raises(ValueError):
        store.submit(token, "example/lm", "Change", "Intent", "patch", "../request", BASE)


def test_concurrent_retries_make_only_one_record(store):
    """Concurrent requests with the same idempotency key cannot duplicate work."""
    _, token = issue(store, "Alice", ["example/lm"])
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(
            lambda _: store.submit(token, "example/lm", "Change", "Intent", "patch", "same", BASE),
            range(16)))
    assert len({result[0] for result in results}) == 1
    assert sum(result[1] for result in results) == 1


def test_rejection_retains_audit_and_retry_status(store):
    """Rejection removes the patch but cannot reopen it via an idempotent retry."""
    _, token = issue(store, "Alice", ["example/lm"])
    submission_id, _, _ = store.submit(token, "example/lm", "Change", "Intent", "patch", "request", BASE)
    assert store.reject(submission_id, "admin") == "rejected"
    assert store.reject(submission_id, "admin") == "conflict"
    assert store.reject("unknown", "admin") == "missing"
    assert store.admin_get(submission_id)["rejected_by"] == "admin"
    assert "patch" not in store.admin_get(submission_id)
    assert "rejected_by" not in store.status(token, submission_id)
    assert store.submit(token, "example/lm", "Change", "Intent", "patch", "request", BASE) == (submission_id, False, "rejected")


TRANSIENT_FIELDS = ("publication_failures", "publication_attempt", "publication_retry_at",
                    "review_attempt", "review_retry_at", "partial_reviews")


def seed_transient_fields(store, submission_id):
    """Stamp per-attempt state onto the persisted record, as a retried publisher would."""
    with open(store.path, encoding="utf-8") as source:
        data = json.load(source)
    data["submissions"][submission_id].update({
        "publication_failures": ["github unavailable", "github unavailable"],
        "publication_attempt": "stale-attempt",
        "publication_retry_at": 1,
        "review_attempt": "stale-review",
        "review_retry_at": 1,
        "partial_reviews": {"task": {"prompt_hash": "hash", "vote": "Approve"}},
    })
    with open(store.path, "w", encoding="utf-8") as target:
        json.dump(data, target)


def test_rejection_clears_transient_publication_fields(store):
    """A rejected record keeps its audit metadata but never per-attempt state."""
    _, token = issue(store, "Alice", ["example/lm"])
    submission_id, _, _ = store.submit(token, "example/lm", "Change", "Intent", "patch", "request", BASE)
    seed_transient_fields(store, submission_id)
    assert store.reject(submission_id, "admin") == "rejected"
    record = store.admin_get(submission_id)
    assert all(field not in record for field in TRANSIENT_FIELDS)
    assert record["rejected_by"] == "admin"
    assert record["review_status"] == "cancelled"
    assert "patch" not in record


def test_published_record_clears_transient_publication_fields(store):
    """Publishing clears the same per-attempt state and keeps the PR result."""
    _, token = issue(store, "Alice", ["example/lm"])
    submission_id, _, _ = store.submit(token, "example/lm", "Change", "Intent", "patch", "request", BASE)
    seed_transient_fields(store, submission_id)
    store.set_publication_enabled(True, "admin")
    claim = store.claim_publication(now=2)
    assert claim
    assert store.finish_publication(submission_id, claim["publication_attempt"], "published",
                                    pr_url="https://github.com/example/lm/pull/1", now=3)
    record = store.admin_get(submission_id)
    assert all(field not in record for field in TRANSIENT_FIELDS)
    assert record["pr_url"].endswith("/pull/1")
    assert "patch" not in record


def test_quarantined_publication_failures_stop_retrying_at_the_cap(store, monkeypatch):
    """A persistently failing submission cannot be re-claimed forever."""
    monkeypatch.delenv("AB_MAX_PUBLICATION_FAILURES", raising=False)
    monkeypatch.setattr("submission_store._MAX_PUBLICATION_FAILURES", 3)
    _, token = issue(store, "Alice", ["example/lm"])
    submission_id, _, _ = store.submit(token, "example/lm", "Change", "Intent", "patch", "request", BASE)
    store.set_publication_enabled(True, "admin")
    now = 1_000
    for expected in range(1, 4):
        claim = store.claim_publication(now=now)
        assert claim, "a record below the cap must remain claimable"
        assert store.finish_publication(submission_id, claim["publication_attempt"], "quarantined",
                                        message="github unavailable", now=now)
        record = store.admin_get(submission_id)
        assert len(record["publication_failures"]) == expected
        if expected < 3:
            assert record["publication_retry_at"] == now + 120
        now += 120
    record = store.admin_get(submission_id)
    assert "publication_retry_at" not in record
    assert "retries exhausted" in record["publication_message"]
    # The cap is enforced at the claim gate, so no future time re-opens the loop.
    assert store.claim_publication(now=10**9) is None


def test_publication_failure_cap_resolves_env_override_else_default(monkeypatch):
    """The cap is a discoverable module constant an admin can override at runtime."""
    monkeypatch.delenv("AB_MAX_PUBLICATION_FAILURES", raising=False)
    assert submission_store._MAX_PUBLICATION_FAILURES == 5
    assert submission_store._publication_failure_cap() == 5
    monkeypatch.setenv("AB_MAX_PUBLICATION_FAILURES", "2")
    assert submission_store._publication_failure_cap() == 2
    # Malformed, zero or negative overrides never widen or disable the cap.
    for invalid in ("", " ", "abc", "2.5", "0", "-3"):
        monkeypatch.setenv("AB_MAX_PUBLICATION_FAILURES", invalid)
        assert submission_store._publication_failure_cap() == 5


def test_publication_failure_cap_env_override_stops_retries_earlier(store, monkeypatch):
    """A lowered override exhausts the retry loop with no code change."""
    monkeypatch.setenv("AB_MAX_PUBLICATION_FAILURES", "2")
    _, token = issue(store, "Alice", ["example/lm"])
    submission_id, _, _ = store.submit(token, "example/lm", "Change", "Intent", "patch", "request", BASE)
    store.set_publication_enabled(True, "admin")
    now = 1_000
    for _ in range(2):
        claim = store.claim_publication(now=now)
        assert claim, "a record below the overridden cap must remain claimable"
        assert store.finish_publication(submission_id, claim["publication_attempt"], "quarantined",
                                        message="github unavailable", now=now)
        now += 120
    record = store.admin_get(submission_id)
    assert len(record["publication_failures"]) == 2
    assert "publication_retry_at" not in record
    assert "retries exhausted" in record["publication_message"]
    # The overridden cap is enforced at the claim gate just like the default.
    assert store.claim_publication(now=10**9) is None


def test_docs_ab_md_pins_the_publication_retry_semantics():
    """docs/ab.md must state the retry schedule, cap and per-attempt fields
    exactly as submission_store.py implements them (the #1152 docs follow-up).
    The module constants are the single source of truth: if the code moves and
    the docs are not updated in the same change — or the docs are reworded so
    the stated numbers no longer match — this fails loudly instead of quietly
    teaching operators a stale schedule (same drift-guard pattern as the
    config.json.example test in tests/test_branch_policy.py)."""
    docs_path = Path(__file__).resolve().parents[1] / "docs" / "ab.md"
    docs = docs_path.read_text()
    # The override name must match the env var the store actually reads.
    assert "AB_MAX_PUBLICATION_FAILURES" in docs, (
        "docs/ab.md must name the AB_MAX_PUBLICATION_FAILURES override")
    # The documented consecutive-failure cap must equal the module default.
    cap = re.search(r"stop retrying after (\d+) consecutive failures", docs)
    assert cap, "docs/ab.md must state the consecutive-failure retry cap"
    assert int(cap.group(1)) == submission_store._MAX_PUBLICATION_FAILURES, (
        f"docs/ab.md cap has drifted from _MAX_PUBLICATION_FAILURES "
        f"({submission_store._MAX_PUBLICATION_FAILURES}) — update the docs")
    # The documented re-claim schedule must equal the delay constant.
    schedule = re.search(r"re-claimed on a (\d+)-minute schedule", docs)
    assert schedule, "docs/ab.md must state the re-claim schedule"
    assert int(schedule.group(1)) * 60 == submission_store._PUBLICATION_RETRY_DELAY, (
        f"docs/ab.md schedule has drifted from _PUBLICATION_RETRY_DELAY "
        f"({submission_store._PUBLICATION_RETRY_DELAY}s) — update the docs")
    # The per-attempt fields named by the follow-up must be documented.
    assert "publication_failures" in docs, (
        "docs/ab.md must document the publication_failures field semantics")
    assert "publication_retry_at" in docs, (
        "docs/ab.md must document the publication_retry_at field semantics")


def test_publication_unknown_is_held_and_never_reclaimed(store):
    """An unknown publication outcome is terminal; no automatic retry can loop."""
    _, token = issue(store, "Alice", ["example/lm"])
    submission_id, _, _ = store.submit(token, "example/lm", "Change", "Intent", "patch", "request", BASE)
    store.set_publication_enabled(True, "admin")
    claim = store.claim_publication(now=1)
    assert claim
    assert store.finish_publication(submission_id, claim["publication_attempt"], "publication_unknown",
                                    message="inspect GitHub", now=2)
    record = store.admin_get(submission_id)
    assert record["status"] == "publication_unknown"
    assert "publication_retry_at" not in record
    # The claim gate only accepts quarantined records, at any point in the future.
    assert store.claim_publication(now=10**9) is None
    assert store.admin_get(submission_id)["status"] == "publication_unknown"
    # A stale fenced result cannot resurrect the held record.
    assert not store.finish_publication(submission_id, "stale-attempt", "quarantined", now=3)
    # An administrator can still reject the held record.
    assert store.reject(submission_id, "admin") == "rejected"
