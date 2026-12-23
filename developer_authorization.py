"""Unexposed authorization building block for delegated developer operations."""

import re
import uuid

import httpx
import jwt

import oidc


class AuthorizationDenied(Exception):
    """The delegated operation is unauthorized or authorization is unavailable."""


def _uuid(value):
    """Accept only canonical directory object identifiers."""
    if not isinstance(value, str):
        raise AuthorizationDenied("Invalid authorization configuration or identity")
    try:
        normalized = str(uuid.UUID(value))
    except ValueError as error:
        raise AuthorizationDenied("Invalid authorization configuration or identity") from error
    if value.lower() != normalized:
        raise AuthorizationDenied("Invalid authorization configuration or identity")
    return normalized


async def authorize_developer(token, *, tenant, audience, scope, client_id,
                              repository, action, policy, graph_config):
    """Verify a delegated access token and current repo/action group membership.

    All arguments other than token, repository and action must come from trusted
    operator configuration. This helper does not authenticate the calling service.
    """
    tenant = _uuid(tenant)
    client_id = _uuid(client_id)
    graph_tenant = getattr(graph_config, "tenant_id", None)
    if (not isinstance(token, str) or not 1 <= len(token) <= 32768
            or not isinstance(audience, str) or not audience
            or not isinstance(scope, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", scope)
            or not isinstance(repository, str) or not repository
            or not isinstance(action, str) or not action
            or not isinstance(policy, dict)
            or not isinstance(graph_tenant, str) or graph_tenant.lower() != tenant):
        raise AuthorizationDenied("Authorization is not configured")
    repo_rules = policy.get(repository.lower())
    groups = repo_rules.get(action) if isinstance(repo_rules, dict) else None
    if not isinstance(groups, list) or not groups or len(groups) > 20:
        raise AuthorizationDenied("Repository action is not authorized")
    groups = list(dict.fromkeys(_uuid(group) for group in groups))

    # Pin the signing-key endpoint to the configured tenant, never token claims.
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise AuthorizationDenied("Invalid delegated access token")
        keys = await oidc.fetch_jwks(
            f"https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys")
        matches = [key for key in keys if key.get("kid") == header["kid"] and key.get("kty") == "RSA"]
        if len(matches) != 1:
            raise AuthorizationDenied("Invalid delegated access token")
        claims = jwt.decode(
            token, key=jwt.algorithms.RSAAlgorithm.from_jwk(matches[0]),
            algorithms=["RS256"], audience=audience,
            issuer=f"https://login.microsoftonline.com/{tenant}/v2.0",
            options={"require": ["exp", "iat", "iss", "aud", "tid", "oid", "azp", "scp", "ver"]},
        )
    except AuthorizationDenied:
        raise
    except (jwt.PyJWTError, ValueError, TypeError, KeyError, httpx.HTTPError) as error:
        raise AuthorizationDenied("Delegated access token could not be verified") from error

    if (claims.get("ver") != "2.0" or not isinstance(claims.get("tid"), str)
            or claims["tid"].lower() != tenant or not isinstance(claims.get("azp"), str)
            or claims["azp"].lower() != client_id
            or not isinstance(claims.get("scp"), str)
            or scope not in claims["scp"].split()):
        raise AuthorizationDenied("Invalid delegated access token")
    actor = _uuid(claims.get("oid"))

    # The token's group claims may be stale; query Graph for each operation.
    try:
        graph_token = await oidc.fetch_app_token(graph_config, "https://graph.microsoft.com/.default")
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            response = await client.post(
                f"https://graph.microsoft.com/v1.0/users/{actor}/checkMemberGroups",
                headers={"Authorization": f"Bearer {graph_token}"},
                json={"groupIds": groups},
            )
        response.raise_for_status()
        memberships = response.json().get("value")
        if (not isinstance(memberships, list)
                or any(not isinstance(group, str) or group not in groups for group in memberships)):
            raise AuthorizationDenied("Directory membership could not be verified")
    except AuthorizationDenied:
        raise
    except (oidc.OidcError, httpx.HTTPError, ValueError, TypeError, AttributeError) as error:
        raise AuthorizationDenied("Directory membership could not be verified") from error
    if not memberships:
        raise AuthorizationDenied("Repository action is not authorized")
    return {"tenant": tenant, "actor": actor}
