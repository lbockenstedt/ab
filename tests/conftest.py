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
#
# The capture below does NOT assume this conftest is the first thing loaded:
# the function found on tempfile is verified to be the genuine stdlib one
# before it is trusted as "the original". If a prior patch exists at import
# time, we refuse to cement it as the restore target -- the earlier patcher
# owns the restore, and we leave its function in place.
# ---------------------------------------------------------------------------


def _is_stdlib_mkdtemp(fn):
    """True if *fn* is the genuine stdlib ``tempfile.mkdtemp``.

    A monkey-patch (wrapper, mock, or replacement) almost never carries both
    the stdlib ``__module__`` and ``__qualname__``; this makes the
    "no prior patch exists" assumption explicit and checked instead of
    implicit (see the #1066 review follow-up).
    """
    return (getattr(fn, "__module__", None) == "tempfile"
            and getattr(fn, "__qualname__", None) == "mkdtemp")


if _is_stdlib_mkdtemp(tempfile.mkdtemp):
    _orig_mkdtemp = tempfile.mkdtemp
else:
    # Something patched mkdtemp before this conftest was imported. We cannot
    # know the true original from here, so record None and skip the restore
    # rather than "restoring" a patch and making it permanent.
    _orig_mkdtemp = None


def pytest_sessionfinish(session, exitstatus):
    """Restore tempfile.mkdtemp after the test session for hygiene."""
    if _orig_mkdtemp is not None and tempfile.mkdtemp is not _orig_mkdtemp:
        tempfile.mkdtemp = _orig_mkdtemp