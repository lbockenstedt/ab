"""PRReview must run decoupled from run_scan_cycle: a slow PR review must
never block scan_repo_issues / auto_fix, and the launch must be single-flight."""
import ast
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from github import GithubException


ROOT = Path(__file__).resolve().parents[1]


def _extract_functions(filename, names, namespace):
    """Execute the real functions without importing application startup code."""
    tree = ast.parse((ROOT / filename).read_text())
    nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
             and n.name in names]
    assert {n.name for n in nodes} == set(names), "function(s) not found in %s" % filename
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(body=nodes, type_ignores=[]), filename, "exec"), namespace)
    return namespace


def _cycle_namespace(state=None):
    """The hand-built namespace run_scan_cycle executes against (same pattern as
    tests/test_scan_cycle_singleflight.py), with the REAL spawn helper so the
    decoupling is exercised end to end."""
    clock = Mock()
    clock.now.return_value.strftime.side_effect = map(str, count())
    ns = {
        "state": state if state is not None else {"status": "Idle", "available_labels": ["automated-fix"]},
        "main": SimpleNamespace(
            get_monitored_repos=Mock(return_value=["o/r"]),
            verify_production_fixes=Mock(), scan_hub_logs=Mock()),
        "Github": Mock(return_value=SimpleNamespace(
            get_user=Mock(return_value=SimpleNamespace(login="test-bot")))),
        "GithubException": GithubException,
        "load_dotenv": Mock(), "load_config": Mock(return_value={
            "GITHUB_TOKEN": "unused-test-token", "self_log_scan_enabled": False}),
        "load_processed": Mock(return_value={}), "datetime": clock, "time": time,
        "os": SimpleNamespace(getenv=lambda name: None), "logger": Mock(),
        "_label_cache": {"repos": ["o/r"], "at": time.time()},
        "LABEL_DISCOVERY_TTL_S": 1_000_000, "update_task_state": Mock(),
        "scan_self_logs": Mock(), "scan_repo_issues": Mock(),
        "ThreadPoolExecutor": ThreadPoolExecutor, "_SCAN_CYCLE_LOCK": threading.Lock(),
    }
    return ns


@pytest.fixture
def decoupled(monkeypatch):
    """run_scan_cycle + the real spawn_pr_review_scan, with a blocking PR pass."""
    entered, release = threading.Event(), threading.Event()
    calls = []

    def slow_scan(gh, config):
        """Stand in for pr_review.scan_open_prs: block until released."""
        calls.append((gh, config))
        entered.set()
        assert release.wait(15), "test did not release the PR review pass"

    monkeypatch.setitem(sys.modules, "pr_review",
                        SimpleNamespace(scan_open_prs=slow_scan))
    monkeypatch.setitem(sys.modules, "feature_drive",
                        SimpleNamespace(scan_feature_requests=Mock()))
    monkeypatch.setitem(sys.modules, "skills_loader",
                        SimpleNamespace(load_skills=Mock(return_value={})))
    monkeypatch.setitem(sys.modules, "gh_actions_health",
                        SimpleNamespace(outage=Mock(return_value=(False, ""))))
    monkeypatch.setitem(sys.modules, "health_check",
                        SimpleNamespace(scan_health=Mock()))
    ns = _cycle_namespace()
    _extract_functions("workers.py",
                       ["run_scan_cycle", "spawn_pr_review_scan"], ns)
    # The real spawn helper needs its own lock + threading in the namespace.
    ns["_PR_REVIEW_LAUNCH_LOCK"] = threading.Lock()
    ns["threading"] = threading
    return SimpleNamespace(ns=ns, run=ns["run_scan_cycle"],
                           spawn=ns["spawn_pr_review_scan"],
                           entered=entered, release=release, calls=calls)


def test_cycle_returns_promptly_while_pr_review_still_running(decoupled):
    """A multi-hour PR review must not hold the cycle: run_scan_cycle completes
    (and scan_repo_issues runs) while the background PR pass is still blocked."""
    worker = threading.Thread(target=decoupled.run)
    worker.start()
    try:
        assert decoupled.entered.wait(10), "PR review pass never started"
        worker.join(10)
        assert not worker.is_alive(), "run_scan_cycle blocked on the PR review pass"
        assert decoupled.ns["scan_repo_issues"].call_count == 1
        assert decoupled.ns["state"]["status"] == "Idle"
        # The PR pass is STILL running when the cycle finished.
        assert len(decoupled.calls) == 1
    finally:
        decoupled.release.set()
        worker.join(10)


def test_spawn_is_single_flight(decoupled):
    """Overlapping launches coalesce: the second spawn is skipped while the
    first pass is in flight, and the guard releases when it finishes."""
    gh, cfg = Mock(), {"pr_review_enabled": True}
    assert decoupled.spawn(gh, cfg) is True
    assert decoupled.entered.wait(10), "first pass never started"
    # Second launch while the first is still running: skipped, not queued.
    assert decoupled.spawn(gh, cfg) is False
    assert len(decoupled.calls) == 1
    decoupled.release.set()
    # Once the pass finishes the guard is released: a later cycle can spawn.
    deadline = time.time() + 10
    while time.time() < deadline:
        if decoupled.ns["_PR_REVIEW_LAUNCH_LOCK"].acquire(blocking=False):
            decoupled.ns["_PR_REVIEW_LAUNCH_LOCK"].release()
            break
        time.sleep(0.05)
    else:
        pytest.fail("spawn guard never released after the pass finished")
    # The second spawn launches a fresh pass (same blocking stub, released at once
    # via the already-set event) — it must not hang the test.
    assert decoupled.spawn(gh, cfg) is True
    deadline = time.time() + 10
    while time.time() < deadline:
        if decoupled.ns["_PR_REVIEW_LAUNCH_LOCK"].acquire(blocking=False):
            decoupled.ns["_PR_REVIEW_LAUNCH_LOCK"].release()
            break
        time.sleep(0.05)
    else:
        pytest.fail("second pass never finished")


def test_gh_outage_still_suppresses_pr_review(decoupled):
    """Backoff gating is preserved: during a GitHub Actions outage the cycle
    neither runs PR review nor the issue/feature scans."""
    sys.modules["gh_actions_health"].outage = Mock(return_value=(True, "Actions outage"))
    decoupled.run()
    assert decoupled.ns["state"]["status"] == "Backing off: Actions outage"
    assert decoupled.ns["scan_repo_issues"].call_count == 0
    assert len(decoupled.calls) == 0


def test_spawn_is_only_launched_from_run_scan_cycle():
    """Structural pin: the spawn helper's only caller is run_scan_cycle, so the
    pause gating in poller_worker (which skips cycles while state["paused"])
    still governs when PR review can start."""
    tree = ast.parse((ROOT / "workers.py").read_text())
    callers = set()
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for sub in ast.walk(node):
            if (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name)
                    and sub.func.id == "spawn_pr_review_scan"):
                callers.add(node.name)
    assert callers == {"run_scan_cycle"}