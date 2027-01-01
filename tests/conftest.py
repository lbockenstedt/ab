"""Test-wide setup: never start AB's background workers inside pytest.

Importing main starts the updater worker, which hard-resets this checkout to
origin and exits the process to restart -- wiping uncommitted work and killing
the test run."""
import os
import shutil
import tempfile
import threading
import pytest

os.environ["AB_DISABLE_WORKERS"] = "1"

# ---------------------------------------------------------------------------
# Hygiene: never let a pytest run write AB's diagnostic files beside the
# checkout. fix_engine._log_fix_failure appends fix_failures.jsonl beside the
# log, and main.get_log_path() falls back to ./ab.log when its folder is not
# writable -- so without a redirect every test that exercises the fix flow
# (including the o/r placeholder-repo tests) drops records into the repo root
# or, worse, the production log dir. Point the log -- and with it the failure
# log -- at a session temp dir here, at conftest import time, before any test
# module imports main. Tests that monkeypatch LOG_FILE_PATH themselves still
# win for their own duration.
# ---------------------------------------------------------------------------
_PYTEST_LOG_DIR = tempfile.mkdtemp(prefix="ab_pytest_logs_")
os.environ["LOG_FILE_PATH"] = os.path.join(_PYTEST_LOG_DIR, "ab.log")


# ---------------------------------------------------------------------------
# Hygiene: ensure tempfile.mkdtemp is restored after the test session.
#
# Some tests monkey-patch tempfile.mkdtemp (e.g. to redirect temp dirs).
# The monkey-patching is a global side effect that persists after the test
# session if this conftest is ever imported outside a pytest run. A
# session-scoped fixture captures the true original at session start and
# restores it at session end, which is more robust than capturing at import time.
#
# The capture/restore runs under a module lock: a pytest session is
# single-threaded, but the same global is also reachable from
# pytest_sessionfinish and from any threaded harness importing this module,
# where an unguarded `global` mutation would race (#1284 review follow-up).
# ---------------------------------------------------------------------------
_orig_mkdtemp = None
_mkdtemp_lock = threading.Lock()


def _capture_mkdtemp():
    """Record the true tempfile.mkdtemp once; later captures are no-ops."""
    global _orig_mkdtemp
    with _mkdtemp_lock:
        if _orig_mkdtemp is None:
            _orig_mkdtemp = tempfile.mkdtemp


def _restore_mkdtemp():
    """Put tempfile.mkdtemp back to the captured original (idempotent)."""
    global _orig_mkdtemp
    with _mkdtemp_lock:
        if _orig_mkdtemp is not None:
            tempfile.mkdtemp = _orig_mkdtemp


@pytest.fixture(scope="session", autouse=True)
def _save_restore_mkdtemp():
    """Capture the real tempfile.mkdtemp at session start and restore at end."""
    _capture_mkdtemp()
    try:
        yield
    finally:
        _restore_mkdtemp()


def pytest_sessionfinish(session, exitstatus):
    """Restore tempfile.mkdtemp and drop the session log dir after the test session.

    This handles the case where conftest is imported outside a pytest run.
    """
    _restore_mkdtemp()
    shutil.rmtree(_PYTEST_LOG_DIR, ignore_errors=True)
