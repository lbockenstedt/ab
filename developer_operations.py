"""Unexposed, journaled GitHub operations for developer environments."""

import fcntl
import html
import json
import logging
import os
import re
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager

import pr_template
from branch_policy import is_auto_created, is_protected

logger = logging.getLogger("AppBuilder")
_LOCK = threading.RLock()
_SHA = re.compile(r"[0-9a-f]{40}")
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")


class OperationError(Exception):
    """A developer operation was refused without exposing remote details."""


def _request_id(value):
    """Require a canonical, stable UUID for one request."""
    try:
        canonical = str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError) as error:
        raise OperationError("Invalid request identifier") from error
    if value != canonical:
        raise OperationError("Invalid request identifier")
    return canonical


def _branch_name(value, config, default_branch):
    """Reject invalid names and branches reserved for fleet automation."""
    if (not isinstance(value, str) or not _BRANCH.fullmatch(value)
            or is_protected(value, config, default_branch)
            or is_auto_created(value, config)
            or value.lower().startswith(("promote/", "backmerge/", "ab-submission/"))):
        raise OperationError("Branch name is invalid or reserved")
    result = subprocess.run(["git", "check-ref-format", "--branch", value],
                            capture_output=True, timeout=10, check=False)
    if result.returncode:
        raise OperationError("Branch name is invalid or reserved")
    return value


class DeveloperOperations:
    """Serialize remote writes behind a durable local intent journal.

    Only trusted integration code may call this class. It must authenticate the
    service and supply an authorization callback that independently verifies the
    delegated actor and current repository/action permission on every call.
    """

    def __init__(self, path):
        """Locate the private JSON journal and its cross-process lock."""
        self.path = path

    @contextmanager
    def _locked(self):
        """Hold the journal lock through remote writes, fencing other workers."""
        with _LOCK:
            directory = os.path.dirname(self.path) or "."
            os.makedirs(directory, mode=0o700, exist_ok=True)
            fd = os.open(self.path + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                os.close(fd)

    def _read(self):
        """Fail closed if the journal is malformed."""
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError as error:
            raise OperationError("Operation journal is missing") from error
        try:
            metadata = os.fstat(fd)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
                raise OperationError("Operation journal permissions are invalid")
            with os.fdopen(fd, encoding="utf-8") as source:
                fd = None
                data = json.load(source)
        finally:
            if fd is not None:
                os.close(fd)
        if not isinstance(data, dict) or any(not isinstance(value, dict) for value in data.values()):
            raise OperationError("Operation journal is invalid")
        for key, record in data.items():
            if _request_id(key) != key or record.get("id") != key or not isinstance(record.get("intent"), dict):
                raise OperationError("Operation journal is invalid")
        return data

    def _save(self, data):
        """Persist the write-ahead record before any remote mutation."""
        directory = os.path.dirname(self.path) or "."
        fd, tmp = tempfile.mkstemp(prefix=".developer-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as target:
                json.dump(data, target)
                target.flush()
                os.fsync(target.fileno())
            os.replace(tmp, self.path)
            dir_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _review_lock(self, request_id):
        """Claim a review job across processes, or return None if it is active."""
        fd = os.open(self.path + "." + request_id + ".review.lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return None
        return fd

    @staticmethod
    def _actor(authorize, action, repository):
        """Get the verified actor exclusively from trusted authorization code."""
        actor = authorize(action, repository)
        if (not isinstance(actor, dict) or not isinstance(actor.get("tenant"), str)
                or not isinstance(actor.get("actor"), str)
                or not actor["tenant"] or not actor["actor"]):
            raise OperationError("Actor authorization failed")
        return {"tenant": actor["tenant"], "actor": actor["actor"]}

    def create_branch(self, *, request_id, repository, branch, base_sha, repo, config, authorize):
        """Create a named branch from the verified dev snapshot, never update one."""
        request_id = _request_id(request_id)
        if (not isinstance(repository, str) or not _REPO.fullmatch(repository)
                or not isinstance(base_sha, str) or not _SHA.fullmatch(base_sha)
                or getattr(repo, "full_name", "").lower() != repository.lower()):
            raise OperationError("Invalid repository or base")
        branch = _branch_name(branch, config, getattr(repo, "default_branch", None))
        actor = self._actor(authorize, "create_branch", repository)
        intent = {"action": "create_branch", "repository": repository.lower(), "branch": branch,
                  "base": "dev", "base_sha": base_sha, **actor}
        with self._locked():
            records = self._read()
            record = records.get(request_id)
            if record:
                if record.get("intent") != intent:
                    raise OperationError("Request identifier already used")
                if record.get("status") in ("pending", "writing"):
                    record["status"] = "unknown" if record["status"] == "writing" else "failed"
                    record["finished_at"] = int(time.time())
                    self._save(records)
                return dict(record)
            record = {"id": request_id, "intent": intent, "status": "pending", "created_at": int(time.time())}
            records[request_id] = record
            self._save(records)
            try:
                if repo.get_branch("dev").commit.sha != base_sha:
                    record["status"] = "conflict"
                else:
                    try:
                        repo.get_git_ref("heads/" + branch)
                    except Exception as error:
                        if getattr(error, "status", None) != 404:
                            raise
                    else:
                        record["status"] = "conflict"
                if record["status"] == "conflict":
                    record["finished_at"] = int(time.time())
                    self._save(records)
                    return dict(record)

                if self._actor(authorize, "create_branch", repository) != actor:
                    raise OperationError("Actor authorization changed")
            except Exception as error:  # noqa: BLE001 - fail closed before mutation
                logger.warning("Developer branch preflight failed: %s", type(error).__name__)
                record["status"] = "failed"
                record["finished_at"] = int(time.time())
                self._save(records)
                return dict(record)
            record["status"] = "writing"
            record["write_started_at"] = int(time.time())
            self._save(records)
            try:
                repo.create_git_ref(ref="refs/heads/" + branch, sha=base_sha)
            except Exception as error:  # noqa: BLE001 - remote mutation may have succeeded
                logger.warning("Developer branch publication unconfirmed: %s", type(error).__name__)
                record["status"] = "conflict" if getattr(error, "status", None) == 422 else "unknown"
            else:
                try:
                    record["status"] = ("created" if repo.get_branch(branch).commit.sha == base_sha
                                        else "unknown")
                except Exception as error:  # noqa: BLE001 - the write already succeeded
                    logger.warning("Developer branch verification failed: %s", type(error).__name__)
                    record["status"] = "unknown"
            record["finished_at"] = int(time.time())
            self._save(records)
            return dict(record)

    def status(self, *, request_id, authorize):
        """Read only the originating actor's operation after fresh authorization."""
        request_id = _request_id(request_id)
        with self._locked():
            records = self._read()
            record = records.get(request_id)
            if not record:
                return None
            intent = record.get("intent") or {}
            actor = self._actor(authorize, intent.get("action"), intent.get("repository"))
            if (actor["tenant"] != intent.get("tenant") or actor["actor"] != intent.get("actor")):
                return None
            if record.get("status") in ("pending", "writing"):
                record["status"] = "unknown" if record["status"] == "writing" else "failed"
                record["finished_at"] = int(time.time())
                self._save(records)
            if record.get("review_status") == "running":
                fd = self._review_lock(request_id)
                if fd is not None:
                    try:
                        record["review_status"] = "unknown"
                        record["review_finished_at"] = int(time.time())
                        self._save(records)
                    finally:
                        os.close(fd)
            return dict(record)

    def create_pr(self, *, request_id, branch_operation_id, repository, expected_head_sha,
                  title, intent_text, repo, authorize, review_ready):
        """Create a dev PR for an owned branch and durably record review pending."""
        request_id = _request_id(request_id)
        branch_operation_id = _request_id(branch_operation_id)
        if (not isinstance(repository, str) or not _REPO.fullmatch(repository)
                or getattr(repo, "full_name", "").lower() != repository.lower()
                or not isinstance(expected_head_sha, str) or not _SHA.fullmatch(expected_head_sha)
                or not isinstance(title, str) or not title.strip() or len(title) > 200
                or not isinstance(intent_text, str) or not intent_text.strip() or len(intent_text) > 4000):
            raise OperationError("Invalid pull request details")
        actor = self._actor(authorize, "create_pr", repository)
        intent = {"action": "create_pr", "repository": repository.lower(),
                  "branch_operation_id": branch_operation_id, "expected_head_sha": expected_head_sha,
                  "title": title.strip(), "intent_text": intent_text.strip(), **actor}
        with self._locked():
            records = self._read()
            record = records.get(request_id)
            if record:
                if record.get("intent") != intent:
                    raise OperationError("Request identifier already used")
                if record.get("status") in ("pending", "writing"):
                    record["status"] = "unknown" if record["status"] == "writing" else "failed"
                    record["finished_at"] = int(time.time())
                    self._save(records)
                return dict(record)
            source = records.get(branch_operation_id) or {}
            source_intent = source.get("intent") or {}
            if (source.get("status") != "created" or source_intent.get("action") != "create_branch"
                    or source_intent.get("repository") != repository.lower()
                    or source_intent.get("tenant") != actor["tenant"]
                    or source_intent.get("actor") != actor["actor"]):
                raise OperationError("Branch operation is unavailable")
            branch = source_intent["branch"]
            record = {"id": request_id, "intent": intent, "status": "pending", "created_at": int(time.time())}
            records[request_id] = record
            self._save(records)
            try:
                if not review_ready(repository):
                    raise OperationError("Required PR review is unavailable")
                repo.get_branch("dev")
                if repo.get_branch(branch).commit.sha != expected_head_sha:
                    record["status"] = "conflict"
                else:
                    owner = repo.full_name.split("/", 1)[0]
                    if next(iter(repo.get_pulls(state="open", head=f"{owner}:{branch}", base="dev")), None):
                        record["status"] = "conflict"
                if record["status"] == "conflict":
                    record["finished_at"] = int(time.time())
                    self._save(records)
                    return dict(record)
                if self._actor(authorize, "create_pr", repository) != actor:
                    raise OperationError("Actor authorization changed")
                if not review_ready(repository):
                    raise OperationError("Required PR review is unavailable")
            except Exception as error:  # noqa: BLE001 - fail closed before mutation
                logger.warning("Developer PR preflight failed: %s", type(error).__name__)
                record["status"] = "failed"
                record["finished_at"] = int(time.time())
                self._save(records)
                return dict(record)
            quoted_intent = "\n".join("> " + html.escape(line) for line in intent_text.splitlines())
            body = pr_template.render(
                intent=quoted_intent, solution="Changes from the developer environment branch.",
                guardrails="Targets dev. Existing AppBuilder review and merge policies apply.",
                verification="Not verified by this operation; AppBuilder review is pending.",
            )
            record["status"] = "writing"
            record["write_started_at"] = int(time.time())
            self._save(records)
            try:
                pr = repo.create_pull(title=title.strip(), body=body, head=branch, base="dev")
            except Exception as error:  # noqa: BLE001 - remote mutation may have succeeded
                logger.warning("Developer PR publication unconfirmed: %s", type(error).__name__)
                record["status"] = "conflict" if getattr(error, "status", None) == 422 else "unknown"
            else:
                try:
                    valid = (pr.head.sha == expected_head_sha and pr.head.ref == branch
                             and pr.head.repo.full_name.lower() == repository.lower()
                             and pr.base.ref == "dev"
                             and pr.base.repo.full_name.lower() == repository.lower()
                             and isinstance(pr.number, int) and not isinstance(pr.number, bool)
                             and pr.number > 0
                             and pr.html_url == f"https://github.com/{repo.full_name}/pull/{pr.number}")
                    if valid:
                        record.update(status="created", pr_url=pr.html_url,
                                      pr_number=pr.number, review_status="pending")
                    else:
                        record["status"] = "unknown"
                except (AttributeError, TypeError):
                    record["status"] = "unknown"
            record["finished_at"] = int(time.time())
            self._save(records)
            return dict(record)

    def process_review_once(self, *, review_ready, reviewer):
        """Dispatch one durable PR review; interrupted dispatches are held."""
        with self._locked():
            records = self._read()
            for record in records.values():
                if record.get("status") != "created" or record.get("review_status") != "pending":
                    continue
                repository = record["intent"]["repository"]
                if not review_ready(repository):
                    continue
                fd = self._review_lock(record["id"])
                if fd is None:
                    continue
                record["review_status"] = "running"
                record["review_attempt"] = uuid.uuid4().hex
                record["review_started_at"] = int(time.time())
                try:
                    self._save(records)
                except Exception:
                    os.close(fd)
                    raise
                claim = dict(record)
                break
            else:
                return False
        try:
            try:
                if not review_ready(repository):
                    result = "pending"
                else:
                    reviewer(repository, claim["pr_number"])
                    result = "dispatched"
            except Exception as error:  # noqa: BLE001 - a review may have side effects
                logger.warning("Developer review dispatch unconfirmed: %s", type(error).__name__)
                result = "unknown"
            with self._locked():
                records = self._read()
                record = records.get(claim["id"])
                if (record and record.get("review_status") == "running"
                        and record.get("review_attempt") == claim["review_attempt"]):
                    record["review_status"] = result
                    record["review_finished_at"] = int(time.time())
                    record.pop("review_attempt", None)
                    self._save(records)
            return True
        finally:
            os.close(fd)

    def recover_reviews(self):
        """Hold abandoned review dispatches while preserving live process claims."""
        with self._locked():
            records = self._read()
            changed = False
            for record in records.values():
                if record.get("review_status") != "running":
                    continue
                fd = self._review_lock(record["id"])
                if fd is None:
                    continue
                try:
                    record["review_status"] = "unknown"
                    record["review_finished_at"] = int(time.time())
                    record.pop("review_attempt", None)
                    changed = True
                finally:
                    os.close(fd)
            if changed:
                self._save(records)
