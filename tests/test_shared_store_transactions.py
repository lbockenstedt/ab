"""Shared-store transactions: one cross-process lock over history and the receipt journal."""
import errno
import hashlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace as N

import pytest

import main  # noqa: F401 -- preserve production import/re-export order
import app_state as app
import config_store as storage
import local_requests
import state_lock
import workers

REPO = Path(__file__).resolve().parents[1]

# Child process body: bind the real modules to ``root`` then run one workload.
CHILD = r"""
import hashlib, os, sys, time
os.environ["AB_DISABLE_WORKERS"] = "1"
sys.path.insert(0, sys.argv[1])
root, mode, count, tag = sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
import main
import config_store, local_requests
config_store.STATE_FILE = os.path.join(root, "processed_issues.json")
local_requests.PATH = os.path.join(root, "local_requests.json")
open(os.path.join(root, "ready-" + tag), "w").close()
for i in range(count):
    if mode == "history":
        def bump(current, i=i):
            current["counter"]["n"] += 1
            current[tag + ":" + str(i)] = {"status": "fixed"}
        config_store._update_processed(bump)
    else:
        key = hashlib.sha256((tag + str(i)).encode()).hexdigest()
        def add(rows, key=key, i=i):
            rows[key] = {"scope": tag, "task": "fix",
                         "request_id": "%010d-%s" % (i, "c" * 32)}
        local_requests._change(add)
"""


def spawn(root, mode, count, tag):
    """Start one child workload against ``root``."""
    return subprocess.Popen([sys.executable, "-c", CHILD, str(REPO), str(root), mode, str(count), tag],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, cwd=str(REPO))


def finish(procs, timeout=120):
    """Wait for every child; return when all exit 0."""
    for proc in procs:
        _, err = proc.communicate(timeout=timeout)
        assert proc.returncode == 0, err.decode()[-2000:]


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A canonical state root holding history and journal, with a seeded counter record."""
    base = Path(os.path.realpath(tmp_path)) / "state"
    base.mkdir()
    monkeypatch.setattr(storage, "STATE_FILE", str(base / "processed_issues.json"))
    monkeypatch.setattr(local_requests, "PATH", str(base / "local_requests.json"))
    monkeypatch.setattr(app, "state", {})
    monkeypatch.chdir(tmp_path)
    storage.save_processed({"counter": {"status": "failed", "n": 0}})
    return base


def key_for(text):
    """A valid journal key."""
    return hashlib.sha256(text.encode()).hexdigest()


def add_receipt(rows, scope="o/r:1", n=1):
    """Insert one unresolved receipt row."""
    rows[key_for(scope + str(n))] = {"scope": scope, "task": "fix", "request_id": f"{n:010d}-" + "d" * 32}


def run_in_thread(fn, timeout=10):
    """Run ``fn`` in another thread; return (finished, error). A hang means a leaked lock."""
    box = {}

    def target():
        """Capture the outcome."""
        try:
            fn()
        except BaseException as exc:  # noqa: BLE001 - reported to the test
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout)
    return not thread.is_alive(), box.get("error")


def probe_free(root, timeout=0.5):
    """True when another thread can take the shared lock now (nothing holds it)."""
    def grab():
        """Acquire and release with a short timeout."""
        lock = state_lock.StateLock(str(root), timeout=timeout)
        lock.acquire()
        lock.release()
    done, error = run_in_thread(grab)
    return done and error is None


def test_multiprocess_history_and_receipt_writers_lose_nothing(root):
    history = [spawn(root, "history", 15, f"h{i}") for i in range(4)]
    receipts = [spawn(root, "receipt", 15, f"r{i}") for i in range(4)]
    finish(history + receipts)
    saved = json.loads((root / "processed_issues.json").read_text())
    assert saved["counter"]["n"] == 60
    assert {f"h{t}:{i}" for t in range(4) for i in range(15)} <= set(saved)
    rows = json.loads((root / "local_requests.json").read_text())
    assert len(rows) == 60 and {row["scope"] for row in rows.values()} == {f"r{i}" for i in range(4)}


def test_worker_snapshot_transaction_excludes_other_process_receipt_writers(root, monkeypatch):
    """No other process can write a receipt between the worker's snapshot and its commit."""
    app.update_processed(lambda c: c.__setitem__("o/r:1", {"status": "failed", "timestamp": "2026-01-01"}))
    inside, release = threading.Event(), threading.Event()
    real = workers.update_processed

    def paused(mutator):
        """Hold the transaction open after the receipt snapshot was taken."""
        inside.set()
        assert release.wait(30)
        return real(mutator)

    monkeypatch.setattr(workers, "update_processed", paused)
    result = {}
    worker = threading.Thread(target=lambda: result.update(ok=workers._count_retry("o/r:1", {}, {})))
    worker.start()
    assert inside.wait(30)
    child = spawn(root, "receipt", 1, "late")
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            child.wait(timeout=1.5)  # blocked on the shared lock
        assert not (root / "local_requests.json").exists()
    finally:
        release.set()
        worker.join(30)
    finish([child])
    assert result["ok"] is True  # the snapshot saw no receipt, so the charge committed
    assert json.loads((root / "processed_issues.json").read_text())["o/r:1"]["auto_retries"] == 1
    assert len(json.loads((root / "local_requests.json").read_text())) == 1


def test_history_writer_waits_for_a_held_receipt_transaction_in_another_process(root):
    with storage.shared_store_transaction(local_requests.PATH):
        child = spawn(root, "history", 1, "wait")
        with pytest.raises(subprocess.TimeoutExpired):
            child.wait(timeout=1.5)
        assert "wait:0" not in json.loads((root / "processed_issues.json").read_text())
    finish([child])
    assert "wait:0" in json.loads((root / "processed_issues.json").read_text())


def snapshot(*paths):
    """Bytes of each path (None when absent) plus any lock files in their directories."""
    dirs = {Path(p).parent for p in paths}
    return ([Path(p).read_bytes() if Path(p).exists() else None for p in paths],
            sorted(str(d / state_lock.LOCK_FILE_NAME) for d in dirs if (d / state_lock.LOCK_FILE_NAME).exists()))


def test_journal_in_another_directory_fails_closed_without_modifying_either_file(root, tmp_path, monkeypatch):
    other = Path(os.path.realpath(tmp_path)) / "elsewhere"
    other.mkdir()
    journal = other / "local_requests.json"
    journal.write_text("{}")
    monkeypatch.setattr(local_requests, "PATH", str(journal))
    history = root / "processed_issues.json"
    before = snapshot(history, journal)
    with pytest.raises(storage.ProcessedStoreError, match="lock root"):
        local_requests.pending("o/r:1")
    with pytest.raises(storage.ProcessedStoreError):
        local_requests._change(add_receipt)
    with pytest.raises(storage.ProcessedStoreError):
        workers._count_retry("counter", {}, {})
    with pytest.raises(storage.ProcessedStoreError):
        with local_requests._guard():
            pass
    assert snapshot(history, journal) == before  # no file changed, no lock file created in "other"
    assert not (other / state_lock.LOCK_FILE_NAME).exists()


@pytest.mark.parametrize("breakage", ["missing", "symlink", "lock_is_directory", "flock_error"])
def test_unusable_root_or_lock_fails_closed_without_fallback(root, tmp_path, monkeypatch, breakage):
    history, journal = root / "processed_issues.json", root / "local_requests.json"
    journal.write_text("{}")
    before = snapshot(history, journal)
    if breakage == "missing":
        gone = Path(os.path.realpath(tmp_path)) / "gone"
        monkeypatch.setattr(storage, "STATE_FILE", str(gone / "processed_issues.json"))
        monkeypatch.setattr(local_requests, "PATH", str(gone / "local_requests.json"))
    elif breakage == "symlink":
        link = Path(os.path.realpath(tmp_path)) / "link"
        link.symlink_to(root)
        monkeypatch.setattr(storage, "STATE_FILE", str(link / "processed_issues.json"))
        monkeypatch.setattr(local_requests, "PATH", str(link / "local_requests.json"))
    elif breakage == "lock_is_directory":
        (root / state_lock.LOCK_FILE_NAME).unlink()  # the fixture's save created the real file
        (root / state_lock.LOCK_FILE_NAME).mkdir()
        before = snapshot(history, journal)
    else:
        def broken(fd, op):
            """A non-contention flock failure."""
            raise OSError(errno.EIO, "io error")
        monkeypatch.setattr(state_lock, "_flock", broken)
    with pytest.raises(storage.ProcessedStoreError):
        app.update_processed(lambda c: c.clear())
    with pytest.raises(storage.ProcessedStoreError):
        storage.save_processed({})
    with pytest.raises(storage.ProcessedStoreError):
        local_requests.pending("o/r:1")
    with pytest.raises(storage.ProcessedStoreError):
        local_requests._change(add_receipt)
    if breakage != "missing" and breakage != "symlink":
        assert snapshot(history, journal) == before
    assert not (Path(os.path.realpath(tmp_path)) / "gone").exists()


def test_ambiguous_lock_cleanup_is_an_explicit_store_error(root, monkeypatch):
    real_close = state_lock._close_fd

    def close_then_fail(fd):
        """Really close, then report failure: the cleanup state is uncertain."""
        real_close(fd)
        raise OSError(errno.EIO, "close failed")

    monkeypatch.setattr(state_lock, "_close_fd", close_then_fail)
    with pytest.raises(storage.ProcessedStoreError, match="cleanup uncertain"):
        local_requests._change(add_receipt)
    # The root is now refused for this process; no later call reports success.
    monkeypatch.setattr(state_lock, "_close_fd", real_close)
    with pytest.raises(storage.ProcessedStoreError):
        app.update_processed(lambda c: c.clear())


def test_exceptions_release_every_lock(root):
    def boom(current):
        """Fail inside a history callback."""
        current["counter"]["n"] = 99
        raise ValueError("callback failed")

    with pytest.raises(ValueError):
        app.update_processed(boom)
    with pytest.raises(ValueError):
        local_requests._change(lambda rows: (_ for _ in ()).throw(ValueError("edit failed")))
    with pytest.raises(ValueError):
        with storage.shared_store_transaction(local_requests.PATH), local_requests._LOCK:
            raise ValueError("body failed")
    assert probe_free(root)
    assert storage.load_processed()["counter"]["n"] == 0  # nothing from the failed callback
    # A thread that did not take the locks can still run a full transaction.
    done, error = run_in_thread(lambda: app.update_processed(lambda c: c["counter"].update(n=1)))
    assert done and error is None
    done, error = run_in_thread(lambda: local_requests._change(add_receipt))
    assert done and error is None


def test_nested_transactions_are_reentrant_and_release_fully(root):
    def nested():
        """Every layer re-enters the shared lock the worker transaction already holds."""
        with storage.shared_store_transaction(local_requests.PATH):
            with local_requests._guard():
                local_requests._change(add_receipt)
                assert local_requests.pending("o/r:1")
                app.update_processed(lambda c: c["counter"].update(n=5))
                app.recompute_issue_counters()
                local_requests.consume("o/r:1", [])
        with local_requests._guard():
            workers._count_retry("counter", {}, {})

    done, error = run_in_thread(nested)
    assert done and error is None
    assert probe_free(root)
    assert storage.load_processed()["counter"]["n"] == 5


def test_global_lock_order_shared_then_inflight_then_journal_then_processed(root, monkeypatch):
    """The github sync takes the locks in the documented order: another thread cannot interleave."""
    import fix_engine
    order = []

    def spy(name, lock):
        """Record entry to each lock in the order taken."""
        class Spy:
            """Context manager forwarding to ``lock``."""
            def __enter__(self_inner):
                """Log then take."""
                order.append(name)
                return lock.__enter__()

            def __exit__(self_inner, *exc):
                """Release."""
                return lock.__exit__(*exc)
        return Spy()

    real_shared = storage.shared_store_transaction
    monkeypatch.setattr(workers, "shared_store_transaction", lambda path=None: spy("shared", real_shared(path)))
    monkeypatch.setattr(fix_engine, "_inflight_lock", spy("inflight", fix_engine._inflight_lock))
    monkeypatch.setattr(local_requests, "_LOCK", spy("journal", local_requests._LOCK))
    monkeypatch.setattr(app, "_processed_lock", spy("processed", app._processed_lock))
    gh = N(get_repo=lambda name: N(get_issue=lambda n: N(state="open", labels=[])))
    app.update_processed(lambda c: c.__setitem__("o/r:7", {"status": "failed", "timestamp": "2026-01-01"}))
    order.clear()
    workers.sync_github_issue_state(gh, limit=5)
    first = {name: order.index(name) for name in dict.fromkeys(order)}
    assert first["shared"] < first["inflight"] < first["journal"] < first["processed"]


def test_no_network_or_status_call_while_the_shared_lock_is_held(root, monkeypatch):
    seen = []

    def assert_unlocked(label):
        """Called from the 'network': another thread must be able to take the shared lock."""
        seen.append((label, probe_free(root)))

    class Client:
        """A hub client whose every call probes the lock."""

        def request_sync(self, kind, payload, **kwargs):
            """Pretend inference finished."""
            assert_unlocked("request_sync")
            return {"request_state": "done", "status": "SUCCESS"}

    reply = local_requests.complete(Client(), {"task": "fix"}, "o/r:1", 5)
    assert reply["status"] == "SUCCESS"
    # A second turn with an unresolved row goes through the status lookup path.
    local_requests._change(lambda rows: add_receipt(rows, "o/r:2", 2))
    assert local_requests.reconcile("o/r:2", Client()) == "done"
    monkeypatch.setattr(workers, "_get_hub_agent_client", lambda: Client(), raising=False)
    local_requests._change(lambda rows: add_receipt(rows, "o/r:3", 3))
    assert local_requests.unresolved_fix_status() in ("clear", "checking")

    app.update_processed(lambda c: c.__setitem__("o/r:9", {"status": "failed", "timestamp": "2026-01-01"}))

    class Gh:
        """GitHub fake whose lookup probes the lock."""

        def get_repo(self, name):
            """Probe, then answer."""
            assert_unlocked("github")
            return N(get_issue=lambda n: N(state="open", labels=[]))

    workers.sync_github_issue_state(Gh(), limit=5)
    assert len(seen) >= 4 and all(free for _, free in seen), seen


def test_existing_primary_wins_over_a_divergent_cwd_file_and_is_never_blocked(root, tmp_path):
    cwd_file = Path("processed_issues.json")
    cwd_file.write_text('{"legacy": {"status": "failed"}}')
    app.update_processed(lambda c: c["counter"].update(n=3))
    assert storage.load_processed()["counter"]["n"] == 3
    assert cwd_file.read_text() == '{"legacy": {"status": "failed"}}'
    assert "legacy" not in json.loads((root / "processed_issues.json").read_text())
