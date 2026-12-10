"""AppBuilder Hub agent — a self-contained WebSocket agent client.

This makes AppBuilder authenticate to the Lab Manager (LM) Hub the same way every
other spoke/agent does: zero-touch connect, admin approval in the Hub WebUI,
HMAC session-key exchange, then signed heartbeats + request/response messages
over a single persistent WebSocket. It replaces the old static-token HTTP
calls (LM_ADMIN_TOKEN / X-Admin-Token), which the Hub never actually honored.

The module is intentionally self-contained — it reimplements the Hub's signing
scheme (core/src/security/signer.py) and mirrors the connect/auth/heartbeat
handshake from core/src/messaging/control_plane.py without importing the lm
package, so AppBuilder can run on hosts that don't have the lm source tree.
"""

# Standard-library imports.
import asyncio
import dataclasses
import collections
import errno
import hashlib
import hmac
import json
import logging
import os
import socket
import ssl
import stat
import sys
import threading
import time
import uuid
from typing import Any, Callable, Dict, Optional

# WebSocket client library.
import websockets
from websockets.exceptions import ConnectionClosedError

# Self-contained runtime DEBUG/INFO flip used by the WebUI "Enable Debug"
# button (the Hub broadcasts SET_LOG_LEVEL to every connected spoke). Inline
# fallback because ab does NOT import lm/core (see module docstring) — the
# fallback is the standard block.
try:
    from logging_setup import set_log_level
except ImportError:
    try:
        from core.src.logging_setup import set_log_level
    except ImportError:
        def set_log_level(enabled):
            """Fallback: set the root logger and every named logger to DEBUG or INFO."""
            # Apply the level to the root and every existing logger.
            level = logging.DEBUG if enabled else logging.INFO
            logging.getLogger().setLevel(level)
            for _n in list(logging.root.manager.loggerDict):
                logging.getLogger(_n).setLevel(level)
            return level

# Logger for this module.
logger = logging.getLogger("HubAgent")


class HubNotReadyError(RuntimeError):
    """A hub request could not be dispatched because the connection was not ready."""


class _HubLogRelayHandler(logging.Handler):
    """Captures INFO+ records into a bounded ring buffer for relay to the hub as
    SPOKE_LOG. Per logging-observability-contract.md: the AppBuilder's own logs
    and crashes must reach the hub (Error Log + the AppBuilder's own GET_LOGS) —
    the tool that triages every module can't be the one blind spot. Buffered
    while disconnected; drained by the relay task once connected."""

    def __init__(self, buf: "collections.deque"):
        """Store the shared ring buffer that records are appended to."""
        # INFO and above only.
        super().__init__(level=logging.INFO)
        self._buf = buf

    def emit(self, record: logging.LogRecord) -> None:
        """Append a formatted, timestamped line to the buffer (never raises)."""
        # Format as "time [LEVEL] logger: message"; logging must never fail.
        try:
            self._buf.append(
                f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{record.levelname}] "
                f"{record.name}: {self.format(record)}")
        except Exception:
            pass


# Reconnect backoff (seconds) after a lost/failed connection.
_RECONNECT_DELAY = 5
# Heartbeat interval and handshake timeout, in seconds.
_HEARTBEAT_INTERVAL = 30
_HANDSHAKE_TIMEOUT = 5.0
# After the hub rejects our client cert we disengage it (connect on the session
# key). Retry the cert on a natural reconnect once this long has passed since the
# rejection, so ab auto-recovers mTLS once the hub is taught to trust the
# cert — no manual restart needed.
_CERT_RETRY_INTERVAL = 300

# Errnos that mean "nothing is listening / no route" — the hub is DOWN, not
# refusing us. An LM upgrade restarts the hub, so this is the ordinary case.
_HUB_DOWN_ERRNOS = {errno.ECONNREFUSED, errno.EHOSTUNREACH, errno.ENETUNREACH,
                    errno.ENETDOWN, errno.ETIMEDOUT, errno.EHOSTDOWN}


# Hub commands whose handlers do minutes of work (an LLM turn, a cross-repo
# GitHub dedup search). These MUST NOT be awaited inline in the receive loop:
# while the consumer is suspended nothing drains the socket, the library's
# receive queue (default max_queue=32) fills, it stops reading the transport,
# and a hub that restarts has its close frame left unread — the socket parks in
# CLOSE-WAIT and the agent never notices it was disconnected. Running the work
# off-thread (run_in_executor/to_thread) frees the EVENT LOOP but not the
# CONSUMER, so it does not help; the dispatch itself has to be concurrent.
# Everything not listed here stays inline, because ordering matters for the
# onboarding/approval frames (APPROVED, SPOKE_UPDATE_SESSION_KEY, ...).
_SLOW_CMDS = frozenset({"ANALYZE_LOGS", "ESCALATE_LOG_ISSUE", "HELP_ASK", "help_ask",
                        # Simulation Build Assistant sessions (sim_session.py). Most
                        # are fast, but START/SUBMIT touch disk + GitHub, and a
                        # browser polls every ~1.5s, so none run inline.
                        "SIM_SESSION_PING", "SIM_SESSION_START", "SIM_SESSION_REPLY",
                        "SIM_SESSION_POLL", "SIM_SESSION_CANCEL", "SIM_SESSION_SUBMIT",
                        # Bug/Feature Request capture sessions (request_session.py).
                        "REQ_SESSION_PING", "REQ_SESSION_START", "REQ_SESSION_REPLY",
                        "REQ_SESSION_POLL", "REQ_SESSION_CANCEL", "REQ_SESSION_SUBMIT",
                        "REQ_SESSION_FILED",
                        # OS Updates check shells out to apt (os_updates_ab.py).
                        "OS_UPDATE_CHECK", "OS_UPDATE_APPLY",
                        "OS_UPDATE_APPLY_PACKAGES", "OS_REBOOT"})
# Backstop against a flood of slow commands spawning unbounded tasks. Real
# traffic runs 1-2 concurrently; at the cap we drop and let the hub's durable
# mailbox redeliver, rather than stall the reader (the bug we're fixing).
_MAX_INFLIGHT_HANDLERS = 8


def _hub_unreachable(exc: BaseException) -> bool:
    """True when the connection failed because the hub never answered.

    The cert-rejection heuristic below must fire ONLY when the hub answered and
    refused our client certificate. Without this split, a hub that is simply
    restarting (every LM upgrade → connection refused) is misread as "our cert
    was rejected": ab disengages mTLS and then won't retry the cert for
    _CERT_RETRY_INTERVAL (5 min), turning a routine restart into a five-minute
    mTLS outage.

    An ssl.SSLError is deliberately NOT unreachable — the TLS layer only speaks
    when something IS listening, so it stays a rejection candidate (as does a
    reset mid-handshake, which is how a server commonly refuses a client cert).
    """
    # Timeouts and DNS failures mean the hub never answered.
    if isinstance(exc, (asyncio.TimeoutError, socket.gaierror, socket.timeout)):
        return True                      # timed out / DNS — hub never answered
    if isinstance(exc, ssl.SSLError):
        return False                     # TLS spoke → the hub is up
    # Connection refused / no route errors mean the hub is down.
    if isinstance(exc, OSError) and exc.errno in _HUB_DOWN_ERRNOS:
        return True
    return False


class MessageSigner:
    """HMAC-SHA256 over the canonical JSON of a message (signature excluded).

    Mirrors lm/core/src/security/signer.py exactly: recursively sort dict keys,
    serialize with separators=(',',':'). Python's json.dumps(sort_keys=True)
    sorts nested dict keys recursively too, so this matches the Hub's verify
    path (main.py: json.dumps(data, sort_keys=True, separators=(',',':'))).
    """

    def __init__(self, secret: str):
        """Store the shared HMAC secret."""
        # Shared HMAC secret.
        self.secret = secret

    @staticmethod
    def _canonicalize(obj: Any) -> Any:
        """Return obj with dict keys sorted recursively."""
        # Sort dict keys recursively; lists keep their order.
        if isinstance(obj, dict):
            return {k: MessageSigner._canonicalize(obj[k]) for k in sorted(obj.keys())}
        if isinstance(obj, list):
            return [MessageSigner._canonicalize(i) for i in obj]
        return obj

    def sign(self, msg: Dict[str, Any]) -> str:
        """Return the hex HMAC-SHA256 of msg's canonical JSON, ignoring any "signature" field."""
        # Drop the signature, sort the keys, and serialise compactly.
        data = {k: v for k, v in msg.items() if k != "signature"}
        canonical = self._canonicalize(data)
        message_bytes = json.dumps(canonical, separators=(",", ":")).encode()
        return hmac.new(self.secret.encode(), message_bytes, hashlib.sha256).hexdigest()

    def verify(self, msg: Dict[str, Any]) -> bool:
        """True if msg's "signature" matches its contents."""
        # Unsigned messages fail.
        sig = msg.get("signature")
        if not sig:
            return False
        return hmac.compare_digest(self.sign(msg), sig)

    def sign_bytes(self, message_bytes: bytes) -> str:
        """Return the hex HMAC-SHA256 of raw bytes."""
        # HMAC-SHA256 with the shared secret.
        return hmac.new(self.secret.encode(), message_bytes, hashlib.sha256).hexdigest()

    def verify_bytes(self, message_bytes: bytes, signature: str) -> bool:
        """True if signature is the HMAC of message_bytes (constant-time compare)."""
        # Constant-time comparison.
        return hmac.compare_digest(self.sign_bytes(message_bytes), signature)


def encode_frame(signer, msg: Dict[str, Any]) -> str:
    """Wire form ``<sig>.<body>`` — body serialized ONCE, sig over those exact
    bytes; byte-identical to lm/core so the Hub verifies received bytes directly."""
    # Serialise once and sign exactly those bytes (empty signature when unsigned).
    body = json.dumps(msg, separators=(",", ":"))
    sig = signer.sign_bytes(body.encode()) if signer is not None else ""
    return sig + "." + body


def split_frame(wire: str):
    """Split ``<sig>.<body>`` → (sig, body) on the FIRST '.'; unsigned = ('', body)."""
    # Split on the first "."; no dot means unsigned.
    sig, sep, body = wire.partition(".")
    return ("", wire) if not sep else (sig, body)


def _normalize_hub_ws_url(url: Optional[str]) -> Optional[str]:
    """Fill in a pinned HUB_WS_URL's scheme/port/path with sane defaults.

    Mirrors ``BaseControlPlane._normalize_hub_url`` (core/src/messaging/
    control_plane.py) — this module is intentionally self-contained and
    doesn't import the lm package, so the logic is ported rather than shared.
    ``websockets.connect()`` dials the URL verbatim; a bare host or a URL
    missing the ``/ws/spoke`` path connects to the wrong thing. Defaults:
    scheme -> ``wss``, port -> ``443``, path -> ``/ws/spoke`` (only when the
    port is 443 — a pin to some other, explicitly-given port is assumed to be
    a legacy raw-socket listener with no path routing, so it's left alone).
    Empty/``None`` pass through unchanged.
    """
    # Empty: unchanged.
    if not url:
        return url
    # Add a wss:// scheme if there is none, then parse.
    raw = url.strip()
    if "://" not in raw:
        raw = "wss://" + raw
    from urllib.parse import urlsplit, urlunsplit
    try:
        parts = urlsplit(raw)
    except Exception:
        return url
    # Fill in a default scheme.
    scheme = parts.scheme or "wss"
    netloc = parts.netloc
    # Add port 443 if no port was given (ignoring IPv6 brackets).
    host_part = netloc.rsplit("]", 1)[-1] if netloc else netloc
    if netloc and ":" not in host_part:
        netloc = f"{netloc}:443"
        port = 443
    else:
        port = parts.port
    # ws on 443 means wss.
    if scheme == "ws" and port == 443:
        scheme = "wss"
    # On 443, default the path to /ws/spoke; otherwise drop a trailing slash.
    path = parts.path
    if port == 443 and path in ("", "/"):
        path = "/ws/spoke"
    elif path not in ("", "/"):
        path = path.rstrip("/")
    return urlunsplit((scheme, netloc, path, "", ""))


class HubAgentClient:
    """Persistent Hub WebSocket agent for AppBuilder.

    Runs an asyncio event loop in a daemon thread. Sync callers use
    request_sync(); the loop handles connect/auth/heartbeat/receive.
    """

    def __init__(
        self,
        hub_ws_url: str,
        spoke_id: str,
        secret: str = "",
        hub_secret: str = "",
        on_status: Optional[Callable[[str, str], None]] = None,
        on_secret: Optional[Callable[[str], None]] = None,
        on_hub_secret: Optional[Callable[[str], None]] = None,
        on_connection: Optional[Callable[[bool], None]] = None,
        recovery_psk: str = "",
        on_recovery_psk: Optional[Callable[[str], None]] = None,
    ):
        """Set up connection settings, TLS/mTLS options, callbacks and the log relay.
        Nothing connects until start() is called.
        """
        # Hub URL, our identity, and the secrets for signing and verifying.
        self.hub_ws_url = _normalize_hub_ws_url(hub_ws_url)
        self.spoke_id = spoke_id
        self.secret = secret or ""
        self.hub_secrets = [hub_secret] if hub_secret else []
        # Callbacks for status changes and new secrets (no-ops if not given).
        self.on_status = on_status or (lambda _s, _m: None)
        self.on_secret = on_secret or (lambda _s: None)
        # Fired with the LIVE socket state (True on a completed handshake, False when
        # the connection drops) so the UI can show whether ab is ACTUALLY
        # connected right now — distinct from on_status, which reports the
        # registration state (approved/pending) that persists across brief drops.
        self.on_connection = on_connection or (lambda _c: None)
        self.on_hub_secret = on_hub_secret or (lambda _s: None)
        # Recovery pre-shared key and its change callback.
        self.recovery_psk = (recovery_psk or "").strip()
        self.on_recovery_psk = on_recovery_psk or (lambda _s: None)

        # wss:// TLS to the unified :443 hub. Default: encrypt WITHOUT authenticating
        # the self-signed hub cert (matches BaseControlPlane._client_ssl_ctx); set
        # LM_HUB_TLS_VERIFY=1 + LM_HUB_CA_CERT to verify against a shipped CA.
        self._tls_verify = os.environ.get("LM_HUB_TLS_VERIFY", "0") == "1"
        # Preserve whether the operator actually provided LM_HUB_CA_CERT
        # BEFORE applying the /etc/ab/hub-ca.pem default below — once the
        # default is substituted in, "unset" and "explicitly set to the
        # default path" become indistinguishable from a bare truthiness check
        # on self._tls_ca_cert (which is never empty afterward), so the
        # not-set diagnostic in _client_ssl_ctx would be permanently
        # unreachable without this flag (ab#204/#205 reviewer finding).
        self._tls_ca_cert_explicit = bool((os.environ.get("LM_HUB_CA_CERT", "") or "").strip())
        self._tls_ca_cert = ((os.environ.get("LM_HUB_CA_CERT", "") or "").strip()
                             or "/etc/ab/hub-ca.pem")
        # mTLS CLIENT identity for the wss connection: a Hub-Local-CA clientAuth
        # cert delivered by SPOKE_SET_MTLS_CLIENT_CERT (NOT the LE WebUI cert —
        # public CAs can't issue a cert that chains to the hub's client CA, so an
        # LE cert presented here is rejected at the handshake). When both files
        # exist the SSL context presents them so the hub can mutually-authenticate
        # ab — required by hubs that gate data reads (HUB_REQUEST log/update) on a
        # pinned client cert.
        self._client_cert_file = (os.environ.get("AB_HUB_CLIENT_CERT")
                                  or "/etc/ab/hub-client-cert.pem")
        self._client_key_file = (os.environ.get("AB_HUB_CLIENT_KEY")
                                 or "/etc/ab/hub-client-key.pem")
        # Present the client cert whenever it exists — the hub's reverse
        # HUB_REQUEST channel (log reads + fleet update triggers) is authorized
        # ONLY for the connection that presents the pinned AppBuilder cert over mTLS
        # (_hub_request_authorized), so ab MUST present it to read hub data.
        # AB_HUB_MTLS=0 force-disables (debug). But an UNTRUSTED cert breaks
        # the wss handshake entirely, so _present_cert is a runtime fallback: a
        # handshake failure while presenting flips it off for the next attempt
        # (recover the session-key connection so a corrected cert can be
        # re-deployed), and INSTALL_CERT flips it back on to try the fresh cert.
        self._hub_mtls = os.environ.get("AB_HUB_MTLS", "1") != "0"
        self._present_cert = True
        self._presented_cert = False   # was a cert presented on the current attempt?
        self._cert_ever_worked = False  # did a handshake ever SUCCEED while presenting the cert?
        self._last_conn_error = ""      # last hub-connection error (surfaced on Diagnostics)
        self._cert_rejected = False     # did the hub reject our client cert (handshake died)?
        self._cert_rejected_at = None   # unix ts of the last cert rejection

        # Message signer (only once we have a secret).
        self.signer = MessageSigner(self.secret) if self.secret else None
        # Pending request Futures and optional HUB_PROGRESS handlers keyed by header.message_id.
        self._pending: Dict[str, asyncio.Future] = {}
        self._progress_callbacks: Dict[str, Callable[[dict], None]] = {}
        self._progress_events: Dict[str, asyncio.Event] = {}
        # Long-running handlers dispatched off the receive loop (see _SLOW_CMDS).
        # Held so they aren't garbage-collected mid-flight, and so the in-flight
        # count can be capped.
        self._inflight: set = set()
        # Live socket, approval state, and the loop/thread that run the client.
        self._ws = None
        self._approved = bool(self.secret)  # optimistic; corrected by Hub messages
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

        # Log relay to the hub (contract reqs 1-4). Handler installed ONCE on the
        # root logger; records buffer here while disconnected and are drained as
        # SPOKE_LOG by _log_relay_task once connected. Bounded ring (drop-oldest)
        # so a long hub outage keeps the most recent lines.
        self._log_relay_buf: "collections.deque" = collections.deque(maxlen=1000)
        _relay_handler = _HubLogRelayHandler(self._log_relay_buf)
        _relay_handler.setFormatter(logging.Formatter("%(message)s"))
        logging.getLogger().addHandler(_relay_handler)
        self._install_uncaught_exception_relay()

        # Try to load the hub CA from the WebUI cert.
        self._bootstrap_hub_ca_from_webui_cert()

    # -------------------------------------------------------------- log relay

    def _install_uncaught_exception_relay(self) -> None:
        """Route uncaught SYNC exceptions through the HubAgent logger (→ relay →
        hub) before the interpreter's default handler. asyncio counterpart set
        in _run(). Contract req 4."""
        _prev = sys.excepthook

        def _hook(exc_type, exc, tb):
            """Log the uncaught exception (except Ctrl+C), then call the previous hook."""
            # Log it, unless it is a Ctrl+C, then always call the previous hook.
            try:
                if not issubclass(exc_type, KeyboardInterrupt):
                    logger.error("Uncaught exception", exc_info=(exc_type, exc, tb))
            finally:
                _prev(exc_type, exc, tb)

        # Install the hook.
        sys.excepthook = _hook

    def _asyncio_exception_relay(self, loop, context) -> None:
        """asyncio loop exception handler — relays unhandled task exceptions
        through the HubAgent logger then defers to the default handler."""
        # Log the exception (or the message if there is none), then call the default handler.
        exc = context.get("exception")
        msg = context.get("message") or "unhandled asyncio exception"
        if exc is not None:
            logger.error("Uncaught asyncio exception: %s", msg, exc_info=exc)
        else:
            logger.error("asyncio error: %s", msg)
        loop.default_exception_handler(context)

    async def _log_relay_task(self, websocket) -> None:
        """Drain the buffered log records to the hub as signed SPOKE_LOG frames
        every 5s. The hub registers this agent in active_connections (it auths
        as a spoke), so SPOKE_LOG lands in agent_logs[spoke_id] → Error Log +
        GET_LOGS."""
        # Every 5 seconds, send up to 300 buffered lines.
        while True:
            await asyncio.sleep(5)
            entries = []
            while self._log_relay_buf and len(entries) < 300:
                entries.append(self._log_relay_buf.popleft())
            if not entries:
                continue
            # Wrap them in a signed SPOKE_LOG message; a send failure is only logged at debug.
            try:
                msg = {
                    "header": {"message_id": str(uuid.uuid4()), "timestamp": time.time(),
                               "sender_id": self.spoke_id, "destination_id": "hub"},
                    "payload": {"type": "SPOKE_LOG", "data": {"entries": entries}},
                }
                await websocket.send(encode_frame(self.signer, msg))
            except Exception as e:  # noqa: BLE001
                logger.debug("AppBuilder log relay send failed: %s", e)

    # ------------------------------------------------------------------ public

    def start(self) -> None:
        """Start the client in a background daemon thread."""
        # Already running: nothing to do.
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def _runner():
            """Run the client's event loop in this thread until _run() ends."""
            # Create and own a new event loop for this thread.
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            # Run the main loop; log and report if it dies.
            try:
                self.loop.run_until_complete(self._run())
            except Exception as e:  # pragma: no cover — logged for diagnostics
                logger.error("Hub agent loop exited: %s", e)
                self.on_status("error", f"agent loop exited: {e}")
            finally:
                self.loop.close()

        # Start the background thread.
        self._thread = threading.Thread(target=_runner, name="hub-agent", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the client: signal the loop to stop and fail any pending requests."""
        # Signal stop and cancel pending requests on the loop.
        self._stop.set()
        if self.loop:
            asyncio.run_coroutine_threadsafe(self._cancel_all(), self.loop)

    async def _cancel_all(self, reason="agent shutting down"):
        """Fail pending requests when their connection or the agent stops."""
        # Fail every waiting request, then clear the table.
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(RuntimeError(reason))
        self._pending.clear()
        if hasattr(self, "_progress_callbacks"):
            self._progress_callbacks.clear()
        if hasattr(self, "_progress_events"):
            self._progress_events.clear()

    def request_sync(self, req_type: str, data: Optional[dict] = None, timeout: float = 20.0,
                     report_failure: bool = False, *,
                     on_progress: Optional[Callable[[dict], None]] = None,
                     max_total_timeout: Optional[float] = None) -> Optional[dict]:
        """Thread-safe request. Returns the result dict, or None if the agent
        is not approved/connected (callers treat None as "skip, not 401")."""
        # Not running or not approved: skip.
        if not self.loop or not self._approved:
            return {"status": "ERROR", "code": "no_hub"} if report_failure else None
        # Run the async request on the agent's loop and wait for it.
        try:
            req_kw = {}
            if on_progress is not None:
                req_kw["on_progress"] = on_progress
            if max_total_timeout is not None:
                req_kw["max_total_timeout"] = max_total_timeout
            coro = self.request(req_type, data or {}, timeout, **req_kw)
            future = asyncio.run_coroutine_threadsafe(coro, self.loop)
            wait_limit = max(timeout, max_total_timeout or timeout) + 5
            return future.result(timeout=wait_limit)
        except HubNotReadyError as e:
            logger.warning("Hub request '%s' was not dispatched: %s", req_type, e)
            return {"status": "ERROR", "code": "no_hub"} if report_failure else None
        except Exception as e:
            logger.warning("Hub request '%s' failed: %s", req_type, e)
            return {"status": "ERROR", "code": "dispatch_outcome_unknown"} if report_failure else None

    async def request(self, req_type: str, data: dict, timeout: float = 20.0, *,
                      on_progress: Optional[Callable[[dict], None]] = None,
                      max_total_timeout: Optional[float] = None) -> dict:
        """Send a signed HUB_REQUEST and await the correlated HUB_RESPONSE.

        When ``on_progress`` or ``max_total_timeout`` is given, inbound
        ``HUB_PROGRESS`` frames for this request refresh the idle ``timeout``
        window up to ``max_total_timeout`` so queued jobs do not time out
        while the hub is actively reporting queue progress.
        """
        # Need both a signer and a live socket.
        if not self.signer or not self._ws:
            raise HubNotReadyError("agent not ready (no secret or no connection)")

        # Build the signed HUB_REQUEST with a fresh message id.
        msg_id = str(uuid.uuid4())
        msg = {
            "header": {
                "message_id": msg_id,
                "timestamp": round(time.time(), 6),
                "sender_id": self.spoke_id,
                "destination_id": "hub",
            },
            "payload": {"type": "HUB_REQUEST", "data": {"type": req_type, **data}},
        }

        # Register a future (and optional progress listener), send, and wait.
        fut = asyncio.get_event_loop().create_future()
        self._pending[msg_id] = fut
        progress_callbacks = self.__dict__.setdefault("_progress_callbacks", {})
        progress_events = self.__dict__.setdefault("_progress_events", {})
        progress_evt = None
        if on_progress is not None or max_total_timeout is not None:
            progress_evt = asyncio.Event()
            progress_events[msg_id] = progress_evt
            if callable(on_progress):
                progress_callbacks[msg_id] = on_progress
        try:
            await self._ws.send(encode_frame(self.signer, msg))
            if progress_evt is None:
                return await asyncio.wait_for(fut, timeout=timeout)
            hard_cap = max(timeout, max_total_timeout if max_total_timeout is not None else timeout)
            hard_deadline = time.monotonic() + hard_cap
            while not fut.done():
                remaining = hard_deadline - time.monotonic()
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                wait_slice = min(timeout, remaining)
                evt_task = asyncio.create_task(progress_evt.wait())
                try:
                    done, _ = await asyncio.wait(
                        {fut, evt_task}, timeout=wait_slice, return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    if not evt_task.done():
                        evt_task.cancel()
                        try:
                            await evt_task
                        except asyncio.CancelledError:
                            pass
                if fut.done():
                    return fut.result()
                if evt_task in done and progress_evt.is_set():
                    progress_evt.clear()
                    continue
                raise asyncio.TimeoutError()
            return fut.result()
        finally:
            self._pending.pop(msg_id, None)
            progress_callbacks.pop(msg_id, None)
            progress_events.pop(msg_id, None)

    def report_probe(self, source_ip: str, path: str, method: str) -> None:
        """Fire-and-forget: relay a detected HTTPS-port scanner probe up to the
        hub (``HTTP_PROBE_REPORT``) so it auto-blocks the source centrally on the
        NSG — one deny protects every edge. Thread-safe: called from the FastAPI
        request thread, it schedules the signed send on the agent's own loop. A
        no-op when not connected/approved (best-effort; the hub also detects
        probes on its own :443). The hub re-classifies the path server-side and
        rate-caps this reporter, so a report can never be abused to block an
        arbitrary victim."""
        # Only when connected and approved.
        loop = self.loop
        if loop is None or self._ws is None or self.signer is None or not self._approved:
            return
        data = {"source_ip": source_ip or "", "path": path, "method": method,
                "node": self.spoke_id or "appbuilder"}

        async def _send():
            """Send the signed HTTP_PROBE_REPORT; failures are only logged at debug."""
            # Build and send the report.
            try:
                msg = {"header": {"message_id": str(uuid.uuid4()),
                                  "timestamp": round(time.time(), 6),
                                  "sender_id": self.spoke_id, "destination_id": "hub"},
                       "payload": {"type": "HTTP_PROBE_REPORT", "data": data}}
                await self._ws.send(encode_frame(self.signer, msg))
            except Exception as e:  # noqa: BLE001
                logger.debug("HTTP_PROBE_REPORT send failed: %s", e)

        # Schedule the send on the agent's loop without waiting.
        try:
            asyncio.run_coroutine_threadsafe(_send(), loop)
        except Exception:  # noqa: BLE001 — never break the request path over telemetry
            pass

    def report_login_failure(self, source_ip: str, username: str) -> None:
        """Fire-and-forget: relay a failed AppBuilder WebUI login up to the hub
        (``APP_LOGIN_FAILURE``) so repeated attempts from one source are counted
        toward the SAME brute-force threshold as the hub's own ``/login`` — a
        single NSG deny protects every edge, not just the hub's. Thread-safe:
        called from the FastAPI request thread, schedules the signed send on the
        agent's own loop. A no-op when not connected/approved — ab's own login
        still works (local ``auth.py`` check already happened; this is telemetry
        only). The hub rate-caps this reporter, so a report can never be abused
        to block an arbitrary victim."""
        # Only when connected and approved.
        loop = self.loop
        if loop is None or self._ws is None or self.signer is None or not self._approved:
            return
        data = {"source_ip": source_ip or "", "username": (username or "")[:128],
                "node": self.spoke_id or "appbuilder"}

        async def _send():
            """Send the signed APP_LOGIN_FAILURE; failures are only logged at debug."""
            # Build and send the report.
            try:
                msg = {"header": {"message_id": str(uuid.uuid4()),
                                  "timestamp": round(time.time(), 6),
                                  "sender_id": self.spoke_id, "destination_id": "hub"},
                       "payload": {"type": "APP_LOGIN_FAILURE", "data": data}}
                await self._ws.send(encode_frame(self.signer, msg))
            except Exception as e:  # noqa: BLE001
                logger.debug("APP_LOGIN_FAILURE send failed: %s", e)

        # Schedule the send on the agent's loop without waiting.
        try:
            asyncio.run_coroutine_threadsafe(_send(), loop)
        except Exception:  # noqa: BLE001 — never break the request path over telemetry
            pass

    async def _handle_analyze_logs(self, msg, data):
        """The LM hub has no LLM of its own, so it delegates Log Analysis to us (we
        own the models + already read hub logs). Run analyze_logs off the event-loop
        thread and reply with the result; correlation_id lets the hub's
        request_response match the answer. The hub must use a long timeout (LLM).

        latency_sensitive=False here (unlike routes.py's synchronous Log Analysis
        panel caller): this runs on a background executor thread with no human
        blocked on the reply, only the hub's own long request timeout."""
        # Imported here to keep the agent light at startup.
        import asyncio as _aio
        from llm_client import analyze_logs, parse_log_verdict, is_llm_cooldown_error
        from model_selection import LlmRequirements
        # Read the request and set default results.
        title = str(data.get("title") or "logs")[:200]
        log_text = data.get("logs") or ""
        status, analysis, verdict, error = "ok", "", "none", None
        try:
            # No logs: error.
            if not str(log_text).strip():
                status, error = "error", "no logs provided"
            else:
                # Run the analysis in a worker thread with a small, capable, non-urgent model.
                reqs = LlmRequirements(complexity="small", latency_sensitive=False,
                                       deprioritize_local=True,
                                       prefer_capable_within_tier=True,
                                       min_context_tokens=len(log_text) // 4)
                raw = await _aio.get_event_loop().run_in_executor(
                    None, lambda: analyze_logs(log_text, title, requirements=reqs))
                verdict, analysis = parse_log_verdict(raw)
        # On failure, report the error (saying so when every provider is cooling down).
        except Exception as e:  # noqa: BLE001
            status = "error"
            error = (f"all LLM providers are cooling down / unavailable: {e}"
                     if is_llm_cooldown_error(e) else str(e))
            logger.warning("ANALYZE_LOGS failed: %s", e)
        # Not connected any more: nothing to reply to.
        if self._ws is None or self.signer is None:
            return
        # Reply with the result, linked to the request's message id.
        reply = {
            "correlation_id": msg.get("header", {}).get("message_id"),
            "header": {"message_id": str(uuid.uuid4()), "timestamp": round(time.time(), 6),
                       "sender_id": self.spoke_id, "destination_id": "hub"},
            "payload": {"type": "COMMAND_RESULT",
                        "data": {"status": status, "analysis": analysis, "verdict": verdict,
                                 "error": error, "title": title}},
        }
        try:
            await self._ws.send(encode_frame(self.signer, reply))
        except Exception as e:  # noqa: BLE001
            logger.warning("ANALYZE_LOGS reply send failed: %s", e)

    async def _handle_escalate_log_issue(self, msg, data):
        """Tier-2: the LM hub's log sentinel flagged a real problem in a module and
        escalated it here for deep triage. File a GitHub issue (module repo, deduped)
        so the RepoScan -> fix pipeline engages; AppBuilder's fix step can pull ALL logs.
        Runs off-thread (GitHub I/O) and replies with the filing outcome."""
        import asyncio as _aio
        # Read the escalation details.
        module = str(data.get("module") or "hub")
        log_slice = data.get("logs") or data.get("log_slice") or ""
        analysis = data.get("analysis") or ""
        verdict = data.get("verdict") or "escalate"
        status, detail = "ok", ""
        # File the issue in a worker thread (GitHub calls block).
        try:
            from log_scan import file_escalated_issue
            ok, detail = await _aio.get_event_loop().run_in_executor(
                None, lambda: file_escalated_issue(module, log_slice, analysis, verdict))
            status = "ok" if ok else "error"
            logger.info("ESCALATE_LOG_ISSUE module=%s -> %s (%s)", module,
                        "filed" if ok else "not filed", detail)
        except Exception as e:  # noqa: BLE001
            status, detail = "error", str(e)
            logger.warning("ESCALATE_LOG_ISSUE failed for module=%s: %s", module, e)
        # Not connected any more: nothing to reply to.
        if self._ws is None or self.signer is None:
            return
        # Reply with the outcome, linked to the request's message id.
        reply = {
            "correlation_id": msg.get("header", {}).get("message_id"),
            "header": {"message_id": str(uuid.uuid4()), "timestamp": round(time.time(), 6),
                       "sender_id": self.spoke_id, "destination_id": "hub"},
            "payload": {"type": "COMMAND_RESULT",
                        "data": {"status": status, "detail": detail, "module": module}},
        }
        try:
            await self._ws.send(encode_frame(self.signer, reply))
        except Exception as e:  # noqa: BLE001
            logger.warning("ESCALATE_LOG_ISSUE reply send failed: %s", e)

    async def _ack(self, msg, status="SUCCESS", message=""):
        """Send a COMMAND_RESULT the hub's mailbox treats as an acknowledgement
        (correlation_id = the inbound message_id), so a DURABLE push is cleared and
        not retried to exhaustion. Signed with our session secret; a no-op if we
        have no signer/connection yet."""
        # No connection or signer: skip.
        if self._ws is None or self.signer is None:
            return
        # Build the signed COMMAND_RESULT reply and send it.
        reply = {
            "correlation_id": msg.get("header", {}).get("message_id"),
            "header": {"message_id": str(uuid.uuid4()), "timestamp": round(time.time(), 6),
                       "sender_id": self.spoke_id, "destination_id": "hub"},
            "payload": {"type": "COMMAND_RESULT", "data": {"status": status, "message": message}},
        }
        try:
            await self._ws.send(encode_frame(self.signer, reply))
        except Exception as e:  # noqa: BLE001
            logger.warning("ack send failed: %s", e)

    def cert_diagnostics(self):
        """Runtime hub-connection + mTLS cert state for the Diagnostics page, so
        an operator sees WHY hub-log/update access is or isn't working (and whether
        the WebUI is still on the self-signed cert) without SSHing to the box.

        log_access is the honest signal: the current connection is presenting a
        cert the hub accepted. HUB_REQUEST also requires the hub to have SAN-pinned
        this cert as the AppBuilder identity — that half lives on the hub and can't
        be observed from here, so we report 'mTLS active', not 'authorized'."""
        def _cert_info(path):
            """Describe a certificate file: existence, chain length, subject/issuer, expiry and SANs."""
            # Missing file: report just that.
            info = {"path": path, "exists": bool(path and os.path.exists(path))}
            if not info["exists"]:
                return info
            # File modification time.
            try:
                info["mtime"] = os.path.getmtime(path)
            except OSError:
                pass
            # Count the certificates in the chain.
            try:
                with open(path, "r") as f:
                    info["chain_len"] = f.read().count("-----BEGIN CERTIFICATE-----")
            except Exception:  # noqa: BLE001
                pass
            # Parse the first certificate for subject, issuer, expiry and SANs.
            try:
                from cryptography import x509
                with open(path, "rb") as f:
                    cert = x509.load_pem_x509_certificate(f.read())
                subj = cert.subject.rfc4514_string()
                iss = cert.issuer.rfc4514_string()
                info["subject"] = subj
                info["issuer"] = iss
                info["self_signed"] = (subj == iss)
                try:
                    info["not_after"] = cert.not_valid_after_utc.isoformat()
                except Exception:  # noqa: BLE001 - older cryptography
                    info["not_after"] = cert.not_valid_after.isoformat()
                try:
                    san = cert.extensions.get_extension_for_class(
                        x509.SubjectAlternativeName).value
                    info["sans"] = [n.value for n in san]
                except Exception:  # noqa: BLE001 - no SAN ext
                    info["sans"] = []
                # Extended Key Usage — the crux of "verifies as a chain but rejected
                # as a CLIENT cert". A server verifying a client cert enforces the
                # clientAuth purpose; a serverAuth-only cert fails mTLS even though
                # its chain is valid. No EKU extension = usable for any purpose.
                _eku_names = {"1.3.6.1.5.5.7.3.1": "serverAuth",
                              "1.3.6.1.5.5.7.3.2": "clientAuth"}
                try:
                    eku = cert.extensions.get_extension_for_class(
                        x509.ExtendedKeyUsage).value
                    info["eku"] = [_eku_names.get(o.dotted_string, o.dotted_string)
                                   for o in eku]
                    info["client_auth"] = "1.3.6.1.5.5.7.3.2" in [o.dotted_string for o in eku]
                except Exception:  # noqa: BLE001 - no EKU ext = any purpose OK
                    info["eku"] = []
                    info["client_auth"] = True
                # Full chain breakdown: subject/issuer of EVERY cert in the file
                # (leaf -> intermediate(s) -> root), so the Diagnostics page shows
                # what the ROOT is — the whole question of whether the issuing CA is
                # a public one the hub's system store trusts, or a private/internal
                # CA it can never trust via the system store. Parse each PEM block
                # (load_pem_x509_certificates isn't in older cryptography).
                try:
                    with open(path, "rb") as f:
                        raw = f.read()
                    end = b"-----END CERTIFICATE-----"
                    chain = []
                    for seg in raw.split(end):
                        if b"-----BEGIN CERTIFICATE-----" not in seg:
                            continue
                        try:
                            c = x509.load_pem_x509_certificate(seg + end)
                            s = c.subject.rfc4514_string()
                            i = c.issuer.rfc4514_string()
                            chain.append({"subject": s, "issuer": i,
                                          "self_signed": s == i})
                        except Exception:  # noqa: BLE001
                            continue
                    # Store the parsed chain.
                    info["chain"] = chain
                except Exception:  # noqa: BLE001
                    pass
            except Exception as e:  # noqa: BLE001 - cryptography missing / parse error
                info["parse_error"] = str(e)
            return info

        # WebUI cert path and whether the socket is live.
        webui_cert = os.environ.get("AB_SSL_CERT", "/etc/ab/cert.pem")
        connected = self._ws is not None
        # Return the connection and certificate state.
        return {
            "available": True,
            "hub_ws_url": self.hub_ws_url,
            "connected": connected,
            "mtls_enabled": self._hub_mtls,
            "present_cert": self._present_cert,
            "presented_this_attempt": self._presented_cert,
            "cert_ever_worked": self._cert_ever_worked,
            "cert_rejected": self._cert_rejected,
            "cert_rejected_at": self._cert_rejected_at,
            "last_error": self._last_conn_error,
            # mTLS is active on the live connection only if we presented the cert
            # this attempt AND we're still connected (a rejected cert is disengaged).
            "mtls_active": bool(connected and self._presented_cert),
            "client_cert": _cert_info(self._client_cert_file),
            "webui_cert": _cert_info(webui_cert),
        }

    # ------------------------------------------------------------------ loop

    async def _run(self):
        """Main client loop: connect and serve, handle disconnects (stale secret, rejected cert),
        and reconnect until stop() is called.
        """
        # Relay unhandled asyncio-task exceptions through the logger → hub
        # (sync excepthook installed in __init__). Contract req 4.
        try:
            asyncio.get_running_loop().set_exception_handler(self._asyncio_exception_relay)
        except Exception:  # noqa: BLE001
            pass
        # Report the starting state: reconnecting with a saved secret, or waiting for approval.
        logger.info("Hub agent starting: %s -> %s", self.spoke_id, self.hub_ws_url)
        if self.secret:
            self.on_status("pending", "reconnecting with stored secret")
        else:
            self.on_status("not_registered", "awaiting admin approval")

        # Reconnect until asked to stop.
        while not self._stop.is_set():
            # Auto-retry a previously-rejected client cert on this reconnect once
            # enough time has passed — so mTLS log/update access self-heals after
            # the hub is taught to trust the cert, without a manual ab restart.
            if (not self._present_cert and self._cert_rejected and self._cert_rejected_at
                    and (time.time() - self._cert_rejected_at) > _CERT_RETRY_INTERVAL):
                self._present_cert = True
                logger.info("wss: re-arming the mTLS client cert to retry "
                            "(>%ds since the last rejection)", _CERT_RETRY_INTERVAL)
            # Connect and serve until the connection drops.
            try:
                await self._connect_and_serve()
            except ConnectionClosedError as e:
                # Stale/rotated session secret: Hub sends 1008 "Authentication".
                # Clear the stored secret so the next retry reconnects zero-touch
                # and receives a freshly provisioned key from the Hub.
                if (
                    self.secret
                    and getattr(e, "rcvd", None)
                    and e.rcvd.code == 1008
                    and "Authentication" in (e.rcvd.reason or "")
                ):
                    logger.warning(
                        "Hub rejected secret for '%s' (stale/rotated key). "
                        "Clearing stored secret — next retry uses zero-touch provisioning.",
                        self.spoke_id,
                    )
                    self.secret = ""
                    self.signer = None
                    self._approved = False
                    self.on_secret("")
                    self.on_status("not_registered", "secret rejected — re-onboarding")
                # Any other close: just reconnect.
                else:
                    logger.warning("Hub connection closed (%s); reconnecting", e)
            except (OSError, Exception) as e:
                logger.warning("Hub connection error (%s); reconnecting in %ds", e, _RECONNECT_DELAY)
                self._last_conn_error = str(e)
                # If we presented the client cert this attempt and the handshake
                # died before we ever connected WITH the cert, it is being REJECTED
                # (untrusted CA / not chained to the hub's mTLS CA). Drop it for the
                # next attempt so the session-key connection recovers instead of
                # hard-looping offline. Gate on _cert_ever_worked (NOT the secret) —
                # ab keeps a persisted session secret across the transport-
                # layer cert, so the old `not self.secret` guard never fired and the
                # rejected cert stranded it. A restart or a fresh INSTALL_CERT
                # re-arms _present_cert to try again (e.g. after the hub is taught to
                # trust the AppBuilder cert's CA).
                # ...but ONLY when the hub actually answered. A hub that is down or
                # restarting (every LM upgrade) refuses the connection outright,
                # which is not a verdict on our certificate — treating it as one
                # disengaged mTLS and then blocked the retry for _CERT_RETRY_INTERVAL.
                if self._presented_cert and not self._cert_ever_worked and not _hub_unreachable(e):
                    self._present_cert = False
                    self._cert_rejected = True
                    self._cert_rejected_at = time.time()
                    logger.warning(
                        "wss: hub rejected our client cert (handshake failed) — "
                        "retrying WITHOUT it so the basic connection recovers. The hub "
                        "must trust the AppBuilder cert's CA before mTLS log/update "
                        "access can work; re-deploy it from the LE module (tagged "
                        "AppBuilder) or restart ab to retry.")

            # _connect_and_serve returned/raised → the socket is down. Mark the live
            # connection false so the UI reflects the drop immediately (the
            # registration status set above is intentionally left as-is).
            self._ws = None
            await self._cancel_all("hub connection lost")
            self.on_connection(False)
            if self._stop.is_set():
                break
            await asyncio.sleep(_RECONNECT_DELAY)

    def _client_ssl_ctx(self):
        """SSL context for a ``wss://`` connect to the hub. Default: unverified
        (encrypt without authenticating the self-signed hub cert) — the exact
        private API used hub-wide (see memory ssl-create-unverified-context).
        Without this, ``websockets.connect`` builds a verifying context for a
        wss:// URI and the self-signed hub cert fails CERTIFICATE_VERIFY_FAILED."""
        # With verification on and a CA file present, verify against that CA.
        try:
            if self._tls_verify and self._tls_ca_cert and os.path.exists(self._tls_ca_cert):
                ctx = ssl.create_default_context(cafile=self._tls_ca_cert)
            elif self._tls_verify:
                # ab#204/#205: verification was explicitly requested
                # (LM_HUB_TLS_VERIFY=1) but LM_HUB_CA_CERT is unset or points
                # at a file that doesn't exist. Falling back to the system
                # trust store here is the correct fail-closed behavior for a
                # verify-on request — silently downgrading to unverified would
                # defeat the operator's explicit choice — but it will reject
                # the hub's self-signed cert with CERTIFICATE_VERIFY_FAILED,
                # which without this log reads as an unexplained connection
                # drop rather than a config problem the operator can fix.
                if not self._tls_ca_cert_explicit:
                    logger.warning(
                        "wss: LM_HUB_TLS_VERIFY=1 but LM_HUB_CA_CERT is not set — "
                        "falling back to the system trust store, which will reject "
                        "the hub's self-signed certificate. Set LM_HUB_CA_CERT to "
                        "the hub's CA file to connect with verification enabled.")
                else:
                    logger.warning(
                        "wss: LM_HUB_TLS_VERIFY=1 but LM_HUB_CA_CERT=%s does not "
                        "exist — falling back to the system trust store, which "
                        "will reject the hub's self-signed certificate.",
                        self._tls_ca_cert)
                ctx = ssl.create_default_context()
            # Default: encrypt without verifying the hub's self-signed cert.
            else:
                ctx = ssl._create_unverified_context()
            # Present the installed mTLS client cert (needed for HUB_REQUEST) —
            # unless a prior handshake failure flipped _present_cert off, so a
            # wrong/untrusted cert can't permanently brick connectivity.
            self._presented_cert = False
            if (self._hub_mtls and self._present_cert and ctx is not None
                    and os.path.exists(self._client_cert_file)
                    and os.path.exists(self._client_key_file)):
                try:
                    ctx.load_cert_chain(self._client_cert_file, self._client_key_file)
                    self._presented_cert = True
                    logger.info("wss: presenting hub mTLS client cert %s", self._client_cert_file)
                except Exception as e:  # noqa: BLE001
                    logger.warning("wss: could not load client cert (mTLS off): %s", e)
            return ctx
        # Could not build a context: log it and return None.
        except Exception as e:  # noqa: BLE001
            logger.error("Could not build wss SSL context: %s", e)
            return None

    def _atomic_write_file(self, path: str, content: str, mode: int = 0o644) -> bool:
        """Write a material file by same-directory replace; return True if changed."""
        # Make sure the content ends with a newline.
        content = content if content.endswith("\n") else content + "\n"
        # Unchanged and already at the right mode: nothing to do.
        if self._file_is_current(path, content, mode):
            return False
        # Stage a fully written copy, then atomically swap it into place.
        tmp = self._stage_file(path, content, mode)
        try:
            os.replace(tmp, path)
        except BaseException:
            self._discard_file(tmp)
            raise
        return True

    @staticmethod
    def _file_is_current(path: str, content: str, mode: int) -> bool:
        """Return True if ``path`` already holds ``content`` with permission bits ``mode``.

        A file with the right content but the wrong mode is chmod-ed. If that
        chmod fails, this returns False so the caller rewrites the file: the new
        copy is created with the right mode, so an old world-readable key does
        not stay exposed just because its content did not change.
        """
        # Different or unreadable content: the caller writes it.
        try:
            with open(path, "r") as f:
                if f.read() != content:
                    return False
        except OSError:
            return False
        # Same content: make sure the mode is right too.
        try:
            if stat.S_IMODE(os.stat(path).st_mode) != mode:
                os.chmod(path, mode)
            return True
        except OSError:
            return False

    @staticmethod
    def _discard_file(path: str) -> None:
        """Remove ``path`` if it exists; used to clean up staged temp files."""
        try:
            os.remove(path)
        except OSError:
            pass

    @staticmethod
    def _stage_file(path: str, content: str, mode: int) -> str:
        """Write ``content`` to a new temp file next to ``path`` and return the temp name.

        The temp file is created owner-only (0600) with O_EXCL, never under the
        umask: these are private keys and .env secrets, and open(..., "w") would
        leave them world-readable until the chmod (or for good, if the chmod
        failed). It is fsynced and given its final ``mode`` before it is returned,
        so the caller's os.replace is the only step left. On failure the temp file
        is removed and the error is raised.
        """
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = f"{path}.tmp-{os.getpid()}-{uuid.uuid4().hex}"
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, mode)
        except BaseException:
            # Never leave a stray temp copy of a key behind.
            HubAgentClient._discard_file(tmp)
            raise
        return tmp

    def _install_cert_pair(self, cert_path: str, cert_pem: str, key_path: str, key_pem: str) -> None:
        """Check a cert/key pair, then replace both files so a failure keeps the old pair.

        Runs in a worker thread (the handlers call it through asyncio.to_thread):
        it parses the pair and fsyncs files, which must not block the event loop.

        Steps:
        1. Refuse a pair that will not load (``_cert_pair_error``); nothing is written.
        2. Stage both new files (written, fsynced, final mode). A failure here
           changes nothing on disk.
        3. Replace the key, then the cert. If the cert replace fails, put the old
           key back (or remove the new key if there was none), so the files on
           disk are never a new key with the old cert after an ERROR reply.
        The one remaining window is a crash between the two os.replace calls.
        """
        # 1. Check the pair before touching anything.
        bad = self._cert_pair_error(cert_pem, key_pem)
        if bad:
            raise ValueError(bad)
        # Remember the old key so a failed cert swap can restore it.
        try:
            with open(key_path, "r") as f:
                old_key = f.read()
        except FileNotFoundError:
            old_key = None
        # 2. Stage both files.
        staged = []
        try:
            staged.append(self._stage_file(key_path, key_pem, 0o600))
            staged.append(self._stage_file(cert_path, cert_pem, 0o644))
            # 3. Swap them in, key first; roll the key back if the cert swap fails.
            os.replace(staged[0], key_path)
            try:
                os.replace(staged[1], cert_path)
            except BaseException as swap_err:
                # A failed rollback leaves the new key with the old cert, which is
                # not the "old pair kept" state an ordinary ERROR means, so it is
                # raised as its own error naming the mismatch.
                try:
                    if old_key is None:
                        try:
                            os.remove(key_path)
                        except FileNotFoundError:
                            pass
                    else:
                        self._atomic_write_file(key_path, old_key, 0o600)
                except Exception as e:  # noqa: BLE001
                    logger.error("Could not restore the previous key at %s: %s", key_path, e)
                    raise RuntimeError(
                        f"cert install failed ({type(swap_err).__name__}) and the previous key "
                        f"could not be restored ({type(e).__name__}): {key_path} no longer "
                        f"matches {cert_path}; reinstall the pair") from swap_err
                raise
        finally:
            for tmp in staged:
                self._discard_file(tmp)

    @staticmethod
    def _cert_pair_error(cert_pem: str, key_pem: str) -> str:
        """Return why ``cert_pem``/``key_pem`` would not load as a TLS pair, or "" if they do.

        Checked before anything is written: INSTALL_CERT restarts AB to load the
        pair, and a malformed or mismatched pair would leave uvicorn unable to
        start (or the hub link unable to handshake) until someone fixed the
        files by hand. The check is the same ``load_cert_chain`` the listener uses,
        run on copies in a private temporary directory.
        """
        import tempfile
        with tempfile.TemporaryDirectory(prefix="ab-certcheck-") as d:
            cert_path = os.path.join(d, "cert.pem")
            key_path = os.path.join(d, "key.pem")
            for path, body in ((cert_path, cert_pem), (key_path, key_pem)):
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(body)
            try:
                ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert_path, key_path)
            except (ssl.SSLError, OSError, ValueError) as e:
                return f"cert/key do not load as a pair ({type(e).__name__})"
        return ""

    def _persist_env_key(self, key: str, value: str) -> None:
        """Persist a single environment key in /etc/ab/.env atomically."""
        # Read the existing .env (if any).
        env_file = os.path.join(os.environ.get("AB_CONFIG_DIR", "/etc/ab"), ".env")
        os.makedirs(os.path.dirname(env_file) or ".", exist_ok=True)
        lines = []
        try:
            with open(env_file, "r") as f:
                lines = f.read().splitlines()
        except OSError:
            pass
        # Replace the first line for this key, drop any repeats, or append it.
        rendered = f"{key}={value}"
        replaced = False
        out = []
        for line in lines:
            if line.startswith(f"{key}="):
                if not replaced:
                    out.append(rendered)
                    replaced = True
                continue
            out.append(line)
        if not replaced:
            out.append(rendered)
        # Write atomically with owner-only permissions, then update this process's environment.
        self._atomic_write_file(env_file, "\n".join(out) + "\n", 0o600)
        os.environ[key] = value

    @staticmethod
    def _ca_bundle_from_fullchain(fullchain: str) -> str:
        """Return every certificate in a fullchain PEM except the first (the leaf): the CA bundle."""
        # Split on BEGIN markers and rebuild each complete certificate block.
        blocks = []
        start = "-----BEGIN CERTIFICATE-----"
        end = "-----END CERTIFICATE-----"
        for part in fullchain.split(start):
            if end not in part:
                continue
            body = part.split(end, 1)[0]
            blocks.append(f"{start}{body}{end}\n")
        # Drop the leaf certificate.
        return "".join(blocks[1:]).strip()

    def _persist_hub_ca_bundle(self, ca_bundle: str) -> bool:
        """Save a hub CA bundle, point LM_HUB_CA_CERT at it, and return True if the file changed."""
        # Empty bundle: nothing to save.
        ca_bundle = (ca_bundle or "").strip()
        if not ca_bundle:
            return False
        # Write the bundle and use it as the CA from now on.
        ca_path = self._tls_ca_cert or "/etc/ab/hub-ca.pem"
        changed = self._atomic_write_file(ca_path, ca_bundle, 0o644)
        self._tls_ca_cert = ca_path
        self._tls_ca_cert_explicit = True
        # Save the CA path to .env so it survives restarts.
        try:
            self._persist_env_key("LM_HUB_CA_CERT", ca_path)
        except Exception as e:  # noqa: BLE001
            logger.warning("Could not persist LM_HUB_CA_CERT=%s: %s", ca_path, e)
        return changed

    def _bootstrap_hub_ca_from_webui_cert(self) -> None:
        """Recover the CA bundle from AB's installed fullchain after upgrade."""
        # Already have a CA file: nothing to do.
        ca_path = self._tls_ca_cert or "/etc/ab/hub-ca.pem"
        if os.path.exists(ca_path):
            return
        # Extract the CA certs from the WebUI fullchain and save them.
        webui_cert = os.environ.get("AB_SSL_CERT", "/etc/ab/cert.pem")
        try:
            with open(webui_cert, "r") as f:
                ca_bundle = self._ca_bundle_from_fullchain(f.read())
            if ca_bundle:
                self._persist_hub_ca_bundle(ca_bundle)
                logger.info("Recovered hub CA bundle from WebUI fullchain into %s", ca_path)
        except Exception as e:  # noqa: BLE001
            logger.debug("Could not recover hub CA bundle from %s: %s", webui_cert, e)

    async def _handle_clear_mtls_client_cert(self, msg):
        """Revocation: delete our mTLS client cert + stop presenting it (reconnect
        cert-less). The WebUI/LE cert is untouched. HUB_REQUEST access ends."""
        try:
            # Delete the client cert and key files.
            for p in (self._client_cert_file, self._client_key_file):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass
            # Stop presenting a cert.
            self._present_cert = False
            self._cert_ever_worked = False
            logger.info("SPOKE_CLEAR_MTLS_CLIENT_CERT: mTLS client cert cleared (revoked)")
        except Exception as e:  # noqa: BLE001
            logger.warning("SPOKE_CLEAR_MTLS_CLIENT_CERT failed: %s", e)
        # Acknowledge, then close the socket so we reconnect without the cert.
        await self._ack(msg, "SUCCESS", "mtls client cert cleared")
        if self._ws is not None:
            try:
                await self._ws.close(code=1012, reason="reconnect cert-less (revoked)")
            except Exception:  # noqa: BLE001
                pass

    async def _handle_get_mtls_status(self, msg):
        """Report our mTLS material presence for the hub's readiness card
        (System → Hub Status). Mirrors the shape every real spoke returns from
        the shared control_plane's SPOKE_GET_MTLS_STATUS handler
        (``{"status":"SUCCESS","mtls":{...}}``) so the card can render a
        per-spoke green/amber dot for AppBuilder instead of a false "offline"
        (ab is self-contained and otherwise never answers this probe, so the
        hub's request times out and marks us offline even though our WS link is
        up and we DO hold the hub-CA mTLS client cert). Read-only; no side
        effects. The top-level correlation_id echoes the inbound message_id so
        the hub's request_response path matches the reply."""
        # Not connected: nothing to reply to.
        if self._ws is None or self.signer is None:
            return
        # Report which mTLS files exist and whether the cert is presented.
        cc = self._client_cert_file
        ck = self._client_key_file
        ca = self._tls_ca_cert
        mtls = {
            "enabled": bool(self._hub_mtls and self._present_cert),
            "ca_present": bool(ca and os.path.exists(ca)),
            "client_cert_present": bool(cc and os.path.exists(cc)),
            "client_key_present": bool(ck and os.path.exists(ck)),
            "server_cert_present": False,
            "ca_path": ca,
            "client_cert_path": cc,
            "client_key_path": ck,
            "server_cert_path": "",
        }
        # Reply with the status, linked to the request's message id.
        reply = {
            "correlation_id": msg.get("header", {}).get("message_id"),
            "header": {"message_id": str(uuid.uuid4()), "timestamp": round(time.time(), 6),
                       "sender_id": self.spoke_id, "destination_id": "hub"},
            "payload": {"type": "COMMAND_RESULT",
                        "data": {"status": "SUCCESS", "mtls": mtls}},
        }
        try:
            await self._ws.send(encode_frame(self.signer, reply))
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to send SPOKE_GET_MTLS_STATUS reply: %s", e)

    async def _handle_set_mtls_client_cert(self, msg, data):
        """Install the Hub-Local-CA clientAuth cert the hub minted for our mTLS
        CLIENT identity (public CAs no longer issue clientAuth). Written to the mTLS
        client paths ONLY — the WebUI/server cert stays the LE cert. Ack, then
        reconnect to present it. This is what finally makes ab's HUB_REQUEST
        channel (hub logs + fleet updates) authorize: the hub trusts its own CA and
        SAN-pins us."""
        status, message = "SUCCESS", "mtls client cert installed"
        try:
            # Both cert and key are required.
            cert = data.get("cert") or ""
            key = data.get("key") or ""
            if not cert or not key:
                status, message = "ERROR", "missing cert/key"
            else:
                fc = cert if cert.endswith("\n") else cert + "\n"
                pk = key if key.endswith("\n") else key + "\n"
                # Check the pair, then replace both files (old pair kept on any failure).
                await asyncio.to_thread(self._install_cert_pair,
                                        self._client_cert_file, fc, self._client_key_file, pk)
                # Present the new cert from now on.
                self._present_cert = True
                self._cert_ever_worked = False
                self._cert_rejected = False
                message = "hub-CA mTLS client cert installed — reconnecting to present it"
                logger.info("SPOKE_SET_MTLS_CLIENT_CERT: %s", message)
        except Exception as e:  # noqa: BLE001
            status, message = "ERROR", str(e)
            logger.warning("SPOKE_SET_MTLS_CLIENT_CERT failed: %s", e)
        # Acknowledge, then reconnect to present the new cert.
        await self._ack(msg, status, message)
        if status == "SUCCESS" and self._ws is not None:
            try:
                await self._ws.close(code=1012, reason="reconnect to present hub-CA mTLS cert")
            except Exception:  # noqa: BLE001
                pass

    async def _handle_install_cert(self, msg, data):
        """Install a hub-distributed (LE) cert as the WebUI SERVER cert
        (AB_SSL_CERT/KEY, default /etc/ab/cert.pem+key.pem) — so browsers AND
        GitHub webhooks reach the ab WebUI over a PUBLICLY-TRUSTED cert instead of
        the install-time self-signed one (GitHub rejects self-signed webhook URLs).

        This does NOT touch the hub mTLS CLIENT identity. That is a SEPARATE,
        Hub-Local-CA clientAuth cert delivered by SPOKE_SET_MTLS_CLIENT_CERT
        (hub-client-cert.pem) — public/LE CAs can't issue a cert that chains to the
        hub's client CA, so writing the LE cert there would clobber the valid
        local-CA cert and make the hub REJECT our wss handshake, killing the
        HUB_REQUEST channel (hub-log reads + fleet update triggers).

        Write the WebUI cert, reply the COMMAND_RESULT the hub's request_response
        awaits, then trigger a graceful full-service restart so uvicorn reloads the
        new cert (a running listener can't hot-swap its cert). Mirrors the
        INSTALL_CERT contract other cert-capable spokes implement
        (cert_distribution.py)."""
        status, message = "SUCCESS", "cert installed"
        try:
            # Both fullchain and private key are required.
            fullchain = data.get("fullchain") or ""
            privkey = data.get("privkey") or ""
            if not fullchain or not privkey:
                status, message = "ERROR", "missing fullchain/privkey"
            else:
                fc = fullchain if fullchain.endswith("\n") else fullchain + "\n"
                pk = privkey if privkey.endswith("\n") else privkey + "\n"
                # Ensure the intermediate is bundled. The system trust store holds
                # only ROOTS (ISRG), not LE intermediates, so a verifier can only
                # build leaf -> intermediate -> root if WE present the intermediate.
                # If the hub/LE sent the chain separately and fullchain didn't
                # already include it, append it — otherwise browsers show an
                # incomplete chain for the WebUI cert.
                chain = data.get("chain") or ""
                if chain.strip() and chain.strip() not in fc:
                    fc = fc + (chain if chain.endswith("\n") else chain + "\n")
                # WebUI server cert ONLY (so GitHub webhooks + browsers trust it).
                # Do NOT write the hub mTLS client cert here — see docstring.
                # A pair that will not load would stop AB starting after the
                # restart, so it is checked first and the old pair kept on failure.
                webui_cert = os.environ.get("AB_SSL_CERT", "/etc/ab/cert.pem")
                webui_key = os.environ.get("AB_SSL_KEY", "/etc/ab/key.pem")
                await asyncio.to_thread(self._install_cert_pair, webui_cert, fc, webui_key, pk)
                # Save the CA bundle (the separate chain, or the non-leaf certs of the fullchain).
                # The pair and the bundle go live together. If the bundle save fails,
                # the new pair is on disk but not loaded, and an older bundle may
                # still be in place. Restarting then could reconnect to the hub with
                # a stale trust bundle and lose the link the retry needs, so the
                # reply is ERROR (the hub re-pushes any target whose last status is
                # not SUCCESS) with a message naming this partial state, and there
                # is no restart. The hub's retry rewrites the same pair, saves the
                # bundle, and replies SUCCESS with the restart.
                domain = data.get("domain") or "?"
                ca_bundle = chain.strip() or self._ca_bundle_from_fullchain(fc)
                try:
                    if ca_bundle:
                        await asyncio.to_thread(self._persist_hub_ca_bundle, ca_bundle)
                except Exception as e:  # noqa: BLE001
                    status = "ERROR"
                    message = (f"WebUI cert for {domain} written but not loaded: hub CA bundle "
                               f"not saved ({type(e).__name__}); no restart until the hub's retry saves it")
                    logger.warning("INSTALL_CERT: %s: %s", message, e)
                else:
                    # Report success.
                    message = f"WebUI cert installed for {domain} — restarting to load it"
                    logger.info("INSTALL_CERT: %s", message)
        except Exception as e:  # noqa: BLE001
            status, message = "ERROR", str(e)
            logger.warning("INSTALL_CERT failed: %s", e)
        # Reply the COMMAND_RESULT the hub awaits (correlation_id echoes the
        # inbound message_id; signed with our session secret).
        if self._ws is not None and self.signer is not None:
            reply = {
                "correlation_id": msg.get("header", {}).get("message_id"),
                "header": {"message_id": str(uuid.uuid4()), "timestamp": round(time.time(), 6),
                           "sender_id": self.spoke_id, "destination_id": "hub"},
                "payload": {"type": "COMMAND_RESULT", "data": {"status": status, "message": message}},
            }
            try:
                await self._ws.send(encode_frame(self.signer, reply))
            except Exception as e:  # noqa: BLE001
                logger.warning("INSTALL_CERT: failed to send result: %s", e)
        # Success: trigger a graceful full-service restart so uvicorn reloads the
        # new WebUI server cert (a live listener can't hot-swap its cert) AND the
        # reconnect presents the new mTLS client cert. Prefer the restart_worker's
        # deferred-restart flag (grace window + watchdog backstop, decoupled from
        # this task); if app_state isn't importable, fall back to just closing the
        # ws so at least the mTLS cert is re-presented on reconnect.
        if status == "SUCCESS":
            restarted = False
            try:
                import app_state
                app_state.state["restart_pending"] = True
                restarted = True
                logger.info("INSTALL_CERT: restart scheduled to load the new cert(s)")
            except Exception as e:  # noqa: BLE001
                logger.warning("INSTALL_CERT: could not schedule restart (%s) — "
                               "closing ws to at least re-present the mTLS cert", e)
            if not restarted and self._ws is not None:
                try:
                    await self._ws.close(code=1012, reason="reconnect to present new cert")
                except Exception:  # noqa: BLE001
                    pass

    def _verify_hub_challenge(self, challenge: str, signature, signatures_field):
        """Check the hub's challenge signature against every retained
        ``hub_secrets`` entry: the single ``signature`` first, then the hub's
        rotation-window ``signatures`` list. Returns ``(verified, matched_index)``;
        index 0 is the hub's current root secret, >0 an older retained one."""
        # Collect the signatures to check: the single one (index 0), then the rotation list.
        challenge = challenge or ""
        sigs = []
        if isinstance(signature, str) and signature:
            sigs.append((0, signature))
        if isinstance(signatures_field, list):
            sigs.extend((i, sg) for i, sg in enumerate(signatures_field) if isinstance(sg, str) and sg)
        # Try each known hub secret against each signature.
        for hs in self.hub_secrets:
            expected = hmac.new(hs.encode(), challenge.encode(), hashlib.sha256).hexdigest()
            for idx, sg in sigs:
                if hmac.compare_digest(expected, sg):
                    return True, idx
        return False, None

    def _recovery_psk_verifies(self, challenge: str, recovery_signature) -> bool:
        """Fails closed on any missing piece (no stored PSK, no signature)."""
        # Missing PSK, challenge or signature: not verified.
        if not self.recovery_psk or not challenge:
            return False
        if not isinstance(recovery_signature, str) or not recovery_signature:
            return False
        # Compare against HMAC(recovery PSK, challenge).
        expected = hmac.new(self.recovery_psk.encode(), challenge.encode(),
                            hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, recovery_signature)

    @staticmethod
    def _hub_secret_proof_present(signature, signatures_field) -> bool:
        """True if the hub sent any non-empty secret-based signature."""
        # A single signature, or any non-empty entry in the list.
        if isinstance(signature, str) and signature:
            return True
        if isinstance(signatures_field, list):
            return any(isinstance(sg, str) and sg for sg in signatures_field)
        return False

    def _connection_has_verified_tls(self, websocket) -> bool:
        """True only for an active websocket on a TLS transport with verify-on."""
        # Verification turned off: not verified TLS.
        if not self._tls_verify:
            return False
        # Check that the socket really is TLS.
        transport = getattr(websocket, "transport", None)
        if transport is None:
            return False
        try:
            return transport.get_extra_info("ssl_object") is not None
        except Exception:  # noqa: BLE001
            return False

    def _drop_stale_hub_secrets(self) -> None:
        """Forget the stored hub secrets (and the saved copy) so the hub can send fresh ones."""
        # Clear the secrets in memory and in storage.
        self.hub_secrets = []
        try:
            self.on_hub_secret("")
        except Exception as e:  # noqa: BLE001
            logger.warning("Could not clear stale hub secret: %s", e)

    async def _connect_and_serve(self):
        """Open one hub connection, complete the authentication handshake, then serve messages
        until it closes.
        """
        # max_size: the hub's GET_LOGS response aggregates every spoke's logs
        # and can exceed the default 1 MiB frame ceiling, which closed us with
        # code 1009 "message too big". Match the hub's 16 MiB ceiling so the
        # large GET_LOGS response arrives intact (the hub also self-caps its
        # payload under 12 MiB in collect_all_logs).
        # For wss:// pass an explicit SSL context (unverified by default) so the
        # self-signed hub cert doesn't fail the handshake; ws:// passes ssl=None.
        _ssl = self._client_ssl_ctx() if str(self.hub_ws_url or "").startswith("wss://") else None
        # ping_interval/ping_timeout: without these, websockets uses ~20s defaults —
        # so if ab's event loop stalls during heavy work (a scan/fix/LLM call),
        # the keepalive pong is late and the hub connection is dropped, causing the
        # "keeps going offline" flap. Generous values tolerate transient stalls while
        # still detecting a truly dead socket within ~2 min.
        async with websockets.connect(self.hub_ws_url, max_size=16 * 1024 * 1024,
                                      ping_interval=30, ping_timeout=90, ssl=_ssl) as websocket:
            # Remember the live socket.
            self._ws = websocket
            # The wss handshake completed. If we presented the client cert, the hub
            # ACCEPTED it — remember that, so a later transient network drop doesn't
            # get mistaken for a cert rejection and disengage a working cert.
            if self._presented_cert:
                self._cert_ever_worked = True
                self._cert_rejected = False
            self._last_conn_error = ""   # handshake succeeded — clear the last error
            self.on_connection(True)     # socket is LIVE now (distinct from approval)

            # 1. Spoke authentication handshake.
            # module_type "ab" (NOT "agent"): ab is a STANDALONE
            # module, not a generic multi-role node. Connecting as "agent" made
            # the hub treat it as a role-hosting agent — it hid from the plain
            # approval list, tried to LOAD_ROLE a (non-existent) ab role
            # (UI stuck on "activating"), and diverted the session-key push so it
            # never armed. The hub reaches ab by spoke_id ("ab",
            # HUB_AGENT_ID) and broadcasts SET_LOG_LEVEL to ALL spokes, so a
            # distinct type keeps every integration working while it registers as
            # an ordinary approvable module.
            auth_payload = {"spoke_id": self.spoke_id, "module_type": "ab"}
            sent_secret = bool(self.secret)
            if self.secret:
                auth_payload["secret"] = self.secret
            await websocket.send(json.dumps(auth_payload, separators=(",", ":")))
            logger.info("Connected to Hub as %s; performing mutual auth...", self.spoke_id)

            # 2. Hub mutual authentication (verify Hub's identity proof).
            try:
                hub_proof_json = await asyncio.wait_for(websocket.recv(), timeout=_HANDSHAKE_TIMEOUT)
                hub_proof = json.loads(hub_proof_json)
            except asyncio.TimeoutError:
                await websocket.close(1008, "Mutual authentication timed out")
                raise

            if hub_proof.get("status") != "HUB_VERIFIED":
                await websocket.close(1008, "Mutual authentication failed")
                raise RuntimeError(f"unexpected hub proof: {hub_proof.get('status')}")

            # Gather what we can use to verify the hub: secret signatures, recovery PSK, verified
            # TLS.
            challenge = hub_proof.get("challenge", "")
            signature = hub_proof.get("signature", "")
            hub_ok = {"status": "HUB_OK"}
            proof_present = self._hub_secret_proof_present(
                signature, hub_proof.get("signatures"))
            recovery_psk_configured = bool(self.recovery_psk)
            recovery_verified = self._recovery_psk_verifies(
                challenge, hub_proof.get("recovery_signature"))
            verified_tls = self._connection_has_verified_tls(websocket)
            # With stored hub secrets: check the challenge against them.
            if self.hub_secrets:
                verified, matched_index = self._verify_hub_challenge(
                    challenge, signature, hub_proof.get("signatures"))
                if verified:
                    # index > 0: an older retained secret matched, so the hub
                    # re-provisions us onto its current root secret.
                    if matched_index is not None and matched_index > 0:
                        hub_ok["hub_secret_index"] = matched_index
                elif recovery_verified:
                    # The recovery PSK derives from a hub root that never
                    # rotates, so it authenticates the hub independently of the
                    # stale secret and of TLS.
                    logger.warning(
                        "Hub identity verified via durable recovery PSK — stored "
                        "hub_secret is stale. Dropping it so the hub can re-provision.")
                    self._drop_stale_hub_secrets()
                elif verified_tls:
                    if proof_present:
                        logger.warning(
                            "Hub identity verification failed for all known secrets — TLS "
                            "verifies the hub, so treating as a stale rotation: dropping "
                            "hub_secret so the hub can re-provision.")
                    else:
                        logger.warning(
                            "Hub identity proof was absent or malformed, but verified TLS "
                            "still authenticated the hub. Dropping stale hub_secret so the "
                            "hub can re-provision; investigate the hub proof payload.")
                    self._drop_stale_hub_secrets()
                else:
                    # TLS is unverified, so the hub proof is the only
                    # authenticator: refuse rather than hand a possible MITM
                    # the chance to re-provision us.
                    await websocket.close(1008, "Hub identity unverified (TLS verify off)")
                    raise RuntimeError(
                        "hub identity verification failed (stale hub secret, TLS verify off "
                        "and no recovery PSK) — set LM_HUB_TLS_VERIFY=1 or re-provision HUB_SECRET")
            # No hub secrets but a recovery PSK: it must verify.
            elif recovery_psk_configured:
                if not recovery_verified:
                    await websocket.close(1008, "Hub identity unverified (recovery PSK failed)")
                    raise RuntimeError(
                        "hub identity verification failed (no hub secret and recovery PSK "
                        "did not verify)")
            # Nothing to verify with: continue, but warn.
            else:
                logger.warning(
                    "No hub secret or recovery PSK configured — skipping Hub identity "
                    "verification (insecure).")
            # Tell the hub we accept it.
            await websocket.send(json.dumps(hub_ok, separators=(",", ":")))

            # We presented a stored secret and the hub sent HUB_VERIFIED without
            # closing 1008 "Authentication" — so it ACCEPTED our secret: we are an
            # already-approved spoke re-establishing its session. The hub only
            # (re)sends SPOKE_UPDATE_SESSION_KEY / APPROVED on a ZERO-TOUCH connect,
            # NOT when a valid secret is presented, so without this flip the status
            # set to "pending" at reconnect (line ~374) would stick forever and
            # ab would keep suppressing its hub-log scans as if unapproved. A
            # stale secret self-corrects: the hub closes 1008 → the reconnect
            # handler clears the secret and re-onboards zero-touch.
            if sent_secret and self.secret:
                self._approved = True
                self.on_status("approved", "reconnected — session re-established")

            # 3. Heartbeat task (unsigned while pending so the Hub accepts it).
            async def heartbeat():
                """Send a HEARTBEAT every interval; if a send fails, close the socket to force a reconnect."""
                # Build and send a heartbeat (signed once we have a secret).
                while True:
                    try:
                        ts = round(time.time(), 6)
                        msg = {
                            "header": {"message_id": str(uuid.uuid4()), "timestamp": ts,
                                       "sender_id": self.spoke_id, "destination_id": "hub"},
                            "payload": {"type": "HEARTBEAT", "data": {}},
                        }
                        await websocket.send(encode_frame(self.signer, msg))
                    except Exception as e:  # noqa: BLE001
                        # A heartbeat that can't be sent means the socket is gone.
                        # Returning SILENTLY (the old behaviour) was the "ab
                        # is offline after every LM upgrade" hang: the task simply
                        # stopped, so the hub's last_seen froze and aged forever
                        # while ab kept scanning repos, believing it was
                        # connected — and nothing logged a thing. Say so, and close
                        # the socket so the receive loop raises, _connect_and_serve
                        # returns, and the reconnect loop actually runs.
                        logger.warning(
                            "Heartbeat send failed (%s) — hub connection is dead; "
                            "closing it to force a reconnect.", e)
                        self._last_conn_error = "heartbeat send failed: %s" % e
                        try:
                            await websocket.close()
                        except Exception:  # noqa: BLE001 — already tearing down
                            pass
                        return
                    # Wait until the next one.
                    await asyncio.sleep(_HEARTBEAT_INTERVAL)

            # Start the heartbeat task.
            hb_task = asyncio.create_task(heartbeat())
            # Drain buffered logs (startup + reconnect gap) to the hub and keep
            # streaming while connected. Started per-connection; the capturing
            # handler (added in __init__) persists so nothing is lost between.
            lr_task = asyncio.create_task(self._log_relay_task(websocket))
            # Read messages until the socket closes.
            try:
                async for message in websocket:
                    # Wire form <sig>.<body>: verify the RECEIVED body bytes
                    # directly, parse once. Bootstrap (no secret yet) allows
                    # unsigned so onboarding frames pass.
                    sig, body = split_frame(message)
                    try:
                        msg = json.loads(body)
                    except json.JSONDecodeError:
                        continue
                    if self.secret and (not self.signer or not sig
                                        or not self.signer.verify_bytes(body.encode(), sig)):
                        logger.warning("Missing or invalid signature — dropping")
                        continue
                    # Slow handlers run as their own task so this loop keeps
                    # draining the socket; everything else stays inline (ordering).
                    if (msg.get("payload") or {}).get("type") in _SLOW_CMDS:
                        self._dispatch_slow(msg)
                    else:
                        await self._handle_message(msg)
            # On exit, stop the background tasks and forget the socket.
            finally:
                hb_task.cancel()
                lr_task.cancel()
                await asyncio.gather(hb_task, lr_task, return_exceptions=True)
                self._ws = None

    # ------------------------------------------------------------------ dispatch

    def _verify(self, msg: dict) -> bool:
        """The HMAC is now verified at the receive loop over the RECEIVED body
        bytes (<sig>.<body> format) before dispatch — the parsed dict no longer
        carries a "signature" field, so re-verifying it here would always fail.
        Kept as an always-true hook for existing call sites."""
        # Always true; see the docstring.
        return True

    def _read_version(self) -> str:
        """Read this agent's VERSION file (beside this module) for get_version
        replies. Falls back to ``"unknown"`` if unreadable."""
        # Read VERSION from this module's directory.
        try:
            p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")
            with open(p) as f:
                return f.read().strip() or "unknown"
        except Exception:
            return "unknown"

    def _dispatch_slow(self, msg: dict) -> None:
        """Run a long-running handler off the receive loop.

        Fire-and-forget swallows exceptions and lets the task be garbage-collected
        mid-flight, so the task is held in ``_inflight`` and its result inspected in
        a done-callback. Over the cap we shed load rather than stall the reader,
        which is the failure mode this exists to prevent.

        Shedding is NOT a silent drop. Only mailbox-pushed commands get redelivered;
        the hub sends HELP_ASK (and the other _SLOW_CMDS reached through
        ``request_response``) with ids that are deliberately never placed in
        ``mailbox.pending_ack``, so for those there is nothing to redeliver and a
        bare ``return`` left the hub-side waiter blocked until its full timeout
        elapsed -- surfacing to the operator as a hung Help assistant rather than a
        busy one. We therefore answer with a FAILED COMMAND_RESULT correlated to the
        inbound message_id, so the caller fails fast with an accurate reason and can
        retry. A mailbox-pushed command is unaffected: the same reply clears its
        pending_ack entry and the hub redelivers on its own schedule.
        """
        # Command type, for logging.
        cmd = (msg.get("payload") or {}).get("type")
        if len(self._inflight) >= _MAX_INFLIGHT_HANDLERS:
            # WARNING, not ERROR: this is designed backpressure with a definite
            # reply, not a fault. At ERROR the self-log scanner filed an issue
            # every time the agent was merely busy (ab#209, #183, #179, #13, #12).
            logger.warning(
                "Shedding %s — %d handlers already in flight (cap %d). Replying "
                "FAILED so the caller retries; the receive loop stays responsive.",
                cmd, len(self._inflight), _MAX_INFLIGHT_HANDLERS)
            async def _busy_reply():
                """Reply FAILED ("agent busy") to the hub for the shed command."""
                # Wrapped so a send failure is reported here rather than
                # surfacing as an unhandled task exception on the event loop.
                try:
                    await self._ack(
                        msg, status="FAILED",
                        message=(f"agent busy: {_MAX_INFLIGHT_HANDLERS} handlers "
                                 f"in flight, {cmd} shed — retry shortly"))
                except Exception as e:  # noqa: BLE001
                    logger.warning("busy-reply for %s failed to send: %s", cmd, e)

            # Schedule the busy reply and return without running the handler.
            try:
                asyncio.get_event_loop().create_task(_busy_reply())
            except Exception as e:  # noqa: BLE001
                logger.warning("busy-reply for %s could not be scheduled: %s", cmd, e)
            return
        # Run the handler as its own task and keep a reference to it.
        task = asyncio.create_task(self._handle_message(msg))
        self._inflight.add(task)

        def _done(t: "asyncio.Task") -> None:
            """Remove the finished task and log any exception it raised."""
            # Forget the finished task; log any failure.
            self._inflight.discard(t)
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                logger.warning("Handler for %s failed: %s", cmd, exc)

        # Run the cleanup when the task finishes.
        task.add_done_callback(_done)

    async def _send_command_result(self, msg: dict, cmd_type: str, rdata: dict) -> None:
        """Reply a COMMAND_RESULT correlated to the inbound message_id (the key
        the hub's request_response waits on)."""
        # Build the signed reply.
        reply = {
            "correlation_id": msg.get("header", {}).get("message_id"),
            "header": {
                "message_id": str(uuid.uuid4()),
                "timestamp": round(time.time(), 6),
                "sender_id": self.spoke_id,
                "destination_id": "hub",
            },
            "payload": {"type": "COMMAND_RESULT", "data": rdata},
        }
        # Send it; a failure is only logged.
        try:
            await self._ws.send(encode_frame(self.signer, reply))
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to send %s reply: %s", cmd_type, e)

    async def _handle_message(self, msg: dict) -> None:
        """Handle one message from the hub: onboarding/approval, certificates, log level, requests,
        and commands delegated to AppBuilder.
        """
        # Drop messages that fail verification.
        if not self._verify(msg):
            logger.warning("Invalid signature on inbound message; dropping.")
            return

        # Command type and data.
        payload = msg.get("payload", {})
        cmd_type = payload.get("type")
        data = payload.get("data", {}) or {}

        # Hub says we still need admin approval.
        if cmd_type == "APPROVAL_REQUIRED":
            self._approved = False
            self.on_status("pending", "pending admin approval — approve in Hub WebUI (Setup → Spoke Approvals)")
            return

        if cmd_type == "APPROVED":
            # Secret may already have arrived via SPOKE_UPDATE_SESSION_KEY;
            # approval just confirms it. Status flips to approved once we
            # have a secret (set in SPOKE_UPDATE_SESSION_KEY / on connect).
            if self.secret:
                self._approved = True
                self.on_status("approved", "approved by admin")
            else:
                self.on_status("pending", "approved — awaiting session key")
            return

        # Hub sent a new session key: save it and start signing with it.
        if cmd_type == "SPOKE_UPDATE_SESSION_KEY":
            new_secret = data.get("secret")
            if new_secret:
                self.secret = new_secret
                self.signer = MessageSigner(new_secret)
                self._approved = True
                self.on_secret(new_secret)
                self.on_status("approved", "session key received — zero-touch ready")
                logger.info("Session key received from Hub for %s", self.spoke_id)
            return

        # Certificate commands are handled by dedicated methods.
        if cmd_type == "INSTALL_CERT":
            await self._handle_install_cert(msg, data)
            return

        if cmd_type == "SPOKE_SET_MTLS_CLIENT_CERT":
            await self._handle_set_mtls_client_cert(msg, data)
            return

        if cmd_type == "SPOKE_CLEAR_MTLS_CLIENT_CERT":
            await self._handle_clear_mtls_client_cert(msg)
            return

        if cmd_type == "SPOKE_GET_MTLS_STATUS":
            await self._handle_get_mtls_status(msg)
            return

        if cmd_type == "SPOKE_SET_MTLS_MATERIALS":
            # A CA bundle is required.
            # AB keeps its own SAN-pinned client cert, so never adopt the
            # wildcard client cert/key. The CA bundle is still required for hub
            # verification and for the mTLS readiness card, so persist that.
            ca_bundle = (data.get("ca_bundle") or data.get("ca") or "").strip()
            if not ca_bundle:
                await self._ack(msg, "ERROR", "missing ca_bundle")
                return
            # Save it and acknowledge.
            try:
                changed = await asyncio.to_thread(self._persist_hub_ca_bundle, ca_bundle)
                await self._ack(
                    msg, "SUCCESS",
                    "hub CA bundle installed"
                    if changed else "hub CA bundle already current")
                logger.info("SPOKE_SET_MTLS_MATERIALS: hub CA bundle %s at %s; "
                            "kept AppBuilder dedicated client cert",
                            "installed" if changed else "already current",
                            self._tls_ca_cert)
            except Exception as e:  # noqa: BLE001
                await self._ack(msg, "ERROR", f"CA bundle install failed: {e}")
                logger.warning("SPOKE_SET_MTLS_MATERIALS CA install failed: %s", e)
            return

        # New hub secret: keep it first, plus up to two older ones for rotation.
        if cmd_type == "SPOKE_SET_HUB_SECRET":
            new_hub_secret = data.get("hub_secret")
            if new_hub_secret:
                self.hub_secrets.insert(0, new_hub_secret)
                self.hub_secrets = self.hub_secrets[:3]
                self.on_hub_secret(new_hub_secret)
                logger.info("Hub secret stored for %s", self.spoke_id)
            return

        # New recovery PSK: save it if it changed and acknowledge.
        if cmd_type == "SPOKE_SET_RECOVERY_PSK":
            new_psk = data.get("recovery_psk")
            if new_psk:
                if new_psk != self.recovery_psk:
                    self.recovery_psk = new_psk
                    self.on_recovery_psk(new_psk)
                    logger.info("Recovery PSK provisioned for %s", self.spoke_id)
                await self._ack(msg, "SUCCESS", "Recovery PSK stored")
            else:
                await self._ack(msg, "ERROR", "missing recovery_psk")
            return

        # Log analysis and escalation are delegated to their handlers.
        if cmd_type == "ANALYZE_LOGS":
            await self._handle_analyze_logs(msg, data)
            return

        if cmd_type == "ESCALATE_LOG_ISSUE":
            await self._handle_escalate_log_issue(msg, data)
            return

        if cmd_type in ("CONSOLE_SET_ACCOUNTS", "CONSOLE_SET_CREDENTIALS"):
            # AB is an agent, not a console spoke: the LM hub fans console
            # accounts out to its own console spokes, so AB has nothing to do.
            # Acknowledged here so the message is not logged as unhandled.
            return

        # Interim progress for one of our requests (e.g. LLM queue position):
        # refresh its idle timer and notify its callback without resolving the future.
        if cmd_type == "HUB_PROGRESS":
            corr_id = data.get("correlation_id")
            evt = getattr(self, "_progress_events", {}).get(corr_id)
            if evt is not None:
                evt.set()
            cb = getattr(self, "_progress_callbacks", {}).get(corr_id)
            if callable(cb):
                try:
                    cb(dict(data))
                except Exception as e:  # noqa: BLE001 — progress callbacks are best-effort
                    logger.debug("HUB_PROGRESS callback failed for %s: %s", corr_id, e)
            elif corr_id not in self._pending:
                logger.debug("HUB_PROGRESS with unknown correlation_id: %s", corr_id)
            return

        # Reply to one of our requests: resolve the waiting future.
        if cmd_type == "HUB_RESPONSE":
            corr_id = data.get("correlation_id")
            result = data.get("result")
            fut = self._pending.pop(corr_id, None)
            getattr(self, "_progress_callbacks", {}).pop(corr_id, None)
            getattr(self, "_progress_events", {}).pop(corr_id, None)
            if fut and not fut.done():
                fut.set_result(result)
            else:
                logger.debug("HUB_RESPONSE with unknown correlation_id: %s", corr_id)
            return

        # Approval revoked.
        if cmd_type == "DENIED":
            self._approved = False
            self.on_status("error", "approval revoked by admin")
            return

        if cmd_type in ("HELP_ASK", "help_ask"):
            # LLM-turn executor for the hub's Help "Ask" assistant. The HUB owns
            # the doc corpus, the tools, and the agentic loop; AppBuilder just runs
            # ONE model turn (reusing its multi-provider call_llm) and returns the
            # normalized {content, tool_calls}. call_llm is sync → run off-thread
            # so we don't block the agent's WS receive loop. Reply mirrors the
            # get_version COMMAND_RESULT pattern (correlation_id echoes the inbound
            # message_id; the hub's request_response keys on it).
            if self._ws is None:
                return
            # Message id to reply to; imports are deferred because main imports this module.
            corr = msg.get("header", {}).get("message_id")
            try:
                from main import call_llm  # lazy: main imports this module
                from model_selection import LlmRequirements
                msgs = data.get("messages") or []
                tools = data.get("tools") or None
                system = data.get("system") or "You are the Lab Manager help assistant."
                # A human is waiting on the hub's chat UI for this reply, and the
                # tool set (if any) is caller-supplied by the hub itself, not fixed
                # ahead of time -- so needs_tools mirrors whether the hub actually
                # sent any this turn.
                #
                # ROLE-BASED ROUTING. Every turn used to be routed identically:
                # cost-first + latency_sensitive, which resolves to the FREE tier --
                # so the free model both picked the tools AND wrote the final prose.
                # That is the wrong split. Choosing a tool and a query string is an
                # easy, latency-critical job; turning the gathered docs/code into a
                # correct answer is the hard one, and it happens ONCE per question.
                #
                # The hub tags each turn (it owns the loop, so only it knows which
                # turn this is) and we map that to requirements:
                #
                #   tool       fastest capable model -- many of these per question
                #   tool_hard  the loop is struggling: same tier, strongest model
                #   final      the single synthesis turn: smartest available
                #
                # Not latency-free by accident: on the measured endpoints the free
                # model is SLOWER than both Sonnet and Opus, so this is faster as
                # well as better.
                #
                # Unknown/absent role falls back to the previous behaviour, so an
                # older hub that doesn't send one keeps working unchanged.
                _role = str(data.get("role") or "").strip().lower()
                # Ask AI is the chat agent: it follows the chat pin (the Sonnet
                # endpoint the operator pinned), whatever the turn role.
                from main import load_config  # lazy: main imports this module
                _chat_pin = (load_config().get("chat_pin") or "").strip() or None
                if _role == "final":
                    # No tools on this turn by construction, and it is the answer the
                    # user actually reads -- buy the best model available.
                    _help_ask_reqs = LlmRequirements(
                        complexity="large", needs_tools=bool(tools),
                        prefer_capable=True)
                elif _role == "tool_hard":
                    # Escalated tool turn: the hub told us its searches aren't
                    # landing. Raise complexity to "large" as well as asking for the
                    # strongest model in tier -- the flag ALONE is not enough, because
                    # max_complexity is a hard FILTER while capability_rank only
                    # orders. With the free tier holding a single endpoint,
                    # "best within tier" is a no-op there and the weak model would be
                    # re-picked forever; raising complexity is what actually filters
                    # it out and promotes a stronger one. Still not prefer_capable:
                    # that jumps to the frontier tier, and several tool turns may
                    # remain.
                    _help_ask_reqs = LlmRequirements(
                        complexity="large", needs_tools=bool(tools),
                        prefer_capable_within_tier=True)
                else:
                    _help_ask_reqs = LlmRequirements(
                        complexity="medium", needs_tools=bool(tools), latency_sensitive=True)
                # call_llm does NOT return a (value, error) tuple — it returns the
                # result directly (a {"text", "tool_calls"} dict when `tools` is
                # passed, per _request_ollama et al.; a bare string otherwise) and
                # RAISES on failure (see llm_client.call_llm's final `return result`
                # / `raise Exception(...)`). The previous `result, err = call_llm(...)`
                # unpacked the returned dict's KEYS via tuple-assignment — result
                # became the literal string "text", err became "tool_calls" — so
                # `if err:` was ALWAYS true on a successful tool-turn and every
                # working call surfaced as {"status": "ERROR", "message":
                # "tool_calls"}. This is what "Ask AI gives a tool_calls error" was.
                if _chat_pin:
                    _help_ask_reqs = dataclasses.replace(_help_ask_reqs, pin_key=_chat_pin)
                result = await asyncio.to_thread(
                    call_llm, "", system_prompt=system, messages=msgs, tools=tools,
                    requirements=_help_ask_reqs)
                # Return the text and any tool calls (string results have none).
                if isinstance(result, dict):
                    rdata = {"status": "SUCCESS", "assistant": {
                        "content": result.get("text") or "",
                        "tool_calls": result.get("tool_calls") or [],
                    }}
                else:
                    rdata = {"status": "SUCCESS", "assistant": {
                        "content": str(result or ""), "tool_calls": [],
                    }}
            # On failure, return the error.
            except Exception as e:  # noqa: BLE001
                logger.warning("HELP_ASK failed: %s", e)
                rdata = {"status": "ERROR", "message": str(e)}
            # Reply, linked to the request's message id.
            reply = {
                "correlation_id": corr,
                "header": {
                    "message_id": str(uuid.uuid4()),
                    "timestamp": round(time.time(), 6),
                    "sender_id": self.spoke_id,
                    "destination_id": "hub",
                },
                "payload": {"type": "COMMAND_RESULT", "data": rdata},
            }
            try:
                await self._ws.send(encode_frame(self.signer, reply))
            except Exception as e:  # noqa: BLE001
                logger.warning("Failed to send HELP_ASK reply: %s", e)
            return

        if cmd_type in ("SIM_SESSION_PING", "SIM_SESSION_START", "SIM_SESSION_REPLY",
                        "SIM_SESSION_POLL", "SIM_SESSION_CANCEL", "SIM_SESSION_SUBMIT",
                        "REQ_SESSION_PING", "REQ_SESSION_START", "REQ_SESSION_REPLY",
                        "REQ_SESSION_POLL", "REQ_SESSION_CANCEL", "REQ_SESSION_SUBMIT",
                        "REQ_SESSION_FILED"):
            # Interactive Simulation Build Assistant (LM Simulations → Assistant)
            # and its sibling, the Bug/Feature Request capture assistant (LM
            # footer modal, REQ_SESSION_*). The hub only relays; AppBuilder owns
            # the Copilot CLI session, the rules/skills it reads, and the
            # hand-off. Every command answers immediately — a turn runs on its
            # own thread and the browser polls *_SESSION_POLL for progress. Same
            # COMMAND_RESULT reply shape as HELP_ASK.
            if self._ws is None:
                return
            # Request sessions and simulation sessions share one interface; run in a worker thread.
            if cmd_type.startswith("REQ_"):
                import request_session as _sessions  # lazy: imports main
            else:
                import sim_session as _sessions  # lazy: imports main
            rdata = await asyncio.to_thread(_sessions.handle_command, cmd_type, data)
            await self._send_command_result(msg, cmd_type, rdata)
            return

        if cmd_type in ("OS_UPDATE_CHECK", "OS_UPDATE_APPLY",
                        "OS_UPDATE_APPLY_PACKAGES", "OS_REBOOT"):
            # Hub OS Updates panel. Apply/reboot run via the watchdog — see os_updates_ab.py.
            if self._ws is None:
                return
            # Run the OS update command in a worker thread and reply.
            import os_updates_ab
            try:
                rdata = await asyncio.to_thread(os_updates_ab.handle_command, cmd_type, data)
            except Exception as e:  # noqa: BLE001
                rdata = {"status": "ERROR", "message": f"{cmd_type} failed: {e}"}
            await self._send_command_result(msg, cmd_type, rdata)
            return

        if cmd_type in ("get_version", "GET_VERSION"):
            # Hub queries our version after approval (and now after a
            # post-connect admin approval). Reply with a signed COMMAND_RESULT
            # carrying data.version — the Hub stores it (main.py: COMMAND_RESULT
            # with a "version" key) so the Diagnostics page shows our .NN
            # instead of "unknown". The top-level correlation_id echoes the
            # inbound message_id (the Hub's ack path keys on it).
            if self._ws is None:
                return
            # Reply with our version, linked to the request's message id.
            reply = {
                "correlation_id": msg.get("header", {}).get("message_id"),
                "header": {
                    "message_id": str(uuid.uuid4()),
                    "timestamp": round(time.time(), 6),
                    "sender_id": self.spoke_id,
                    "destination_id": "hub",
                },
                "payload": {
                    "type": "COMMAND_RESULT",
                    "data": {"status": "SUCCESS", "version": self._read_version()},
                },
            }
            try:
                await self._ws.send(encode_frame(self.signer, reply))
            except Exception as e:
                logger.warning("Failed to send get_version reply: %s", e)
            return

        if cmd_type in ("SET_LOG_LEVEL", "SPOKE_SET_LOG_LEVEL"):
            # WebUI "Enable Debug" broadcast. It's broadcast to every connected
            # spoke (any module_type), so ab receives it while in
            # active_connections; without a handler here it silently dropped to
            # "Unhandled"
            # and the AppBuilder/HubAgent loggers never flipped to DEBUG.
            enabled = bool(data.get("enabled", False))
            level = set_log_level(enabled)
            logger.info("Log level set to %s", logging.getLevelName(level))
            return

        # Anything else is ignored.
        logger.debug("Unhandled Hub message type: %s", cmd_type)

    # ------------------------------------------------------------------- console

    def send_console_accounts(self, accounts: list) -> None:
        """Fire-and-forget: relay the operator's console account selection up to
        the LM hub (``CONSOLE_SET_ACCOUNTS``), which owns the console module and
        fans the list out to its own console spokes.

        Thread-safe: called from the FastAPI request thread, it schedules the
        signed send on the agent's own event loop (same pattern as
        :meth:`report_probe`). A no-op when not connected/approved — the
        selection is already persisted in config and is re-pushed on the next
        save, so a dropped relay is never data loss.
        """
        # Only when connected and approved.
        loop = self.loop
        if loop is None or self._ws is None or self.signer is None or not self._approved:
            logger.debug("Hub agent not ready; console accounts not relayed")
            return

        async def _send():
            """Send the signed CONSOLE_SET_ACCOUNTS; failures are only logged at debug."""
            # Build and send the message.
            try:
                msg = {"header": {"message_id": str(uuid.uuid4()),
                                  "timestamp": round(time.time(), 6),
                                  "sender_id": self.spoke_id, "destination_id": "hub"},
                       "payload": {"type": "CONSOLE_SET_ACCOUNTS",
                                   "data": {"accounts": list(accounts)}}}
                await self._ws.send(encode_frame(self.signer, msg))
                logger.info("Console accounts relayed to hub: %s", accounts)
            except Exception as e:  # noqa: BLE001
                logger.debug("CONSOLE_SET_ACCOUNTS send failed: %s", e)

        # Schedule the send on the agent's loop without waiting.
        try:
            asyncio.run_coroutine_threadsafe(_send(), loop)
        except Exception:  # noqa: BLE001 — never fail the save over a relay
            pass


# Module-level singleton, started by AppBuilder at app startup if HUB_WS_URL is set.
hub_agent_client: Optional[HubAgentClient] = None


def start_agent_from_config(config: dict, on_status=None, on_secret=None, on_hub_secret=None, on_connection=None,
                            on_recovery_psk=None) -> Optional[HubAgentClient]:
    """Build and start the Hub agent from a AppBuilder config dict.

    Returns the client (also stored as the module singleton), or None if
    HUB_WS_URL is not configured.
    """
    global hub_agent_client
    # No hub URL configured: don't start.
    hub_ws_url = (config.get("HUB_WS_URL") or "").strip()
    if not hub_ws_url:
        return None
    # Our identity and saved secrets.
    spoke_id = (config.get("HUB_AGENT_ID") or "ab").strip() or "ab"
    secret = (config.get("HUB_AGENT_SECRET") or "").strip()
    hub_secret = (config.get("HUB_SECRET") or "").strip()
    # Create the client, store it as the module singleton, and start it.
    client = HubAgentClient(
        hub_ws_url=hub_ws_url,
        spoke_id=spoke_id,
        secret=secret,
        hub_secret=hub_secret,
        on_status=on_status,
        on_secret=on_secret,
        on_hub_secret=on_hub_secret,
        on_connection=on_connection,
        recovery_psk=(config.get("HUB_RECOVERY_PSK") or "").strip(),
        on_recovery_psk=on_recovery_psk,
    )
    hub_agent_client = client
    client.start()
    return client