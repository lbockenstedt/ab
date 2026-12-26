"""Test-wide setup: never start AB's background workers inside pytest.

Importing main starts the updater worker, which hard-resets this checkout to
origin and exits the process to restart -- wiping uncommitted work and killing
the test run."""
import os
import tempfile

os.environ["AB_DISABLE_WORKERS"] = "1"

# ---------------------------------------------------------------------------
# Hygiene: ensure every tempfile symbol tests may monkey-patch is restored
# after the test session.
#
# Some tests monkey-patch tempfile symbols (mkdtemp, mkstemp,
# TemporaryDirectory, NamedTemporaryFile, ...) e.g. to redirect temp dirs or
# inject failures. Such patching is a global side effect that persists after
# the test session if this conftest is ever imported outside a pytest run. A
# pytest_sessionfinish hook restores the originals for hygiene.
#
# The capture below does NOT assume this conftest is the first thing loaded:
# each symbol found on tempfile is verified to be the genuine stdlib one
# before it is trusted as "the original". If a prior patch exists at import
# time, we refuse to cement it as the restore target -- the earlier patcher
# owns the restore, and we leave its function in place.
# ---------------------------------------------------------------------------

# Every tempfile symbol the test suite is known to (or might) monkey-patch.
_TEMPFILE_SYMBOLS = (
    "mkdtemp",
    "mkstemp",
    "NamedTemporaryFile",
    "TemporaryDirectory",
    "gettempdir",
)


def _is_stdlib_symbol(fn, name):
    """True if *fn* is the genuine stdlib ``tempfile.<name>``.

    A monkey-patch (wrapper, mock, or replacement) almost never carries both
    the stdlib ``__module__`` and ``__qualname__``; this makes the
    "no prior patch exists" assumption explicit and checked instead of
    implicit (see the #1066 review follow-up, #1132, #1133).
    """
    return (getattr(fn, "__module__", None) == "tempfile"
            and getattr(fn, "__qualname__", None) == name)


def _capture_originals():
    """Record the genuine stdlib symbols; skip any already patched at import.

    If something patched a symbol before this conftest was imported, we cannot
    know the true original from here, so we record None for it and skip the
    restore rather than "restoring" a patch and making it permanent.
    """
    originals = {}
    for name in _TEMPFILE_SYMBOLS:
        fn = getattr(tempfile, name, None)
        if fn is not None and _is_stdlib_symbol(fn, name):
            originals[name] = fn
    return originals


_ORIG_TEMFILE = _capture_originals()


def pytest_sessionfinish(session, exitstatus):
    """Restore monkey-patched tempfile symbols after the test session."""
    for name, original in _ORIG_TEMFILE.items():
        if getattr(tempfile, name, None) is not original:
            setattr(tempfile, name, original)
