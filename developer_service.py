"""Explicit assembly of the private, default-disabled developer service."""

import os


def build_developer_server():
    """Build the configured server without starting it or opening a socket."""
    from main import load_config

    config = load_config()
    settings = config.get("developer_api") or {}
    if settings.get("enabled") is not True:
        return None

    import oidc
    from config_store import CONFIG_DIR
    from developer_api import create_developer_app
    from developer_operations import DeveloperOperations, OperationError
    from developer_transport import make_developer_server
    from github_ops import repo_in_fix_scope
    from pr_review import reprocess_one_pr

    graph = oidc.get_oidc_config()
    if (not all(isinstance(settings.get(key), str) and settings[key]
                for key in ("tenant", "audience", "scope", "client_id"))
            or not isinstance(settings.get("policy"), dict) or not settings["policy"]
            or not graph.has_credential()
            or graph.tenant_id.lower() != settings["tenant"].lower()):
        raise OperationError("Developer authorization configuration is incomplete")
    journal = DeveloperOperations(os.path.join(CONFIG_DIR, "developer_operations.json"))
    with journal._locked():
        journal._read()

    def github_client():
        """Resolve the current server-side GitHub credential only when needed."""
        from github import Github
        token = load_config().get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")
        if not token:
            raise RuntimeError("GitHub connection is unavailable")
        return Github(token, timeout=20)

    def reviewer(repository, number):
        """Run AppBuilder's existing review flow with the current configuration."""
        reprocess_one_pr(repository, number, config=load_config())

    def review_unavailable(config, repository):
        """Hold PR creation and review dispatch until their race is addressed."""
        return False

    app = create_developer_app(
        load_config=load_config, graph_config=oidc.get_oidc_config,
        resolve_repository=repo_in_fix_scope, github_client=github_client,
        operations=journal, review_ready=review_unavailable, reviewer=reviewer,
    )
    transport = settings.get("transport") or {}
    return make_developer_server(
        app, host=transport.get("host"), port=transport.get("port"),
        certificate=transport.get("certificate"), private_key=transport.get("private_key"),
        client_ca=transport.get("client_ca"), peer_pins=transport.get("peer_pins"),
    )
