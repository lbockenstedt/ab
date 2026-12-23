"""Keep confirmed feature publication separate from later completion failures."""

import contextlib
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

import main  # noqa: F401 - imported first so the conftest fixture isolates the state root
import test_feature_build as harness


COMMIT = "0123456789abcdef0123456789abcdef01234567"


def run_build(monkeypatch, failure=None):
    """Run the actual builder with isolated history and counted external fakes."""
    ns = harness._load_ns()
    ns["logger"] = logging.getLogger(__name__)
    repo, issue = harness._FakeGhRepo(), harness._FakeGhIssue()
    git_repo = harness._FakeRepoGit(changed=["page.py", "docs/change.md"])
    ns["skills_loader"]._instructions["skill"] = "# Build this small documented change"
    ns["_llm_holder"]["responses"] = ['{"pr_body": "Built change and docs"}']
    ns["_store"]["owner/repo:42"] = {
        "title": "Keep identity", "issue_url": "https://github.com/owner/repo/issues/42",
        "commit": "stale", "branch": "old-branch", "pr_url": "old-pr",
    }

    def clone(url, path, branch=None):
        """Provide changed files so the real syntax and docs gates execute."""
        for name in git_repo._changed:
            dest = Path(path) / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text("")
        return git_repo

    monkeypatch.setattr(ns["git"].Repo, "clone_from", clone)
    original_commit = git_repo.index.commit

    def commit(message):
        """Return the commit GitPython actually returns after a successful commit."""
        if failure == "commit":
            raise RuntimeError("commit failed")
        original_commit(message)
        return SimpleNamespace(hexsha=COMMIT)

    git_repo.index.commit = commit
    from github_ops import PublicationLookupError

    def lookup(*args, **kwargs):
        """Model the strict post-push PR lookup: nothing, an exact PR, or an unprovable answer."""
        if failure == "lookup":
            raise PublicationLookupError("ambiguous")
        if failure == "existing":
            return harness._FakePR()
        return None

    ns["find_exact_open_pull_request"] = lookup
    create_pull = repo.create_pull

    def create(**kwargs):
        """Fail PR publication without undoing a confirmed branch push."""
        if failure in ("create", "422"):
            status = 422 if failure == "422" else 503
            raise ns["GithubException"](status, "PR publication failed", None)
        return create_pull(**kwargs)

    repo.create_pull = create
    if failure == "push":
        def push(*args, **kwargs):
            """Reject before a push has been confirmed."""
            raise RuntimeError("push failed")
        ns["push_or_raise"] = push
    if failure == "cleanup":
        @contextlib.contextmanager
        def remote(*args):
            """Fail remote cleanup after the body confirmed the push."""
            yield
            raise RuntimeError("remote cleanup failed")
        ns["_authenticated_remote"] = remote
    if failure in ("record", "record_store", "built_store"):
        def finalize(*args, **kwargs):
            """Fail the atomic final write after the PR is confirmed."""
            if failure == "record":
                raise RuntimeError("completion failed")
            raise ns["ProcessedStoreError"]("history disk full")
        ns["_finalize_feature_built"] = finalize

    result = ns["build_feature"](
        None, repo, issue, {"skill": "skill"},
        {"GITHUB_TOKEN": "test", "feature_require_docs": True})
    return result, dict(ns["_store"]["owner/repo:42"]), ns, git_repo, repo


def _phase(record):
    """The write-ahead marker phase left in the record, if any."""
    return (record.get("publication_evidence") or {}).get("phase")


@pytest.mark.parametrize("failure, phase", [
    ("create", "pr_intent"), ("422", "pr_intent"), ("lookup", "pushed"), ("cleanup", "push_intent")])
def test_confirmed_push_context_survives_later_completion_failure(monkeypatch, failure, phase):
    """An uncertain outcome after the push keeps the marker: never success, failure or a second create."""
    result, record, ns, git_repo, repo = run_build(monkeypatch, failure)
    assert result[0] is False and COMMIT in result[1] and "Human reconciliation" in result[1]
    assert record["status"] == "awaiting_human" and _phase(record) == phase
    assert record["title"] == "Keep identity" and record["pr_url"] == "old-pr"
    assert record["publication_evidence"]["branch"] == git_repo.remotes.origin.pushed[0][0]
    assert len(git_repo.commits) == len(git_repo.remotes.origin.pushed) == 1 and repo.created_prs == []
    assert len(ns["_llm_holder"]["calls"]) == 1


@pytest.mark.parametrize("failure", ["commit", "push"])
def test_unconfirmed_publication_does_not_inherit_stale_artifacts(monkeypatch, failure):
    """No confirmed push means no new or retained publication claim."""
    result, record, ns, git_repo, _ = run_build(monkeypatch, failure)
    assert result[0] is False and "Published" not in result[1]
    # A push error leaves the intent (the remote may have accepted it), so the record is parked.
    assert record["status"] == ("awaiting_human" if failure == "push" else "feature_failed")
    # Nothing new was confirmed, so the earlier artifacts are untouched (never a new commit or PR).
    assert (record.get("commit"), record.get("branch"), record.get("pr_url")) in (
        ("stale", "old-branch", "old-pr"), (None, None, None))
    assert not git_repo.remotes.origin.pushed
    assert len(ns["_llm_holder"]["calls"]) == 1


@pytest.mark.parametrize("failure", [None, "existing"])
def test_success_and_existing_reuse_retain_confirmed_artifacts(monkeypatch, failure):
    """Normal publication and recovered PR races remain successful, once only."""
    result, record, ns, git_repo, _ = run_build(monkeypatch, failure)
    assert result == (True, "https://github.com/owner/repo/pull/99")
    assert record["status"] == "feature_built" and record["commit"] == COMMIT
    assert record["branch"] == git_repo.remotes.origin.pushed[0][0]
    assert record["pr_url"] == result[1]
    assert len(git_repo.commits) == len(git_repo.remotes.origin.pushed) == 1
    assert len(ns["_llm_holder"]["calls"]) == 1


@pytest.mark.parametrize("failure", ["record", "record_store", "built_store"])
def test_history_failure_still_reports_every_known_artifact(monkeypatch, caplog, failure):
    """A failed final write keeps the pr_opened marker and reports the known commit, branch and PR."""
    result, record, ns, git_repo, repo = run_build(monkeypatch, failure)
    assert result[0] is False and COMMIT in result[1] and COMMIT in caplog.text
    assert git_repo.remotes.origin.pushed[0][0] in result[1]
    assert record.get("status") != "feature_built" and _phase(record) == "pr_opened"
    assert len(git_repo.commits) == len(git_repo.remotes.origin.pushed) == len(repo.created_prs) == 1
    assert len(ns["_llm_holder"]["calls"]) == 1
