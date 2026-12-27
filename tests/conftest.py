"""Test-wide setup: never start AB's background workers inside pytest.

Importing main starts the updater worker, which hard-resets this checkout to
origin and exits the process to restart -- wiping uncommitted work and killing
the test run."""
import atexit
import contextlib
import functools
import os
import shutil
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

    This conftest's own mkdtemp tracking wrapper is transparent --
    ``functools.wraps`` gives it the stdlib ``__module__``/``__qualname__``
    (#1171) -- so it also carries an explicit marker attribute that excludes
    it here: a wrapper is never "the original", not even our own.
    """
    if getattr(fn, "_ab_tracking_wrapper", False):
        return False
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

# ---------------------------------------------------------------------------
# Hygiene part 2: track and clean up the temp directories created via
# tempfile.mkdtemp() during the test session (#1057), hardened against the
# process-global concern raised in #1171.
#
# The wrapper is a pure pass-through: it records the created path, then
# delegates to the genuine stdlib mkdtemp with identical arguments and
# return value.  It is installed only when mkdtemp was the genuine stdlib
# symbol at import time -- if a prior patch exists, that patcher owns the
# symbol and we neither wrap nor restore over it.
#
# Cleanup is idempotent and error-tolerant (rmtree ignore_errors); it runs
# at pytest_sessionfinish and again at process exit via atexit, so even a
# non-pytest import of this conftest leaves no stray temp dirs behind.
#
# #1171: the wrapper is process-global, so a test that intentionally checks
# mkdtemp behavior must not be silently affected by it.  Two mechanisms:
#
# 1. Transparency -- the wrapper is built with functools.wraps, so it
#    carries the stdlib __name__/__module__/__qualname__/__doc__ and a
#    __wrapped__ link to the genuine symbol (inspect.unwrap sees through
#    it), while an explicit _ab_tracking_wrapper marker keeps it from ever
#    being mistaken for the genuine original (_is_stdlib_symbol).
# 2. Opt-out -- tests that exercise mkdtemp behavior, or that need a
#    directory to outlive the session, run inside untracked_mkdtemp():
#    calls in the block pass straight through to the stdlib and their dirs
#    are not recorded, so session-end cleanup never touches them.
#
# A test that intentionally monkey-patches mkdtemp (e.g. to inject a
# failure) is unaffected: its patch replaces the wrapper for its duration,
# and monkeypatch's undo -- or pytest_sessionfinish -- puts the wrapper or
# the genuine original back.  The wrapper never clobbers a test-owned
# patch, and a test-owned patch never defeats the session-end restore.
# ---------------------------------------------------------------------------

_TRACKED_MKTEMPS = []
_MKTEMPS_TRACKING_INSTALLED = False
# Nesting depth of untracked_mkdtemp() blocks; > 0 means tracking is
# suspended and mkdtemp calls pass through unrecorded.
_MKTEMP_SUSPEND_DEPTH = 0


def _cleanup_tracked_mkdtemps():
    """Remove every temp directory the tracking wrapper recorded.

    Idempotent: each path is removed once and popped, so a second call
    (atexit after pytest_sessionfinish) is a no-op.  Already-gone paths are
    ignored rather than raised.
    """
    while _TRACKED_MKTEMPS:
        path = _TRACKED_MKTEMPS.pop()
        shutil.rmtree(path, ignore_errors=True)


@contextlib.contextmanager
def untracked_mkdtemp():
    """Suspend mkdtemp tracking for the duration of the block (#1171).

    Inside the block ``tempfile.mkdtemp()`` behaves exactly like the stdlib,
    but created directories are not recorded and are therefore never removed
    by session-end cleanup.  Nestable and exception-safe: tracking resumes
    only after every enclosing block has exited.  Use this in tests that
    intentionally check mkdtemp behavior or need a directory that must
    outlive the test session.
    """
    global _MKTEMP_SUSPEND_DEPTH
    _MKTEMP_SUSPEND_DEPTH += 1
    try:
        yield
    finally:
        _MKTEMP_SUSPEND_DEPTH -= 1


def _install_mkdtemp_tracking():
    """Wrap the genuine stdlib mkdtemp to record dirs for later cleanup.

    Idempotent.  A no-op when mkdtemp was not the genuine stdlib symbol at
    import time: a prior patcher owns the symbol, so we leave it alone
    rather than risk wrapping or cementing someone else's patch (#1171).

    The wrapper is transparent (functools.wraps) and honors the
    untracked_mkdtemp() suspension flag: while suspended it is a pure
    pass-through that records nothing (#1171).
    """
    global _MKTEMPS_TRACKING_INSTALLED
    if _MKTEMPS_TRACKING_INSTALLED:
        return
    original = _ORIG_TEMFILE.get("mkdtemp")
    if original is None:
        return
    _MKTEMPS_TRACKING_INSTALLED = True

    @functools.wraps(original)
    def _tracking_mkdtemp(*args, **kwargs):
        if _MKTEMP_SUSPEND_DEPTH:
            # Suspended (#1171): pass through to the stdlib unchanged;
            # the caller owns the directory, session cleanup never sees it.
            return original(*args, **kwargs)
        path = original(*args, **kwargs)
        _TRACKED_MKTEMPS.append(path)
        return path

    # Explicit marker: functools.wraps made the wrapper carry the stdlib
    # __module__/__qualname__, so only this attribute reliably identifies
    # it as ours rather than as the genuine original.
    _tracking_mkdtemp._ab_tracking_wrapper = True

    tempfile.mkdtemp = _tracking_mkdtemp


_install_mkdtemp_tracking()
atexit.register(_cleanup_tracked_mkdtemps)


def pytest_sessionfinish(session, exitstatus):
    """Clean up tracked temp dirs, then restore patched tempfile symbols."""
    _cleanup_tracked_mkdtemps()
    for name, original in _ORIG_TEMFILE.items():
        if getattr(tempfile, name, None) is not original:
            setattr(tempfile, name, original)
