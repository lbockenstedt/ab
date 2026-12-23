"""Unstarted, direct mTLS transport for the private developer service."""

import hashlib
import hmac
import re
import ssl

import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol


def _peer_matches(transport, pins):
    """Match the TLS peer certificate itself, never a request header."""
    tls = transport.get_extra_info("ssl_object")
    if tls is None:
        return False
    try:
        certificate = tls.getpeercert(binary_form=True)
    except (ssl.SSLError, ValueError):
        return False
    if not certificate:
        return False
    fingerprint = hashlib.sha256(certificate).hexdigest()
    return any(hmac.compare_digest(fingerprint, pin) for pin in pins)


def make_developer_server(app, *, host, port, certificate, private_key, client_ca, peer_pins):
    """Build, but do not start, a dedicated HTTPS server with a pinned mTLS peer."""
    if (not isinstance(host, str) or not host or not isinstance(port, int)
            or isinstance(port, bool) or not 1 <= port <= 65535
            or any(not isinstance(path, str) or not path for path in
                   (certificate, private_key, client_ca))
            or not isinstance(peer_pins, list) or not peer_pins
            or any(not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{64}", pin)
                   for pin in peer_pins)):
        raise ValueError("Incomplete developer transport configuration")
    pins = tuple(peer_pins)

    class PinnedClientProtocol(H11Protocol):
        """Close connections whose verified TLS certificate is not pinned."""

        def connection_made(self, transport):
            """Record TLS identity before any HTTP request can be processed."""
            self._developer_peer_verified = _peer_matches(transport, pins)
            super().connection_made(transport)
            if not self._developer_peer_verified:
                transport.close()
                return
            app = self.app

            async def verified_app(scope, receive, send):
                """Pass the in-process TLS decision, never an HTTP header."""
                scope["developer_mtls_verified"] = True
                await app(scope, receive, send)

            self.app = verified_app

        def data_received(self, data):
            """Do not dispatch HTTP data from an unverified connection."""
            if not self._developer_peer_verified:
                self.transport.close()
                return
            super().data_received(data)

    config = uvicorn.Config(
        app, host=host, port=port, http=PinnedClientProtocol, ws="none",
        ssl_certfile=certificate, ssl_keyfile=private_key, ssl_ca_certs=client_ca,
        ssl_cert_reqs=ssl.CERT_REQUIRED, ssl_version=ssl.PROTOCOL_TLS_SERVER,
        proxy_headers=False, access_log=False, limit_concurrency=20,
    )
    return uvicorn.Server(config)
