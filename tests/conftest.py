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
    """Point imported history storage at a private canonical directory per test."""
    store = sys.modules.get("config_store")
    if store is not None:
        monkeypatch.setattr(store, "STATE_FILE",
                            os.path.join(os.path.realpath(tmp_path), "processed_issues.json"))
