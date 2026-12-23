"""Test-wide setup: never start AB's background workers inside pytest.

Importing main starts the updater worker, which hard-resets this checkout to
origin and exits the process to restart -- wiping uncommitted work and killing
the test run."""
import os

os.environ["AB_DISABLE_WORKERS"] = "1"
import sys

import pytest


@pytest.fixture(autouse=True)
def isolated_state_root(tmp_path, monkeypatch):
    """Point the shared history and receipt journal at one private directory per test.

    The shared StateLock root is the history's directory, and the journal must be in
    it, so both default to the test's tmp_path. Modules not imported by the test are
    left alone. A test that needs another layout patches both paths itself."""
    store = sys.modules.get("config_store")
    if store is not None:
        monkeypatch.setattr(store, "STATE_FILE", str(tmp_path / "processed_issues.json"))
    journal = sys.modules.get("local_requests")
    if journal is not None:
        monkeypatch.setattr(journal, "PATH", str(tmp_path / "local_requests.json"))
