"""Tests for issue_claims: cross-process flock claims on real temp dirs."""

import multiprocessing
import os
import subprocess
import sys
import threading

import pytest

import issue_claims
from issue_claims import ClaimError, ClaimFatalError, ClaimInheritedError, ClaimManager, canonical_issue_key

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIMEOUT = 30


@pytest.fixture
def root(tmp_path):
    """A canonical existing directory."""
    return os.path.realpath(str(tmp_path))


def _child_try(root, keys, conn):
    """Child process: try to claim keys, report the outcome, then wait to exit."""
    handle, busy = ClaimManager(root).acquire(keys)
    conn.send((handle is not None, busy))
    conn.recv()  # hold until the parent says stop
    if handle:
        handle.close()


def _spawn(root, keys):
    """Start a child that claims keys; return (process, pipe, outcome)."""
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    proc = ctx.Process(target=_child_try, args=(root, keys, child))
    proc.start()
    assert parent.poll(TIMEOUT)
    return proc, parent, parent.recv()


def _stop(proc, conn):
    """Tell the child to finish and join it with a bound."""
    conn.send("stop")
    proc.join(TIMEOUT)
    assert not proc.is_alive()


def test_canonical_key_matches_fix_engine_semantics():
    """Aliases collapse; other namespaces and malformed values are unchanged."""
    assert canonical_issue_key(" Owner/Repo :007") == "owner/repo:7"
    assert canonical_issue_key("noslash:5") == "noslash:5"
    assert canonical_issue_key("owner/repo:abc") == "owner/repo:abc"
    assert canonical_issue_key("plain") == "plain"
    assert canonical_issue_key("pr-fix:owner/repo#5") == "pr-fix:owner/repo#5"


def test_canonical_pr_keys_normalized_per_scope():
    """PR aliases fold case/number within their prefix; scopes stay distinct."""
    assert canonical_issue_key("PR-Fix: Owner/Repo #007") == "pr-fix:owner/repo#7"
    assert canonical_issue_key("pr-review:Owner/REPO#05") == "pr-review:owner/repo#5"
    keys = {
        canonical_issue_key(k)
        for k in ("pr-fix:o/r#5", "pr-review:o/r#5", "o/r:5")
    }
    assert len(keys) == 3
    # Malformed PR shapes are left untouched.
    assert canonical_issue_key("pr-fix:norepo#5") == "pr-fix:norepo#5"
    assert canonical_issue_key("pr-fix:o/r#x") == "pr-fix:o/r#x"
    assert canonical_issue_key("pr-other:O/R#5") == "pr-other:O/R#5"


@pytest.mark.parametrize("prefix", ["pr-fix", "pr-review"])
def test_pr_alias_across_processes_one_owner(root, prefix):
    """Two aliases of the same PR conflict across processes; other scopes do not."""
    handle, busy = ClaimManager(root).acquire([f"{prefix}:Owner/Repo#7"])
    assert handle and busy == []
    proc, conn, (ok, child_busy) = _spawn(root, [f"{prefix.upper()}:owner/repo#007"])
    try:
        assert ok is False and child_busy == [f"{prefix}:owner/repo#7"]
    finally:
        _stop(proc, conn)
    other = "pr-review" if prefix == "pr-fix" else "pr-fix"
    h2, b2 = ClaimManager(root).acquire([f"{other}:owner/repo#7", "owner/repo:7"])
    assert h2 and b2 == []
    h2.close()
    handle.close()


def test_alias_across_processes_one_owner(root):
    """Parent holds one alias; a child using another alias is busy."""
    handle, busy = ClaimManager(root).acquire(["Owner/Repo:5"])
    assert handle and busy == []
    proc, conn, (ok, child_busy) = _spawn(root, ["owner/repo:005"])
    try:
        assert ok is False and child_busy == ["owner/repo:5"]
    finally:
        _stop(proc, conn)
        handle.close()


def test_two_managers_same_process_conflict(root):
    """Independent managers in one process also exclude via flock."""
    a, b = ClaimManager(root), ClaimManager(root)
    h, _ = a.acquire(["o/r:1"])
    h2, busy = b.acquire(["O/R:1"])
    assert h2 is None and busy == ["o/r:1"]
    h.close()
    h3, _ = b.acquire(["o/r:1"])
    assert h3 is not None
    h3.close()


def test_distinct_keys_and_pr_keys_do_not_conflict(root):
    """Different issues, and PR namespace vs issue, are separate claims."""
    m = ClaimManager(root)
    h1, _ = m.acquire(["o/r:1"])
    h2, busy2 = ClaimManager(root).acquire(["o/r:2"])
    h3, busy3 = ClaimManager(root).acquire(["pr-fix:o/r#1"])
    assert h2 and h3 and busy2 == busy3 == []
    for h in (h1, h2, h3):
        h.close()


def test_same_manager_second_acquire_is_busy(root):
    """No nesting: re-acquiring an owned key is busy, even in this manager."""
    m = ClaimManager(root)
    h, _ = m.acquire(["o/r:1"])
    again, busy = m.acquire(["o/r:1"])
    assert again is None and busy == ["o/r:1"]
    h.close()
    h2, _ = m.acquire(["o/r:1"])
    assert h2
    h2.close()


def test_bulk_failure_releases_partial_claims(root):
    """A conflict on a later key leaves no earlier key held."""
    proc, conn, (ok, _) = _spawn(root, ["o/r:9"])
    assert ok
    try:
        m = ClaimManager(root)
        h, busy = m.acquire(["o/r:1", "o/r:9", "o/r:2"])
        assert h is None and busy == ["o/r:9"]
        assert m._owned == {}
        # Earlier keys are free again for another manager.
        h2, busy2 = ClaimManager(root).acquire(["o/r:1", "o/r:2"])
        assert h2 and busy2 == []
        h2.close()
    finally:
        _stop(proc, conn)


def test_duplicate_aliases_in_one_call_acquire_once(root):
    """Aliases within a single bulk call are deduplicated, not self-conflicting."""
    h, busy = ClaimManager(root).acquire(["O/R:1", "o/r:01", "o/r:1"])
    assert h and busy == [] and h.keys == ["o/r:1"]
    h.close()


def test_empty_bulk_is_valid_noop(root):
    """An empty key list returns a usable empty handle."""
    h, busy = ClaimManager(root).acquire([])
    assert h is not None and busy == [] and h.keys == []
    h.close()
    h.close()


def test_handle_close_idempotent_and_context_manager(root):
    """close() twice is safe; with-block releases."""
    m = ClaimManager(root)
    with m.acquire(["o/r:1"])[0] as h:
        assert ClaimManager(root).acquire(["o/r:1"])[0] is None
    h.close()
    h2, _ = ClaimManager(root).acquire(["o/r:1"])
    assert h2
    h2.close()


def test_handle_transfer_to_worker_thread(root):
    """The same handle can be closed by another thread, releasing the claim."""
    m = ClaimManager(root)
    h, _ = m.acquire(["o/r:1"])
    done = threading.Event()

    def worker():
        h.close()
        done.set()

    t = threading.Thread(target=worker)
    t.start()
    assert done.wait(TIMEOUT)
    t.join(TIMEOUT)
    h2, _ = m.acquire(["o/r:1"])
    assert h2
    h2.close()


def test_one_handle_close_does_not_release_other_handle(root):
    """Closing a handle only releases its own keys."""
    m = ClaimManager(root)
    h1, _ = m.acquire(["o/r:1"])
    h2, _ = m.acquire(["o/r:2"])
    h1.close()
    assert ClaimManager(root).acquire(["o/r:2"])[0] is None
    assert list(m._owned) == ["o/r:2"]
    h2.close()


def test_lock_released_when_holder_exits_file_persists(root):
    """After the holder process exits the lock is free; the file stays."""
    proc, conn, (ok, _) = _spawn(root, ["o/r:1"])
    assert ok
    lock_dir = os.path.join(root, issue_claims.LOCK_DIR_NAME)
    files = os.listdir(lock_dir)
    assert len(files) == 1
    assert ClaimManager(root).acquire(["o/r:1"])[0] is None
    proc.kill()  # exit without releasing explicitly
    proc.join(TIMEOUT)
    assert not proc.is_alive()
    h, busy = ClaimManager(root).acquire(["o/r:1"])
    assert h and busy == []
    h.close()
    assert os.listdir(lock_dir) == files
    mode = os.stat(os.path.join(lock_dir, files[0])).st_mode & 0o777
    assert mode == 0o600


def test_subprocess_holder_via_python_exits_cleanly(root):
    """A plain subprocess can hold and release; it is reaped with a bound."""
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from issue_claims import ClaimManager;"
        "h, b = ClaimManager(sys.argv[2]).acquire(['o/r:3']);"
        "print('ok' if h else 'busy', flush=True); sys.stdin.readline()"
    )
    p = subprocess.Popen(
        [sys.executable, "-c", code, REPO_DIR, root],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        assert p.stdout.readline().strip() == "ok"
        assert ClaimManager(root).acquire(["o/r:3"])[0] is None
    finally:
        p.communicate("\n", timeout=TIMEOUT)
    h, _ = ClaimManager(root).acquire(["o/r:3"])
    assert h
    h.close()


@pytest.mark.parametrize("bad", ["", "   ", "a\x00b", None, 5])
def test_malformed_keys_rejected(root, bad):
    """Bad keys raise ValueError and claim nothing."""
    m = ClaimManager(root)
    with pytest.raises(ValueError):
        m.acquire(["o/r:1", bad])
    assert m._owned == {}


def test_bad_roots_fail_explicitly(root, tmp_path):
    """Empty, relative, missing, non-directory and non-canonical roots raise."""
    with pytest.raises(ValueError):
        ClaimManager("")
    with pytest.raises(ValueError):
        ClaimManager("relative/dir")
    with pytest.raises(ValueError):
        ClaimManager(os.path.join(root, "missing"))
    afile = os.path.join(root, "f")
    open(afile, "w").close()
    with pytest.raises(ValueError):
        ClaimManager(afile)
    link = os.path.join(root, "link")
    os.symlink(root, link)
    with pytest.raises(ValueError):
        ClaimManager(link)


def test_lock_dir_must_be_directory(root):
    """A file squatting on the lock directory name is an explicit error."""
    open(os.path.join(root, issue_claims.LOCK_DIR_NAME), "w").close()
    with pytest.raises(OSError):
        ClaimManager(root)


def _lock_path(m, key):
    """Lock file path for a canonical key."""
    return m._path(key)


def test_symlink_lock_target_rejected(root):
    """A symlink in place of the lock file is refused, not followed."""
    m = ClaimManager(root)
    target = os.path.join(root, "victim")
    open(target, "w").close()
    os.symlink(target, _lock_path(m, "o/r:1"))
    with pytest.raises(ClaimError):
        m.acquire(["o/r:1"])
    assert m._owned == {}


def test_non_regular_lock_target_rejected(root):
    """A directory or FIFO at the lock path is refused."""
    m = ClaimManager(root)
    os.mkdir(_lock_path(m, "o/r:1"))
    with pytest.raises(ClaimError):
        m.acquire(["o/r:1"])
    fifo = _lock_path(m, "o/r:2")
    os.mkfifo(fifo)
    with pytest.raises(ClaimError):
        m.acquire(["o/r:2"])
    assert m._owned == {}


def test_open_error_propagates_and_releases_partial(root, monkeypatch):
    """An open failure on a later key raises, never busy/success, leaking nothing."""
    m = ClaimManager(root)
    real_open = os.open
    calls = []

    def flaky(path, *args, **kwargs):
        calls.append(path)
        if len(calls) == 2:
            raise OSError(5, "boom")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(issue_claims.os, "open", flaky)
    with pytest.raises(ClaimError):
        m.acquire(["o/r:1", "o/r:2"])
    monkeypatch.undo()
    assert m._owned == {}
    h, busy = ClaimManager(root).acquire(["o/r:1", "o/r:2"])
    assert h and busy == []
    h.close()


def test_flock_error_propagates_not_busy(root, monkeypatch):
    """A non-contention flock error raises ClaimError."""
    m = ClaimManager(root)

    def bad_flock(fd, op):
        raise OSError(5, "io error")

    monkeypatch.setattr(issue_claims.fcntl, "flock", bad_flock)
    with pytest.raises(ClaimError):
        m.acquire(["o/r:1"])
    monkeypatch.undo()
    assert m._owned == {}
    h, _ = m.acquire(["o/r:1"])
    assert h
    h.close()


def _close_then_raise(monkeypatch, times=1):
    """Make os.close really close the fd, then raise, for the first ``times`` calls."""
    real_close = os.close
    state = {"left": times}

    def flaky_close(fd):
        real_close(fd)
        if state["left"] > 0:
            state["left"] -= 1
            raise OSError(5, "close failed after closing")

    monkeypatch.setattr(issue_claims.os, "close", flaky_close)
    return real_close


def test_close_error_never_retries_reused_fd_number(root, monkeypatch):
    """An errored close is not retried: a reused fd number stays untouched."""
    m = ClaimManager(root)
    h, _ = m.acquire(["o/r:1"])
    key_fd = h._entries[0][1]
    _close_then_raise(monkeypatch)
    with pytest.raises(ClaimFatalError):
        h.close()
    monkeypatch.undo()
    other_fd = os.open(os.devnull, os.O_RDONLY)
    try:
        assert other_fd == key_fd  # lowest free number is reused
        with pytest.raises(ClaimFatalError):
            h.close()  # re-reports the failure; must not touch other_fd
        os.fstat(other_fd)  # still open
        # Key stays registered as potentially held; manager refuses new work.
        assert list(m._owned) == ["o/r:1"]
        with pytest.raises(ClaimFatalError):
            m.acquire(["o/r:2"])
    finally:
        os.close(other_fd)


def test_rollback_close_error_is_fatal_not_busy(root, monkeypatch):
    """A close error while rolling back a busy bulk acquire is explicit and fatal."""
    blocker, _ = ClaimManager(root).acquire(["o/r:2"])
    m = ClaimManager(root)
    _close_then_raise(monkeypatch)
    with pytest.raises(ClaimFatalError):
        m.acquire(["o/r:1", "o/r:2"])  # o/r:2 busy -> rollback -> close raises
    monkeypatch.undo()
    with pytest.raises(ClaimFatalError):
        m.acquire(["o/r:3"])
    with pytest.raises(ClaimFatalError):
        m.acquire([])
    blocker.close()


def test_rollback_close_error_after_open_failure_is_fatal(root, monkeypatch):
    """A close error during rollback of an I/O failure also goes fatal."""
    m = ClaimManager(root)
    real_open = os.open
    calls = []

    def flaky_open(path, *args, **kwargs):
        calls.append(path)
        if len(calls) == 2:
            raise OSError(5, "boom")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(issue_claims.os, "open", flaky_open)
    _close_then_raise(monkeypatch)
    with pytest.raises(ClaimFatalError):
        m.acquire(["o/r:1", "o/r:2"])
    monkeypatch.undo()
    with pytest.raises(ClaimFatalError):
        m.acquire(["o/r:4"])


def test_concurrent_acquire_and_close_wait_for_failed_close(root, monkeypatch):
    """Acquire and a second close cannot succeed before a failing close resolves."""
    m = ClaimManager(root)
    h, _ = m.acquire(["o/r:1"])
    real_close = os.close
    in_close, release = threading.Event(), threading.Event()

    def blocking_close(fd):
        real_close(fd)
        in_close.set()
        assert release.wait(TIMEOUT)
        raise OSError(5, "close failed after closing")

    monkeypatch.setattr(issue_claims.os, "close", blocking_close)
    results = {}

    def run(name, fn):
        try:
            results[name] = ("ok", fn())
        except BaseException as exc:  # recorded for the assertions below
            results[name] = ("err", exc)

    t1 = threading.Thread(target=run, args=("close1", h.close))
    t1.start()
    assert in_close.wait(TIMEOUT)
    t2 = threading.Thread(target=run, args=("close2", h.close))
    t3 = threading.Thread(target=run, args=("acquire", lambda: m.acquire(["o/r:2"])))
    t2.start()
    t3.start()
    t2.join(0.3)
    t3.join(0.3)
    # Both are still blocked behind the unresolved close.
    assert t2.is_alive() and t3.is_alive() and set(results) == set()
    monkeypatch.undo()  # later closes use the real os.close
    release.set()
    for t in (t1, t2, t3):
        t.join(TIMEOUT)
        assert not t.is_alive()
    assert results["close1"][0] == "err" and isinstance(results["close1"][1], ClaimFatalError)
    assert results["close2"][0] == "err" and isinstance(results["close2"][1], ClaimFatalError)
    assert results["acquire"][0] == "err" and isinstance(results["acquire"][1], ClaimFatalError)
    assert list(m._owned) == ["o/r:1"]


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_forked_child_refuses_inherited_manager_and_handle(root):
    """A child forked while another thread holds the locks fails closed, no hang."""
    import select
    import time

    m = ClaimManager(root)
    h, _ = m.acquire(["o/r:1"])
    held, finish = threading.Event(), threading.Event()

    def holder():
        with h._lock, m._mutex:  # these locks are "owned" by a thread the child lacks
            held.set()
            finish.wait(TIMEOUT)

    t = threading.Thread(target=holder)
    t.start()
    assert held.wait(TIMEOUT)
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:  # child: never return into pytest
        code = 1
        try:
            out = []
            for fn in (lambda: m.acquire(["o/r:2"]), h.close, lambda: h.keys):
                try:
                    fn()
                    out.append("ok")
                except ClaimInheritedError:
                    out.append("refused")
            os.write(w, ",".join(out).encode())
            code = 0
        finally:
            os._exit(code)
    os.close(w)
    try:
        ready, _, _ = select.select([r], [], [], TIMEOUT)
        data = os.read(r, 100) if ready else b"timeout"
    finally:
        os.close(r)
        deadline = time.monotonic() + TIMEOUT
        status = None
        while time.monotonic() < deadline:
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                break
            time.sleep(0.01)
        else:
            os.kill(pid, 9)
            os.waitpid(pid, 0)
            status = -1
        finish.set()
        t.join(TIMEOUT)
    assert data == b"refused,refused,refused"
    assert status == 0
    # Parent's claim was untouched by the child, then releases normally.
    assert ClaimManager(root).acquire(["o/r:1"])[0] is None
    h.close()
    h2, _ = ClaimManager(root).acquire(["o/r:1"])
    assert h2
    h2.close()
