"""Synthetic, create-only developer branch operation tests."""

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from developer_operations import DeveloperOperations, OperationError

SHA = "a" * 40
ACTOR = {"tenant": "tenant", "actor": "user"}


class RemoteError(Exception):
    """Fake GitHub failure carrying its HTTP status."""

    def __init__(self, status):
        self.status = status


class Repo:
    """An in-memory GitHub repository with controllable failure points."""

    full_name = "example/repo"
    default_branch = "main"

    def __init__(self):
        self.refs = {"dev": SHA}
        self.created = 0
        self.error_after_create = False
        self.verify_error = False
        self.pulls = []
        self.pr_timeout = False

    def get_branch(self, name):
        if self.verify_error and name != "dev":
            raise RemoteError(422)
        if name not in self.refs:
            raise RemoteError(404)
        return SimpleNamespace(commit=SimpleNamespace(sha=self.refs[name]))

    def get_git_ref(self, name):
        branch = name.removeprefix("heads/")
        if branch not in self.refs:
            raise RemoteError(404)
        return self.refs[branch]

    def create_git_ref(self, *, ref, sha):
        name = ref.removeprefix("refs/heads/")
        if name in self.refs:
            raise RemoteError(422)
        self.refs[name] = sha
        self.created += 1
        if self.error_after_create:
            raise TimeoutError("ambiguous response")

    def get_pulls(self, *, state, head, base):
        assert state == "open" and base == "dev"
        return [pr for pr in self.pulls if f"example:{pr.head.ref}" == head]

    def create_pull(self, *, title, body, head, base):
        assert title and body and base == "dev"
        endpoint = SimpleNamespace(repo=SimpleNamespace(full_name=self.full_name))
        pr = SimpleNamespace(
            head=SimpleNamespace(ref=head, sha=self.refs[head], repo=endpoint.repo),
            base=SimpleNamespace(ref=base, repo=endpoint.repo),
            number=len(self.pulls) + 1,
        )
        pr.html_url = f"https://github.com/{self.full_name}/pull/{pr.number}"
        self.pulls.append(pr)
        if self.pr_timeout:
            raise TimeoutError("ambiguous response")
        return pr


@pytest.fixture
def operation(tmp_path):
    """Return a journal, fake repo, stable request and authorized caller."""
    path = tmp_path / "operations.json"
    path.write_text("{}", encoding="utf-8")
    path.chmod(0o600)
    store = DeveloperOperations(str(path))
    repo = Repo()
    request = str(uuid.uuid4())
    authorizations = []

    def authorize(action, repository):
        authorizations.append((action, repository))
        return dict(ACTOR)

    def create(**overrides):
        args = {"request_id": request, "repository": "example/repo", "branch": "lrb",
                "base_sha": SHA, "repo": repo, "config": {}, "authorize": authorize}
        return store.create_branch(**{**args, **overrides})

    return store, repo, request, authorizations, authorize, create


def test_branch_creation_is_create_only_and_idempotent(operation):
    """Retries return the first result and never overwrite the requested name."""
    store, repo, request, authorizations, authorize, create = operation
    result = create()
    assert result["status"] == "created"
    assert all(isinstance(result[key], int) for key in ("created_at", "write_started_at", "finished_at"))
    assert result["intent"]["branch"] == "lrb"
    assert repo.refs["lrb"] == SHA
    assert create() == result
    assert store.status(request_id=request, authorize=authorize) == result
    assert repo.created == 1
    assert len(authorizations) == 4
    with pytest.raises(OperationError):
        create(branch="another")
    assert repo.created == 1


@pytest.mark.parametrize("branch", ["dev", "main", "promote/dev-to-qa", "bug/1-fix",
                                     "ai-feature/1-test", "bad..ref", "-bad"])
def test_reserved_or_invalid_branches_are_rejected(operation, branch):
    """Protected, automation-owned and malformed refs cannot be created."""
    _, repo, _, _, _, create = operation
    with pytest.raises(OperationError):
        create(branch=branch)
    assert repo.created == 0


def test_existing_branch_and_moved_dev_conflict(operation):
    """A ref collision or changed base never writes to GitHub."""
    _, repo, _, _, _, create = operation
    repo.refs["lrb"] = SHA
    assert create()["status"] == "conflict"
    assert repo.created == 0
    repo.refs.pop("lrb")
    repo.refs["dev"] = "b" * 40
    assert create(request_id=str(uuid.uuid4()))["status"] == "conflict"
    assert repo.created == 0


def test_ambiguous_write_is_held_without_retry(operation):
    """An accepted write followed by a timeout is never replayed."""
    store, repo, request, _, authorize, create = operation
    repo.error_after_create = True
    assert create()["status"] == "unknown"
    assert create()["status"] == "unknown"
    assert store.status(request_id=request, authorize=authorize)["status"] == "unknown"
    assert repo.created == 1


def test_ambiguous_collision_with_identical_ref_is_not_adopted(operation):
    """A competing actor's identical ref is indistinguishable after a timeout."""
    store, repo, request, _, authorize, create = operation

    def competing_create(*, ref, sha):
        repo.refs[ref.removeprefix("refs/heads/")] = sha
        raise TimeoutError("write result lost")

    repo.create_git_ref = competing_create
    assert create()["status"] == "unknown"
    assert repo.refs["lrb"] == SHA
    assert create()["status"] == "unknown"
    assert store.status(request_id=request, authorize=authorize)["status"] == "unknown"
    assert repo.created == 0


def test_verification_error_after_write_is_unknown(operation):
    """A post-write error is not mistaken for a create conflict."""
    _, repo, _, _, _, create = operation
    repo.verify_error = True
    assert create()["status"] == "unknown"
    assert repo.created == 1


def test_interrupted_write_is_held(operation):
    """Recovery never replays an intent left at the write boundary."""
    store, repo, request, _, authorize, create = operation
    result = create()
    result["status"] = "writing"
    with open(store.path, "w", encoding="utf-8") as target:
        json.dump({request: result}, target)
    assert store.status(request_id=request, authorize=authorize)["status"] == "unknown"
    assert create()["status"] == "unknown"
    assert repo.created == 1


def test_permission_is_rechecked_before_writing(operation):
    """Revocation between preflight and the write prevents the write."""
    _, repo, _, _, _, create = operation
    count = 0

    def authorize(action, repository):
        nonlocal count
        count += 1
        if count == 2:
            raise PermissionError("revoked")
        return dict(ACTOR)

    assert create(authorize=authorize)["status"] == "failed"
    assert repo.created == 0


def test_concurrent_retries_create_once(operation):
    """The durable claim fences concurrent callers of the same request."""
    _, repo, _, _, _, create = operation
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: create(), range(2)))
    assert [result["status"] for result in results] == ["created", "created"]
    assert repo.created == 1


def test_missing_journal_never_starts_a_write(operation):
    """A missing or deleted journal cannot silently reset idempotency."""
    store, repo, _, _, _, create = operation
    import os
    os.unlink(store.path)
    with pytest.raises(OperationError, match="journal is missing"):
        create()
    assert repo.created == 0


def test_insecure_journal_permissions_never_start_a_write(operation):
    """The journal cannot expose actor identities to other users."""
    store, repo, _, _, _, create = operation
    import os
    os.chmod(store.path, 0o644)
    with pytest.raises(OperationError, match="permissions"):
        create()
    assert repo.created == 0


def _create_pr(operation, **overrides):
    """Request a PR for the existing synthetic branch."""
    store, repo, request, _, authorize, _ = operation
    args = {"request_id": str(uuid.uuid4()), "branch_operation_id": request,
            "repository": repo.full_name, "expected_head_sha": SHA,
            "title": "Feature", "intent_text": "The intended change", "repo": repo,
            "authorize": authorize, "review_ready": lambda _: True}
    return store.create_pr(**{**args, **overrides})


def test_pr_is_separate_authorized_action_and_review_is_pending(operation):
    """Only an explicitly requested PR is opened; a retry does not duplicate it."""
    store, repo, _, _, authorize, create = operation
    assert create()["status"] == "created"
    assert repo.pulls == []
    request = str(uuid.uuid4())
    pr = _create_pr(operation, request_id=request)
    assert pr["status"] == "created"
    assert pr["review_status"] == "pending"
    assert pr["pr_url"] == "https://github.com/example/repo/pull/1"
    assert _create_pr(operation, request_id=request) == pr
    assert store.status(request_id=request, authorize=authorize) == pr
    assert len(repo.pulls) == 1


def test_pr_refuses_changed_head_and_unavailable_review(operation):
    """A changed head or unavailable required reviewer cannot open a PR."""
    _, repo, _, _, _, create = operation
    create()
    repo.refs["lrb"] = "b" * 40
    assert _create_pr(operation)["status"] == "conflict"
    repo.refs["lrb"] = SHA
    assert _create_pr(operation, review_ready=lambda _: False)["status"] == "failed"
    assert repo.pulls == []


def test_pr_timeout_and_existing_pull_are_never_adopted(operation):
    """A remote timeout stays unknown; a different request cannot adopt the PR."""
    _, repo, _, _, _, create = operation
    create()
    repo.pr_timeout = True
    request = str(uuid.uuid4())
    assert _create_pr(operation, request_id=request)["status"] == "unknown"
    assert _create_pr(operation, request_id=request)["status"] == "unknown"
    repo.pr_timeout = False
    assert _create_pr(operation)["status"] == "conflict"
    assert len(repo.pulls) == 1


def test_head_change_during_pr_creation_is_held_without_dispatch(operation):
    """A changed head in GitHub's non-atomic create window is not queued for review."""
    store, repo, _, _, _, create = operation
    create()
    create_pull = repo.create_pull

    def race(**kwargs):
        repo.refs["lrb"] = "b" * 40
        return create_pull(**kwargs)

    repo.create_pull = race
    assert _create_pr(operation)["status"] == "unknown"
    assert len(repo.pulls) == 1
    assert not store.process_review_once(review_ready=lambda _: True, reviewer=lambda *_: None)


def test_pr_rejects_another_actors_branch(operation):
    """A user cannot open a PR through another user's branch operation."""
    _, repo, _, _, _, create = operation
    create()
    with pytest.raises(OperationError, match="Branch operation is unavailable"):
        _create_pr(operation, authorize=lambda *_: {"tenant": "tenant", "actor": "other"})
    assert repo.pulls == []


def test_review_dispatch_is_durable_and_not_a_claim_of_approval(operation):
    """A pending PR is dispatched once, without reporting a review verdict."""
    store, _, _, _, authorize, create = operation
    create()
    result = _create_pr(operation)
    calls = []
    assert store.process_review_once(review_ready=lambda _: True,
                                     reviewer=lambda repo, number: calls.append((repo, number)))
    assert calls == [("example/repo", 1)]
    status = store.status(request_id=result["id"], authorize=authorize)
    assert status["review_status"] == "dispatched"
    assert isinstance(status["review_started_at"], int)
    assert isinstance(status["review_finished_at"], int)
    assert not store.process_review_once(review_ready=lambda _: True, reviewer=lambda *_: None)


def test_unavailable_review_does_not_dispatch_pending_work(operation):
    """A disabled review gate keeps existing pending reviews on hold."""
    store, _, _, _, authorize, create = operation
    create()
    result = _create_pr(operation)
    calls = []
    assert not store.process_review_once(review_ready=lambda _: False, reviewer=lambda *args: calls.append(args))
    assert calls == []
    assert store.status(request_id=result["id"], authorize=authorize)["review_status"] == "pending"


def test_review_failure_is_held_without_automatic_replay(operation):
    """A reviewer exception may have caused side effects and must not be replayed."""
    store, _, _, _, authorize, create = operation
    create()
    result = _create_pr(operation)

    def failing_reviewer(*_):
        raise TimeoutError("unknown review result")

    assert store.process_review_once(review_ready=lambda _: True, reviewer=failing_reviewer)
    assert store.status(request_id=result["id"], authorize=authorize)["review_status"] == "unknown"
    assert not store.process_review_once(review_ready=lambda _: True, reviewer=lambda *_: None)


def test_interrupted_review_status_requires_inactive_claim(operation):
    """Status holds a crashed review, but never changes a live review claim."""
    store, _, _, _, authorize, create = operation
    create()
    result = _create_pr(operation)
    with open(store.path, encoding="utf-8") as source:
        records = json.load(source)
    records[result["id"]]["review_status"] = "running"
    with open(store.path, "w", encoding="utf-8") as target:
        json.dump(records, target)
    import os
    fd = store._review_lock(result["id"])
    try:
        assert store.status(request_id=result["id"], authorize=authorize)["review_status"] == "running"
    finally:
        os.close(fd)
    assert store.status(request_id=result["id"], authorize=authorize)["review_status"] == "unknown"
