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
"""
import os
from types import SimpleNamespace

import git
import pytest

import main  # noqa: F401 -- preserve production import order
import fix_engine
from fix_engine import FixCheckoutResetError, _reset_failed_checkout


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