"""Resilience for the fix-checkout clone (#1196-class; the dominant fix-pipeline
failure mode).

The main fix clone in process_single_issue used to be a bare
`git.Repo.clone_from(...)` with no disk-capacity guard, no retry, and no way to
tell a full disk from a transient network blip. A clone that failed partway
(left a partial checkout, or died on a full tmpfs) ended the run with a bare
GitCommandError, and a retry just filled the disk again. These tests exercise
`_clone_fix_repo`'s recovery stages:

1. Disk-capacity guard: a filesystem below the free-space floor raises
   CloneDiskSpaceError BEFORE any clone is attempted.
2. Transient clone failures are retried with exponential backoff; a partial
   clone directory is removed between attempts so git's non-empty-destination
   refusal cannot block the retry.
3. A persistent clone failure still ends in a bounded RuntimeError after
   `attempts` tries -- recovery must not turn into an infinite retry.
4. ENOSPC from git ("No space left on device") stops retrying immediately and
   raises CloneDiskSpaceError -- the disk is full, another attempt repeats it.
5. The happy path clones on the first try and never sleeps or discards.
6. The process_single_issue wiring: CloneDiskSpaceError is recorded as a
   distinct `failed` status with failure_kind "clone_disk_full" (not replayed
   as a code failure), and the error class is raised from exactly the audited
   helper site (AST guard, mirroring the #1296 checkout-reset guard).
"""
import os
from types import SimpleNamespace

import git
import pytest

import main  # noqa: F401 -- must precede fix_engine (circular import via main)
import fix_engine
from fix_engine import CloneDiskSpaceError, _clone_fix_repo, _tmp_dir_free_mb


class _RecordingLogger:
    """Stand-in for main's logger: captures (level, message) pairs so the
    diagnostic lines can be asserted without log-file plumbing."""

    def __init__(self):
        self.records = []

    def _log(self, level, msg):
        self.records.append((level, str(msg)))

    def debug(self, msg):
        self._log("DEBUG", msg)

    def info(self, msg):
        self._log("INFO", msg)

    def warning(self, msg):
        self._log("WARNING", msg)

    def error(self, msg):
        self._log("ERROR", msg)

    def messages(self, level):
        return [msg for lvl, msg in self.records if lvl == level]


def _make_origin(path):
    """A real one-commit bare-ish origin repo to clone from."""
    origin = git.Repo.init(path)
    with origin.config_writer() as cw:
        cw.set_value("user", "name", "Test")
        cw.set_value("user", "email", "test@example.com")
    with open(os.path.join(path, "tracked.txt"), "w") as f:
        f.write("original\n")
    origin.git.add("tracked.txt")
    origin.git.commit("-m", "initial")
    origin.git.branch("dev")
    return origin


def _fake_clone(monkeypatch, fail_times, error):
    """Replace git.Repo.clone_from with a stand-in that fails `fail_times`
    times, then succeeds by creating a real repo at `path`. Returns the call
    counter and the list of (url, path, branch) tuples it was called with."""
    calls = []
    state = {"n": 0}

    def fake_clone_from(url, path, branch=None, **kwargs):
        calls.append((url, path, branch))
        state["n"] += 1
        if state["n"] <= fail_times:
            # Leave a partial directory behind, like a real killed clone.
            os.makedirs(path, exist_ok=True)
            with open(os.path.join(path, "partial.txt"), "w") as f:
                f.write("junk\n")
            raise error
        return git.Repo.clone_from  # placeholder; replaced below

    monkeypatch.setattr(fix_engine.git, "Repo",
                        SimpleNamespace(clone_from=fake_clone_from))
    return calls, state


def test_low_disk_raises_before_cloning(tmp_path, monkeypatch):
    """A filesystem below the free-space floor raises CloneDiskSpaceError
    before any clone is attempted."""
    monkeypatch.setattr(fix_engine, "_tmp_dir_free_mb", lambda _p: 100)
    calls, _ = _fake_clone(monkeypatch, fail_times=0, error=RuntimeError("unused"))
    with pytest.raises(CloneDiskSpaceError):
        _clone_fix_repo("https://example.invalid/r.git", str(tmp_path / "repo"),
                        "dev", "o/r#1", min_free_mb=512)
    assert calls == [], "no clone is attempted when the disk is already full"


def test_transient_clone_failures_are_retried_with_backoff(tmp_path, monkeypatch):
    """Two transient failures then success: bounded retries with exponential
    backoff, and each failed attempt's partial directory is discarded so the
    next clone does not hit git's non-empty-destination refusal."""
    origin = _make_origin(str(tmp_path / "origin"))
    # Let attempts 1-2 fail, then delegate to the real clone_from.
    real_clone = git.Repo.clone_from
    state = {"n": 0}

    def flaky_clone(url, path, branch=None, **kwargs):
        state["n"] += 1
        if state["n"] <= 2:
            os.makedirs(path, exist_ok=True)
            with open(os.path.join(path, "partial.txt"), "w") as f:
                f.write("junk\n")
            raise git.GitCommandError("git", 128, "fatal: simulated network blip")
        return real_clone(url, path, branch=branch, **kwargs)

    monkeypatch.setattr(fix_engine.git, "Repo",
                        SimpleNamespace(clone_from=flaky_clone))
    monkeypatch.setattr(fix_engine, "_tmp_dir_free_mb", lambda _p: 5000)
    sleeps = []
    repo = _clone_fix_repo(origin.git_dir, str(tmp_path / "repo"), "dev",
                           "o/r#2", delay=0.5, sleep=sleeps.append)
    assert state["n"] == 3
    assert sleeps == [0.5, 1.0], "exponential backoff between attempts"
    assert os.path.isfile(os.path.join(repo.working_dir, "tracked.txt"))
    assert not os.path.exists(os.path.join(str(tmp_path / "repo"), "partial.txt")), \
        "the partial clone is discarded before the retry"


def test_persistent_clone_failure_still_raises_after_bounded_attempts(tmp_path, monkeypatch):
    """A persistently failing clone ends in a bounded RuntimeError after
    `attempts` tries -- not an infinite retry."""
    monkeypatch.setattr(fix_engine, "_tmp_dir_free_mb", lambda _p: 5000)
    calls, state = _fake_clone(monkeypatch, fail_times=99,
                               error=RuntimeError("fatal: simulated outage"))
    with pytest.raises(RuntimeError) as exc_info:
        _clone_fix_repo("https://example.invalid/r.git", str(tmp_path / "repo"),
                        "dev", "o/r#3", attempts=3, delay=0,
                        sleep=lambda _s: None)
    assert state["n"] == 3, "attempts are bounded, not infinite"
    assert "o/r#3" in str(exc_info.value)
    assert len(calls) == 3


def test_enospc_from_git_stops_retrying_immediately(tmp_path, monkeypatch):
    """ENOSPC from git is not retried: the disk is full, another attempt just
    repeats the failure. CloneDiskSpaceError is raised on the first ENOSPC."""
    monkeypatch.setattr(fix_engine, "_tmp_dir_free_mb", lambda _p: 5000)
    _calls, state = _fake_clone(monkeypatch, fail_times=99,
                                error=git.GitCommandError(
                                    "git", 128,
                                    "error: unable to write pack file: "
                                    "No space left on device"))
    sleeps = []
    with pytest.raises(CloneDiskSpaceError):
        _clone_fix_repo("https://example.invalid/r.git", str(tmp_path / "repo"),
                        "dev", "o/r#4", attempts=3, delay=1.0,
                        sleep=sleeps.append)
    assert state["n"] == 1, "ENOSPC stops retrying on the first occurrence"
    assert sleeps == [], "no backoff when the disk is full"


def test_happy_path_clones_on_first_try_without_sleeping(tmp_path, monkeypatch):
    """A first-try success never sleeps and never discards anything."""
    origin = _make_origin(str(tmp_path / "origin"))
    real_clone = git.Repo.clone_from
    monkeypatch.setattr(fix_engine.git, "Repo",
                        SimpleNamespace(clone_from=real_clone))
    monkeypatch.setattr(fix_engine, "_tmp_dir_free_mb", lambda _p: 5000)
    repo = _clone_fix_repo(origin.git_dir, str(tmp_path / "repo"), "dev",
                           "o/r#5", delay=1.0,
                           sleep=lambda _s: (_ for _ in ()).throw(
                               AssertionError("no backoff on the happy path")))
    assert os.path.isfile(os.path.join(repo.working_dir, "tracked.txt"))


def test_tmp_dir_free_mb_is_none_for_unstatable_path(tmp_path):
    """A path that cannot be stat'd (nonexistent, or a non-directory) yields
    None, never a crash -- the guard then lets the clone proceed."""
    assert _tmp_dir_free_mb(str(tmp_path / "does-not-exist")) is None


def test_clone_disk_full_is_recorded_as_distinct_failure_kind():
    """The process_single_issue wiring: CloneDiskSpaceError is a distinct
    failure kind ("clone_disk_full") that is NOT in the replayable set, so a
    retry is not fed back as a code failure."""
    assert "clone_disk_full" not in fix_engine._REPLAYABLE_FAILURE_KINDS
    import inspect
    src = inspect.getsource(fix_engine.process_single_issue)
    assert "CloneDiskSpaceError" in src, \
        "process_single_issue must handle CloneDiskSpaceError distinctly"
    assert '"clone_disk_full"' in src or "'clone_disk_full'" in src, \
        "the recorded failure_kind must be clone_disk_full"


def test_clone_disk_space_error_is_raised_only_from_the_clone_helper():
    """AST guard mirroring the #1296 checkout-reset guard: CloneDiskSpaceError
    is raised from exactly one audited site (_clone_fix_repo). A second raise
    site is an unaudited copy of the recovery contract."""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(fix_engine))

    def _raised_class(exc_node):
        if isinstance(exc_node, ast.Name):
            return exc_node.id
        if isinstance(exc_node, ast.Call) and isinstance(exc_node.func, ast.Name):
            return exc_node.func.id
        return None

    def raise_sites(node):
        return [n for n in ast.walk(node)
                if isinstance(n, ast.Raise)
                and _raised_class(getattr(n, "exc", None)) == "CloneDiskSpaceError"]

    helper = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef) and n.name == "_clone_fix_repo")
    everywhere = raise_sites(tree)
    in_helper = raise_sites(helper)
    assert len(everywhere) == len(in_helper) == 2, (
        "CloneDiskSpaceError must be raised from exactly two audited sites in "
        f"_clone_fix_repo (low-disk guard + ENOSPC); found {len(everywhere)} "
        "raise site(s) in fix_engine.py -- a new site is an unaudited copy of "
        "the clone-recovery contract: route it through the helper, or review "
        "it and adjust this guard")