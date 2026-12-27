"""Restricted API-key and quarantined code-submission storage."""

import fcntl
import hashlib
import hmac
import json
import os
import re
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager

_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/(?!\.\.?$)[A-Za-z0-9_.-]{1,100}$")
_KEY = re.compile(r"^absub_[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$")
_MAX_PATCH = 1_000_000
_MAX_PENDING = 100
_MAX_PENDING_PER_KEY = 10
_MAX_PENDING_BYTES = 10_000_000
# Consecutive retryable publication outcomes after which a record stops being
# re-claimed automatically; an administrator must resolve it from there.
# AB_MAX_PUBLICATION_FAILURES overrides this default at runtime; a missing,
# malformed or non-positive value falls back to the module default.
_MAX_PUBLICATION_FAILURES = 5
# Seconds a quarantined record waits before it may be re-claimed after a
# retryable publication failure. docs/ab.md and the docs-drift test in
# tests/test_submission_store.py pin this schedule.
_PUBLICATION_RETRY_DELAY = 120
_ACTIVE_STATUSES = frozenset(("quarantined", "publishing", "publication_unknown", "publication_failed"))
# Per-attempt state that must never survive a terminal transition (published or rejected).
# Popping an absent field is a no-op, so records from older store revisions that carried
# fields like publication_failures clean up identically.
_TRANSIENT_FIELDS = ("publication_failures", "publication_attempt", "publication_retry_at",
                     "review_attempt", "review_retry_at", "partial_reviews")
_LOCK = threading.RLock()


def _publication_failure_cap():
    """Resolve the retry cap at call time: env override first, module default else.

    The default is read from the module global on every call so tests (and any
    future in-process tuning) can still pin it; an invalid override never
    widens or disables the cap, it falls back to the safe default.
    """
    raw = os.getenv("AB_MAX_PUBLICATION_FAILURES")
    if raw:
        try:
            cap = int(raw)
        except ValueError:
            cap = 0
        if cap > 0:
            return cap
    return _MAX_PUBLICATION_FAILURES


class SubmissionStore:
    """Atomically persist credentials and unexecuted patches in private files."""

    def __init__(self, path):
        """Locate the separate quarantine and credential snapshots."""
        self.path = path
        self.key_path = path + ".keys"

    @contextmanager
    def _locked(self):
        """Serialize state transitions across threads and overlapping processes."""
        with _LOCK:
            os.makedirs(os.path.dirname(self.path) or ".", mode=0o700, exist_ok=True)
            fd = os.open(self.path + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                os.close(fd)

    @staticmethod
    def _read_file(path, field):
        """Read one snapshot, failing closed on corruption."""
        try:
            with open(path, encoding="utf-8") as source:
                data = json.load(source)
        except FileNotFoundError:
            return {field: {}}
        if not isinstance(data, dict) or not isinstance(data.get(field), dict):
            raise TypeError("invalid code submission store")
        return data

    def _read_keys(self):
        """Read and validate the small credential store without loading patches."""
        if not os.path.exists(self.key_path) and os.path.exists(self.path):
            raise RuntimeError("submission credential store is missing")
        data = self._read_file(self.key_path, "keys")
        for key_id, record in data["keys"].items():
            if (not isinstance(key_id, str) or not isinstance(record, dict)
                    or not isinstance(record.get("digest"), str)
                    or not re.fullmatch(r"[0-9a-f]{64}", record["digest"])
                    or record["digest"][:24] != key_id
                    or not isinstance(record.get("revoked"), bool)
                    or not isinstance(record.get("repositories"), list)
                    or not record["repositories"]
                    or any(not isinstance(repo, str) or not _REPO.fullmatch(repo)
                           or repo != repo.lower() for repo in record["repositories"])):
                raise ValueError("invalid submission credential record")
        return data

    def _read_submissions(self):
        """Read and validate the quarantined submission store."""
        data = self._read_file(self.path, "submissions")
        if any(not isinstance(record, dict) for record in data["submissions"].values()):
            raise TypeError("invalid submission record")
        return data

    def _write(self, path, data):
        """Replace the store without exposing a partial or world-readable file."""
        directory = os.path.dirname(path) or "."
        os.makedirs(directory, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".submissions-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as target:
                json.dump(data, target, ensure_ascii=True)
                target.flush()
                os.fsync(target.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def create_key(self, name, repositories, digest, actor):
        """Store only a verifier, like auth.py's password records, not the bearer key."""
        # Reject malformed scopes before entering the shared store lock.
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError("invalid key name")
        if (not isinstance(repositories, list) or not repositories or len(repositories) > 100
                or any(not isinstance(repo, str) or not _REPO.fullmatch(repo)
                       for repo in repositories)):
            raise ValueError("invalid repository allowlist")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("invalid submission key verifier")
        key_id = digest[:24]
        record = {"name": name.strip(), "repositories": sorted({r.lower() for r in repositories}),
                  "digest": digest,
                  "created_at": int(time.time()), "created_by": actor, "revoked": False}
        # Allocate the verifier and its audit identity atomically.
        with self._locked():
            data = self._read_keys()
            if key_id in data["keys"]:
                raise RuntimeError("credential identifier collision")
            data["keys"][key_id] = record
            self._write(self.key_path, data)
        return key_id

    def list_keys(self):
        """Return credential metadata without the verifier."""
        with self._locked():
            records = self._read_keys()["keys"]
            return [{"id": key_id, **{k: v for k, v in record.items() if k != "digest"}}
                    for key_id, record in records.items()]

    def revoke_key(self, key_id, actor):
        """Revoke one credential without deleting its audit identity."""
        with self._locked():
            data = self._read_keys()
            if key_id not in data["keys"]:
                return False
            data["keys"][key_id]["revoked"] = True
            data["keys"][key_id]["revoked_at"] = int(time.time())
            data["keys"][key_id]["revoked_by"] = actor
            self._write(self.key_path, data)
            return True

    def authenticate(self, token):
        """Check a key before accepting a request body."""
        with self._locked():
            return self._authenticate(self._read_keys(), token) is not None

    def permits_repository(self, token, repository):
        """Check a valid key's repository scope without reading submitted patches."""
        with self._locked():
            return self._authorized(token, repository)

    def review_enabled(self):
        """Return the explicit preliminary-review switch, disabled by default."""
        with self._locked():
            return self._read_keys().get("review_enabled") is True

    def set_review_enabled(self, enabled, actor):
        """Save the administrator's preliminary-review switch and audit identity."""
        if not isinstance(enabled, bool):
            raise TypeError("review setting must be boolean")
        with self._locked():
            data = self._read_keys()
            data["review_enabled"] = enabled
            data["review_setting_by"] = actor
            data["review_setting_at"] = int(time.time())
            self._write(self.key_path, data)

    def publication_enabled(self):
        """Return the explicit automatic-publication switch, disabled by default."""
        with self._locked():
            return self._read_keys().get("publication_enabled") is True

    def set_publication_enabled(self, enabled, actor):
        """Save the administrator's automatic-publication switch."""
        if not isinstance(enabled, bool):
            raise TypeError("publication setting must be boolean")
        with self._locked():
            data = self._read_keys()
            data["publication_enabled"] = enabled
            data["publication_setting_by"] = actor
            data["publication_setting_at"] = int(time.time())
            self._write(self.key_path, data)

    @staticmethod
    def _authenticate(data, token):
        """Authenticate one presented credential without revealing its verifier."""
        if not isinstance(token, str) or not _KEY.fullmatch(token):
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        key_id = digest[:24]
        record = data["keys"].get(key_id)
        if (not isinstance(record, dict) or record.get("revoked")
                or not isinstance(record.get("digest"), str)
                or not hmac.compare_digest(record["digest"], digest)):
            return None
        return key_id

    @staticmethod
    def validate_submission(repository, title, description, patch, request_id, base_sha):
        """Validate all bounded fields before performing network operations."""
        if (not isinstance(repository, str) or not _REPO.fullmatch(repository)
                or not isinstance(title, str) or not title.strip() or len(title) > 200
                or not isinstance(description, str) or not description.strip() or len(description) > 4000
                or not isinstance(patch, str) or not patch or len(patch.encode()) > _MAX_PATCH
                or not isinstance(request_id, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", request_id)
                or not isinstance(base_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", base_sha)):
            raise ValueError("invalid submission")

    def _authorized(self, token, repository):
        """Authenticate and enforce the repository allowlist under the store lock."""
        keys = self._read_keys()
        key_id = self._authenticate(keys, token)
        if key_id is None:
            raise PermissionError("invalid credential")
        if repository.lower() not in keys["keys"][key_id]["repositories"]:
            raise PermissionError("repository not permitted")
        return key_id

    @staticmethod
    def _existing(data, key_id, repository, title, description, patch, request_id, base_sha):
        """Find a retry and reject reuse of its identifier for different content."""
        digest = hashlib.sha256(patch.encode()).hexdigest()
        for existing in data["submissions"].values():
            if existing.get("key_id") == key_id and existing.get("request_id") == request_id:
                if (existing.get("patch_sha256") != digest
                        or existing.get("repository", "").lower() != repository.lower()
                        or existing.get("title") != title.strip()
                        or existing.get("description") != description.strip()
                        or existing.get("base_sha") != base_sha):
                    raise ValueError("request identifier already used for different content")
                return existing["id"], False, existing["status"]
        return None

    def existing(self, token, repository, title, description, patch, request_id, base_sha):
        """Check authorization and return an existing idempotent submission, if any."""
        self.validate_submission(repository, title, description, patch, request_id, base_sha)
        with self._locked():
            key_id = self._authorized(token, repository)
            return self._existing(self._read_submissions(), key_id, repository, title, description,
                                  patch, request_id, base_sha)

    def submit(self, token, repository, title, description, patch, request_id, base_sha):
        """Quarantine a patch; never run it or publish it."""
        # Recheck credentials and idempotency under the same lock as insertion.
        self.validate_submission(repository, title, description, patch, request_id, base_sha)
        with self._locked():
            key_id = self._authorized(token, repository)
            data = self._read_submissions()
            existing = self._existing(data, key_id, repository, title, description, patch, request_id, base_sha)
            if existing:
                return existing
            # Bound outstanding work independently by count, key, and bytes.
            if sum(s.get("status") in _ACTIVE_STATUSES for s in data["submissions"].values()) >= _MAX_PENDING:
                raise OverflowError("submission queue is full")
            if sum(s.get("status") in _ACTIVE_STATUSES and s.get("key_id") == key_id
                   for s in data["submissions"].values()) >= _MAX_PENDING_PER_KEY:
                raise OverflowError("submission key queue is full")
            pending_bytes = sum(len(s.get("patch", "").encode()) for s in data["submissions"].values()
                                if s.get("status") in _ACTIVE_STATUSES)
            if pending_bytes + len(patch.encode()) > _MAX_PENDING_BYTES:
                raise OverflowError("submission queue storage is full")
            submission_id = uuid.uuid4().hex
            data["submissions"][submission_id] = {
                "id": submission_id, "key_id": key_id, "request_id": request_id,
                "repository": repository, "base": "dev", "base_sha": base_sha, "title": title.strip(),
                "description": description.strip(),
                "patch": patch, "patch_sha256": hashlib.sha256(patch.encode()).hexdigest(), "status": "quarantined",
                "created_at": int(time.time()), "review_status": "pending",
            }
            self._write(self.path, data)
            return submission_id, True, "quarantined"

    def status(self, token, submission_id):
        """Return only the caller's submission metadata."""
        with self._locked():
            key_id = self._authenticate(self._read_keys(), token)
            if key_id is None:
                raise PermissionError("invalid credential")
            data = self._read_submissions()
            record = data["submissions"].get(submission_id)
            if not record or record.get("key_id") != key_id:
                return None
            visible = ("id", "repository", "base", "base_sha", "title", "status", "created_at",
                       "patch_sha256", "review_status", "review_message", "publication_message", "pr_url")
            return {key: record[key] for key in visible if key in record}

    def claim_review(self, now=None):
        """Claim one eligible quarantined patch with a fenced attempt identifier."""
        now = int(time.time()) if now is None else now
        with self._locked():
            if self._read_keys().get("review_enabled") is not True:
                return None
            data = self._read_submissions()
            for record in data["submissions"].values():
                if (record.get("status") == "quarantined" and record.get("review_status") == "pending"
                        and record.get("review_retry_at", 0) <= now):
                    record["review_status"] = "running"
                    record["review_attempt"] = uuid.uuid4().hex
                    record["review_started_at"] = now
                    self._write(self.path, data)
                    return dict(record)
            return None

    def review_authorized(self, claim):
        """Check that the claimed patch and its key still permit a review."""
        with self._locked():
            record = self._read_submissions()["submissions"].get(claim["id"])
            key = self._read_keys()["keys"].get(claim["key_id"])
            return bool(
                record and key and not key.get("revoked")
                and record.get("status") == "quarantined"
                and record.get("review_status") == "running"
                and record.get("review_attempt") == claim.get("review_attempt")
                and record.get("repository", "").lower() in key["repositories"]
                and record.get("patch_sha256") == claim.get("patch_sha256")
                and hashlib.sha256(claim.get("patch", "").encode()).hexdigest() == claim.get("patch_sha256")
                and record.get("base_sha") == claim.get("base_sha")
            )

    def save_review_vote(self, claim, task, prompt_hash, vote):
        """Persist one local review before starting another reviewer."""
        with self._locked():
            data = self._read_submissions()
            record = data["submissions"].get(claim["id"])
            key = self._read_keys()["keys"].get(claim["key_id"])
            if (not record or not key or key.get("revoked")
                    or record.get("status") != "quarantined"
                    or record.get("review_status") != "running"
                    or record.get("review_attempt") != claim.get("review_attempt")):
                return False
            record.setdefault("partial_reviews", {})[task] = {"prompt_hash": prompt_hash, "vote": vote}
            self._write(self.path, data)
            return True

    def finish_review(self, submission_id, attempt, status, reviews=None, message=None, now=None):
        """Record a preliminary review only if its claim is still current."""
        # Fence stale workers before changing the persisted review state.
        if status not in ("complete", "pending", "unknown", "failed"):
            raise ValueError("invalid review status")
        now = int(time.time()) if now is None else now
        with self._locked():
            data = self._read_submissions()
            record = data["submissions"].get(submission_id)
            if (not record or record.get("status") != "quarantined"
                    or record.get("review_status") != "running"
                    or record.get("review_attempt") != attempt):
                return False
            record["review_status"] = status
            record["review_updated_at"] = now
            record.pop("review_attempt", None)
            # Only deferred attempts may be retried automatically.
            if status == "pending":
                record["review_retry_at"] = now + 120
            else:
                record.pop("review_retry_at", None)
            if status == "complete":
                record["preliminary_reviews"] = reviews
            if status in ("complete", "failed"):
                record.pop("partial_reviews", None)
            if message:
                record["review_message"] = message
            else:
                record.pop("review_message", None)
            self._write(self.path, data)
            return True

    def interrupt_reviews(self):
        """Hold interrupted jobs rather than replaying a possibly running request."""
        with self._locked():
            data = self._read_submissions()
            changed = False
            for record in data["submissions"].values():
                if record.get("status") == "quarantined" and record.get("review_status") == "running":
                    record["review_status"] = "unknown"
                    record.pop("review_attempt", None)
                    changed = True
            if changed:
                self._write(self.path, data)

    def admin_list(self):
        """List quarantined submissions without their potentially large patches."""
        with self._locked():
            data = self._read_submissions()
            return [{k: v for k, v in record.items() if k not in ("patch", "preliminary_reviews", "partial_reviews")}
                    for record in data["submissions"].values()]

    def admin_get(self, submission_id):
        """Return one complete quarantined submission to an administrator."""
        with self._locked():
            return self._read_submissions()["submissions"].get(submission_id)

    @staticmethod
    def _publication_review_ready(keys, record):
        """Do not publish while an enabled or previously failed review is unresolved."""
        reviews = record.get("preliminary_reviews") or []
        status = record.get("review_status")
        return not (status in ("running", "unknown", "failed")
                    or (keys.get("review_enabled") is True and status != "complete")
                    or (status == "complete" and
                        (len(reviews) < 2 or any(
                            not isinstance(review, dict) or review.get("verdict") != "Approve"
                            for review in reviews))))

    def claim_publication(self, now=None):
        """Claim an authorized patch, fencing concurrent publishers."""
        now = int(time.time()) if now is None else now
        with self._locked():
            keys = self._read_keys()
            if keys.get("publication_enabled") is not True:
                return None
            data = self._read_submissions()
            cap = _publication_failure_cap()
            for record in data["submissions"].values():
                # A record whose tracked failures reach the cap is never claimed
                # again, so a persistently failing submission cannot loop forever.
                if (record.get("status") != "quarantined"
                        or record.get("publication_retry_at", 0) > now
                        or len(record.get("publication_failures") or []) >= cap):
                    continue
                key = keys["keys"].get(record.get("key_id"))
                patch = record.get("patch")
                if (not key or key.get("revoked")
                        or record.get("repository", "").lower() not in key["repositories"]
                        or not isinstance(patch, str)
                        or hashlib.sha256(patch.encode()).hexdigest() != record.get("patch_sha256")):
                    continue
                if not self._publication_review_ready(keys, record):
                    continue
                record["status"] = "publishing"
                record["publication_attempt"] = uuid.uuid4().hex
                record["publication_started_at"] = now
                record["publication_branch"] = "ab-submission/" + record["id"]
                self._write(self.path, data)
                return dict(record)
            return None

    def publication_authorized(self, claim):
        """Recheck the key, patch and publication switch before GitHub writes."""
        with self._locked():
            keys = self._read_keys()
            record = self._read_submissions()["submissions"].get(claim["id"])
            key = keys["keys"].get(claim["key_id"])
            return bool(keys.get("publication_enabled") is True and key and not key.get("revoked")
                        and record and record.get("status") == "publishing"
                        and record.get("publication_attempt") == claim.get("publication_attempt")
                        and self._publication_review_ready(keys, record)
                        and record.get("repository", "").lower() in key["repositories"]
                        and record.get("base_sha") == claim.get("base_sha")
                        and record.get("title") == claim.get("title")
                        and record.get("description") == claim.get("description")
                        and record.get("patch_sha256") == claim.get("patch_sha256")
                        and hashlib.sha256(claim.get("patch", "").encode()).hexdigest() == claim.get("patch_sha256"))

    @staticmethod
    def _clear_transient_fields(record):
        """Drop per-attempt state so a terminal record never lingers with it."""
        for field in _TRANSIENT_FIELDS:
            record.pop(field, None)

    def finish_publication(self, submission_id, attempt, status, message=None, pr_url=None, now=None):
        """Record a fenced result; ambiguous remote writes are never replayed."""
        if status not in ("quarantined", "published", "publication_unknown", "publication_failed"):
            raise ValueError("invalid publication status")
        now = int(time.time()) if now is None else now
        with self._locked():
            data = self._read_submissions()
            record = data["submissions"].get(submission_id)
            if (not record or record.get("status") != "publishing"
                    or record.get("publication_attempt") != attempt):
                return False
            record["status"] = status
            record.pop("publication_attempt", None)
            record["publication_updated_at"] = now
            if status == "quarantined":
                # Track each retryable outcome and stop scheduling retries at
                # the cap; the claim gate skips exhausted records, so a
                # persistently failing submission can never loop indefinitely.
                cap = _publication_failure_cap()
                failures = record.get("publication_failures") or []
                failures = (failures + [message or "publication failed"])[-cap:]
                record["publication_failures"] = failures
                if len(failures) >= cap:
                    record.pop("publication_retry_at", None)
                    note = "publication retries exhausted; administrator action required"
                    message = f"{message}; {note}" if message else note
                else:
                    record["publication_retry_at"] = now + _PUBLICATION_RETRY_DELAY
            else:
                record.pop("publication_retry_at", None)
            if message:
                record["publication_message"] = message
            else:
                record.pop("publication_message", None)
            if pr_url:
                record["pr_url"] = pr_url
            if status == "published":
                record.pop("patch", None)
                self._clear_transient_fields(record)
            self._write(self.path, data)
            return True

    def interrupt_publications(self):
        """Hold interrupted jobs whose GitHub write outcome may be unknown."""
        with self._locked():
            data = self._read_submissions()
            changed = False
            for record in data["submissions"].values():
                if record.get("status") == "publishing":
                    record["status"] = "publication_unknown"
                    record.pop("publication_attempt", None)
                    record["publication_message"] = "Publication interrupted; inspect GitHub before retrying"
                    changed = True
            if changed:
                self._write(self.path, data)

    def reject(self, submission_id, actor):
        """Reject a quarantined patch while retaining its audit metadata."""
        # Fence any active review and remove the untrusted patch atomically.
        with self._locked():
            data = self._read_submissions()
            record = data["submissions"].get(submission_id)
            if not record:
                return "missing"
            if record.get("status") not in ("quarantined", "publication_failed", "publication_unknown"):
                return "conflict"
            record["status"] = "rejected"
            record["rejected_by"] = actor
            record["rejected_at"] = int(time.time())
            record["review_status"] = "cancelled"
            self._clear_transient_fields(record)
            record.pop("patch", None)
            self._write(self.path, data)
            return "rejected"
