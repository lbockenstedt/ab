"""Unit tests for the mkdtemp tracking/cleanup hygiene in tests/conftest.py.

Covers #1057 (temp directories created via ``tempfile.mkdtemp()`` during the
test session are tracked and cleaned up at session finish and at process exit)
and the #1171 hardening (the process-global wrapper must not interfere with
tests that intentionally monkey-patch ``mkdtemp``).
"""
import os
import shutil
import tempfile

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