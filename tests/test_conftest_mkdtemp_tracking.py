"""Unit tests for the mkdtemp tracking/cleanup hygiene in tests/conftest.py.

Covers #1057 (temp directories created via ``tempfile.mkdtemp()`` during the
test session are tracked and cleaned up at session finish and at process exit)
and the #1171 hardening (the process-global wrapper must not interfere with
tests that intentionally check or monkey-patch ``mkdtemp``: it is transparent
via ``functools.wraps``, and ``untracked_mkdtemp()`` suspends tracking for
tests that need mkdtemp to behave exactly like the stdlib).
"""
import inspect
import os
import shutil
import tempfile

import pytest

import conftest


def test_tracking_wrapper_is_installed():
    # mkdtemp was the genuine stdlib symbol at import time, so the tracking
    # wrapper must be installed and the original recorded.
    assert conftest._MKTEMPS_TRACKING_INSTALLED
    assert "mkdtemp" in conftest._ORIG_TEMFILE


def test_mkdtemp_call_is_tracked():
    # A real mkdtemp() call is recorded so cleanup can remove it later.
    saved = conftest._TRACKED_MKTEMPS
    conftest._TRACKED_MKTEMPS = []
    try:
        path = tempfile.mkdtemp(prefix="ab_track_")
        assert os.path.isdir(path)
        assert path in conftest._TRACKED_MKTEMPS
    finally:
        conftest._cleanup_tracked_mkdtemps()
        conftest._TRACKED_MKTEMPS = saved


def test_cleanup_removes_tracked_dirs_and_is_idempotent():
    # Cleanup removes the dirs, empties the list, and a second call (atexit
    # running after pytest_sessionfinish) is a harmless no-op.
    saved = conftest._TRACKED_MKTEMPS
    conftest._TRACKED_MKTEMPS = []
    try:
        path = tempfile.mkdtemp(prefix="ab_cleanup_")
        assert os.path.isdir(path)
        conftest._cleanup_tracked_mkdtemps()
        assert not os.path.exists(path)
        assert conftest._TRACKED_MKTEMPS == []
        conftest._cleanup_tracked_mkdtemps()
        assert conftest._TRACKED_MKTEMPS == []
    finally:
        conftest._TRACKED_MKTEMPS = saved


def test_cleanup_ignores_already_gone_dirs():
    # A tracked dir removed behind the tracker's back must not raise.
    saved = conftest._TRACKED_MKTEMPS
    conftest._TRACKED_MKTEMPS = []
    try:
        path = tempfile.mkdtemp(prefix="ab_gone_")
        shutil.rmtree(path)
        conftest._TRACKED_MKTEMPS.append(path)
        conftest._cleanup_tracked_mkdtemps()
        assert conftest._TRACKED_MKTEMPS == []
    finally:
        conftest._TRACKED_MKTEMPS = saved


def test_install_is_idempotent():
    # Re-installing must not double-wrap or change the active symbol.
    before = tempfile.mkdtemp
    conftest._install_mkdtemp_tracking()
    assert tempfile.mkdtemp is before


def test_sessionfinish_restores_original_over_a_test_patch():
    # A test that leaves mkdtemp patched must still see the genuine original
    # restored at session finish -- the patch never becomes permanent.
    genuine = conftest._ORIG_TEMFILE["mkdtemp"]
    saved_list = conftest._TRACKED_MKTEMPS
    saved_mkdtemp = tempfile.mkdtemp
    conftest._TRACKED_MKTEMPS = []
    try:
        def _patched(*args, **kwargs):
            return genuine(*args, **kwargs)

        tempfile.mkdtemp = _patched
        conftest.pytest_sessionfinish(session=None, exitstatus=0)
        assert tempfile.mkdtemp is genuine
    finally:
        tempfile.mkdtemp = saved_mkdtemp
        conftest._TRACKED_MKTEMPS = saved_list


def test_test_owned_patch_is_not_clobbered_during_session(monkeypatch):
    # #1171: a test that intentionally replaces mkdtemp keeps its own patch
    # for the duration of the test; the conftest wrapper does not overwrite it
    # and the test's call goes to its own function with its own arguments.
    calls = []

    def _own_patch(*args, **kwargs):
        calls.append((args, kwargs))
        return "/unused"

    monkeypatch.setattr(tempfile, "mkdtemp", _own_patch)
    result = tempfile.mkdtemp(prefix="x", dir="/tmp")
    assert result == "/unused"
    assert calls == [((), {"prefix": "x", "dir": "/tmp"})]


def test_wrapper_is_transparent_but_marked():
    # #1171: the tracking wrapper presents itself as the stdlib mkdtemp
    # (functools.wraps: __name__/__module__/__qualname__/__doc__ and a
    # __wrapped__ link inspect.unwrap can follow) while an explicit marker
    # attribute keeps it distinguishable from the genuine symbol.
    wrapper = tempfile.mkdtemp
    assert wrapper.__name__ == "mkdtemp"
    assert wrapper.__module__ == "tempfile"
    assert wrapper.__qualname__ == "mkdtemp"
    assert wrapper.__wrapped__ is conftest._ORIG_TEMFILE["mkdtemp"]
    assert inspect.unwrap(tempfile.mkdtemp) is conftest._ORIG_TEMFILE["mkdtemp"]
    assert getattr(wrapper, "_ab_tracking_wrapper", False)


def test_is_stdlib_symbol_rejects_tracking_wrapper():
    # A transparent wrapper must never be captured as "the original": the
    # marker keeps _is_stdlib_symbol honest even though the wrapper now
    # carries stdlib __module__/__qualname__ (#1171).
    assert not conftest._is_stdlib_symbol(tempfile.mkdtemp, "mkdtemp")
    assert conftest._is_stdlib_symbol(conftest._ORIG_TEMFILE["mkdtemp"], "mkdtemp")


def test_untracked_mkdtemp_skips_tracking_and_cleanup():
    # #1171: inside untracked_mkdtemp() mkdtemp behaves like the stdlib but
    # its dir is not recorded, so session-end cleanup never removes it.
    saved = conftest._TRACKED_MKTEMPS
    conftest._TRACKED_MKTEMPS = []
    path = None
    try:
        with conftest.untracked_mkdtemp():
            path = tempfile.mkdtemp(prefix="ab_untracked_")
            assert os.path.isdir(path)
        assert conftest._TRACKED_MKTEMPS == []
        conftest._cleanup_tracked_mkdtemps()
        # Never tracked -> cleanup must leave it alone.
        assert os.path.isdir(path)
    finally:
        if path is not None:
            shutil.rmtree(path, ignore_errors=True)
        conftest._TRACKED_MKTEMPS = saved


def test_untracked_mkdtemp_resumes_tracking_after_block():
    # Tracking is active again once the block exits.
    saved = conftest._TRACKED_MKTEMPS
    conftest._TRACKED_MKTEMPS = []
    try:
        with conftest.untracked_mkdtemp():
            tempfile.mkdtemp(prefix="ab_suspended_")
        assert conftest._TRACKED_MKTEMPS == []
        path = tempfile.mkdtemp(prefix="ab_resumed_")
        assert path in conftest._TRACKED_MKTEMPS
    finally:
        conftest._cleanup_tracked_mkdtemps()
        conftest._TRACKED_MKTEMPS = saved


def test_untracked_mkdtemp_is_exception_safe_and_nestable():
    # A raise inside the block must still resume tracking when the block
    # exits; nested blocks resume only after the outermost exits.
    with conftest.untracked_mkdtemp():
        with pytest.raises(RuntimeError):
            with conftest.untracked_mkdtemp():
                raise RuntimeError("boom")
        # Inner block exited via exception; the outer block is still active.
        assert conftest._MKTEMP_SUSPEND_DEPTH == 1
    assert conftest._MKTEMP_SUSPEND_DEPTH == 0

    saved = conftest._TRACKED_MKTEMPS
    conftest._TRACKED_MKTEMPS = []
    try:
        path = tempfile.mkdtemp(prefix="ab_after_exc_")
        assert path in conftest._TRACKED_MKTEMPS
    finally:
        conftest._cleanup_tracked_mkdtemps()
        conftest._TRACKED_MKTEMPS = saved


def test_untracked_mkdtemp_passes_args_through_unchanged():
    # Suspension is a pure pass-through: prefix/suffix/dir reach the stdlib.
    path = None
    try:
        with conftest.untracked_mkdtemp():
            path = tempfile.mkdtemp(prefix="ab_args_", suffix="_s")
        assert os.path.basename(path).startswith("ab_args_")
        assert path.endswith("_s")
    finally:
        if path is not None:
            shutil.rmtree(path, ignore_errors=True)