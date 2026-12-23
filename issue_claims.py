"""Cross-process issue claims built on ``fcntl.flock`` and used by fix_engine.

Scope and assumptions:
  * Claims coordinate the wired fix, feature-build, retry and PR-review paths;
    any new entry point must use the same claim and store transaction protocol.
  * Linux/macOS, local filesystem only. No network-FS or multi-host guarantee.
  * Every process that must exclude the others has to use the same ``root``
    (an existing, absolute, canonical directory). Mixing claim schemes during
    a cutover gives no exclusion between the old and new scheme.
  * Lock files live in a fixed private subdirectory of ``root``, named by the
    sha256 of the canonical key. They are persistent: never deleted or
    renamed (unlinking a flock file would let two holders lock different
    inodes). The OS drops a lock when its last inherited descriptor closes.
  * Contention is reported as "busy". Every other OS error raises
    ``ClaimError``; it is never reported as success or as busy.
  * Fail-closed cleanup: if ``os.close`` raises, the descriptor state is
    unknown (on Linux it may already be released, and its number may be
    reused by an unrelated open). The fd number is therefore NEVER retried or
    closed again, the affected keys stay registered as held, and the manager
    becomes fatal: it raises ``ClaimFatalError`` on every later ``acquire``.
    Recovery needs process restart / operator intervention. Partial-rollback
    close errors are never swallowed and never turned into "busy".
  * Fork safety: a manager or handle records its creator PID and checks it
    BEFORE touching any of its locks. A forked child that uses an inherited
    object gets ``ClaimInheritedError`` (a fatal error) from ``acquire``,
    ``close`` and ``keys`` instead of hanging on a mutex whose owning thread
    did not survive the fork. The child must build its own ``ClaimManager``.
    It never unlocks, closes or retries inherited descriptors. Caveat: a
    flock belongs to the open file description, which fork shares. If a child
    still holds an inherited fd, the parent's ``close()`` (or exit) does NOT
    release the lock until the child exits or closes its copy, and
    ``O_CLOEXEC`` only closes the fd at exec. Avoid forking while holding
    claims, or exec promptly in the child.
  * Canonical keys: ``owner/repo:N`` issue aliases fold repo case and the
    number. ``pr-fix:<owner>/<repo>#<N>`` and ``pr-review:<owner>/<repo>#<N>``
    fold the prefix case, repo case and the number independently, so one PR
    cannot get two claims through aliases. The scopes (issue, pr-fix,
    pr-review) stay distinct from each other. Other values are unchanged.
"""

import errno
import fcntl
import hashlib
import os
import stat
import threading

LOCK_DIR_NAME = ".issue-claims"


class ClaimError(OSError):
    """An unexpected I/O failure while claiming or releasing (not contention)."""


class ClaimFatalError(ClaimError):
    """Cleanup left a lock in an unknown state; the manager refuses more work."""


class ClaimInheritedError(ClaimFatalError):
    """A manager or handle was used in a forked child; create a new manager."""


def _check_creator(obj):
    """Refuse use of an object created by another process (checked before any lock)."""
    if os.getpid() != obj._pid:
        raise ClaimInheritedError(
            errno.EPERM,
            f"{type(obj).__name__} was created in pid {obj._pid}, not {os.getpid()}: "
            "create a new ClaimManager in the child",
        )


PR_PREFIXES = ("pr-fix", "pr-review")


def _canonical_pr_key(value):
    """Normalize ``pr-fix|pr-review:<owner>/<repo>#<N>``; None if not that shape."""
    prefix, separator, rest = value.partition(":")
    prefix = prefix.strip().casefold()
    if not separator or prefix not in PR_PREFIXES:
        return None
    repo, hash_sep, number = rest.rpartition("#")
    if not hash_sep or "/" not in repo:
        return None
    try:
        number = int(number)
    except ValueError:
        return None
    return f"{prefix}:{repo.strip().casefold()}#{number}"


def canonical_issue_key(value):
    """Share claims across case/numeric aliases of a GitHub identity.

    Issue keys keep the ``fix_engine._issue_claim_key`` semantics. PR keys
    (``pr-fix:``/``pr-review:``) are normalized within their own prefix, so
    PR-fix, PR-review and issue scopes remain distinct.
    """
    pr_key = _canonical_pr_key(value)
    if pr_key is not None:
        return pr_key
    repo, separator, number = value.rpartition(":")
    if not separator or "/" not in repo:
        return value
    try:
        number = int(number)
    except ValueError:
        return value
    return f"{repo.strip().casefold()}:{number}"


def _check_key(key):
    """Reject keys that are not non-empty text, so none shares a lock by accident."""
    if not isinstance(key, str) or not key.strip() or "\x00" in key:
        raise ValueError(f"malformed claim key: {key!r}")


class ClaimHandle:
    """Owns exactly the lock fds returned by one successful ``acquire``."""

    def __init__(self, manager, entries):
        """Hold ``entries``, a list of (key, fd) pairs owned by this handle."""
        self._pid = os.getpid()
        self._manager = manager
        self._entries = list(entries)
        self._lock = threading.Lock()
        self._failure = None  # OSError from an uncertain close, if any

    @property
    def keys(self):
        """Canonical keys still held by this handle."""
        _check_creator(self)
        with self._lock:
            return [key for key, _ in self._entries]

    def close(self):
        """Release every fd this handle owns; thread-safe and idempotent.

        The handle lock is held until cleanup finishes, so a concurrent
        close() waits and cannot report success early. The manager mutex is
        also held for the whole cleanup (lock order: handle, then manager;
        acquire never takes the handle lock), so no acquire can run between
        an uncertain close and the fatal flag being published.
        Each fd is closed exactly once. An fd whose close raised is in an
        unknown state (it may already be released and its number reused), so
        it is never retried: its key stays registered as held, the manager is
        marked fatal, and ClaimFatalError is raised, now and from every later
        close() of this handle. In a forked child it raises
        ClaimInheritedError and touches no lock or fd.
        """
        _check_creator(self)
        with self._lock:
            if self._failure is not None:
                raise ClaimFatalError(
                    self._failure.errno, f"claim release failed earlier: {self._failure}"
                ) from self._failure
            entries, self._entries = self._entries, []
            first_error = None
            with self._manager._mutex:
                for key, fd in entries:
                    try:
                        os.close(fd)
                    except OSError as exc:
                        first_error = first_error or exc
                        continue
                    if self._manager._owned.get(key) is self:
                        del self._manager._owned[key]
                if first_error is not None:
                    self._manager._fatal = first_error
            if first_error is not None:
                self._failure = first_error
                raise ClaimFatalError(
                    first_error.errno, f"claim release failed, manager is fatal: {first_error}"
                ) from first_error

    def __enter__(self):
        """Return the handle for use in a ``with`` block."""
        return self

    def __exit__(self, *exc_info):
        """Release the claims on leaving the block."""
        self.close()


class ClaimManager:
    """Acquires all-or-nothing sets of claims under one lock root."""

    def __init__(self, root):
        """Validate ``root`` and create the private lock subdirectory."""
        if not isinstance(root, str) or not root:
            raise ValueError("root must be a non-empty string")
        if not os.path.isabs(root):
            raise ValueError(f"root must be an absolute path: {root!r}")
        if os.path.realpath(root) != root:
            raise ValueError(f"root must be canonical (no symlinks, '..'): {root!r}")
        if not os.path.isdir(root):
            raise ValueError(f"root is not an existing directory: {root!r}")
        self.root = root
        self._dir = os.path.join(root, LOCK_DIR_NAME)
        try:
            os.makedirs(self._dir, mode=0o700, exist_ok=True)
            if not stat.S_ISDIR(os.lstat(self._dir).st_mode):
                raise ClaimError(errno.ENOTDIR, f"not a directory: {self._dir}")
        except OSError as exc:
            if isinstance(exc, ClaimError):
                raise
            raise ClaimError(exc.errno, f"cannot prepare lock dir: {exc}") from exc
        self._pid = os.getpid()
        self._mutex = threading.Lock()
        self._owned = {}  # canonical key -> owning ClaimHandle
        self._fatal = None  # set to the OSError after an uncertain close

    def _path(self, key):
        """Stable lock file path from the sha256 of the UTF-8 key."""
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return os.path.join(self._dir, digest + ".lock")

    @staticmethod
    def _close_fds(fds):
        """Close each fd exactly once, never retrying; return the first error or None."""
        first_error = None
        for fd in fds:
            try:
                os.close(fd)
            except OSError as exc:
                first_error = first_error or exc
        return first_error

    def _fail_closed(self, close_error, cause):
        """Mark the manager fatal after an uncertain close and raise ClaimFatalError."""
        self._fatal = close_error
        raise ClaimFatalError(
            close_error.errno, f"lock cleanup failed, manager is fatal: {close_error}"
        ) from (cause or close_error)

    def _open(self, key):
        """Open and validate the lock file; return its fd."""
        flags = os.O_RDWR | os.O_CREAT
        flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        flags |= getattr(os, "O_NONBLOCK", 0)  # never hang opening a FIFO
        try:
            fd = os.open(self._path(key), flags, 0o600)
        except OSError as exc:
            raise ClaimError(exc.errno, f"cannot open lock for {key!r}: {exc}") from exc
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ClaimError(errno.EINVAL, f"lock target is not a regular file: {key!r}")
        except BaseException as exc:
            close_error = self._close_fds([fd])
            if close_error:
                self._fail_closed(close_error, exc)
            raise
        return fd

    def acquire(self, keys):
        """Claim all ``keys`` or none; returns ``(handle, [])`` or ``(None, busy_keys)``.

        Busy means this manager already holds the key or another process holds
        the flock. Other errors raise (ValueError for bad keys, ClaimError for
        I/O) after rolling back partial claims. If that rollback itself fails
        the manager goes fatal and ClaimFatalError is raised, never busy. A
        fatal manager refuses all later acquires. The manager mutex is held
        only during this non-blocking attempt, never during caller work.
        """
        _check_creator(self)
        keys = list(keys)
        for key in keys:
            _check_key(key)
        wanted = sorted({canonical_issue_key(k) for k in keys})
        with self._mutex:
            if self._fatal is not None:
                raise ClaimFatalError(
                    self._fatal.errno, f"manager is fatal after cleanup failure: {self._fatal}"
                )
            held = [k for k in wanted if k in self._owned]
            if held:
                return None, held
            entries, busy, error = [], None, None
            try:
                for key in wanted:
                    fd = self._open(key)
                    entries.append((key, fd))
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        busy = key
                        break
                    except OSError as exc:
                        raise ClaimError(exc.errno, f"flock failed for {key!r}: {exc}") from exc
            except BaseException as exc:
                error = exc
            if busy is None and error is None:
                handle = ClaimHandle(self, entries)
                for key in wanted:
                    self._owned[key] = handle
                return handle, []
            close_error = self._close_fds([fd for _, fd in entries])
            if close_error:
                self._fail_closed(close_error, error)
            if error is not None:
                raise error
            return None, [busy]
