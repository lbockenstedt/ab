"""Private developer API tests with synthetic identities and GitHub."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import developer_api
from developer_operations import DeveloperOperations

SHA = "a" * 40


class Missing(Exception):
    """Fake GitHub 404."""

    status = 404


class Repo:
    """Minimal create-only GitHub fake."""

    full_name = "example/repo"
    default_branch = "main"

    def __init__(self):
        self.refs = {"dev": SHA}
        self.writes = 0
        self.pulls = []

    def get_branch(self, name):
        return SimpleNamespace(commit=SimpleNamespace(sha=self.refs[name]))

    def get_git_ref(self, name):
        if name.removeprefix("heads/") not in self.refs:
            raise Missing()
        return object()

    def create_git_ref(self, *, ref, sha):
        self.refs[ref.removeprefix("refs/heads/")] = sha
        self.writes += 1

    def get_pulls(self, *, state, head, base):
        return []

    def create_pull(self, *, title, body, head, base):
        endpoint = SimpleNamespace(full_name=self.full_name)
        pr = SimpleNamespace(
            head=SimpleNamespace(ref=head, sha=self.refs[head], repo=endpoint),
            base=SimpleNamespace(ref=base, repo=endpoint), number=1,
            html_url="https://github.com/example/repo/pull/1",
        )
        self.pulls.append(pr)
        return pr


@pytest.fixture
def api(tmp_path, monkeypatch):
    """Create an isolated app with fake authorization and GitHub."""
    config = {"developer_api": {"enabled": True, "tenant": "t", "audience": "a",
                                "scope": "s", "client_id": "c", "policy": {}}}
    path = tmp_path / "operations.json"
    path.write_text("{}", encoding="utf-8")
    path.chmod(0o600)
    store = DeveloperOperations(str(path))
    repo = Repo()
    calls = []

    async def authorize(token, **kwargs):
        calls.append((token, kwargs["action"], kwargs["repository"]))
        if token != "delegated-user":
            raise developer_api.AuthorizationDenied("denied")
        return {"tenant": "tenant", "actor": "user"}

    monkeypatch.setattr(developer_api, "authorize_developer", authorize)

    class Github:
        def get_repo(self, name):
            assert name == repo.full_name
            return repo

        def close(self):
            pass

    app = developer_api.create_developer_app(
        load_config=lambda: config, graph_config=lambda: None,
        resolve_repository=lambda cfg, name: name if name == repo.full_name else None,
        github_client=Github, operations=store, review_ready=lambda *_: True,
        reviewer=lambda *_: None,
    )

    async def verified(scope, receive, send):
        scope["developer_mtls_verified"] = True
        await app(scope, receive, send)

    return app, verified, repo, config, calls


def test_public_mount_or_forged_headers_cannot_authorize(api):
    """The API cannot be reached through a normal public ASGI mount."""
    app, _, repo, _, _ = api
    with TestClient(app, base_url="https://testserver") as client:
        response = client.get("/v1/developer-environments/dev-head?repository=example/repo",
                              headers={"authorization": "Bearer delegated-user",
                                       "x-client-cert": "forged"})
    assert response.status_code == 403
    assert repo.writes == 0


def test_verified_service_requires_user_and_rechecks_before_branch_write(api):
    """The mTLS service decision alone does not grant actor authorization."""
    _, app, repo, config, calls = api
    payload = {"request_id": str(uuid.uuid4()), "repository": "example/repo",
               "branch": "lrb", "base": "dev", "base_sha": SHA}
    with TestClient(app, base_url="https://testserver") as client:
        path = "/v1/developer-environments/branches"
        assert client.post(path, json=payload).status_code == 401
        assert client.post(path, json=payload, headers={"authorization": "Bearer invalid"}).status_code == 403
        headers = {"authorization": "Bearer delegated-user"}
        response = client.post(path, json=payload, headers=headers)
        assert response.status_code == 200 and response.json()["status"] == "created"
        assert response.headers["cache-control"] == "no-store"
        status = client.get(f"/v1/developer-environments/operations/{payload['request_id']}",
                            params={"repository": "example/repo", "action": "create_branch"},
                            headers=headers)
        assert status.status_code == 200 and status.json()["status"] == "created"
        config["developer_api"]["enabled"] = False
        assert client.post(path, json=payload, headers=headers).status_code == 403
    assert repo.writes == 1
    assert len([call for call in calls if call[0] == "delegated-user"]) >= 3


def test_unmanaged_repository_and_non_dev_base_fail_before_github(api):
    """Neither an unconfigured repo nor an alternate base reaches a remote write."""
    _, app, repo, _, _ = api
    headers = {"authorization": "Bearer delegated-user"}
    payload = {"request_id": str(uuid.uuid4()), "repository": "example/other",
               "branch": "lrb", "base": "dev", "base_sha": SHA}
    with TestClient(app, base_url="https://testserver") as client:
        path = "/v1/developer-environments/branches"
        assert client.post(path, json=payload, headers=headers).status_code == 403
        payload.update(repository="example/repo", base="main")
        assert client.post(path, json=payload, headers=headers).status_code == 409
    assert repo.writes == 0


def test_revocation_after_admission_prevents_write(api, monkeypatch):
    """The service switch is rechecked at the branch write boundary."""
    _, app, repo, config, _ = api
    checks = 0

    async def authorize(token, **kwargs):
        nonlocal checks
        checks += 1
        if checks == 2:
            config["developer_api"]["enabled"] = False
        return {"tenant": "tenant", "actor": "user"}

    monkeypatch.setattr(developer_api, "authorize_developer", authorize)
    payload = {"request_id": str(uuid.uuid4()), "repository": "example/repo",
               "branch": "lrb", "base": "dev", "base_sha": SHA}
    with TestClient(app, base_url="https://testserver") as client:
        response = client.post("/v1/developer-environments/branches", json=payload,
                               headers={"authorization": "Bearer delegated-user"})
    assert response.status_code == 503 and response.json()["status"] == "failed"
    assert repo.writes == 0


def test_pr_action_queues_review_only_after_separate_request(api):
    """Branch creation never implicitly opens a pull request."""
    _, app, repo, _, calls = api
    headers = {"authorization": "Bearer delegated-user"}
    branch_id = str(uuid.uuid4())
    branch = {"request_id": branch_id, "repository": "example/repo",
              "branch": "lrb", "base": "dev", "base_sha": SHA}
    pr = {"request_id": str(uuid.uuid4()), "branch_operation_id": branch_id,
          "repository": "example/repo", "expected_head_sha": SHA,
          "title": "Feature", "intent": "Describe the intended change"}
    with TestClient(app, base_url="https://testserver") as client:
        assert client.post("/v1/developer-environments/branches", json=branch, headers=headers).status_code == 200
        assert repo.pulls == []
        response = client.post("/v1/developer-environments/pull-requests", json=pr, headers=headers)
        assert response.status_code == 200
        assert response.json()["review_status"] == "pending"
    assert len(repo.pulls) == 1
    assert any(action == "create_pr" for _, action, _ in calls)
