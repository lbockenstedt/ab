"""Owner-safe, process-shared transaction mutex for one local AB state root.

Used by ``config_store.shared_store_transaction`` around local history,
receipt and journal transactions only, never across network calls.

Assumptions (not detectable here, the caller must guarantee them):
  * Single host, local filesystem (ext4, APFS, ...) on Linux or macOS.
    POSIX ``flock`` is advisory and unreliable on NFS and similar.
  * Every process that shares the state uses the same root directory and
    this same lock file name.

Fork caveat: a child created by fork() while the lock is held inherits the
descriptor, and the flock belongs to the shared open file description. The
child never closes or unlocks it. If the parent explicitly and successfully
unlocks (LOCK_UN), that releases the shared flock despite the inherited
descriptor. If the parent exits (or dies) without unlocking, the inherited
descriptor can keep the flock alive until the child exits (or execs, as
``O_CLOEXEC`` is set); ordinary parent exit does NOT always release it. Do not
fork while holding the lock. A pre-fork ``StateLock`` raises ``StateLockError``
in the child without touching any inherited lock state; create a new one there.

Behaviour:
  * The lock file ``.ab-state.lock`` lives in the root and is never unlinked.
  * One in-process manager per root (keyed by device+inode) is shared by every
    ``StateLock`` instance, so two consumers in one thread cannot self-deadlock
    and threads are serialized before touching ``flock``.
  * Reentrant for the owning thread; release by another thread is an error.
  * Acquisition waits about ``timeout`` seconds, then raises
    ``StateLockTimeout``; a failed acquisition holds nothing. The timeout is
    not a hard bound: filesystem calls (open, fstat, flock) are not
    interruptible and can delay it.
  * A file descriptor close is attempted exactly once and never retried (the
    number may already be reused). An ambiguous unlock/close failure marks the
    root manager fatal and every later acquisition raises
    ``StateLockFatalError``.
"""

import errno
import fcntl
import math
import os
import stat
import threading
import time

LOCK_FILE_NAME = ".ab-state.lock"
DEFAULT_TIMEOUT = 30.0
_POLL_SECONDS = 0.02


class StateLockError(Exception):
    """Base class for all state lock failures."""


class StateLockPathError(StateLockError):
    """The root or lock file is not a safe, canonical, regular location."""


class StateLockTimeout(StateLockError):
    """The lock could not be acquired within the allowed time."""


class StateLockFatalError(StateLockError):
    """Cleanup was ambiguous; the root's lock is refused for this process."""


def _flock(fd, op):
    """Thin wrapper over fcntl.flock (a seam for tests)."""
    fcntl.flock(fd, op)


def _close_fd(fd):
    """Thin wrapper over os.close (a seam for tests)."""
    os.close(fd)


class _RootManager:
    """Per-root in-process state: owner thread, depth, fd and fatal flag."""

    def __init__(self, root, lock_path):
        """Create an idle manager for ``root``."""
        self.root = root
        self.lock_path = lock_path
        self.cond = threading.Condition()
        self.pid = os.getpid()  # process that created this manager
        # Owning Thread object (not its recyclable numeric ident). Holding the
        # reference keeps the identity unique; if the owner thread dies without
        # releasing, the lock stays held and waiters time out (fail closed).
        self.owner = None  # thread that owns or is acquiring
        self.depth = 0
        self.fd = None
        self.fatal = None  # error text once cleanup was ambiguous

    def _check_pid(self):
        """Refuse use from a forked child.

        Call BEFORE taking ``cond``: the pid is immutable, and a child's
        inherited condition may be stuck locked by a parent thread that no
        longer exists, so touching it could hang forever.

        A child inherits this manager's owner/depth/fd but not the right to
        the lock. It must neither enter as a "reentrant owner" nor unlock or
        close the parent's descriptor, so it fails closed; the child must make
        a new StateLock after the fork.
        """
        if os.getpid() != self.pid:
            raise StateLockError("StateLock used in a forked child; create a new StateLock")

    def _fail_fatal(self, what):
        """Record a fatal condition (call with cond held)."""
        if self.fatal is None:
            self.fatal = what

    def _open_locked_fd(self):
        """Open and verify the lock file; return a descriptor we own."""
        flags = os.O_RDWR | os.O_CREAT | os.O_NONBLOCK
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        try:
            fd = os.open(self.lock_path, flags, 0o600)
        except OSError as exc:
            raise StateLockPathError(f"cannot open lock file {self.lock_path}: {exc}") from exc
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode):
                raise StateLockPathError(f"lock file is not a regular file: {self.lock_path}")
            pst = os.lstat(self.lock_path)
            if (pst.st_dev, pst.st_ino) != (fst.st_dev, fst.st_ino):
                raise StateLockPathError(f"lock file was replaced: {self.lock_path}")
        except BaseException:
            self._close_once(fd)
            raise
        return fd

    def _close_once(self, fd):
        """Close ``fd`` once; on failure mark fatal, never retry."""
        try:
            _close_fd(fd)
        except OSError as exc:
            with self.cond:
                self._fail_fatal(f"close failed: {exc}")
            raise StateLockFatalError(f"close of lock descriptor failed: {exc}") from exc

    def _flock_until(self, fd, deadline):
        """Take LOCK_EX before ``deadline``; raise on timeout or OS error."""
        while True:
            try:
                _flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                    raise StateLockError(f"flock failed on {self.lock_path}: {exc}") from exc
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StateLockTimeout(f"timed out waiting for {self.lock_path}")
            time.sleep(min(_POLL_SECONDS, remaining))

    def acquire(self, timeout):
        """Acquire (or re-enter) the lock for the calling thread."""
        self._check_pid()
        me = threading.current_thread()
        deadline = time.monotonic() + timeout
        with self.cond:
            while True:
                if self.fatal:
                    raise StateLockFatalError(f"state lock refused: {self.fatal}")
                if self.owner is me:
                    self.depth += 1
                    return
                if self.owner is None:
                    self.owner = me  # claim; depth 0 means still acquiring
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise StateLockTimeout(f"timed out waiting for {self.lock_path}")
                self.cond.wait(remaining)
        fd = None
        try:
            fd = self._open_locked_fd()
            self._flock_until(fd, deadline)
        except BaseException:
            # Failed: closing the fd drops any lock; close exactly once.
            try:
                if fd is not None:
                    self._close_once(fd)
            finally:
                with self.cond:
                    self.owner = None
                    self.cond.notify_all()
            raise
        with self.cond:
            self.fd = fd
            self.depth = 1

    def release(self):
        """Release one level; the outermost release unlocks and closes."""
        self._check_pid()
        me = threading.current_thread()
        with self.cond:
            if self.owner is not me or self.depth <= 0:
                raise StateLockError("release by a thread that does not hold the lock")
            self.depth -= 1
            if self.depth > 0:
                return
            fd, self.fd = self.fd, None
            problem = None
            try:
                _flock(fd, fcntl.LOCK_UN)
            except OSError as exc:
                problem = f"unlock failed: {exc}"
            try:
                _close_fd(fd)  # once only; closing also drops the flock
            except OSError as exc:
                problem = (problem + "; " if problem else "") + f"close failed: {exc}"
            if problem:
                self._fail_fatal(problem)
            self.owner = None
            self.cond.notify_all()
        if problem:
            raise StateLockFatalError(f"ambiguous state lock cleanup: {problem}")


_registry = {}
_registry_lock = threading.Lock()


def _reset_after_fork():
    """Give a forked child fresh in-process state (it holds no lock)."""
    global _registry_lock
    _registry_lock = threading.Lock()
    _registry.clear()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)


def _manager_for(root):
    """Return the shared manager for ``root``, creating it once."""
    st = os.stat(root)
    key = (st.st_dev, st.st_ino)
    with _registry_lock:
        mgr = _registry.get(key)
        if mgr is None:
            mgr = _registry[key] = _RootManager(root, os.path.join(root, LOCK_FILE_NAME))
        return mgr


class StateLock:
    """Reentrant exclusive lock over one existing canonical state directory."""

    def __init__(self, root, timeout=DEFAULT_TIMEOUT):
        """Validate ``root`` (absolute, existing, canonical dir) and bind to it."""
        if not isinstance(root, (str, os.PathLike)):
            raise StateLockPathError("root must be a path")
        root = os.fspath(root)
        if not isinstance(root, str) or not os.path.isabs(root):
            raise StateLockPathError(f"root must be an absolute path: {root!r}")
        try:
            real = os.path.realpath(root)
            if os.path.islink(root) or real != root:
                raise StateLockPathError(f"root is not canonical (symlink or '..'): {root}")
            if not stat.S_ISDIR(os.stat(root).st_mode):
                raise StateLockPathError(f"root is not a directory: {root}")
        except OSError as exc:
            raise StateLockPathError(f"root is not usable: {root}: {exc}") from exc
        self.root = root
        self.timeout = self._check_timeout(timeout)
        self._manager = _manager_for(root)

    @staticmethod
    def _check_timeout(timeout):
        """Return ``timeout`` as a non-negative finite float or raise."""
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ValueError("timeout must be a number")
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("timeout must be finite and >= 0")
        return float(timeout)

    def acquire(self, timeout=None):
        """Acquire the lock, waiting at most ``timeout`` seconds."""
        wait = self.timeout if timeout is None else self._check_timeout(timeout)
        self._manager.acquire(wait)

    def release(self):
        """Release one nesting level held by the calling thread."""
        self._manager.release()

    def __enter__(self):
        """Acquire with the default timeout."""
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        """Release; never swallow the body's exception."""
        self.release()
        return False
