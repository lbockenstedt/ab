"""The mkdtemp save/restore hygiene is thread-safe (#1284 review follow-up).

The session fixture in conftest.py captures tempfile.mkdtemp into a module
global and puts it back at session end. A reviewer flagged the unguarded
`global` mutation as not thread-safe; capture/restore now runs under a
module-level lock. These tests pin the contract: capture keeps the first
(true) original, restore always puts that original back, and concurrent
capture/restore calls neither raise nor corrupt the global. One test drives
the mechanism in full isolation with mock sentinels, independent of the
session fixture (#1284 review follow-up).

Run: pytest tests/test_conftest_mkdtemp_hygiene.py -q
"""
import tempfile
import threading
from unittest.mock import Mock

import conftest  # the module pytest already loaded for this session


def test_capture_keeps_first_original_and_restore_roundtrips():
    """A repeated capture is a no-op; restore puts the captured original back."""
    captured = conftest._orig_mkdtemp  # the session fixture captured at start
    assert captured is not None
    conftest._capture_mkdtemp()
    assert conftest._orig_mkdtemp is captured  # second capture changed nothing

    try:
        tempfile.mkdtemp = lambda *a, **k: None  # pretend a test patched it
        conftest._restore_mkdtemp()
        assert tempfile.mkdtemp is captured
    finally:
        conftest._restore_mkdtemp()  # idempotent; leave the true original


def test_capture_restore_roundtrip_in_isolation(monkeypatch):
    """The mechanism is verifiable standalone -- no session fixture involved.

    The tests above observe the session fixture's capture; this one drives
    _capture_mkdtemp/_restore_mkdtemp directly from a pristine global with
    mock sentinels in place of tempfile.mkdtemp, pinning the contract in
    isolation (#1284 review follow-up). It is pure in-memory global mutation
    -- no filesystem or platform behavior -- so the same test gives the same
    signal on every platform, Linux CI included, and needs no skipif.
    """
    first = Mock(name="first_mkdtemp")
    impostor = Mock(name="impostor_mkdtemp")

    saved = conftest._orig_mkdtemp
    conftest._orig_mkdtemp = None  # pristine process: nothing captured yet
    try:
        # First capture records whatever mkdtemp is live at that moment...
        monkeypatch.setattr(tempfile, "mkdtemp", first)
        conftest._capture_mkdtemp()
        assert conftest._orig_mkdtemp is first

        # ...and a second capture never overwrites the recorded original.
        monkeypatch.setattr(tempfile, "mkdtemp", impostor)
        conftest._capture_mkdtemp()
        assert conftest._orig_mkdtemp is first

        # Restore always puts the first-captured original back.
        conftest._restore_mkdtemp()
        assert tempfile.mkdtemp is first

        # Restore is a safe no-op when nothing was ever captured.
        conftest._orig_mkdtemp = None
        conftest._restore_mkdtemp()
        assert tempfile.mkdtemp is first  # the live value is left alone
    finally:
        conftest._orig_mkdtemp = saved  # hand the session's capture back


def test_concurrent_capture_restore_is_serialized():
    """Racing capture/restore calls neither raise nor corrupt the global."""
    captured = conftest._orig_mkdtemp
    errors = []

    def churn():
        try:
            for _ in range(100):
                conftest._capture_mkdtemp()
                tempfile.mkdtemp = lambda *a, **k: None
                conftest._restore_mkdtemp()
        except Exception as exc:  # pragma: no cover - failure path
            errors.append(exc)

    threads = [threading.Thread(target=churn) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    conftest._restore_mkdtemp()  # leave the true original in place
    assert not errors
    assert tempfile.mkdtemp is captured