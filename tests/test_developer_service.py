"""Default-disabled developer service assembly tests."""

import sys
from types import SimpleNamespace

import pytest

import developer_service


def test_service_is_not_built_when_disabled(monkeypatch):
    """A missing switch never opens or assembles a listener."""
    monkeypatch.setitem(sys.modules, "main", SimpleNamespace(load_config=dict))
    assert developer_service.build_developer_server() is None


def test_service_assembly_requires_private_journal(tmp_path, monkeypatch):
    """Assembly fails closed without a durable journal and never starts the server."""
    import developer_api
    import developer_transport
    import oidc
    from developer_operations import OperationError

    settings = {"enabled": True, "tenant": "tenant", "audience": "audience",
                "scope": "scope", "client_id": "client", "policy": {"repo": {}},
                "transport": {"host": "127.0.0.1", "port": 12345,
                              "certificate": "server.pem", "private_key": "server.key",
                              "client_ca": "ca.pem", "peer_pins": ["a" * 64]}}
    monkeypatch.setitem(sys.modules, "main", SimpleNamespace(load_config=lambda: {"developer_api": settings}))
    monkeypatch.setitem(sys.modules, "config_store", SimpleNamespace(CONFIG_DIR=str(tmp_path)))
    monkeypatch.setitem(sys.modules, "github_ops", SimpleNamespace(repo_in_fix_scope=lambda *_: None))
    monkeypatch.setitem(sys.modules, "pr_review", SimpleNamespace(reprocess_one_pr=lambda *_, **__: None))
    monkeypatch.setattr(oidc, "get_oidc_config",
                        lambda: SimpleNamespace(tenant_id="tenant", has_credential=lambda: True))
    built = []
    app_config = {}
    monkeypatch.setattr(developer_api, "create_developer_app",
                        lambda **kwargs: app_config.update(kwargs) or object())
    monkeypatch.setattr(developer_transport, "make_developer_server",
                        lambda app, **kwargs: built.append((app, kwargs)) or "not-started")
    with pytest.raises(OperationError, match="journal is missing"):
        developer_service.build_developer_server()
    assert built == []
    journal = tmp_path / "developer_operations.json"
    journal.write_text("{}", encoding="utf-8")
    journal.chmod(0o600)
    assert developer_service.build_developer_server() == "not-started"
    assert built[0][1]["peer_pins"] == ["a" * 64]
    assert app_config["review_ready"]({"pr_review_enabled": True}, "example/repo") is False
