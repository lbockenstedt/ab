"""Synthetic private HTTPS client-certificate tests."""

import asyncio
import hashlib
import ipaddress
import socket
import ssl
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from developer_transport import make_developer_server


def _issue(tmp_path, name, issuer=None, issuer_key=None, *, ca=False, server=False):
    """Create a short-lived synthetic certificate for one test."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    builder = (x509.CertificateBuilder().subject_name(subject)
               .issuer_name(issuer.subject if issuer else subject)
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - timedelta(minutes=1))
               .not_valid_after(now + timedelta(days=1))
               .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
               .add_extension(
                   x509.AuthorityKeyIdentifier.from_issuer_public_key((issuer_key or key).public_key()),
                   critical=False)
               .add_extension(x509.KeyUsage(
                   digital_signature=True, content_commitment=False, key_encipherment=not ca,
                   data_encipherment=False, key_agreement=False, key_cert_sign=ca, crl_sign=ca,
                   encipher_only=None, decipher_only=None), critical=True))
    if server:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
    cert = builder.sign(issuer_key or key, hashes.SHA256())
    cert_path = tmp_path / f"{name}.pem"
    key_path = tmp_path / f"{name}-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    return cert, key, str(cert_path), str(key_path)


def test_missing_transport_trust_is_rejected():
    """The listener cannot be constructed without all required trust material."""
    with pytest.raises(ValueError):
        make_developer_server(None, host="127.0.0.1", port=12345,
                              certificate="cert", private_key="key",
                              client_ca="ca", peer_pins=[])


def test_https_requires_ca_and_pinned_client_certificate(tmp_path):
    """Only the pinned certificate from the trusted CA reaches the ASGI app."""
    ca, ca_key, ca_path, _ = _issue(tmp_path, "ca", ca=True)
    _, _, server_cert, server_key = _issue(tmp_path, "server", ca, ca_key, server=True)
    allowed, _, allowed_cert, allowed_key = _issue(tmp_path, "allowed", ca, ca_key)
    _, _, other_cert, other_key = _issue(tmp_path, "other", ca, ca_key)
    foreign_ca, foreign_key, _, _ = _issue(tmp_path, "foreign-ca", ca=True)
    _, _, foreign_cert, foreign_key_path = _issue(tmp_path, "foreign", foreign_ca, foreign_key)
    pin = hashlib.sha256(allowed.public_bytes(serialization.Encoding.DER)).hexdigest()
    calls = []

    async def app(scope, receive, send):
        assert scope["type"] == "http"
        assert scope["developer_mtls_verified"] is True
        calls.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def run():
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = make_developer_server(
            app, host="127.0.0.1", port=listener.getsockname()[1],
            certificate=server_cert, private_key=server_key, client_ca=ca_path,
            peer_pins=[pin],
        )
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async def ready():
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("test server stopped before starting")
                    await asyncio.sleep(0.01)
            await asyncio.wait_for(ready(), timeout=10)
            url = f"https://127.0.0.1:{listener.getsockname()[1]}/test"
            for certificate, key, allowed_peer in [
                (allowed_cert, allowed_key, True),
                (other_cert, other_key, False),
                (foreign_cert, foreign_key_path, False),
                (None, None, False),
            ]:
                context = ssl.create_default_context(cafile=ca_path)
                if certificate:
                    context.load_cert_chain(certificate, key)
                async with httpx.AsyncClient(verify=context, trust_env=False, timeout=5) as client:
                    if allowed_peer:
                        assert (await client.get(url)).status_code == 200
                    else:
                        with pytest.raises(httpx.TransportError):
                            await client.get(url, headers={"x-client-cert": "forged"})
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=10)
            listener.close()

    asyncio.run(run())
    assert calls == ["/test"]


def test_pinned_service_still_requires_a_delegated_actor(tmp_path, monkeypatch):
    """A trusted service alone cannot call the developer API."""
    import developer_api

    ca, ca_key, ca_path, _ = _issue(tmp_path, "api-ca", ca=True)
    _, _, server_cert, server_key = _issue(tmp_path, "api-server", ca, ca_key, server=True)
    peer, _, peer_cert, peer_key = _issue(tmp_path, "api-peer", ca, ca_key)
    pin = hashlib.sha256(peer.public_bytes(serialization.Encoding.DER)).hexdigest()

    async def authorize(token, **kwargs):
        if token != "valid-user":
            raise developer_api.AuthorizationDenied("denied")
        return {"tenant": "tenant", "actor": "user"}

    class Github:
        def get_repo(self, name):
            assert name == "example/repo"
            return self

        def get_branch(self, name):
            assert name == "dev"
            return type("Branch", (), {"commit": type("Commit", (), {"sha": "a" * 40})()})()

        def close(self):
            pass

    class Operations:
        def recover_reviews(self):
            pass

        def process_review_once(self, **kwargs):
            return False

    monkeypatch.setattr(developer_api, "authorize_developer", authorize)
    settings = {"developer_api": {"enabled": True, "tenant": "t", "audience": "a",
                                  "scope": "s", "client_id": "c", "policy": {}}}
    app = developer_api.create_developer_app(
        load_config=lambda: settings, graph_config=lambda: None,
        resolve_repository=lambda cfg, repo: repo if repo == "example/repo" else None,
        github_client=Github, operations=Operations(), review_ready=lambda *_: True,
        reviewer=lambda *_: None,
    )

    async def run():
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = make_developer_server(
            app, host="127.0.0.1", port=listener.getsockname()[1],
            certificate=server_cert, private_key=server_key, client_ca=ca_path,
            peer_pins=[pin],
        )
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async def ready():
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("test server stopped before starting")
                    await asyncio.sleep(0.01)
            await asyncio.wait_for(ready(), timeout=10)
            context = ssl.create_default_context(cafile=ca_path)
            context.load_cert_chain(peer_cert, peer_key)
            url = f"https://127.0.0.1:{listener.getsockname()[1]}/v1/developer-environments/dev-head"
            async with httpx.AsyncClient(verify=context, trust_env=False, timeout=5) as client:
                params = {"repository": "example/repo"}
                assert (await client.get(url, params=params,
                                         headers={"Authorization": "Bearer invalid"})).status_code == 403
                result = await client.get(url, params=params,
                                          headers={"Authorization": "Bearer valid-user"})
                assert result.status_code == 200 and result.json()["base_sha"] == "a" * 40
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=10)
            listener.close()

    asyncio.run(run())
