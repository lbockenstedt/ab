"""Automatic publication of scoped submissions without executing patches."""

import hashlib
import secrets
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from types import ModuleType, SimpleNamespace

import pytest

import submission_publish
from submission_store import SubmissionStore


def _git(directory, *args, input=None):
    """Run Git against a test repository."""
    return subprocess.run(["git", "-C", str(directory), *args], input=input, text=True,
                          capture_output=True, check=True).stdout.strip()


@pytest.fixture
def submission(tmp_path):
    """Create a key and one quarantined submission."""
    store = SubmissionStore(str(tmp_path / "submissions.json"))
    token = "absub_" + secrets.token_urlsafe(32)
    key_id = store.create_key("Test", ["example/repo"], hashlib.sha256(token.encode()).hexdigest(), "admin")
    submission_id, _, _ = store.submit(token, "example/repo", "Fix", "Explain the change",
                                       "patch", "one", "a" * 40)
    return store, key_id, token, submission_id


def test_publication_switch_and_claim_are_scoped_and_atomic(submission):
    """Only one worker can claim enabled, authorized work."""
    store, key_id, token, submission_id = submission
    assert store.claim_publication() is None
    store.set_publication_enabled(True, "admin")
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(lambda _: store.claim_publication(), range(16)))
    claims = [claim for claim in results if claim]
    assert len(claims) == 1
    claim = claims[0]
    assert store.publication_authorized(claim)
    assert store.reject(submission_id, "admin") == "conflict"
    store.revoke_key(key_id, "admin")
    assert not store.publication_authorized(claim)
    assert store.finish_publication(submission_id, claim["publication_attempt"], "published",
                                    pr_url="https://github.com/example/repo/pull/1")
    assert store.admin_get(submission_id)["pr_url"].endswith("/pull/1")
    assert "patch" not in store.admin_get(submission_id)
    with pytest.raises(PermissionError):
        store.status(token, submission_id)


def test_publication_waits_for_enabled_review_and_never_uses_reject(submission):
    """An enabled preliminary review must finish with two approvals."""
    store, _, _, submission_id = submission
    store.set_publication_enabled(True, "admin")
    store.set_review_enabled(True, "admin")
    assert store.claim_publication() is None
    claim = store.claim_review()
    assert claim
    assert store.finish_review(submission_id, claim["review_attempt"], "complete",
                               reviews=[{"verdict": "Approve"}, {"verdict": "Reject"}])
    assert store.claim_publication() is None
    store.set_review_enabled(False, "admin")
    assert store.claim_publication() is None


def test_enabling_review_fences_an_existing_publication_claim(submission):
    """A settings change prevents an unreviewed patch from being published."""
    store, _, _, _ = submission
    store.set_publication_enabled(True, "admin")
    claim = store.claim_publication()
    assert store.publication_authorized(claim)
    store.set_review_enabled(True, "admin")
    assert not store.publication_authorized(claim)


def test_publication_requires_enabled_pr_review(submission, monkeypatch):
    """Missing PR review configuration defers instead of silently publishing."""
    store, _, _, _ = submission
    store.set_publication_enabled(True, "admin")
    claim = store.claim_publication()
    main = ModuleType("main")
    main.load_config = lambda: {"GITHUB_TOKEN": "dummy-token"}
    github_ops = ModuleType("github_ops")
    github_ops.get_monitored_repos = lambda config: ["example/repo"]
    routes = ModuleType("submission_routes")
    routes._managed_repo = lambda name: name
    monkeypatch.setitem(sys.modules, "main", main)
    monkeypatch.setitem(sys.modules, "github_ops", github_ops)
    monkeypatch.setitem(sys.modules, "submission_routes", routes)
    with pytest.raises(submission_publish.PublicationError) as error:
        submission_publish.publish(store, claim)
    assert error.value.status == "quarantined"


def test_review_disabled_during_preparation_prevents_push(submission, monkeypatch):
    """A review configuration change fences a claim before its first remote write."""
    store, _, _, _ = submission
    store.set_publication_enabled(True, "admin")
    claim = store.claim_publication()
    config = {"GITHUB_TOKEN": "dummy-token", "pr_review_enabled": True,
              "pr_review_llm_enabled": True, "pr_review_state_logic_enabled": True}
    for name, attrs in {
        "main": {"load_config": lambda: config},
        "github_ops": {"get_monitored_repos": lambda config: ["example/repo"]},
        "submission_routes": {"_managed_repo": lambda name: name},
    }.items():
        module = ModuleType(name)
        module.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, module)

    class Github:
        """Provide repository metadata without making a network request."""

        def __init__(self, token, timeout):
            """Accept the test token."""

        def get_repo(self, name):
            """Expose the expected dev head."""
            return SimpleNamespace(
                full_name=name, clone_url="https://github.com/example/repo.git",
                get_branch=lambda branch: SimpleNamespace(commit=SimpleNamespace(sha=claim["base_sha"])),
            )

        def get_user(self):
            """Expose the test publisher identity."""
            return SimpleNamespace(login="appbuilder", id=1)

        def close(self):
            """Close the fake connection."""

    def prepare(*args):
        """Disable review before returning a prepared commit."""
        config["pr_review_enabled"] = False
        return "git-dir", {}, "commit", "summary"

    monkeypatch.setattr(submission_publish, "Github", Github)
    monkeypatch.setattr(submission_publish, "_prepare_commit", prepare)
    monkeypatch.setattr(submission_publish, "_git",
                        lambda *args, **kwargs: pytest.fail("unexpected Git push"))
    with pytest.raises(submission_publish.PublicationError) as error:
        submission_publish.publish(store, claim)
    assert error.value.status == "quarantined"


def test_interrupted_publication_never_replays_and_keeps_quota(submission, monkeypatch):
    """Unknown writes remain held and continue consuming pending capacity."""
    store, _, token, submission_id = submission
    store.set_publication_enabled(True, "admin")
    claim = store.claim_publication()
    store.interrupt_publications()
    assert store.admin_get(submission_id)["status"] == "publication_unknown"
    assert not store.finish_publication(submission_id, claim["publication_attempt"], "published")
    assert store.claim_publication() is None
    monkeypatch.setattr("submission_store._MAX_PENDING_PER_KEY", 1)
    with pytest.raises(OverflowError):
        store.submit(token, "example/repo", "Other", "Intent", "patch", "two", "a" * 40)
    assert store.reject(submission_id, "admin") == "rejected"
    assert "patch" not in store.admin_get(submission_id)
    assert store.submit(token, "example/repo", "Other", "Intent", "patch", "two", "a" * 40)[1]


def test_failed_publication_can_be_discarded(submission):
    """A failed patch does not permanently consume the per-key quota."""
    store, _, _, submission_id = submission
    store.set_publication_enabled(True, "admin")
    claim = store.claim_publication()
    assert store.finish_publication(submission_id, claim["publication_attempt"], "publication_failed")
    assert store.reject(submission_id, "admin") == "rejected"
    assert "patch" not in store.admin_get(submission_id)


def test_build_commit_applies_patch_without_running_code(tmp_path):
    """A real Git index applies the exact patch without checking out or executing it."""
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "-b", "dev")
    _git(source, "config", "user.name", "Test")
    _git(source, "config", "user.email", "test@example.invalid")
    (source / "café.txt").write_text("before\n")
    _git(source, "add", "café.txt")
    _git(source, "commit", "-m", "base")
    base = _git(source, "rev-parse", "HEAD")
    (source / "café.txt").write_text("after\n")
    patch = _git(source, "diff") + "\n"
    work = tmp_path / "work"
    work.mkdir()
    claim = {"base_sha": base, "patch": patch, "id": "a" * 32}
    git_dir, env, commit, summary = submission_publish._prepare_commit(
        str(work), str(source), "dummy-token", ("AB", "ab@example.invalid"), claim)
    result = subprocess.run(["git", "--git-dir", git_dir, "show", commit + ":café.txt"],
                            env=env, capture_output=True, text=True, check=True)
    assert result.stdout == "after\n"
    assert summary
    assert not (work / "café.txt").exists()
    assert "dummy-token" not in (work / "repo.git" / "config").read_text()
    assert env["GIT_CONFIG_KEY_2"] == "http.followRedirects"
    assert env["GIT_CONFIG_VALUE_2"] == "false"


def test_clone_url_rejects_non_github_or_mismatched_paths():
    """The service credential is never sent to an arbitrary host."""
    repo = SimpleNamespace(full_name="example/repo", clone_url="https://github.com/example/repo.git")
    assert submission_publish._clone_url(repo) == repo.clone_url
    for url in ("https://attacker.invalid/example/repo.git", "https://github.com/example/other.git",
                "https://user@github.com/example/repo.git", "https://github.com/example/repo.git?x=1"):
        repo.clone_url = url
        with pytest.raises(submission_publish.PublicationError):
            submission_publish._clone_url(repo)


def test_fetch_failure_is_retryable_but_patch_failure_is_not(tmp_path, monkeypatch):
    """Transient Git fetch errors retry without treating invalid patches as transient."""
    def run(command, **kwargs):
        """Fail fetch and patch application while allowing init."""
        return SimpleNamespace(returncode=0 if "init" in command else 1, stdout=b"")

    monkeypatch.setattr(submission_publish.subprocess, "run", run)
    with pytest.raises(submission_publish.PublicationError) as error:
        submission_publish._prepare_commit(str(tmp_path), "https://github.com/x/y.git", "token",
                                           ("AB", "ab@example.invalid"), {})
    assert error.value.status == "quarantined"
    with pytest.raises(submission_publish.PublicationError) as error:
        submission_publish._git(["apply"], str(tmp_path), {})
    assert error.value.status == "publication_failed"


def test_publisher_reports_confirmed_pr(submission, monkeypatch):
    """The submitter can see a confirmed PR after publication."""
    store, _, token, submission_id = submission
    store.set_publication_enabled(True, "admin")
    claim = store.claim_publication()
    monkeypatch.setattr(submission_publish, "publish", lambda *_: "https://github.com/example/repo/pull/1")
    monkeypatch.setattr(store, "claim_publication", lambda: claim)
    assert submission_publish.process_one(store)
    result = store.status(token, submission_id)
    assert result["status"] == "published"
    assert result["pr_url"] == "https://github.com/example/repo/pull/1"


def test_end_to_end_opens_dev_pr_from_git_format_patch(tmp_path, monkeypatch):
    """A commit patch is published to dev without executing submitted code."""
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "-b", "dev")
    _git(source, "config", "user.name", "Test")
    _git(source, "config", "user.email", "test@example.invalid")
    (source / "file.txt").write_text("before\n")
    _git(source, "add", "file.txt")
    _git(source, "commit", "-m", "base")
    base = _git(source, "rev-parse", "HEAD")
    _git(source, "switch", "-c", "submitted")
    (source / "file.txt").write_text("after\n")
    _git(source, "commit", "-am", "User commit")
    patch = _git(source, "format-patch", "-1", "--stdout") + "\n"

    store = SubmissionStore(str(tmp_path / "submissions.json"))
    token = "absub_" + secrets.token_urlsafe(32)
    store.create_key("Test", ["example/repo"], hashlib.sha256(token.encode()).hexdigest(), "admin")
    sid, _, _ = store.submit(token, "example/repo", "Fix", "Explain the change", patch, "one", base)
    store.set_publication_enabled(True, "admin")
    pulls = []

    class Repo:
        """A GitHub API fake using a real local Git remote."""

        full_name = "example/repo"
        clone_url = "https://github.com/example/repo.git"

        def get_branch(self, branch):
            """Expose the current head of a real local branch."""
            return SimpleNamespace(commit=SimpleNamespace(sha=_git(source, "rev-parse", branch)))

        def create_pull(self, **kwargs):
            """Record the PR request."""
            pulls.append(kwargs)
            return SimpleNamespace(
                html_url="https://github.com/example/repo/pull/7",
                head=SimpleNamespace(sha=_git(source, "rev-parse", kwargs["head"])),
                base=SimpleNamespace(ref=kwargs["base"]),
            )

    repo = Repo()

    class GitHub:
        """Expose the resolved repository and service identity."""

        def __init__(self, token, timeout):
            """Accept the configured token."""

        def get_repo(self, name):
            """Resolve only the configured repository."""
            assert name == "example/repo"
            return repo

        def get_user(self):
            """Use AB's service identity."""
            return SimpleNamespace(login="appbuilder", id=1)

        def close(self):
            """Release the fake connection."""

    config = {"GITHUB_TOKEN": "dummy-token", "pr_review_enabled": True,
              "pr_review_llm_enabled": True, "pr_review_state_logic_enabled": True}
    for name, attrs in {
        "main": {"load_config": lambda: config},
        "github_ops": {"get_monitored_repos": lambda config: ["example/repo"]},
        "submission_routes": {"_managed_repo": lambda name: name},
    }.items():
        module = ModuleType(name)
        module.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(submission_publish, "Github", GitHub)
    monkeypatch.setattr(submission_publish, "_clone_url", lambda repo: str(source))
    assert submission_publish.process_one(store)
    status = store.status(token, sid)
    assert status["status"] == "published"
    assert status["pr_url"].endswith("/pull/7")
    assert pulls[0]["head"] == "ab-submission/" + sid
    assert pulls[0]["base"] == "dev"
    assert "Explain the change" in pulls[0]["body"]
    assert "Not tested before publication" in pulls[0]["body"]
    assert _git(source, "show", pulls[0]["head"] + ":file.txt") == "after"
    assert _git(source, "rev-parse", "dev") == base

    sid2, _, _ = store.submit(token, "example/repo", "Fix", "Explain the change", patch, "two", base)
    original_git = submission_publish._git

    def push_then_timeout(command, *args, **kwargs):
        """Simulate losing the response after GitHub accepted the branch."""
        result = original_git(command, *args, **kwargs)
        if command[0] == "push":
            raise submission_publish.PublicationError("Git timed out", "quarantined")
        return result

    monkeypatch.setattr(submission_publish, "_git", push_then_timeout)
    assert submission_publish.process_one(store)
    assert store.status(token, sid2)["status"] == "publication_unknown"
    assert _git(source, "show", "ab-submission/" + sid2 + ":file.txt") == "after"
    assert len(pulls) == 1
    assert not submission_publish.process_one(store)


def test_uncertain_push_is_not_replayed(submission, monkeypatch):
    """A remote write whose outcome is unknown remains held."""
    store, _, _, submission_id = submission
    store.set_publication_enabled(True, "admin")

    def unknown(*_):
        """Simulate a GitHub timeout after a write was attempted."""
        raise submission_publish.PublicationError("Inspect GitHub", "publication_unknown")

    monkeypatch.setattr(submission_publish, "publish", unknown)
    assert submission_publish.process_one(store)
    assert store.admin_get(submission_id)["status"] == "publication_unknown"
    assert store.claim_publication() is None
