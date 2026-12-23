"""A process must own freshly loaded PR state before authorizing work."""

import os
import subprocess
import sys

import pytest

import main
import app_state
import pr_state_owner as owner


@pytest.fixture
def isolated_owner():
    """Keep the test's lock and process state separate from other tests."""
    monkeypatch = pytest.MonkeyPatch()
    for name, value in (("_phase", "undecided"), ("_owner_pid", None),
                        ("_fd", None), ("_path", None), ("_reason", "not claimed")):
        monkeypatch.setattr(owner, name, value)
    yield
    if owner._fd is not None:
        os.close(owner._fd)
    monkeypatch.undo()


def test_owner_requires_reload_before_authorizing(tmp_path, isolated_owner):
    """Claiming a lock alone cannot authorize an import-time snapshot."""
    with pytest.raises(owner.ReviewStateUnavailable):
        owner.require_owner()
    assert owner.claim_primary(str(tmp_path / "isolated.lock"))
    with pytest.raises(owner.ReviewStateUnavailable):
        owner.require_owner()
    owner.activate()
    owner.require_owner()
    with pytest.raises(owner.ReviewStateUnavailable):
        owner.claim_primary(str(tmp_path / "isolated.lock"))


def test_second_process_never_claims_an_owned_lock(tmp_path, isolated_owner):
    """A competing process cannot activate a stale PR snapshot."""
    lock = str(tmp_path / "isolated.lock")
    assert owner.claim_primary(lock)
    owner.activate()
    code = """
import pr_state_owner as owner, sys
assert not owner.claim_primary(sys.argv[1])
try:
    owner.activate()
except owner.ReviewStateUnavailable:
    pass
else:
    raise AssertionError("non-owner activated")
try:
    owner.claim_primary(sys.argv[1])
except owner.ReviewStateUnavailable:
    pass
else:
    raise AssertionError("non-owner retried ownership")
"""
    subprocess.run([sys.executable, "-c", code, lock], check=True, timeout=10)


def test_replaced_lock_refuses_later_actions(tmp_path, isolated_owner, monkeypatch):
    """A replaced lock file cannot silently split process ownership."""
    lock = tmp_path / "isolated.lock"
    assert owner.claim_primary(str(lock))
    owner.activate()
    lock.unlink()
    lock.write_text("replacement")
    with pytest.raises(owner.ReviewStateUnavailable, match="uncertain"):
        owner.require_owner()
    monkeypatch.setattr(owner.os, "lstat", lambda path: os.fstat(owner._fd))
    with pytest.raises(owner.ReviewStateUnavailable, match="uncertain"):
        owner.require_owner()


def test_symlink_lock_is_rejected(tmp_path, isolated_owner):
    """Refuse a lock path that is a symlink."""
    target = tmp_path / "other"
    target.touch()
    lock = tmp_path / "isolated.lock"
    lock.symlink_to(target)
    assert not owner.claim_primary(str(lock))
    with pytest.raises(owner.ReviewStateUnavailable):
        owner.activate()


def test_forked_process_cannot_use_parent_ownership(tmp_path, isolated_owner, monkeypatch):
    """A child inheriting the descriptor cannot use the parent's cached state."""
    assert owner.claim_primary(str(tmp_path / "isolated.lock"))
    owner.activate()
    monkeypatch.setattr(owner.os, "getpid", lambda: owner._owner_pid + 1)
    with pytest.raises(owner.ReviewStateUnavailable):
        owner.require_owner()


def test_lock_error_is_permanently_read_only(tmp_path, isolated_owner):
    """An unavailable lock must not start work or be acquired later from stale state."""
    assert not owner.claim_primary(str(tmp_path / "missing" / "isolated.lock"))
    with pytest.raises(owner.ReviewStateUnavailable):
        owner.require_owner()
    with pytest.raises(owner.ReviewStateUnavailable):
        owner.claim_primary(str(tmp_path / "isolated.lock"))


def test_worker_claim_reloads_state_before_authorizing(tmp_path, isolated_owner, monkeypatch):
    """A record written after import must replace the stale import-time snapshot."""
    monkeypatch.setattr(main, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(main, "_WORKER_LOCK_PATH", str(tmp_path / "isolated.lock"))
    monkeypatch.setitem(app_state.state, "pr_reviews", {"stale": {}})
    path = tmp_path / "pr_reviews.json"
    path.write_text('{"o/r#1": {"local_hold": {"id": "preserve"}}}')
    assert main._acquire_worker_singleton()
    assert app_state.state["pr_reviews"] == {"o/r#1": {"local_hold": {"id": "preserve"}}}
    owner.require_owner()


def test_corrupt_review_state_never_enables_workers(tmp_path, isolated_owner, monkeypatch):
    """Invalid authority keeps the lock but cannot enable actions or overwrite evidence."""
    monkeypatch.setattr(main, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(main, "_WORKER_LOCK_PATH", str(tmp_path / "isolated.lock"))
    path = tmp_path / "pr_reviews.json"
    path.write_text("{bad")
    assert not main._acquire_worker_singleton()
    with pytest.raises(owner.ReviewStateUnavailable):
        owner.require_owner()
    assert path.read_text() == "{bad"
