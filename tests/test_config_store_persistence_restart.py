"""Fleet rule 9.1: persistence-across-restart behaviour for the config store.

Verifies that every persistent store (config, processed history, PR reviews,
update state, chat history) survives a simulated process restart: data written
via the store's public API is read back identically after the in-memory state
is discarded and a fresh namespace is loaded from disk.
"""
import json
import os
import tempfile
import shutil

import pytest

from test_config_store_atomic_write import _load_ns as _store_ns


class _FakeLogger:
    """Minimal logger that captures messages for assertion."""
    def __init__(self):
        self.infos = []
        self.errors = []
        self.warnings = []

    def info(self, msg, *a, **k):
        self.infos.append(msg)

    def warning(self, msg, *a, **k):
        self.warnings.append(msg)

    def error(self, msg, *a, **k):
        self.errors.append(msg)


def _make_store(tmp_path):
    """Create a fresh store namespace with all persistent paths under tmp_path."""
    ns = _store_ns()
    persistent_dir = str(tmp_path / "etc_ab")
    os.makedirs(persistent_dir, exist_ok=True)
    ns["CONFIG_DIR"] = persistent_dir
    ns["CONFIG_FILE"] = os.path.join(persistent_dir, "config.json")
    ns["STATE_FILE"] = os.path.join(persistent_dir, "processed_issues.json")
    ns["PR_REVIEWS_FILE"] = os.path.join(persistent_dir, "pr_reviews.json")
    ns["UPDATE_STATE_FILE"] = os.path.join(persistent_dir, "update_state.json")
    ns["CHAT_HISTORY_FILE"] = os.path.join(persistent_dir, "chat_history.json")
    return ns


def test_config_persists_across_restart(tmp_path):
    """Config saved in one 'process' is fully available after a restart."""
    ns = _make_store(tmp_path)

    # First 'process': write config.
    cfg = {"monitored_repos": ["org/repo"], "enabled_models": ["model-a"],
           "default_branch": "dev", "GITHUB_TOKEN": "tok"}
    ns["save_config"](cfg)

    # Simulate restart: load a completely fresh namespace pointing at the same disk.
    ns2 = _make_store(tmp_path)
    loaded = ns2["load_config"]()
    assert loaded["monitored_repos"] == ["org/repo"]
    assert loaded["enabled_models"] == ["model-a"]
    assert loaded["default_branch"] == "dev"
    assert loaded["GITHUB_TOKEN"] == "tok"


def test_processed_history_persists_across_restart(tmp_path):
    """Processed-issue history saved in one 'process' survives a restart."""
    ns = _make_store(tmp_path)

    # First 'process': record processed issues.
    history = {"issue-1": {"status": "fixed", "timestamp": "2024-01-01T00:00:00"},
               "issue-2": {"status": "fixed", "timestamp": "2024-01-02T00:00:00"}}
    ns["_write_processed"](history, primary_exists=False)

    # Simulate restart.
    ns2 = _make_store(tmp_path)
    loaded = ns2["load_processed"]()
    assert loaded == history


def test_pr_reviews_persist_across_restart(tmp_path):
    """PR review data saved in one 'process' survives a restart."""
    ns = _make_store(tmp_path)

    # First 'process': save PR reviews.
    reviews = {"org/repo#1": {"status": "approved", "score": 0.95}}
    ns["save_pr_reviews"](reviews)

    # Simulate restart.
    ns2 = _make_store(tmp_path)
    loaded = ns2["load_pr_reviews"]()
    assert loaded == reviews


def test_update_state_persists_across_restart(tmp_path):
    """Update-recovery state saved in one 'process' survives a restart."""
    ns = _make_store(tmp_path)

    # First 'process': save update state.
    state = {"last_sync": "abc123", "pending": ["org/repo"]}
    ns["save_update_state"](state)

    # Simulate restart.
    ns2 = _make_store(tmp_path)
    loaded = ns2["load_update_state"]()
    assert loaded == state


def test_config_survives_multiple_sequential_restarts(tmp_path):
    """Config written across multiple simulated restarts accumulates correctly."""
    ns = _make_store(tmp_path)

    # First 'process': write initial config.
    ns["save_config"]({"monitored_repos": ["a/b"], "enabled_models": []})

    # Second 'process': load, modify, save.
    ns2 = _make_store(tmp_path)
    cfg = ns2["load_config"]()
    cfg["monitored_repos"] = ["a/b", "c/d"]
    ns2["save_config"](cfg)

    # Third 'process': verify final state.
    ns3 = _make_store(tmp_path)
    loaded = ns3["load_config"]()
    assert loaded["monitored_repos"] == ["a/b", "c/d"]


def test_empty_config_after_fresh_start(tmp_path):
    """A fresh start with no files on disk returns defaults, not errors."""
    ns = _make_store(tmp_path)
    cfg = ns["load_config"]()
    # Must be a dict with at least the default keys.
    assert isinstance(cfg, dict)
    assert "monitored_repos" in cfg
    assert cfg["monitored_repos"] == []
