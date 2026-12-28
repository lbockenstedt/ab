"""Contract test for the tests/conftest.py mkdtemp-restore hygiene (#1169 / #1057).

#1169 (a review follow-up to #1057) flagged that conftest's ``tempfile.mkdtemp``
capture could be left behind as dead code when the restore logic is refactored
-- a ``# noqa``-suppressed unused variable whose replacement silently drops the
session-end restore.  The literal dead line named in #1169 is not present on the
current branch (the capture at tests/conftest.py is live, consumed by
``pytest_sessionfinish``), but the *class* of bug it describes -- a broken or
dead capture/restore path in conftest going unnoticed -- is what this pins.

Contract: after any test monkey-patches ``tempfile.mkdtemp``, conftest's
``pytest_sessionfinish`` hook must put the pre-session symbol back so a global
patch never leaks past the session.  This asserts the hook's observable
behavior, not its internal variable names, so it survives the conftest
hardening tracked in #1131/#1132/#1133/#1163/#1171.

Run: pytest tests/test_conftest_mkdtemp_hygiene.py -q
"""
import importlib.util
import tempfile
from pathlib import Path

_CONFTEST_PATH = Path(__file__).resolve().parent / "conftest.py"


def _load_conftest():
    """Load tests/conftest.py as an isolated module so its hook can be called
    directly.  pytest also auto-loads conftest as a session plugin; this loads
    a second, independent instance (unique module name) to avoid clashing with
    the plugin-registered one."""
    spec = importlib.util.spec_from_file_location(
        "_ab_conftest_under_test", _CONFTEST_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_sessionfinish_restores_patched_mkdtemp(monkeypatch):
    """The hygiene hook must undo a mkdtemp patch back to the pre-session value."""
    before = tempfile.mkdtemp
    mod = _load_conftest()

    def sentinel(*args, **kwargs):
        return None

    monkeypatch.setattr(tempfile, "mkdtemp", sentinel)
    assert tempfile.mkdtemp is sentinel        # precondition: the patch took hold

    mod.pytest_sessionfinish(None, 0)          # exercise the restore hook

    assert tempfile.mkdtemp is before          # contract: restored, not leaked


def test_conftest_exposes_sessionfinish_hook():
    """conftest must define the pytest_sessionfinish hook the contract relies on."""
    mod = _load_conftest()
    hook = getattr(mod, "pytest_sessionfinish", None)
    assert callable(hook), "conftest.py must define pytest_sessionfinish"