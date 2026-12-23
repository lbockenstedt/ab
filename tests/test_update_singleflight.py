"""Self-update checks preserve ownership, rollback authority and event-loop responsiveness."""
import ast
import asyncio
import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
import logging
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace as N

import pytest


@pytest.fixture
def activity_guard(monkeypatch):
    """Isolate the process-local gate from other tests."""
    import fix_update_guard
    monkeypatch.setattr(fix_update_guard, "_active", 0)
    monkeypatch.setattr(fix_update_guard, "_barrier", None)
    monkeypatch.setattr(fix_update_guard, "_local", threading.local())
    return fix_update_guard


@pytest.fixture
def updater(tmp_path):
    """Execute the actual updater against fake git/process I/O and a private marker."""
    events, stored, state = [], {"last_known_good_commit": "older", "failed_commits": []}, {}
    scenario = {"kind": "no_change", "remote": "old"}
    repo = N(head=N(commit=N(hexsha="old")))
    marker = tmp_path / "update_pending"

    def reset(flag, target):
        """Record deployment transitions without touching any checkout."""
        events.append(("reset", target))
        if target == "old" and scenario.get("rollback_fail"):
            raise RuntimeError("simulated rollback failure")
        if target == "old" and scenario.get("rollback_noop"):
            return
        repo.head.commit.hexsha = target

    def fetch():
        """Allow a test to pause an owner at the real fetch boundary."""
        events.append("fetch")
        if scenario.get("fetch"):
            scenario["fetch"]()

    def construct(path):
        """Record entry before the updater can read or replace rollback state."""
        events.append("repo")
        if scenario["kind"] == "exception":
            raise RuntimeError("simulated git failure")
        return repo

    def save(data):
        """Keep the saved state separate from each caller's working snapshot."""
        events.append(("save", copy.deepcopy(data)))
        stored.clear()
        stored.update(copy.deepcopy(data))

    class SyntaxProblem(Exception):
        """Represent a compiler rejection without executing repository code."""

    def compile_file(*args, **kwargs):
        """Expose the real syntax-failure exit without invoking a compiler."""
        if scenario["kind"] == "syntax":
            raise SyntaxProblem("simulated syntax failure")

    opened = []

    @contextmanager
    def marker_file(create):
        """Inject each marker I/O failure into old raw and new atomic publication."""
        if scenario.get("marker_fail") == "open":
            raise OSError("marker open failed")
        with create() as file:
            opened.append(file)

            def write(content):
                """Fail after partial output without hiding the file's closed state."""
                if scenario.get("marker_fail") == "write":
                    file.write(content[:1])
                    raise OSError("marker write failed")
                return file.write(content)

            yield N(name=file.name, write=write)
        if scenario.get("marker_fail") == "close":
            raise OSError("marker close failed")

    def publish(source, destination):
        """Expose only a closed complete SHA at the watchdog's observed pathname."""
        events.append(("publish", Path(source).read_text()))
        assert all(file.closed for file in opened)
        assert Path(source).name != "update_pending"
        assert not marker.exists()
        if scenario.get("marker_fail") == "replace":
            raise OSError("marker replace failed")
        os.replace(source, destination)

    def remove(path):
        """Keep failed cleanup visible without deleting files outside the private fixture."""
        if scenario.get("cleanup_fail"):
            raise OSError("marker cleanup failed")
        os.remove(path)

    repo.git = N(reset=reset)
    repo.remotes = N(origin=N(fetch=fetch, pull=lambda: None))
    repo.active_branch = N(tracking_branch=lambda: N(name="origin/work"))
    repo.commit = lambda name: N(hexsha=scenario["remote"])
    repo.is_dirty = lambda **kwargs: False
    fake_os = N(getcwd=lambda: str(tmp_path), path=os.path, stat=os.stat,
                replace=publish, remove=remove,
                walk=lambda path: [(str(tmp_path), [], ["module.py"])])
    ns = {
        "git": N(Repo=construct), "os": fake_os, "state": state,
        "CONFIG_DIR": str(tmp_path), "logger": logging.getLogger("update-test"),
        "load_update_state": lambda: copy.deepcopy(stored), "save_update_state": save,
        "get_version": lambda: "test", "_UPDATE_CHECK_LOCK": threading.Lock(),
        "_UPDATE_RECOVERY_COMMIT": None,
        "datetime": N(now=lambda: datetime(2026, 1, 1, 12)),
        "fix_update_guard": N(begin_update=lambda **kwargs: True,
                              finish_update=lambda outcome: None),
        "local_requests": N(unresolved_fix_status=lambda: "clear"),
        "tempfile": N(NamedTemporaryFile=lambda **kwargs: marker_file(
            lambda: tempfile.NamedTemporaryFile(**kwargs))),
        "open": lambda path, mode: marker_file(lambda: open(path, mode)),
        "py_compile": N(compile=compile_file, PyCompileError=SyntaxProblem),
        "_requirements_changed": lambda *args: scenario["kind"] == "dependency",
        "_sync_dependencies": lambda: (False, "simulated dependency failure"),
    }
    source = Path(__file__).resolve().parents[1] / "workers.py"
    node = next(n for n in ast.parse(source.read_text()).body
                if isinstance(n, ast.FunctionDef) and n.name == "check_for_updates")
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), ns)
    return N(check=ns["check_for_updates"], ns=ns, events=events, stored=stored,
             state=state, scenario=scenario, repo=repo, marker=marker, os=fake_os)


def test_busy_check_cannot_touch_git_or_rollback_state_and_later_check_runs(updater):
    """A second call must not enter the deployment transaction owned by a paused call."""
    entered, release = threading.Event(), threading.Event()

    def pause():
        """Hold exactly one invocation at its fetch boundary."""
        entered.set()
        assert release.wait(5)

    updater.scenario["fetch"] = pause
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(updater.check)
        assert entered.wait(5)
        before = copy.deepcopy(updater.events)
        updater.scenario.pop("fetch")
        try:
            busy = updater.check()
            assert updater.events == before
            assert busy == (False, "Update check already in progress.")
        finally:
            release.set()
        assert first.result(5) == (None, "No updates available.")
    assert updater.check() == (None, "No updates available.")
    assert updater.events.count("repo") == 2


def test_unverified_update_defers_before_overwriting_last_known_good(updater):
    """The durable marker still protects rollback after restart_pending was cleared."""
    updater.marker.write_text("unverified")
    updater.repo.head.commit.hexsha = "unverified"
    updater.state["restart_pending"] = False
    before = copy.deepcopy(updater.stored)
    result = updater.check()
    assert result == (False, "Update deferred: previous update awaiting watchdog verification.")
    assert updater.events == [] and updater.stored == before
    assert updater.marker.read_text() == "unverified"


def test_marker_stat_failure_does_not_authorize_an_update(updater):
    """An inaccessible marker is not evidence that no update is pending."""
    def denied(path):
        """Simulate an unreadable marker directory without changing real permissions."""
        raise PermissionError("marker permission denied")
    updater.os.stat = denied
    result = updater.check()
    assert result[0] is None and "marker permission denied" in result[1]
    assert updater.events == []


@pytest.mark.parametrize("kind", ["exception", "known_bad", "syntax", "dependency", "success"])
def test_each_owner_exit_releases_the_update_guard(updater, kind):
    """Every real success or failure branch must permit a later verified cycle."""
    updater.scenario.update(kind=kind, remote="new")
    if kind == "known_bad":
        updater.stored["failed_commits"] = ["new"]
    first = updater.check()
    assert first[0] is (True if kind == "success" else None)
    if updater.marker.exists():
        updater.marker.unlink()
    updater.scenario.update(kind="no_change", remote=updater.repo.head.commit.hexsha)
    updater.stored["failed_commits"] = []
    assert updater.check() == (None, "No updates available.")


@pytest.mark.parametrize("restart_pending", [False, True])
def test_absent_marker_retains_normal_baseline_updates(updater, restart_pending):
    """A manual restart flag alone must not be confused with an unverified update."""
    updater.state["restart_pending"] = restart_pending
    assert updater.check() == (None, "No updates available.")
    assert updater.stored["last_known_good_commit"] == "old"


def test_manual_update_runs_blocking_checker_off_the_event_loop(caplog):
    """Check thread ownership directly, without a flaky elapsed-time threshold."""
    loop_thread = threading.get_ident()
    called = []

    def check(*, manual=False):
        """Record the execution thread at the synchronous git-work boundary."""
        called.append((threading.get_ident(), manual))
        return None, "No updates available."

    source = Path(__file__).resolve().parents[1] / "routes.py"
    node = next(n for n in ast.parse(source.read_text()).body
                if isinstance(n, ast.AsyncFunctionDef) and n.name == "update_now")
    node.decorator_list = []
    async def require_owner():
        """The isolated route test has no running app owner."""

    ns = {"asyncio": asyncio, "check_for_updates": check, "_require_active_pr_owner": require_owner,
          "logger": logging.getLogger("route-test")}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), ns)
    caplog.set_level(logging.INFO, logger="route-test")
    assert asyncio.run(ns["update_now"]()) == {"status": "success", "message": "No updates available.", "restarting": False}
    # An applied update schedules a restart, which the WebUI covers with its splash.
    ns["check_for_updates"] = lambda **kwargs: (True, "Update found. Restarting...")
    assert asyncio.run(ns["update_now"]())["restarting"] is True
    assert len(called) == 1 and called[0][0] != loop_thread and called[0][1] is True
    assert "Manual update check: Update found. Restarting..." in caplog.text


def test_active_fix_defers_before_any_checkout_io_then_resumes(updater, activity_guard, caplog):
    """A running owner blocks the whole transaction, not just its restart."""
    entered, finish = threading.Event(), threading.Event()

    @activity_guard.track
    def fix():
        """Hold an actual admitted owner until the test releases it."""
        entered.set()
        assert finish.wait(5)

    updater.ns["fix_update_guard"] = activity_guard
    updater.scenario.update(kind="success", remote="new")
    caplog.set_level(logging.INFO, logger="update-test")
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(fix)
        try:
            assert entered.wait(5)
            assert updater.check()[0] is False
            assert updater.events == [] and not updater.marker.exists()
            assert [r.getMessage() for r in caplog.records].count(
                "Update deferred: fix work is active or an update is restarting.") == 1
        finally:
            finish.set()
        future.result(5)
    assert updater.check()[0] is True
    assert updater.marker.read_text() == "new"


def test_update_reservation_blocks_new_admission_until_safe_exit(updater, activity_guard):
    """A fix racing the fetch cannot enter while reset and verification run."""
    fetching, release, attempted, entered = (threading.Event() for _ in range(4))

    def fetch():
        """Pause the update after admission was reserved."""
        fetching.set()
        assert release.wait(5)

    @activity_guard.track
    def fix():
        """Record entry into the protected fix body."""
        entered.set()

    def submit_fix():
        """Expose the fix attempt before waiting on the barrier."""
        attempted.set()
        fix()

    updater.ns["fix_update_guard"] = activity_guard
    updater.scenario["fetch"] = fetch
    with ThreadPoolExecutor(2) as pool:
        update = pool.submit(updater.check)
        try:
            assert fetching.wait(5)
            future = pool.submit(submit_fix)
            assert attempted.wait(5)
            assert not entered.is_set()
        finally:
            release.set()
        assert update.result(5) == (None, "No updates available.")
        future.result(5)
        assert entered.is_set()


def test_fix_cannot_start_during_remote_status_lookup(updater, activity_guard):
    """The idle observation and receipt lookup share the same admission barrier."""
    checking, release, attempted, entered = (threading.Event() for _ in range(4))

    def status():
        """Pause the receipt check while a fix attempts admission."""
        checking.set()
        assert release.wait(5)
        return "clear"

    @activity_guard.track
    def fix():
        """Observe actual entry into fix work."""
        entered.set()

    def attempt():
        """Announce the attempted admission."""
        attempted.set()
        fix()

    updater.ns.update(fix_update_guard=activity_guard,
                      local_requests=N(unresolved_fix_status=status))
    with ThreadPoolExecutor(2) as pool:
        update = pool.submit(updater.check)
        try:
            assert checking.wait(5)
            future = pool.submit(attempt)
            assert attempted.wait(5)
            assert not entered.is_set()
        finally:
            release.set()
        assert update.result(5) == (None, "No updates available.")
        future.result(5)
    assert entered.is_set()


def test_manual_click_waits_for_scheduled_deferral_then_overrides(updater, activity_guard):
    """A click concurrent with a status lookup is not silently discarded."""
    checking, release, attempted = (threading.Event() for _ in range(3))

    def status():
        """Delay and then defer the scheduled check."""
        checking.set()
        assert release.wait(5)
        return "unknown"

    def manual():
        """Run the click on a separate worker thread."""
        attempted.set()
        return updater.check(manual=True)

    updater.ns.update(fix_update_guard=activity_guard,
                      local_requests=N(unresolved_fix_status=status))
    updater.scenario.update(kind="success", remote="new")
    with ThreadPoolExecutor(2) as pool:
        scheduled = pool.submit(updater.check)
        try:
            assert checking.wait(5)
            click = pool.submit(manual)
            assert attempted.wait(5)
        finally:
            release.set()
        assert scheduled.result(5)[0] is False
        assert click.result(5)[0] is True
    assert updater.marker.read_text() == "new"


def test_manual_wait_is_bounded(updater):
    """A stuck update check cannot hold the manual route's worker indefinitely."""
    calls = []

    def busy(**kwargs):
        """Record the lock timeout without a real wait."""
        calls.append(kwargs)
        return False

    updater.ns["_UPDATE_CHECK_LOCK"] = N(acquire=busy)
    assert updater.check(manual=True) == (False, "Update check already in progress.")
    assert calls == [{"timeout": 60}] and updater.events == []


def test_all_concurrent_fixes_must_finish_before_update(updater, activity_guard):
    """One completed owner cannot hide another concurrent live owner."""
    entered = [threading.Event(), threading.Event()]
    finish = [threading.Event(), threading.Event()]

    @activity_guard.track
    def fix(index):
        """Hold this particular owner until released."""
        entered[index].set()
        assert finish[index].wait(5)

    updater.ns["fix_update_guard"] = activity_guard
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(fix, index) for index in range(2)]
        try:
            assert all(event.wait(5) for event in entered)
            finish[0].set()
            futures[0].result(5)
            assert updater.check()[0] is False and updater.events == []
        finally:
            finish[1].set()
        futures[1].result(5)
    assert updater.check() == (None, "No updates available.")


def test_success_keeps_admissions_closed_until_restart(updater, activity_guard):
    """The watchdog may restart immediately after marker publication."""
    attempted, entered = threading.Event(), threading.Event()

    @activity_guard.track
    def fix():
        """Signal only when admitted."""
        entered.set()

    def attempt():
        """Attempt admission while the restart marker is durable."""
        attempted.set()
        fix()

    updater.ns["fix_update_guard"] = activity_guard
    updater.scenario.update(kind="success", remote="new")
    assert updater.check()[0] is True
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(attempt)
        try:
            assert attempted.wait(5)
            assert not entered.is_set()
            assert activity_guard._barrier == "restart"
        finally:
            activity_guard.finish_update("safe")
        future.result(5)
    assert entered.is_set()


@pytest.mark.parametrize("hour,minute,manual,allowed", [
    (1, 59, False, False), (2, 0, False, True), (2, 59, False, True),
    (3, 0, False, False), (12, 0, True, True), (12, 0, False, False),
])
def test_overrides_are_only_manual_or_local_two_am(updater, activity_guard, hour, minute, manual, allowed, caplog):
    """An ordinary scheduled check never inherits the manual override."""
    entered, finish = threading.Event(), threading.Event()

    @activity_guard.track
    def fix():
        """Keep an owner active during the check."""
        entered.set()
        assert finish.wait(5)

    updater.ns.update(fix_update_guard=activity_guard,
                      datetime=N(now=lambda: datetime(2026, 1, 1, hour, minute)))
    updater.scenario.update(kind="success", remote="new")
    updater.ns["local_requests"] = N(unresolved_fix_status=lambda: "unknown")
    caplog.set_level(logging.INFO, logger="update-test")
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(fix)
        try:
            assert entered.wait(5)
            result = updater.check(manual=manual)
            assert result[0] is (True if allowed else False)
            assert bool(updater.events) is allowed
            messages = [r.getMessage() for r in caplog.records]
            assert ("Update deferred: fix work is active or an update is restarting." in messages) is not allowed
            if allowed:
                assert any("New version detected" in msg for msg in messages)
        finally:
            finish.set()
        future.result(5)


@pytest.mark.parametrize("status", ["running", "unknown", "unavailable", "checking"])
def test_uncertain_remote_fix_fails_closed_and_later_resumes(updater, activity_guard, status):
    """Receipt uncertainty does not mutate disk, and a later clear status resumes."""
    updater.ns["fix_update_guard"] = activity_guard
    updater.ns["local_requests"] = N(unresolved_fix_status=lambda: status)
    updater.scenario.update(kind="success", remote="new")
    assert updater.check()[0] is False
    assert updater.events == [] and not updater.marker.exists()
    updater.ns["local_requests"].unresolved_fix_status = lambda: "clear"
    assert updater.check()[0] is True


def test_receipt_read_exception_fails_closed(updater, activity_guard):
    """An unreadable receipt journal cannot be interpreted as no work."""
    def broken():
        """Simulate a corrupt or unavailable journal."""
        raise OSError("receipt unavailable")
    updater.ns.update(fix_update_guard=activity_guard,
                      local_requests=N(unresolved_fix_status=broken))
    assert updater.check()[0] is False
    assert updater.events == [] and activity_guard._barrier is None


def test_failed_rollback_retains_barrier_until_recovered(updater, activity_guard):
    """A failed reset is not safe to reopen to new owners."""
    updater.ns["fix_update_guard"] = activity_guard
    updater.scenario.update(kind="syntax", remote="new", rollback_fail=True)
    assert updater.check()[0] is None
    assert activity_guard._barrier == "recovery"
    updater.scenario.update(kind="no_change", remote="old", rollback_fail=False)
    assert updater.check() == (None, "No updates available.")
    assert activity_guard._barrier is None


def test_nested_and_exceptional_fix_owners_release(activity_guard):
    """Nested work counts once and exceptions always release the admission."""
    @activity_guard.track
    def inner():
        """Check nesting and raise through both owners."""
        assert activity_guard._active == 1
        raise ValueError("failure")

    @activity_guard.track
    def outer():
        """Exercise reentrant admission."""
        inner()

    with pytest.raises(ValueError):
        outer()
    assert activity_guard._active == 0
    assert activity_guard.begin_update()
    activity_guard.finish_update("safe")


def test_stale_processing_history_does_not_block_idle_update(updater, activity_guard):
    """Persisted processing labels do not imply an in-process owner."""
    updater.ns["fix_update_guard"] = activity_guard
    updater.state["processed"] = {"a/b:1": {"status": "processing"}}
    updater.scenario.update(kind="success", remote="new")
    assert updater.check()[0] is True


@pytest.mark.parametrize("module,name", [
    ("fix_engine", "process_single_issue"),
    ("pr_review", "fix_one_pr"),
    ("pr_review", "fix_pr_description"),
    ("pr_remediate", "auto_remediate_pr"),
    ("feature_build", "build_feature"),
])
def test_real_fix_entry_points_obey_barrier(activity_guard, module, name):
    """Every real fix admission waits before reaching its underlying function."""
    import importlib
    import main  # noqa: F401 - initialise the application's existing import cycle
    function = getattr(importlib.import_module(module), name)
    assert hasattr(function, "__wrapped__")
    attempted, finished = threading.Event(), threading.Event()

    def invoke():
        """Missing arguments raise only after the actual admission barrier."""
        attempted.set()
        try:
            function()
        except TypeError:
            finished.set()

    assert activity_guard.begin_update()
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(invoke)
        try:
            assert attempted.wait(5)
            assert not finished.is_set()
        finally:
            activity_guard.finish_update("safe")
        future.result(5)
    assert finished.is_set() and activity_guard._active == 0


@pytest.mark.parametrize("stage", ["open", "write", "close", "replace"])
def test_marker_publication_failure_restores_checkout_before_next_check(updater, stage):
    """Unpublished or partial markers must not authorize restart or a new rollback baseline."""
    updater.scenario.update(kind="success", remote="new", marker_fail=stage)
    result = updater.check()
    assert result[0] is None and "Rolled back to old" in result[1]
    assert updater.repo.head.commit.hexsha == "old"
    assert updater.stored == {"last_known_good_commit": "old", "failed_commits": []}
    assert not updater.state.get("restart_pending")
    assert not updater.marker.exists()
    assert not list(updater.marker.parent.glob("update_pending.*.tmp"))
    assert updater.ns["_UPDATE_RECOVERY_COMMIT"] is None

    updater.scenario.pop("marker_fail")
    assert updater.check()[0] is True
    assert updater.stored["last_known_good_commit"] == "old"
    assert updater.marker.read_text() == "new"
    assert updater.ns["_UPDATE_RECOVERY_COMMIT"] is None


@pytest.mark.parametrize("kind", ["success", "syntax", "dependency"])
def test_failed_rollbacks_cannot_promote_unverified_head_and_recover(updater, kind):
    """Every checkout-owning failure retains its exact recovery target until reset is confirmed."""
    updater.scenario.update(kind=kind, remote="new", marker_fail="open", rollback_fail=True)
    assert updater.check()[0] is None
    assert updater.ns["_UPDATE_RECOVERY_COMMIT"] == "old"
    assert updater.repo.head.commit.hexsha == "new"
    assert updater.stored["last_known_good_commit"] == "old"
    assert not updater.state.get("restart_pending")
    updater.events.clear()

    result = updater.check()
    assert result[0] is None and "recovery failed" in result[1]
    assert updater.events == ["repo", ("reset", "old")]
    assert updater.stored["last_known_good_commit"] == "old"
    updater.scenario.update(kind="no_change", remote="old", rollback_fail=False)
    assert updater.check() == (None, "No updates available.")
    assert updater.ns["_UPDATE_RECOVERY_COMMIT"] is None


def test_recovery_requires_confirmed_head_and_respects_marker_precedence(updater):
    """A no-op reset cannot clear recovery, and a durable verification marker wins."""
    updater.ns["_UPDATE_RECOVERY_COMMIT"] = "old"
    updater.repo.head.commit.hexsha = "new"
    updater.scenario["rollback_noop"] = True
    assert updater.check()[0] is None
    assert updater.ns["_UPDATE_RECOVERY_COMMIT"] == "old"
    updater.marker.write_text("new")
    updater.events.clear()
    assert "watchdog verification" in updater.check()[1]
    assert updater.events == []
    assert updater.ns["_UPDATE_RECOVERY_COMMIT"] == "old"


@pytest.mark.parametrize("head", ["old", "manual"])
def test_recovery_target_pins_external_checkout_behavior(updater, head):
    """Already-restored HEAD needs no recovery reset; other external HEADs are restored."""
    updater.ns["_UPDATE_RECOVERY_COMMIT"] = "old"
    updater.repo.head.commit.hexsha = head
    updater.scenario["remote"] = "old"
    assert updater.check() == (None, "No updates available.")
    assert updater.events.count(("reset", "old")) == (1 if head == "old" else 2)
    assert updater.stored["last_known_good_commit"] == "old"
    assert updater.ns["_UPDATE_RECOVERY_COMMIT"] is None


def test_atomic_marker_failure_cleanup_is_explicit(updater, caplog):
    """A cleanup error is logged and a leftover temp cannot be a watchdog marker."""
    updater.scenario.update(kind="success", remote="new", marker_fail="write", cleanup_fail=True)
    assert updater.check()[0] is None
    assert "marker cleanup failed" in caplog.text
    assert not updater.marker.exists()
    assert updater.repo.head.commit.hexsha == "old"
    assert len(list(updater.marker.parent.glob("update_pending.*.tmp"))) == 1


def _run_worker_once(updater, check):
    """Execute one real worker iteration through its liveness stamp and diagnostics."""
    class StopLoop(Exception):
        """End one real worker iteration after its finally timestamp."""

    def stop(seconds):
        """Terminate outside the worker's catch so timestamp behavior remains real."""
        raise StopLoop

    source = Path(__file__).resolve().parents[1] / "workers.py"
    nodes = [node for node in ast.parse(source.read_text()).body
             if isinstance(node, ast.FunctionDef)
             and node.name in ("updater_worker", "_log_restart_event")]
    ns = updater.ns
    ns.update(check_for_updates=check,
              time=N(sleep=stop), UPDATER_INTERVAL_SECONDS=1)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), ns)
    with pytest.raises(StopLoop):
        ns["updater_worker"]()
    assert updater.stored["last_update_check_ts"]


def test_worker_logs_active_fix_deferral_without_restart_failure(updater, activity_guard, caplog):
    """A suppressed False result still has one INFO log and keeps its heartbeat."""
    updater.ns["fix_update_guard"] = activity_guard
    caplog.set_level(logging.INFO, logger="update-test")

    @activity_guard.track
    def fix():
        """Run one worker cycle while an actual fix owner is active."""
        _run_worker_once(updater, updater.check)

    fix()
    assert [r.getMessage() for r in caplog.records].count(
        "Update deferred: fix work is active or an update is restarting.") == 1
    assert not updater.state.get("restart_log")
    assert "repo" not in updater.events and "fetch" not in updater.events


@pytest.mark.parametrize("updated, expected", [(False, []), (None, ["failed"]), (True, ["ok"])])
def test_worker_intentional_skip_is_not_a_failed_restart(updater, updated, expected):
    """Keep normal skips distinct while preserving existing success/failure logging and liveness."""
    _run_worker_once(updater, lambda: (updated, "test outcome"))
    assert [row["result"] for row in updater.state.get("restart_log", [])] == expected


def test_real_failed_recovery_is_retained_in_worker_diagnostics(updater):
    """A reset that ran and failed must not disappear as an intentional no-work skip."""
    updater.ns["_UPDATE_RECOVERY_COMMIT"] = "old"
    updater.repo.head.commit.hexsha = "new"
    updater.stored["last_known_good_commit"] = "old"
    updater.scenario["rollback_fail"] = True
    _run_worker_once(updater, updater.check)
    log = updater.state.get("restart_log", [])
    assert len(log) == 1
    assert log[0]["result"] == "failed"
    assert "recovery failed" in log[0]["message"]
    assert updater.stored["last_known_good_commit"] == "old"
