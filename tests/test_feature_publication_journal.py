"""Feature publication journal: locked read-modify-write, strict load, fail-closed fallback."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import main  # noqa: F401 -- preserve production import order (circular with llm_client)
import config_store as storage

_REPO = Path(__file__).resolve().parents[1]
# Child: retargets the state paths, waits for the go file, then records 40 distinct issues.
_CHILD = r"""
import os, sys, time
root, repo, tag = sys.argv[1:]
sys.path.insert(0, repo)
os.environ["AB_DISABLE_WORKERS"] = "1"
os.environ["LOG_FILE_PATH"] = os.path.join(root, "log-" + tag)
import main, config_store
config_store.STATE_FILE = os.path.join(root, "processed_issues.json")
config_store.FEATURE_JOURNAL_FILE = os.path.join(root, "feature_publications.json")
open(os.path.join(root, "ready-" + tag), "w").close()
deadline = time.monotonic() + 40
while not os.path.exists(os.path.join(root, "go")):
    if time.monotonic() >= deadline:
        raise TimeoutError("parent did not start the writers")
    time.sleep(.005)
for i in range(40):
    if not config_store.record_feature_publication("o/r:" + tag + str(i), {"n": i}):
        raise SystemExit("record_feature_publication reported failure")
"""


def _journal(tmp_path):
    """Return the primary journal path in the test's state root."""
    return tmp_path / "feature_publications.json"


def test_two_processes_recording_different_issues_keep_every_entry(tmp_path):
    """Two concurrent writer processes must not lose each other's entries."""
    root = Path(os.path.realpath(tmp_path))
    env = {**os.environ, "AB_DISABLE_WORKERS": "1"}
    children = [
        subprocess.Popen([sys.executable, "-c", _CHILD, str(root), str(_REPO), tag],
                         cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for tag in ("a", "b")
    ]
    try:
        deadline = time.monotonic() + 40
        while not all((root / ("ready-" + t)).exists() for t in ("a", "b")):
            if time.monotonic() >= deadline or any(c.poll() is not None for c in children):
                break
            time.sleep(.02)
        (root / "go").touch()  # release both writers together
        outputs = [c.communicate(timeout=120) for c in children]
    finally:
        for c in children:
            if c.poll() is None:
                c.kill()
                c.wait()  # reap the killed child so no zombie or open pipe outlives the test
    for child, (_, err) in zip(children, outputs):
        assert child.returncode == 0, err.decode(errors="replace")
    saved = json.loads(_journal(tmp_path).read_text())
    expected = {f"o/r:{t}{i}": {"n": i} for t in ("a", "b") for i in range(40)}
    assert {k: {"n": v["n"]} for k, v in saved.items()} == expected


def test_same_issue_merges_details_and_keeps_other_issues(tmp_path):
    """Recording the same issue again merges details; other issues stay as they were."""
    assert storage.record_feature_publication("o/r:1", {"commit": "abc", "pr": 7}) is True
    assert storage.record_feature_publication("o/r:2", {"commit": "def"}) is True
    assert storage.record_feature_publication("o/r:1", {"pr": 8}) is True

    saved = storage.load_feature_publications()
    assert saved["o/r:1"]["commit"] == "abc"  # earlier key kept
    assert saved["o/r:1"]["pr"] == 8  # new value wins
    assert "recorded_at" in saved["o/r:1"]
    assert saved["o/r:2"]["commit"] == "def"


def test_clear_removes_only_that_issue_and_missing_issue_succeeds(tmp_path):
    """Clearing one issue leaves the others; clearing an absent issue is still success."""
    storage.record_feature_publication("o/r:1", {"commit": "abc"})
    storage.record_feature_publication("o/r:2", {"commit": "def"})

    assert storage.clear_feature_publication("o/r:1") is True
    assert storage.clear_feature_publication("o/r:9") is True
    assert set(storage.load_feature_publications()) == {"o/r:2"}


@pytest.mark.parametrize("payload", [
    "{not json",
    json.dumps(["o/r:1"]),
    json.dumps({"o/r:1": "not-a-record"}),
])
def test_corrupt_journal_fails_closed_and_is_unchanged(tmp_path, payload):
    """An invalid journal is never treated as empty: writes fail and the bytes stay put."""
    journal = _journal(tmp_path)
    journal.write_text(payload)

    with pytest.raises(storage.ProcessedUnreadableError):
        storage.load_feature_publications()
    assert storage.record_feature_publication("o/r:2", {"commit": "x"}) is False
    assert storage.clear_feature_publication("o/r:1") is False
    assert journal.read_text() == payload


def test_uncoordinated_cwd_fallback_fails_closed_and_is_unchanged(tmp_path, monkeypatch):
    """A cwd journal outside the lock root is never read as authority or replaced."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    fallback = elsewhere / "feature_publications.json"
    payload = json.dumps({"o/r:1": {"commit": "abc"}})
    fallback.write_text(payload)
    monkeypatch.chdir(elsewhere)

    with pytest.raises(storage.ProcessedFallbackUncoordinated):
        storage.load_feature_publications()
    assert storage.record_feature_publication("o/r:2", {"commit": "x"}) is False
    assert storage.clear_feature_publication("o/r:1") is False
    assert fallback.read_text() == payload
    assert not _journal(tmp_path).exists()


def test_dangling_symlink_primary_fails_closed_and_is_not_replaced(tmp_path):
    """A dangling symlink at the primary is an existing unreadable path, never absent."""
    journal = _journal(tmp_path)
    os.symlink(tmp_path / "missing-target.json", journal)

    with pytest.raises(storage.ProcessedUnreadableError):
        storage.load_feature_publications()
    assert storage.record_feature_publication("o/r:1", {"commit": "abc"}) is False
    assert storage.clear_feature_publication("o/r:1") is False
    assert os.path.islink(journal)  # the link was not replaced by a new journal
    assert not (tmp_path / "missing-target.json").exists()


def test_dangling_coordinated_fallback_fails_closed_and_is_not_replaced(tmp_path, monkeypatch):
    """A dangling cwd copy inside the lock root fails closed rather than reading as empty."""
    monkeypatch.setattr(storage, "FEATURE_JOURNAL_FILE", str(tmp_path / "primary.json"))
    fallback = tmp_path / "feature_publications.json"
    os.symlink(tmp_path / "missing-target.json", fallback)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(storage.ProcessedUnreadableError):
        storage.load_feature_publications()
    assert storage.record_feature_publication("o/r:2", {"commit": "x"}) is False
    assert os.path.islink(fallback)
    assert not (tmp_path / "primary.json").exists()


def test_load_waits_for_the_shared_store_lock(tmp_path):
    """A load taken while another writer holds the lock waits for it, then reads."""
    import threading

    storage.record_feature_publication("o/r:1", {"commit": "abc"})
    result = {}
    with storage.shared_store_transaction(storage.FEATURE_JOURNAL_FILE):
        reader = threading.Thread(
            target=lambda: result.update(data=storage.load_feature_publications()))
        reader.start()
        reader.join(0.3)
        assert reader.is_alive()  # blocked while the lock is held elsewhere
    reader.join(30)
    assert set(result["data"]) == {"o/r:1"}


def test_unexpected_error_in_mutation_still_propagates(tmp_path, monkeypatch):
    """Only expected storage/serialization failures become False; a bug is not hidden."""
    def boom(path, data, **kwargs):
        """Simulate a programming error inside the writer."""
        raise RuntimeError("bug")

    monkeypatch.setattr(storage, "_atomic_write_json", boom)
    with pytest.raises(RuntimeError):
        storage.record_feature_publication("o/r:1", {"commit": "abc"})


def test_missing_primary_without_fallback_is_empty(tmp_path, monkeypatch):
    """No journal anywhere reads as empty, and the first record creates the primary."""
    monkeypatch.chdir(tmp_path)
    assert storage.load_feature_publications() == {}
    assert storage.record_feature_publication("o/r:1", {"commit": "abc"}) is True
    assert set(json.loads(_journal(tmp_path).read_text())) == {"o/r:1"}


def test_coordinated_cwd_fallback_is_authority(tmp_path, monkeypatch):
    """A cwd journal inside the lock root is authority while the primary is absent."""
    primary = tmp_path / "primary.json"
    monkeypatch.setattr(storage, "FEATURE_JOURNAL_FILE", str(primary))
    (tmp_path / "feature_publications.json").write_text(json.dumps({"o/r:1": {"commit": "abc"}}))
    monkeypatch.chdir(tmp_path)

    assert storage.load_feature_publications() == {"o/r:1": {"commit": "abc"}}


def test_journal_writes_are_durable(tmp_path, monkeypatch):
    """Both record and clear publish with durable=True, as the history writer does."""
    calls = []
    real_write = storage._atomic_write_json

    def spy(path, data, **kwargs):
        """Record the write flags, then perform the real atomic write."""
        calls.append((path, kwargs))
        return real_write(path, data, **kwargs)

    monkeypatch.setattr(storage, "_atomic_write_json", spy)
    assert storage.record_feature_publication("o/r:1", {"commit": "abc"}) is True
    assert storage.clear_feature_publication("o/r:1") is True

    assert [c[0] for c in calls] == [storage.FEATURE_JOURNAL_FILE] * 2
    assert all(c[1].get("durable") is True for c in calls)


def test_failed_write_reports_false_and_keeps_previous_journal(tmp_path, monkeypatch):
    """A failed publish is logged and reported as False; the previous journal survives."""
    storage.record_feature_publication("o/r:1", {"commit": "abc"})
    before = _journal(tmp_path).read_text()

    def boom(path, data, **kwargs):
        """Simulate a disk failure during the atomic write."""
        raise OSError("disk full")

    monkeypatch.setattr(storage, "_atomic_write_json", boom)
    assert storage.record_feature_publication("o/r:2", {"commit": "def"}) is False
    assert storage.clear_feature_publication("o/r:1") is False
    assert _journal(tmp_path).read_text() == before
    assert not hasattr(storage, "save_feature_publications")
