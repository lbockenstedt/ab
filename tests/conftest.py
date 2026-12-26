"""Test-wide setup: never start AB's background workers inside pytest.

Importing main starts the updater worker, which hard-resets this checkout to
origin and exits the process to restart -- wiping uncommitted work and killing
the test run."""
import os
import tempfile

os.environ["AB_DISABLE_WORKERS"] = "1"


# ---------------------------------------------------------------------------
# Hygiene: ensure tempfile.mkdtemp is restored after the test session.
#
# Some tests monkey-patch tempfile.mkdtemp (e.g. to redirect temp dirs).
# The monkey-patching is a global side effect that persists after the test
# session if this conftest is ever imported outside a pytest run. A
# pytest_sessionfinish hook restores the original for hygiene.
# ---------------------------------------------------------------------------
_orig_mkdtemp = tempfile.mkdtemp


def pytest_sessionfinish(session, exitstatus):
    """Restore tempfile.mkdtemp after the test session for hygiene."""
    tempfile.mkdtemp = _orig_mkdtemp