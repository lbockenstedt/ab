"""Recovery for a failed fix-checkout reset (#1296).

The #1333 diff only logged the failure and raised; if the reset itself is
what's broken in production (stale `.git` lock from a killed git process,
corrupt index), the run still died with no recovery. These tests exercise
`_reset_failed_checkout`'s recovery stages:

1. A real stale `index.lock` makes `git reset --hard` fail for real; the
   helper discards the stale locks/index and the reset then succeeds,
   leaving a pristine tree (tracked edits reverted, untracked files gone).
2. Transient failures are retried with exponential backoff between them.
3. A persistently broken checkout still ends in FixCheckoutResetError after
   a bounded number of attempts — recovery must not turn into an infinite
   retry against a corrupt repo.
4. `_discard_stale_checkout_state` itself: every stale lock name and the
   index are removed and reported; a missing/unusable git dir is a no-op;
   an unremovable file warns and the best-effort sweep continues (rule 9.1
   follow-up: the recovery core had no direct test, only the one real-lock
   integration case above).
5. The #1333 diagnostics: each failed attempt logs the concrete exception
   type and message (with the attempt N/M framing and the issue id), and a
   recovered run logs the discard + recovery info lines.
6. The rule 4 audit guard (#1296 follow-up): the class is raised from
   exactly one audited site -- an AST check fails if a second
   `raise FixCheckoutResetError` appears elsewhere in fix_engine.py.
"""
import os
from types import SimpleNamespace

import git
import pytest

import main  # noqa: F401 -- preserve production import order
import fix_engine
from fix_engine import (FixCheckoutResetError, _GIT_STALE_LOCK_FILES,
                        _discard_stale_checkout_state, _reset_failed_checkout)


class _RecordingLogger:
    """Stand-in for main's logger: captures (level, message) pairs so the
    diagnostic lines the fix added can be asserted without log-file plumbing.
    """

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


def _make_repo(path):
    """A real one-commit repo with a tracked file, for real git failures."""
    repo = git.Repo.init(path)
    with repo.config_writer() as cw:
        cw.set_value("user", "name", "Test")
        cw.set_value("user", "email", "test@example.com")
    with open(os.path.join(path, "tracked.txt"), "w") as f:
        f.write("original\n")
    repo.git.add("tracked.txt")
    repo.git.commit("-m", "initial")
    return repo


def _fake_repo(git_dir, fail_times, error):
    """Stand-in repo whose .git.reset fails `fail_times` times, then works."""
    state = {"reset": 0, "clean": 0}

    def reset(*args):
        state["reset"] += 1
        if state["reset"] <= fail_times:
            raise error
        return ""

    def clean(*args):
        state["clean"] += 1
        return ""

    repo = SimpleNamespace(git_dir=git_dir,
                           git=SimpleNamespace(reset=reset, clean=clean))
    return repo, state


def test_stale_index_lock_is_recovered(tmp_path):
    path = str(tmp_path / "repo")
    repo = _make_repo(path)
    # Dirt a failed parse_and_apply would leave: a tracked edit + junk file.
    with open(os.path.join(path, "tracked.txt"), "a") as f:
        f.write("dirty edit\n")
    with open(os.path.join(path, "untracked.txt"), "w") as f:
        f.write("junk\n")
    # A lock left by a git process that died mid-write: `git reset --hard`
    # fails with a real GitCommandError ("File exists") until it is removed.
    lock = os.path.join(repo.git_dir, "index.lock")
    with open(lock, "w") as f:
        f.write("")
    with pytest.raises(git.GitCommandError):
        repo.git.reset("--hard", "HEAD")  # sanity: the lock really blocks reset

    _reset_failed_checkout(repo, "o/r#1", delay=0)

    assert not os.path.exists(lock), "stale lock must be discarded"
    assert repo.git.status("--porcelain") == "", "tree must be pristine again"


def test_transient_reset_failures_are_retried_with_backoff(tmp_path):
    repo, state = _fake_repo(str(tmp_path), fail_times=2,
                             error=RuntimeError("fatal: simulated failure"))
    sleeps = []
    _reset_failed_checkout(repo, "o/r#2", delay=0.5, sleep=sleeps.append)
    assert state["reset"] == 3
    assert state["clean"] == 1
    assert sleeps == [0.5, 1.0], "exponential backoff between attempts"


def test_persistent_failure_still_raises_after_bounded_attempts(tmp_path):
    repo, state = _fake_repo(str(tmp_path), fail_times=99,
                             error=RuntimeError("fatal: corrupt object"))
    with pytest.raises(FixCheckoutResetError):
        _reset_failed_checkout(repo, "o/r#3", attempts=3, delay=0,
                                sleep=lambda _s: None)
    assert state["reset"] == 3, "attempts are bounded, not infinite"


def test_first_try_success_never_touches_locks_or_sleeps(tmp_path):
    repo, state = _fake_repo(str(tmp_path), fail_times=0,
                             error=RuntimeError("unused"))
    _reset_failed_checkout(repo, "o/r#4", sleep=lambda _s: (_ for _ in ()).throw(
        AssertionError("no backoff on the happy path")))
    assert state["reset"] == 1
    assert state["clean"] == 1


def test_discard_removes_every_stale_lock_and_the_index(tmp_path, monkeypatch):
    """The recovery core, directly: all six lock names plus the index go,
    and the returned/reported names match what was actually removed."""
    git_dir = tmp_path / "gitdir"
    git_dir.mkdir()
    names = list(_GIT_STALE_LOCK_FILES) + ["index"]
    for name in names:
        (git_dir / name).write_text("")
    rec = _RecordingLogger()
    monkeypatch.setattr(fix_engine, "logger", rec)
    repo = SimpleNamespace(git_dir=str(git_dir), git=None)

    removed = _discard_stale_checkout_state(repo, "o/r#5")

    assert removed == names, "every stale lock and the index are reported"
    for name in names:
        assert not (git_dir / name).exists(), f"{name} must be gone"
    discarded = rec.messages("INFO")
    assert any("Discarded stale checkout state for o/r#5" in m for m in discarded)


def test_discard_tolerates_missing_or_unusable_git_dir(tmp_path):
    """No git dir (absent attribute, None, nonexistent path, or a file where
    a directory should be) is a quiet no-op, never a crash."""
    file_as_git_dir = tmp_path / "not-a-dir"
    file_as_git_dir.write_text("")
    for repo in (SimpleNamespace(git=None),  # no git_dir attribute at all
                 SimpleNamespace(git_dir=None, git=None),
                 SimpleNamespace(git_dir=str(tmp_path / "gone"), git=None),
                 SimpleNamespace(git_dir=str(file_as_git_dir), git=None)):
        assert _discard_stale_checkout_state(repo, "o/r#6") == []


def test_discard_survives_unremovable_state_and_warns(tmp_path, monkeypatch):
    """A file that cannot be removed (a directory named `index` ->
    IsADirectoryError, an OSError subclass) must not abort the sweep: the
    removable state still goes, a warning names the problem, no raise."""
    git_dir = tmp_path / "gitdir"
    git_dir.mkdir()
    (git_dir / "index.lock").write_text("")
    (git_dir / "index").mkdir()  # os.remove() on this raises IsADirectoryError
    rec = _RecordingLogger()
    monkeypatch.setattr(fix_engine, "logger", rec)
    repo = SimpleNamespace(git_dir=str(git_dir), git=None)

    removed = _discard_stale_checkout_state(repo, "o/r#7")

    assert removed == ["index.lock"], "best effort: removable state still goes"
    assert not (git_dir / "index.lock").exists()
    warns = rec.messages("WARNING")
    assert len(warns) == 1, "the unremovable file is reported, once"
    assert "o/r#7" in warns[0] and str(git_dir / "index") in warns[0]


def test_reset_failure_logs_exception_type_and_message(tmp_path, monkeypatch):
    """#1333's diagnostics: every failed attempt logs the concrete exception
    type and message with the attempt N/M framing and the issue id, so a
    transient lock and a permanently corrupt repo stay distinguishable."""
    repo, _state = _fake_repo(
        str(tmp_path), fail_times=99,
        error=RuntimeError("fatal: simulated corruption"))
    rec = _RecordingLogger()
    monkeypatch.setattr(fix_engine, "logger", rec)

    with pytest.raises(FixCheckoutResetError):
        _reset_failed_checkout(repo, "o/r#8", attempts=2, delay=0,
                               sleep=lambda _s: None)

    errors = rec.messages("ERROR")
    assert len(errors) == 2, "one ERROR per failed attempt"
    for i, msg in enumerate(errors, start=1):
        assert f"attempt {i}/2" in msg, "the attempt framing is logged"
        assert "RuntimeError" in msg, "the exception TYPE is logged"
        assert "fatal: simulated corruption" in msg, "the exception message is logged"
        assert "o/r#8" in msg, "the issue id is logged"


def test_recovery_logs_discard_and_recovered_lines(tmp_path, monkeypatch):
    """End-to-end over a real stale lock: the run logs what was discarded
    and that the reset recovered on attempt 2/3, then the tree is pristine."""
    path = str(tmp_path / "repo")
    repo = _make_repo(path)
    lock = os.path.join(repo.git_dir, "index.lock")
    with open(lock, "w") as f:
        f.write("")
    rec = _RecordingLogger()
    monkeypatch.setattr(fix_engine, "logger", rec)

    _reset_failed_checkout(repo, "o/r#9", delay=0)

    assert not os.path.exists(lock), "stale lock must be discarded"
    assert repo.git.status("--porcelain") == "", "tree must be pristine again"
    infos = rec.messages("INFO")
    assert any("Discarded stale checkout state for o/r#9" in m for m in infos)
    assert any("recovered on reset attempt 2/3" in m for m in infos)
    assert rec.messages("ERROR"), "the blocking failure is still logged"


def test_fix_checkout_reset_error_is_raised_only_from_the_recovery_helper():
    """The #1296 rule 4 follow-up (fix the class): the recovery contract --
    bounded attempts, stale lock/index discard, per-try diagnostics -- lives
    in _reset_failed_checkout, and the audit found the class raised from no
    other location. This AST guard keeps that true: a second
    `raise FixCheckoutResetError` anywhere in the module is an unaudited copy
    of the contract, so the test fails until the new site is either routed
    through the helper or explicitly reviewed and accounted for here."""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(fix_engine))

    def _raised_class(exc_node):
        """The class name a Raise targets, through `Name` or `Call` forms."""
        if isinstance(exc_node, ast.Name):
            return exc_node.id
        if isinstance(exc_node, ast.Call) and isinstance(exc_node.func, ast.Name):
            return exc_node.func.id
        return None

    def raise_sites(node):
        return [n for n in ast.walk(node)
                if isinstance(n, ast.Raise)
                and _raised_class(getattr(n, "exc", None)) == "FixCheckoutResetError"]

    helper = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef) and n.name == "_reset_failed_checkout")
    everywhere = raise_sites(tree)
    in_helper = raise_sites(helper)
    assert len(everywhere) == len(in_helper) == 1, (
        "FixCheckoutResetError must be raised from exactly one audited site "
        f"(_reset_failed_checkout); found {len(everywhere)} raise site(s) in "
        "fix_engine.py -- a new site is an unaudited copy of the #1296 "
        "recovery contract: route it through the helper, or review it and "
        "adjust this guard")
