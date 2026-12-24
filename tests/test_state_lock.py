"""Tests for the state lock, including real multiprocess use."""

import errno
import json
import os
import subprocess
import sys
import threading
import time

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import state_lock
from state_lock import (
    StateLock,
    StateLockError,
    StateLockFatalError,
    StateLockPathError,
    StateLockTimeout,
)

COUNTER_SCRIPT = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
from state_lock import StateLock
root, n = sys.argv[2], int(sys.argv[3])
lk = StateLock(root, timeout=20)
path = root + "/counter.json"
for _ in range(n):
    with lk:
        with open(path) as f:
            v = json.load(f)["n"]
        time.sleep(0.001)
        with open(path, "w") as f:
            json.dump({"n": v + 1}, f)
"""

HOLD_SCRIPT = """
import os, sys
sys.path.insert(0, sys.argv[1])
from state_lock import StateLock
StateLock(sys.argv[2]).acquire()
print("ready", flush=True)
if sys.argv[3] == "exit":
    os._exit(0)
sys.stdin.read()
"""


@pytest.fixture
def root(tmp_path):
    """A canonical state root (realpath avoids /var -> /private/var on macOS)."""
    d = os.path.realpath(str(tmp_path))
    return d


@pytest.fixture
def children():
    """Track child processes and always kill them at the end."""
    procs = []
    yield procs
    for p in procs:
        if p.poll() is None:
            p.kill()
        p.wait(timeout=10)
        for s in (p.stdin, p.stdout):
            if s:
                s.close()


def _hold(root, mode, children):
    """Start a child that holds the lock; wait until it says ready."""
    p = subprocess.Popen([sys.executable, "-c", HOLD_SCRIPT, REPO, root, mode],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    children.append(p)
    assert p.stdout.readline().strip() == "ready"
    return p


def test_multiprocess_mutual_exclusion(root, children):
    """Four processes doing read-modify-write lose no updates."""
    with open(os.path.join(root, "counter.json"), "w") as f:
        json.dump({"n": 0}, f)
    procs = [subprocess.Popen([sys.executable, "-c", COUNTER_SCRIPT, REPO, root, "25"])
             for _ in range(4)]
    children.extend(procs)
    for p in procs:
        assert p.wait(timeout=60) == 0
    with open(os.path.join(root, "counter.json")) as f:
        assert json.load(f)["n"] == 100


def test_reentrant_nested_and_shared_root(root):
    """Same thread nests on one instance and across instances of one root."""
    a, b = StateLock(root, timeout=0.5), StateLock(root, timeout=0.5)
    with a:
        with a:  # noqa: SIM117
            with b:
                pass
        mgr = a._manager
        assert mgr.owner is not None and mgr.depth == 1
    assert mgr.owner is None and mgr.fd is None and mgr.depth == 0
    assert a._manager is b._manager


def test_lock_file_stable_and_never_unlinked(root):
    """The lock file persists with the same inode across uses."""
    lk = StateLock(root)
    with lk:
        ino = os.stat(os.path.join(root, state_lock.LOCK_FILE_NAME)).st_ino
    with lk:
        pass
    assert os.stat(os.path.join(root, state_lock.LOCK_FILE_NAME)).st_ino == ino


def test_separate_threads_exclude_each_other(root):
    """A second thread waits for the first and times out when held."""
    lk = StateLock(root, timeout=0.2)
    result = {}

    def other():
        """Try to take the lock from another thread."""
        try:
            lk.acquire()
            result["got"] = True
            lk.release()
        except StateLockTimeout:
            result["timeout"] = True

    with lk:
        t = threading.Thread(target=other)
        t.start()
        t.join(5)
    assert result == {"timeout": True}
    t = threading.Thread(target=other)
    t.start()
    t.join(5)
    assert result.get("got")


def test_release_by_non_owner_thread_refused(root):
    """Only the owning thread may release; the lock stays held."""
    lk = StateLock(root)
    errors = []
    with lk:
        def bad():
            """Release from a foreign thread."""
            try:
                lk.release()
            except StateLockError as exc:
                errors.append(exc)
        t = threading.Thread(target=bad)
        t.start()
        t.join(5)
        assert len(errors) == 1
        assert lk._manager.depth == 1
    with pytest.raises(StateLockError):
        lk.release()


def test_cross_process_timeout_then_release_on_exit(root, children):
    """A held lock times out a waiter; killing the holder frees it."""
    p = _hold(root, "wait", children)
    lk = StateLock(root, timeout=0.2)
    start = time.monotonic()
    with pytest.raises(StateLockTimeout):
        lk.acquire()
    assert time.monotonic() - start < 5
    assert lk._manager.owner is None and lk._manager.fd is None
    p.kill()
    p.wait(timeout=10)
    lk.acquire(timeout=5)
    lk.release()


def test_process_exit_releases_lock(root, children):
    """A process that exits without releasing does not keep the lock."""
    p = _hold(root, "exit", children)
    p.wait(timeout=10)
    lk = StateLock(root)
    lk.acquire(timeout=5)
    lk.release()


def test_non_contention_flock_error_cleans_up(root, monkeypatch):
    """A non-EAGAIN flock error raises, closes the fd once, holds nothing."""
    closed = []
    real_close = state_lock._close_fd
    monkeypatch.setattr(state_lock, "_flock",
                        lambda fd, op: (_ for _ in ()).throw(OSError(errno.EIO, "boom")))
    monkeypatch.setattr(state_lock, "_close_fd", lambda fd: (closed.append(fd), real_close(fd)))
    lk = StateLock(root)
    with pytest.raises(StateLockError, match="flock failed"):
        lk.acquire()
    assert len(closed) == 1
    assert lk._manager.owner is None and lk._manager.fatal is None
    monkeypatch.undo()
    with lk:
        pass


def test_close_failure_not_retried_and_fatal(root, monkeypatch):
    """A failed close is attempted once, marks the root fatal, refuses more."""
    calls = []
    real_close = state_lock._close_fd

    def bad_close(fd):
        """Really close, then report failure (fd number is now reusable)."""
        calls.append(fd)
        real_close(fd)
        raise OSError(errno.EIO, "close boom")

    monkeypatch.setattr(state_lock, "_close_fd", bad_close)
    lk = StateLock(root)
    lk.acquire()
    with pytest.raises(StateLockFatalError):
        lk.release()
    assert len(calls) == 1
    assert lk._manager.owner is None
    monkeypatch.undo()
    with pytest.raises(StateLockFatalError):
        StateLock(root).acquire()


def test_unlock_failure_is_fatal_and_closes_once(root, monkeypatch):
    """An unlock error is ambiguous: fatal, one close, future acquire refused."""
    closed = []
    real_flock, real_close = state_lock._flock, state_lock._close_fd
    import fcntl

    def flock(fd, op):
        """Fail only the unlock."""
        if op == fcntl.LOCK_UN:
            raise OSError(errno.EIO, "unlock boom")
        real_flock(fd, op)

    monkeypatch.setattr(state_lock, "_flock", flock)
    monkeypatch.setattr(state_lock, "_close_fd", lambda fd: (closed.append(fd), real_close(fd)))
    lk = StateLock(root)
    lk.acquire()
    with pytest.raises(StateLockFatalError):
        lk.release()
    assert len(closed) == 1
    with pytest.raises(StateLockFatalError):
        lk.acquire()


def test_fd_reuse_not_closed_after_failed_close(root, monkeypatch):
    """After a failed close the same fd number is reused; we never close it."""
    real_close = state_lock._close_fd
    seen = []

    def bad_close(fd):
        """Close for real then fail."""
        seen.append(fd)
        real_close(fd)
        raise OSError(errno.EIO, "boom")

    monkeypatch.setattr(state_lock, "_close_fd", bad_close)
    lk = StateLock(root)
    lk.acquire()
    held_fd = lk._manager.fd
    with pytest.raises(StateLockFatalError):
        lk.release()
    other = os.open(os.path.join(root, "other"), os.O_RDWR | os.O_CREAT)
    try:
        assert other == held_fd  # lowest free descriptor is reused
        with pytest.raises(StateLockFatalError):
            lk.acquire()
        with pytest.raises(StateLockError):
            lk.release()
        assert seen == [held_fd]
        os.fstat(other)  # still open
    finally:
        os.close(other)


@pytest.mark.parametrize("bad", ["relative/dir", "", "/definitely/not/here/xyz"])
def test_root_validation_rejects(bad):
    """Relative and missing roots are refused."""
    with pytest.raises(StateLockPathError):
        StateLock(bad)


def test_root_must_be_canonical_dir(root):
    """Files, symlinks and non-normalized paths are refused."""
    f = os.path.join(root, "file")
    open(f, "w").close()
    with pytest.raises(StateLockPathError):
        StateLock(f)
    os.mkdir(os.path.join(root, "d"))
    os.symlink(os.path.join(root, "d"), os.path.join(root, "link"))
    with pytest.raises(StateLockPathError):
        StateLock(os.path.join(root, "link"))
    with pytest.raises(StateLockPathError):
        StateLock(os.path.join(root, "d", "..", "d"))
    with pytest.raises(StateLockPathError):
        StateLock(123)


def test_bad_timeout_rejected(root):
    """Timeout must be a finite non-negative number."""
    for bad in (-1, float("inf"), float("nan"), "x", True):
        with pytest.raises(ValueError):
            StateLock(root, timeout=bad)


def test_lock_path_symlink_refused(root):
    """A symlinked lock file is refused and nothing stays held."""
    target = os.path.join(root, "target")
    open(target, "w").close()
    os.symlink(target, os.path.join(root, state_lock.LOCK_FILE_NAME))
    lk = StateLock(root)
    with pytest.raises(StateLockPathError):
        lk.acquire()
    assert lk._manager.owner is None


def test_lock_path_directory_and_fifo_refused(root):
    """A directory or FIFO in place of the lock file is refused."""
    path = os.path.join(root, state_lock.LOCK_FILE_NAME)
    os.mkdir(path)
    lk = StateLock(root)
    with pytest.raises(StateLockPathError):
        lk.acquire()
    os.rmdir(path)
    os.mkfifo(path)
    with pytest.raises(StateLockPathError):
        lk.acquire()
    assert lk._manager.owner is None


def test_recycled_thread_ident_is_not_ownership(root):
    """Owner identity is the Thread object, so a dead owner's ident can't be reused.

    Reusing a numeric ident can't be forced portably (patching get_ident breaks
    threading itself), so assert the owner is the exact Thread object and that
    a later thread is not treated as the (dead) owner.
    """
    lk = StateLock(root, timeout=0.2)
    results = []

    def leak():
        """Take the lock and exit without releasing."""
        lk.acquire()

    t = threading.Thread(target=leak)
    t.start()
    t.join(5)
    assert lk._manager.owner is t

    def other():
        """A different thread (same fake ident) must not re-enter."""
        try:
            lk.acquire()
            results.append("entered")
        except StateLockTimeout:
            results.append("timeout")
        try:
            lk.release()
            results.append("released")
        except StateLockError:
            results.append("release refused")

    t2 = threading.Thread(target=other)
    t2.start()
    t2.join(5)
    assert results == ["timeout", "release refused"]
    assert lk._manager.depth == 1  # the dead owner's hold is untouched


def test_forked_child_cannot_use_inherited_lock(root):
    """A child using the pre-fork object neither enters nor unlocks the parent."""
    lk = StateLock(root, timeout=0.3)
    lk.acquire()
    rfd, wfd = os.pipe()
    pid = os.fork()
    if pid == 0:  # child: report outcomes, always _exit
        out = []
        try:
            for name, fn in (("acquire", lk.acquire), ("release", lk.release)):
                try:
                    fn()
                    out.append(name + ":ok")
                except StateLockError:
                    out.append(name + ":refused")
            try:
                StateLock(root, timeout=0.3).acquire()
                out.append("new:entered")
            except StateLockTimeout:
                out.append("new:timeout")
        except BaseException as exc:  # noqa: BLE001
            out.append("error:" + repr(exc))
        os.write(wfd, ",".join(out).encode())
        os._exit(0)
    os.close(wfd)
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            done, _status = os.waitpid(pid, os.WNOHANG)
            if done:
                break
            time.sleep(0.02)
        else:
            os.kill(pid, 9)
            os.waitpid(pid, 0)
            pytest.fail("forked child did not finish")
        report = os.read(rfd, 4096).decode()
    finally:
        os.close(rfd)
    assert report == "acquire:refused,release:refused,new:timeout"
    assert lk._manager.depth == 1  # parent still holds
    lk.release()


def test_forked_child_refuses_when_parent_thread_held_condition(root):
    """A child must fail closed even if the inherited condition is stuck locked."""
    import signal

    lk = StateLock(root, timeout=0.3)
    held, go = threading.Event(), threading.Event()

    def holder():
        """Hold the manager condition until told to let go."""
        with lk._manager.cond:
            held.set()
            go.wait(30)

    worker = threading.Thread(target=holder)
    worker.start()
    pid = None
    rfd = wfd = None
    try:
        assert held.wait(5)
        rfd, wfd = os.pipe()
        pid = os.fork()
        if pid == 0:  # child: never touch the lock beyond the two calls
            signal.alarm(10)  # hard bound if the fix regresses and it hangs
            out = []
            for name, fn in (("acquire", lk.acquire), ("release", lk.release)):
                try:
                    fn()
                    out.append(name + ":ok")
                except StateLockError:
                    out.append(name + ":refused")
            os.write(wfd, ",".join(out).encode())
            os._exit(0)
        os.close(wfd)
        wfd = None
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            done, _status = os.waitpid(pid, os.WNOHANG)
            if done:
                pid = None
                break
            time.sleep(0.02)
        else:
            pytest.fail("forked child hung on the inherited condition")
        assert os.read(rfd, 4096).decode() == "acquire:refused,release:refused"
    finally:
        go.set()
        worker.join(10)
        if pid is not None:  # failure path: kill and reap the child
            os.kill(pid, 9)
            os.waitpid(pid, 0)
        for fd in (rfd, wfd):
            if fd is not None:
                os.close(fd)
