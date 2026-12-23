"""Delegated developer authorization tests without network access."""

import asyncio
import time
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

import developer_authorization as authorization

TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"
ACTOR = "33333333-3333-4333-8333-333333333333"
GROUP = "44444444-4444-4444-8444-444444444444"
AUDIENCE = "api://developer-test"
SCOPE = "DeveloperEnvironment.Manage"


@pytest.fixture
def authorization_env(monkeypatch):
    """Provide an isolated signing identity and a controllable directory."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk["kid"] = "test-key"
    state = {"members": [GROUP], "requests": 0, "status": 200}

    async def keys(url):
        assert url == f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys"
        return [jwk]

    async def graph_token(config, scope):
        assert config.tenant_id == TENANT
        assert scope == "https://graph.microsoft.com/.default"
        return "test-graph-token"

    def graph(request):
        state["requests"] += 1
        assert request.url.path == f"/v1.0/users/{ACTOR}/checkMemberGroups"
        assert request.headers["authorization"] == "Bearer test-graph-token"
        return httpx.Response(state["status"], json={"value": state["members"]})

    original_client = httpx.AsyncClient
    monkeypatch.setattr(authorization.oidc, "fetch_jwks", keys)
    monkeypatch.setattr(authorization.oidc, "fetch_app_token", graph_token)
    monkeypatch.setattr(authorization.httpx, "AsyncClient",
                        lambda **kw: original_client(transport=httpx.MockTransport(graph), **kw))
    now = int(time.time())
    claims = {"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
              "aud": AUDIENCE, "tid": TENANT, "oid": ACTOR, "azp": CLIENT,
              "scp": SCOPE, "ver": "2.0", "iat": now, "exp": now + 300}
    config = {"tenant": TENANT, "audience": AUDIENCE, "scope": SCOPE,
              "client_id": CLIENT, "repository": "example/repo", "action": "create_branch",
              "policy": {"example/repo": {"create_branch": [GROUP]}},
              "graph_config": SimpleNamespace(tenant_id=TENANT)}

    def check(overrides=None, **config_overrides):
        token = jwt.encode({**claims, **(overrides or {})}, key, algorithm="RS256",
                           headers={"kid": "test-key"})
        return asyncio.run(authorization.authorize_developer(
            token, **{**config, **config_overrides}))

    return state, check


def test_current_membership_is_checked_for_each_operation(authorization_env):
    """A later removal is effective even while the access token remains valid."""
    state, check = authorization_env
    assert check() == {"tenant": TENANT, "actor": ACTOR}
    state["members"] = []
    with pytest.raises(authorization.AuthorizationDenied):
        check({"groups": [GROUP]})
    assert state["requests"] == 2


@pytest.mark.parametrize("changes", [
    {"aud": "other"},
    {"iss": "https://example.invalid"},
    {"tid": "55555555-5555-4555-8555-555555555555"},
    {"tid": []},
    {"azp": "55555555-5555-4555-8555-555555555555"},
    {"azp": []},
    {"scp": "unrelated"},
    {"scp": ["DeveloperEnvironment.Manage"]},
    {"ver": "1.0"},
    {"oid": ""},
    {"exp": 1},
])
def test_invalid_delegation_fails_before_directory_lookup(authorization_env, changes):
    """A verified signature alone cannot authorize an actor."""
    state, check = authorization_env
    with pytest.raises(authorization.AuthorizationDenied):
        check(changes)
    assert state["requests"] == 0


def test_repo_action_scope_and_directory_failure_fail_closed(authorization_env):
    """An absent policy, unavailable directory, or unexpected response denies."""
    state, check = authorization_env
    with pytest.raises(authorization.AuthorizationDenied):
        check(action="create_pr")
    assert state["requests"] == 0
    state["status"] = 503
    with pytest.raises(authorization.AuthorizationDenied):
        check()
    state["status"] = 200
    state["members"] = ["unexpected"]
    with pytest.raises(authorization.AuthorizationDenied):
        check()
