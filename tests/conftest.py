"""Test-wide setup: never start AB's background workers inside pytest.

Importing main starts the updater worker, which hard-resets this checkout to
origin and exits the process to restart -- wiping uncommitted work and killing
the test run."""
import os
import tempfile

os.environ["AB_DISABLE_WORKERS"] = "1"
import sys

import pytest


@pytest.fixture(autouse=True)
def isolated_state_root(tmp_path):
    """Point the shared history and receipt journal at one private directory per test.

    The shared StateLock root is the history's directory, and the journal must be in
    it, so both default to the test's tmp_path. Modules not imported by the test are
    left alone. A test that needs another layout patches both paths itself."""
    monkeypatch = pytest.MonkeyPatch()
    store = sys.modules.get("config_store")
    if store is not None:
        monkeypatch.setattr(store, "STATE_FILE", str(tmp_path / "processed_issues.json"))
        # The publication journal must share the history's lock root, or every
        # journal transaction fails its root check.
        monkeypatch.setattr(store, "FEATURE_JOURNAL_FILE", str(tmp_path / "feature_publications.json"))
        monkeypatch.setattr(store, "PR_REVIEWS_FILE", str(tmp_path / "pr_reviews.json"))
        monkeypatch.setattr(store, "PR_MERGE_LEDGER_FILE", str(tmp_path / "pr_merge_ledger.json"))
    journal = sys.modules.get("local_requests")
    if journal is not None:
        monkeypatch.setattr(journal, "PATH", str(tmp_path / "local_requests.json"))
    app = sys.modules.get("app_state")
    import pr_state_owner as owner
    for name, value in (("_phase", "undecided"), ("_owner_pid", None),
                        ("_fd", None), ("_path", None), ("_reason", "not claimed")):
        monkeypatch.setattr(owner, name, value)
    with tempfile.TemporaryDirectory(prefix="ab-pr-owner-test-") as directory:
        assert owner.claim_primary(os.path.join(directory, "ab.workers.lock"))
        if app is not None and store is not None:
            app.reload_pr_state_under_ownership()
        else:
            owner.activate()
        fd = owner._fd
        yield
        os.close(fd)
    monkeypatch.undo()
