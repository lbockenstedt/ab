"""Exclusive process ownership for the cached PR review state."""

import errno
import fcntl
import os
import stat


class ReviewStateUnavailable(RuntimeError):
    """This process cannot safely authorize or persist PR review work."""


_phase = "undecided"
_owner_pid = None
_fd = None
_path = None
_reason = "ownership has not been established"


def claim_primary(path):
    """Claim the worker lock once; a losing or failed process remains read-only."""
    global _phase, _owner_pid, _fd, _path, _reason
    if _phase != "undecided":
        raise ReviewStateUnavailable("PR state ownership was already decided")
    _phase = "read-only"
    fd = None
    lock_contended = False
    try:
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags, 0o600)
        file_stat = os.fstat(fd)
        path_stat = os.lstat(path)
        if not stat.S_ISREG(file_stat.st_mode) or (
                file_stat.st_dev, file_stat.st_ino) != (path_stat.st_dev, path_stat.st_ino):
            raise OSError("worker lock is not a stable regular file")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            lock_contended = exc.errno in (errno.EAGAIN, errno.EACCES)
            raise
        path_stat = os.lstat(path)
        if (file_stat.st_dev, file_stat.st_ino) != (path_stat.st_dev, path_stat.st_ino):
            raise OSError("worker lock changed during acquisition")
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode("ascii"))
        _fd, _path, _owner_pid = fd, path, os.getpid()
        _phase, _reason = "loading", "PR state has not been reloaded under ownership"
        return True
    except OSError as exc:
        _reason = ("worker lock is held by another process" if lock_contended
                   else f"worker lock unavailable: {exc}")
        if fd is not None:
            os.close(fd)
        return False


def require_loading():
    """Require a newly claimed lock before loading authoritative state."""
    if _phase != "loading" or _owner_pid != os.getpid():
        raise ReviewStateUnavailable(_reason)
    _verify_lock()


def activate():
    """Allow PR work only after the owner has reloaded authoritative state."""
    global _phase, _reason
    require_loading()
    _phase, _reason = "owner", ""


def _verify_lock():
    """Latch read-only if the lock path no longer identifies our descriptor."""
    global _phase, _reason
    try:
        file_stat, path_stat = os.fstat(_fd), os.lstat(_path)
        if (file_stat.st_dev, file_stat.st_ino) != (path_stat.st_dev, path_stat.st_ino):
            raise OSError("worker lock was replaced")
    except OSError as exc:
        _phase, _reason = "read-only", f"PR state ownership is uncertain: {exc}"
        raise ReviewStateUnavailable(_reason) from exc


def require_owner():
    """Refuse PR actions when this process does not own the loaded state."""
    if _phase != "owner" or _owner_pid != os.getpid():
        raise ReviewStateUnavailable(_reason or "PR state belongs to another process")
    _verify_lock()


def reason():
    """Describe why PR state is unavailable in this process."""
    return _reason
