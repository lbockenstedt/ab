"""Background workers + scan/update orchestration for AppBuilder.

Extracted verbatim from main.py: the connectivity / heartbeat / updater / restart
/ poller worker loops, run_scan_cycle + scan_repo_issues + scan_self_logs, the
Hub-agent WebSocket lifecycle, check_for_updates, resolve_self_diagnosis_repo,
the self-scan offset store, model fetch, and the git-diag helpers. Pure move, no
behavior change.

Import ordering: main re-exports these via ``from workers import *`` placed
BEFORE github_ops/log_scan/chat/fix_engine, because those sibling modules import
worker names at import time (`from main import resolve_self_diagnosis_repo /
_get_hub_agent_client / _trigger_spoke_updates / _wait_for_spokes_online /
_is_triage_only`). Conversely, a handful of functions here call back into those
siblings at RUN time (run_scan_cycle -> scan_hub_logs, scan_repo_issues ->
process_single_issue, scan_self_logs -> create_automated_issue, etc.). Since
those siblings are imported after workers, workers references them lazily as
``main.<fn>`` (resolved at call time). ``state`` is imported directly because
app_state is re-exported into main before workers.
"""
# Standard and third-party modules for git, JSON, files, HTTP, processes, threads and time.
import git
import json
import os
import py_compile
import re
import requests
import subprocess
import sys
import tempfile
import threading
import time
import fix_update_guard
import local_requests
# Thread pool, timestamps, .env loading and the GitHub API.
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from dotenv import load_dotenv
from github import Github, GithubException

# main itself, for sibling functions that are only available after this module loads.
import main  # lazy access to sibling functions imported after workers (main.scan_hub_logs, ...)
# Shared config, state, provider helpers and logging re-exported by main.
from main import (
    ANTHROPIC_API_VERSION,
    ANTHROPIC_BASE_URL,
    GOOGLE_BASE_URL,
    OPENAI_BASE_URL,
    OPENROUTER_BASE_URL,
    NVIDIA_BASE_URL,
    CONFIG_DIR,
    SELF_SCAN_OFFSET_FILE,
    _atomic_write_json,
    _any_provider_available,
    _get_provider_config,
    LM_POOL_TASKS,
    _is_lm_pool,
    _is_lmstudio,
    _is_ollama,
    _llm_cb_snapshot,
    _ollama_base_url,
    _local_health_url,
    _normalize_lmstudio_url,
    _provider_configured,
    _provider_credit_cb_snapshot,
    _set_update_cooldown,
    get_log_path,
    get_version,
    load_config,
    load_processed,
    load_update_state,
    update_processed,
    logger,
    update_config,
    save_update_state,
    state,
    update_task_state,
)

def _ollama_model_present(resp, model):
    """True if `model` appears in an Ollama /api/tags response.

    Ollama's /api/tags answers 200 whenever the server is up, regardless of which
    models are pulled — but /api/chat 404s ("model not found") if the requested
    model is missing. So a plain server ping falsely reports the provider healthy.
    This narrows the check to the configured model. Lenient (True) when the body
    can't be parsed, so a transient/odd response never false-flags the provider."""
    # No model configured: nothing more to check.
    want = (model or "").strip()
    if not want:
        return True
    # Read the model names from the response.
    try:
        names = [(m.get("name") or "") for m in (resp.json().get("models") or [])]
    except Exception:
        return True  # unparseable — don't mark offline on a parse hiccup
    # Accept an exact match or the same name with ":latest".
    base_want = want.split(":")[0]
    for nm in names:
        if nm == want or nm == f"{want}:latest":
            return True
        # Tolerate the implicit :latest tag: a bare "llama3" matches pulled "llama3:latest".
        if ":" not in want and nm.split(":")[0] == base_want:
            return True
    # Model not pulled.
    return None


def _check_provider_online(n, config):
    """Ping legacy provider slot n and return True if reachable."""
    # Look up the slot's provider settings and probe them.
    provider, api_key, model, base_url = _get_provider_config(n, config)
    return _probe_endpoint_online(provider, api_key, model, base_url, label=f"Provider {n}")


def _status_probe(status):
    """Probe result for an HTTP status: None for 429 (alive but rate-limited), else whether it is 2xx."""
    return None if status == 429 else status < 300


def _probe_endpoint_online(provider, api_key, model, base_url, label="endpoint"):
    """Ping a single (provider, model, base_url) endpoint.

    Returns True when it answers, None when it answered 429 (alive but
    rate-limited, so we cannot tell if it is usable), and False for anything
    that stops a real call from working: a missing key or model, a rejected key
    (401), an unpulled Ollama model, or an unreachable host. Callers that only
    need online/offline can test the result for truth.

    Shared by the legacy per-slot _check_provider_online and the entry-aware
    _check_entries_online, so the header online/offline pills reflect the SAME
    endpoints the capability/cost picker actually routes over (llm_entries) —
    not the retired 8 fixed provider slots.
    """
    # Normalise the provider name (default openai).
    p = (provider or "openai").lower().strip()
    # claude_cli authenticates via Claude Code session — just check the binary exists.
    if p == "claude_cli":
        if not model:
            return False
        try:
            import subprocess
            r = subprocess.run(["claude", "--version"], capture_output=True, timeout=5)
            return r.returncode == 0
        except Exception:
            return False
    if _is_lm_pool(p):
        # The pool is reached through the hub: online means a hub client exists.
        return bool(model) and _get_hub_agent_client() is not None
    if _is_lmstudio(p):
        # LM Studio needs no API key — just confirm the local server is reachable.
        if not model:
            return False
        try:
            base = _normalize_lmstudio_url(base_url).rstrip("/")
            resp = requests.get(f"{base}/models", timeout=10)
            return _status_probe(resp.status_code)
        except Exception:
            return False
    if _is_ollama(p):
        # Ollama needs no API key (self-hosted; Ollama Cloud sends a Bearer key) —
        # confirm the server is reachable (/api/tags) AND that the configured model
        # is actually pulled. /api/tags is 200 whenever the server is up, but
        # /api/chat 404s if the model is missing, so a bare server ping would
        # falsely show the provider green while every real call fails.
        if not model:
            return False
        try:
            base = _ollama_base_url(p, base_url).rstrip("/")
            headers = {}
            if api_key:
                clean = api_key.strip().replace("Bearer ", "").strip()
                headers["Authorization"] = f"Bearer {clean}"
            resp = requests.get(f"{base}/api/tags", headers=headers, timeout=10)
            if resp.status_code >= 300:
                return _status_probe(resp.status_code)
            if not _ollama_model_present(resp, model):
                logger.warning(
                    f"{label} (ollama) server is up but model '{model}' is not pulled on "
                    f"{base} — pull it (Settings → Local LLM Setup, or `ollama pull {model}`)."
                )
                return False
            return True
        except Exception:
            return False
    if p.startswith("copilot"):
        # Copilot: the stored api_key is a GitHub OAuth token; it must be exchanged
        # for a short-lived Copilot API token, and the models call needs editor headers.
        # No token: every call fails.
        if not api_key:
            return False
        from llm_client import _copilot_api_token, _copilot_headers, COPILOT_API_BASE, CopilotTokenRateLimited
        try:
            tok = _copilot_api_token(api_key)
            resp = requests.get(f"{COPILOT_API_BASE}/models", headers=_copilot_headers(tok), timeout=15)
            if resp.status_code == 401:
                logger.warning(f"{label} (copilot) connectivity check: 401 — token exchange rejected (re-authorize).")
                return False
            return _status_probe(resp.status_code)
        except CopilotTokenRateLimited:
            # The token exchange is throttled: alive, so (like any 429) not an outage.
            return None
        except Exception as e:  # noqa: BLE001
            logger.debug(f"{label} (copilot) connectivity check error: {e}")
            return False
    # Every other provider needs both a key and a model.
    if not api_key or not model:
        return False
    # Call the provider's model-list endpoint with its own auth style.
    try:
        if p == "anthropic":
            base = (base_url or ANTHROPIC_BASE_URL).rstrip("/")
            url = f"{base}/models"
            headers = {"x-api-key": api_key, "anthropic-version": ANTHROPIC_API_VERSION}
            resp = requests.get(url, headers=headers, timeout=10)
        elif p == "google":
            base = (base_url or GOOGLE_BASE_URL).rstrip("/")
            url = f"{base}/v1beta/models"
            resp = requests.get(url, headers={"x-goog-api-key": api_key}, timeout=10)
        elif p == "ollama":
            base = (base_url or "https://ollama.com").rstrip("/")
            url = f"{base}/api/tags"
            headers = {}
            if api_key:
                clean = api_key.strip().replace("Bearer ", "").strip()
                headers["Authorization"] = f"Bearer {clean}"
            resp = requests.get(url, headers=headers, timeout=10)
        elif p == "groq":
            base = (base_url or "https://api.groq.com/openai/v1").rstrip("/")
            url = f"{base}/models"
            headers = {"Authorization": f"Bearer {api_key}"}
            resp = requests.get(url, headers=headers, timeout=10)
        elif p == "openrouter":
            base = (base_url or OPENROUTER_BASE_URL).rstrip("/")
            url = f"{base}/models"
            headers = {"Authorization": f"Bearer {api_key}"}
            resp = requests.get(url, headers=headers, timeout=10)
        elif p == "nvidia":
            base = (base_url or NVIDIA_BASE_URL).rstrip("/")
            url = f"{base}/models"
            headers = {"Authorization": f"Bearer {api_key}"}
            resp = requests.get(url, headers=headers, timeout=10)
        else:
            base = (base_url or OPENAI_BASE_URL).rstrip("/")
            url = f"{base}/models"
            headers = {"Authorization": f"Bearer {api_key}"}
            resp = requests.get(url, headers=headers, timeout=10)
        # 401 (bad key) means every call fails; 429 means it answered but is rate-limited.
        if resp.status_code == 401:
            logger.warning(f"{label} ({provider}) connectivity check: 401 — API key invalid or missing.")
            return False
        if resp.status_code == 429:
            logger.warning(f"{label} ({provider}) connectivity check: 429 — rate-limited (not tripping CB).")
            return None
        # Any 2xx means online.
        return _status_probe(resp.status_code)
    # Network errors: the endpoint is unreachable.
    except Exception as e:
        logger.debug(f"{label} ({provider}) connectivity check error: {e}")
        return False


def _check_entries_online(config):
    """Probe every ENABLED routable endpoint (llm_entries + legacy env slots,
    exactly the set model_selection.select_model ranks) and return a compact
    per-endpoint status list for the header pills.

    The legacy provider_N_online pills only reflected the retired 8 fixed slots
    (llm_slots), so once routing moved to the capability/cost picker over
    llm_entries, endpoints that route fine still showed red. This mirrors the
    real routable set instead. Each probe is wrapped so one unreachable endpoint
    can't abort the whole sweep. Deduplicated by (provider, base_url, model).
    """
    # The endpoint helpers must import. A failure raises to the caller (the worker logs
    # "Connectivity worker error"): returning [] here would read as "no endpoint
    # configured" and raise a false "LLM outage" for a monitoring failure.
    from llm_client import _iter_configured_endpoints, _model_key, get_llm_perf_snapshot
    # "Being used" signal: llm_perf records one sample per completed generation,
    # keyed by ModelKey. n > 0 means this endpoint has actually served a call —
    # the header pills show ONLY these (plus the one serving right now), not
    # every configured endpoint.
    try:
        perf = get_llm_perf_snapshot() or {}
    except Exception:  # noqa: BLE001
        perf = {}
    # The model currently serving, so it counts as "used" even with no samples yet.
    active_model = (state.get("active_llm") or "").strip()
    active_provider = state.get("active_llm_provider")
    # Probe each endpoint once, skipping duplicates.
    out, seen = [], set()
    for entry_id, provider, api_key, model, base_url, rpm in _iter_configured_endpoints(config):
        key = ((provider or "").lower().strip(), (base_url or "").strip(), (model or "").strip())
        if key in seen:
            continue
        seen.add(key)
        label = f"{provider}:{model}" if model else (provider or "endpoint")
        # A failing probe counts as offline rather than stopping the sweep.
        try:
            online = _probe_endpoint_online(provider, api_key, model, base_url, label=label)
        except Exception as e:  # noqa: BLE001
            logger.debug(f"_check_entries_online probe failed for {label}: {e}")
            online = False
        # How many calls this endpoint has served.
        try:
            runs = int((perf.get(_model_key(provider, base_url, model)) or {}).get("n") or 0)
        except Exception:  # noqa: BLE001
            runs = 0
        # Is this the model serving right now?
        is_active = bool(active_model) and (model or "").strip() == active_model and (
            active_provider is None
            or (provider or "").lower().strip() == (active_provider or "").lower().strip())
        # Add the endpoint's status to the list. "throttled" marks an endpoint that
        # answered 429: alive, so it must not count toward an all-endpoints-down outage.
        out.append({"id": entry_id, "provider": provider, "model": model,
                    "base_url": base_url, "online": bool(online), "throttled": online is None,
                    "used": bool(runs > 0 or is_active), "runs": runs})
    return out


def refresh_llm_endpoints_async():
    """Re-probe endpoints and refresh ``state["llm_endpoints_online"]`` now.

    connectivity_worker only rebuilds that list every 15 minutes, so a newly
    added LLM entry stayed absent from the header Providers chip until the next
    tick — indistinguishable, to the user, from the new provider never having
    registered at all. Called after any llm_entries create/update/delete so the
    header reflects the change immediately.

    Runs on a daemon thread: probing every endpoint is network I/O and must
    never block the save request. Best-effort — a probe failure must not turn a
    successful save into an error.
    """
    def _run():
        """Probe all endpoints and store the result in state."""
        try:
            config = load_config()
            endpoints = _check_entries_online(config)
            state["llm_endpoints_online"] = endpoints
            state["any_llm_online"] = any(e["online"] for e in endpoints)
        except Exception as e:  # noqa: BLE001
            logger.debug(f"refresh_llm_endpoints_async failed: {e}")

    # Run the probe in the background so the save is not delayed.
    threading.Thread(target=_run, daemon=True).start()


def connectivity_worker():
    """Periodic check to verify all configured LLM providers are reachable."""
    # The last sweep's status: "up" (an endpoint is online), "degraded" (none online, but some
    # answered 429) or "down" (nothing usable). Starts "up" so a first sweep that finds nothing alerts.
    prev_status = "up"
    # True from the "LLM outage" ERROR until an endpoint is online again.
    outage_open = False
    # Every 15 minutes, probe the legacy slots and every endpoint and store the results.
    while True:
        try:
            config = load_config()
            p1_online = _check_provider_online(1, config)
            p2_online = _check_provider_online(2, config)
            p3_online = _check_provider_online(3, config)
            p4_online = _check_provider_online(4, config)
            state["provider_1_online"] = p1_online
            state["provider_2_online"] = p2_online
            state["provider_3_online"] = p3_online
            state["provider_4_online"] = p4_online
            # Entry-aware view: the header pills read this so they reflect the
            # endpoints the picker actually routes over, not the retired slots.
            endpoints = _check_entries_online(config)
            state["llm_endpoints_online"] = endpoints
            state["any_llm_online"] = any(e["online"] for e in endpoints)
            online_n = sum(1 for e in endpoints if e["online"])
            logger.info(f"Connectivity Check: P1={p1_online}, P2={p2_online}, P3={p3_online}, "
                        f"P4={p4_online}; entries {online_n}/{len(endpoints)} online")
            # With no endpoint online every AI function fails. This used to show
            # only as the INFO line above (13 hours on 2026-11-17, "entries 0/0"),
            # so say it at ERROR when the sweep turns "down", and note when an endpoint
            # is back. "down" is none configured, or every endpoint unusable (no key,
            # rejected key, unreachable, model missing). One that answered 429 is alive but
            # rate-limited: not an outage, and not a recovery either.
            throttled_n = sum(1 for e in endpoints if e.get("throttled"))
            status = "up" if online_n else ("degraded" if throttled_n else "down")
            # Each entry into "down" alerts, including down -> degraded -> down: the
            # INFO in between told the operator the endpoints answered again, so going
            # dark a second time is a new outage, not a repeat of the first. (Staying
            # silent there was the "silent second outage" defect.) outage_open only
            # decides whether "cleared" is logged: it needs an alert and an endpoint online.
            if status == "down" and prev_status != "down":
                logger.error(f"LLM outage: 0 of {len(endpoints)} LLM endpoints are online, so every "
                             "AI function will fail until one is restored. Check Settings > LLM "
                             "endpoints, and that /etc/ab/config.json is readable by the service user.")
                outage_open = True
            elif status == "degraded" and prev_status == "down":
                logger.info(f"LLM endpoints answer again but are rate-limited (HTTP 429): 0 of "
                            f"{len(endpoints)} are online yet")
            elif status == "up" and outage_open:
                logger.info(f"LLM outage cleared: {online_n} of {len(endpoints)} LLM endpoints are online")
                outage_open = False
            prev_status = status
        except Exception as e:
            logger.error(f"Connectivity worker error: {e}")
        time.sleep(900)


def heartbeat_worker():
    """Every 5 seconds, record which providers are configured and which model is active."""
    while True:
        try:
            # Read the four legacy slot settings.
            config = load_config()
            p1_provider, p1_key, p1_model, _ = _get_provider_config(1, config)
            p2_provider, p2_key, p2_model, _ = _get_provider_config(2, config)
            p3_provider, p3_key, p3_model, _ = _get_provider_config(3, config)
            p4_provider, p4_key, p4_model, _ = _get_provider_config(4, config)

            # Note which slots are fully configured.
            p1_configured = _provider_configured(p1_provider, p1_key, p1_model)
            p2_configured = _provider_configured(p2_provider, p2_key, p2_model)
            p3_configured = _provider_configured(p3_provider, p3_key, p3_model)
            p4_configured = _provider_configured(p4_provider, p4_key, p4_model)

            state["provider_1_configured"] = p1_configured
            state["provider_2_configured"] = p2_configured
            state["provider_3_configured"] = p3_configured
            state["provider_4_configured"] = p4_configured
            state["llm_circuit_breaker"] = _llm_cb_snapshot()
            state["provider_credit_cb"] = _provider_credit_cb_snapshot()

            # The active model is slot 1, else slot 2, else the first configured entry.
            if p1_configured:
                state["active_llm"] = p1_model
            elif p2_configured:
                state["active_llm"] = p2_model
            else:
                # The 8 fixed provider slots are retired: an operator may
                # configure ONLY llm_entries, in which case the slots above are
                # all empty and the header would read "Not configured" while
                # routing works fine. Fall back to the first configured entry so
                # the banner reflects the real routable model.
                entry_model = None
                entry_provider = None
                try:
                    from llm_client import _configured_entries
                    for ent in _configured_entries(config):
                        if ent.get("_configured"):
                            entry_model = ent.get("model")
                            entry_provider = ent.get("provider")
                            break
                except Exception:
                    logger.exception("Heartbeat: entry lookup failed")
                if entry_model:
                    state["active_llm"] = entry_model
                    if not state.get("active_llm_provider"):
                        state["active_llm_provider"] = entry_provider
                else:
                    state["active_llm"] = "Not configured"
        except Exception as e:
            logger.error(f"Heartbeat worker error: {e}")
        time.sleep(5)







def _trigger_spoke_updates(config):
    """Trigger updates across the Hub, its spokes, and its agents after a fix push.

    AppBuilder is an authenticated WebSocket agent of the Hub, so it issues a single
    TRIGGER_ALL_UPDATES request rather than the old admin-token HTTP calls (which
    the Hub never actually honored and always returned 401). The Hub self-updates,
    fans SPOKE_UPDATE to every approved spoke, and queues updates for every
    approved agent. Fire-and-forget; actual restarts are asynchronous. A post-update
    cooldown is started so transient "service offline" errors during restarts don't
    produce spurious GitHub issues.

    Returns a human-readable status string so a caller wiring this to a UI button
    (the "Hub Update" action) can surface the outcome. Post-fix callers may ignore
    the return value.
    """
    # No hub agent: just start the cooldown and report.
    client = _get_hub_agent_client()
    if not client:
        logger.debug("_trigger_spoke_updates: Hub agent not configured/approved, skipping")
        _set_update_cooldown(config)
        return "Hub agent not connected — update not triggered"
    # Ask the hub to update itself, its spokes and its agents.
    result = client.request_sync("TRIGGER_ALL_UPDATES", {}, timeout=60)
    if not isinstance(result, dict):
        logger.warning("Hub agent not approved/connected — skipping update trigger")
        _set_update_cooldown(config)
        return "Hub agent not approved/connected — update not triggered"
    # The hub returns {hub, spokes, agents} on success but an ERROR ENVELOPE
    # ({"status":"error","message":...}) when it rejects the request — most
    # commonly the H1 authz denial (the AppBuilder client cert must be pinned via
    # the LE module AND presented over mTLS). That envelope is also a dict, so a
    # bare isinstance check would report a hollow "hub= | spokes= | agents="
    # SUCCESS for a request the hub never honored. Require all three result keys.
    if not all(k in result for k in ("hub", "spokes", "agents")):
        msg = result.get("message") or result.get("status") or "hub rejected the update request"
        logger.warning(f"Hub update NOT triggered: {msg}")
        # Do NOT start the restart cooldown — nothing is restarting, and
        # suppressing issue filing would hide real errors.
        return f"Hub update NOT triggered: {msg}"
    # Summarise each part of the result and log it.
    hub = result.get("hub") or {}
    spokes = result.get("spokes") or {}
    agents = result.get("agents") or {}
    summary = (
        f"Hub update triggered: hub={_upd_summary(hub)} | "
        f"spokes={_upd_summary(spokes)} | agents={_upd_summary(agents)}"
    )
    logger.info(summary)
    # Suppress issue filing while services are restarting.
    _set_update_cooldown(config)
    return summary


def _upd_summary(d):
    """Compact one-line summary of a Hub update-method result dict."""
    # Not a dict: show it as-is.
    if not isinstance(d, dict):
        return str(d)
    # Status message plus any triggered names.
    msg = d.get("message") or d.get("status") or ""
    trig = d.get("triggered") or []
    if isinstance(trig, list) and trig:
        return f"{msg} (triggered: {', '.join(map(str, trig))})"
    return msg


# ---------------------------------------------------------------------------
# Hub agent (WebSocket) — AppBuilder authenticates to the LM Hub as an agent.
# See hub_agent.py for the protocol. The helpers below bridge the async agent
# client to AppBuilder's sync state dict + config file.
# ---------------------------------------------------------------------------

def _derive_ws_url(http_url):
    """Derive a Hub WebSocket URL from an HTTP Hub URL.

    The unified hub shares ONE port (:443) for HTTP + WebSocket, with the spoke
    socket on the ``/ws/spoke`` path — the old bare ``:8765`` raw-socket listener
    is gone. So derive ``wss://<host>:443/ws/spoke`` (hub_agent._normalize_hub_ws_url
    would fill the same defaults). TLS is unverified by default (self-signed hub).
    """
    # Build the wss URL from the hub's host name; empty if it cannot be parsed.
    try:
        from urllib.parse import urlparse
        parsed = urlparse((http_url or "").strip())
        host = parsed.hostname
        if not host:
            return ""
        return f"wss://{host}:443/ws/spoke"
    except Exception:
        return ""


def _hub_agent_on_status(status, message):
    """Callback: the agent client updated its connection/approval status."""
    # Store the new status, message and time seen.
    state["hub_agent_status"] = status
    state["hub_agent_message"] = message or ""
    state["hub_agent_last_seen"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # Record when the agent (re)became approved so the heartbeat triage warm-up
    # gate (log_scan.scan_heartbeats) can avoid filing a false flood of
    # "missing heartbeat" issues while the Hub/telemetry pipeline is still
    # coming up after a reinstall. Reset on every (re)approval.
    if status == "approved":
        state["hub_agent_approved_at"] = state["hub_agent_last_seen"]


def _hub_agent_on_connection(connected):
    """Callback: the LIVE hub socket came up (True) or dropped (False). Distinct
    from approval status — lets the header dot show green only while actually
    connected, so a flapping agent no longer reads as steady-green."""
    # Store whether connected; note when it dropped.
    state["hub_agent_connected"] = bool(connected)
    if not connected:
        state["hub_agent_last_disconnect"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _persist_config_key(key, value):
    """Callback helper: upsert a single key into config.json (agent-managed secrets)."""
    def edit(cfg):
        """Set only the requested key in the current config."""
        cfg[key] = value

    # Edit the latest config; a failure is only a warning.
    try:
        update_config(edit)
    except Exception as e:
        logger.warning(f"Could not persist {key} to config: {e}")


def _hub_agent_on_secret(secret):
    """Callback: the Hub pushed a (possibly empty) session secret."""
    # Save the secret to the config.
    _persist_config_key("HUB_AGENT_SECRET", secret or "")


def _hub_agent_on_hub_secret(hub_secret):
    """Callback: the Hub pushed its (rotated) identity secret for mutual auth."""
    # Save the hub secret to the config.
    _persist_config_key("HUB_SECRET", hub_secret or "")


def _hub_agent_on_recovery_psk(psk):
    """Callback: the Hub pushed its durable recovery PSK (survives secret rotations)."""
    # Save the recovery PSK to the config.
    _persist_config_key("HUB_RECOVERY_PSK", psk or "")


def _get_hub_agent_client():
    """Return the running Hub agent singleton, or None if not started."""
    # Return the client if hub_agent can be imported.
    try:
        import hub_agent
        return hub_agent.hub_agent_client
    except Exception:
        return None


def _start_hub_agent():
    """Start the Hub agent at app startup if a Hub WebSocket URL is configured.

    HUB_WS_URL is authoritative; if it's empty we try to derive it from
    HUB_QUERY_URL (host + :8765). If still empty, the agent stays unstarted and
    state reports "not_registered" — AppBuilder runs fine without Hub integration.
    """
    try:
        # A new client's first callback must not inherit the previous client's cached approval.
        state.update(hub_agent_status="not_registered", hub_agent_connected=False,
                     hub_agent_message="Starting Hub agent")
        # Use HUB_WS_URL, else derive it from HUB_QUERY_URL.
        import hub_agent
        cfg = load_config()
        ws_url = (cfg.get("HUB_WS_URL") or "").strip()
        if not ws_url:
            hq = (cfg.get("HUB_QUERY_URL") or "").strip()
            if hq and "your-netbox" not in hq:
                ws_url = _derive_ws_url(hq)
        # No URL: run without the hub.
        if not ws_url:
            state["hub_agent_status"] = "not_registered"
            state["hub_agent_message"] = "HUB_WS_URL not configured"
            return
        # Pass the resolved WS URL into the config dict the client reads.
        cfg_with_ws = dict(cfg)
        cfg_with_ws["HUB_WS_URL"] = ws_url
        hub_agent.start_agent_from_config(
            cfg_with_ws,
            on_status=_hub_agent_on_status,
            on_secret=_hub_agent_on_secret,
            on_hub_secret=_hub_agent_on_hub_secret,
            on_connection=_hub_agent_on_connection,
            on_recovery_psk=_hub_agent_on_recovery_psk,
        )
    # Start-up failure: record it in state and carry on.
    except Exception as e:
        logger.warning(f"Could not start Hub agent: {e}")
        state["hub_agent_status"] = "error"
        state["hub_agent_message"] = str(e)






def _wait_for_spokes_online(config, min_count=1, timeout=90):
    """Poll until at least min_count spokes appear online, then return their IDs.

    Prefers the Hub agent's GET_SPOKE_STATUS (signed, authenticated). Falls back
    to the public HTTP GET /status endpoint if the agent isn't approved yet —
    that endpoint is ungated and never 401s. Spokes reconnect after their systemd
    unit restarts (~10–20 s). Returns the list of connected spoke IDs, or an
    empty list on timeout.
    """
    # Need either the hub URL or an agent client.
    hub_url = (config.get("HUB_QUERY_URL") or "").rstrip("/")
    client = _get_hub_agent_client()
    if not hub_url and not client:
        return []
    # Check every 5 seconds until the deadline.
    deadline = time.time() + timeout
    logger.info(f"Waiting for ≥{min_count} spoke(s) to reconnect (timeout {timeout}s)…")
    while time.time() < deadline:
        conns = None
        # 1. Try the authenticated agent request first.
        if client:
            result = client.request_sync("GET_SPOKE_STATUS", {}, timeout=10)
            if isinstance(result, dict):
                conns = result.get("active_connections") or []
        # 2. Fall back to the public HTTP /status endpoint.
        if conns is None and hub_url:
            try:
                r = requests.get(f"{hub_url}/status", timeout=10)
                if r.status_code == 200:
                    conns = r.json().get("active_connections", [])
            except Exception:
                conns = None
        # Enough spokes: return them.
        if isinstance(conns, list) and len(conns) >= min_count:
            logger.info(f"Spokes online: {conns}")
            return conns
        time.sleep(5)
    # Timed out.
    logger.warning(f"Timed out after {timeout}s waiting for spokes to come back online")
    return []





_UPDATE_CHECK_LOCK = threading.Lock()
_UPDATE_RECOVERY_COMMIT = None


def check_for_updates(*, manual=False):
    """Checks GitHub for new versions, performs pre-flight syntax checks, and signals a restart if safe."""
    global _UPDATE_RECOVERY_COMMIT
    # A click waits off the event loop so it can override a concurrent
    # scheduled deferral; automatic checks still skip rather than queue.
    acquired = (_UPDATE_CHECK_LOCK.acquire(timeout=60) if manual
                else _UPDATE_CHECK_LOCK.acquire(blocking=False))
    if not acquired:
        logger.info("Update check already in progress.")
        return False, "Update check already in progress."
    reserved = False
    outcome = "safe"
    try:
        # The restart flag clears before restart; only watchdog verification
        # retires this durable marker and makes the current HEAD a safe baseline.
        try:
            os.stat(os.path.join(CONFIG_DIR, "update_pending"))
        except FileNotFoundError:
            pass
        else:
            logger.info("Update deferred: previous update awaiting watchdog verification.")
            return False, "Update deferred: previous update awaiting watchdog verification."

        # Reserve before any checkout recovery or reset, and keep admissions closed
        # through a successful update's watchdog-driven restart.
        forced = manual or datetime.now().hour == 2
        if not fix_update_guard.begin_update(force=forced):
            if not forced:
                logger.info("Update deferred: fix work is active or an update is restarting.")
            return False, "Update deferred: fix work is active or an update is restarting."
        reserved = True
        if not forced:
            try:
                pending = local_requests.unresolved_fix_status()
            except Exception as e:  # noqa: BLE001 - no proof of idleness means defer
                logger.warning("Update deferred: fix receipt status unavailable (%s).", e)
                return False, "Update deferred: fix receipt status unavailable."
            if pending != "clear":
                logger.info("Update deferred: tracked fix inference is %s.", pending)
                return False, f"Update deferred: tracked fix inference is {pending}."

        # Remember the current commit as the last known good one.
        self_repo = git.Repo(os.getcwd())

        def restore_checkout(commit):
            """Release recovery ownership only after HEAD confirms the pinned baseline."""
            global _UPDATE_RECOVERY_COMMIT
            if self_repo.head.commit.hexsha != commit:
                self_repo.git.reset("--hard", commit)
            if self_repo.head.commit.hexsha != commit:
                raise RuntimeError("Rollback did not restore the expected checkout")
            _UPDATE_RECOVERY_COMMIT = None

        if _UPDATE_RECOVERY_COMMIT is not None:
            try:
                restore_checkout(_UPDATE_RECOVERY_COMMIT)
            except Exception as e:
                logger.error("Unverified checkout recovery failed: %s", e)
                return None, f"Update failed: unverified checkout recovery failed ({e})."
        old_commit = self_repo.head.commit.hexsha

        update_state = load_update_state()
        update_state["last_known_good_commit"] = old_commit
        save_update_state(update_state)

        # PRE-PULL GATE: don't re-pull a commit we already know is bad (syntax failure
        # or watchdog rollback). Derive the tracked branch instead of hardcoding main.
        try:
            tracked = None
            try:
                tracked = self_repo.active_branch.tracking_branch().name.split("/")[-1]
            except Exception:
                pass
            tracked = tracked or "main"
            self_repo.remotes.origin.fetch()
            remote_head = self_repo.commit(f"origin/{tracked}").hexsha
        except Exception as fe:
            logger.warning(f"Pre-pull gate: could not read remote head: {fe}")
            remote_head = None
        if remote_head and remote_head in update_state.get("failed_commits", []):
            logger.warning(f"Remote head {remote_head[:7]} is in failed_commits blocklist. Skipping pull.")
            return None, f"Update skipped: remote head {remote_head[:7]} is a known-bad commit."

        # Pin before checkout mutation; failed rollback must never become the next baseline.
        _UPDATE_RECOVERY_COMMIT = old_commit
        # Advance to the fetched remote head. /opt/ab is a DEPLOYMENT MIRROR,
        # not a dev tree — a plain `git pull` aborts with "local changes would be
        # overwritten" the moment any tracked file is dirtied at runtime, wedging
        # self-update forever. Hard-reset to the fetched head instead (robust to a
        # dirty worktree), logging what gets discarded so the dirtying cause stays
        # visible. Fall back to pull only if we couldn't read the remote head.
        if remote_head:
            try:
                if self_repo.is_dirty(untracked_files=False):
                    dirty = self_repo.git.status("--porcelain")
                    logger.warning("Self-update: worktree has local changes; hard-resetting to "
                                   "origin/%s (deployment mirror). Discarding:\n%s", tracked, dirty)
                self_repo.git.reset("--hard", remote_head)
            except Exception as re:
                logger.warning(f"Self-update: hard-reset to {remote_head[:7]} failed ({re}); falling back to pull.")
                self_repo.remotes.origin.pull()
        else:
            self_repo.remotes.origin.pull()
        # Note the commit we ended up on.
        new_commit = self_repo.head.commit.hexsha

        # New code: check it before restarting.
        if old_commit != new_commit:
            cur_version = get_version()
            logger.info(f"New version detected ({cur_version})! {old_commit[:7]} -> {new_commit[:7]}. Validating...")

            # Compile every .py file; stop at the first syntax error.
            syntax_error = False
            for root, _, files in os.walk(os.getcwd()):
                for file in files:
                    if file.endswith(".py"):
                        full_path = os.path.join(root, file)
                        try:
                            py_compile.compile(full_path, doraise=True)
                        except py_compile.PyCompileError as e:
                            logger.error(f"Syntax error in {full_path}: {e}")
                            syntax_error = True
                            break
                if syntax_error: break

            # Syntax error: roll back and blocklist the commit.
            if syntax_error:
                logger.error(f"Syntax check failed for commit {new_commit[:7]}. Rolling back to {old_commit[:7]}...")
                restore_checkout(old_commit)
                update_state = load_update_state()
                if new_commit not in update_state["failed_commits"]:
                    update_state["failed_commits"].append(new_commit)
                    save_update_state(update_state)
                return None, f"Update failed: Syntax error detected. Rolled back to {old_commit[:7]}."

            # Dependency sync. install.sh and update.sh both run
            # `pip install -r requirements.txt`, but self-update previously went
            # straight from `git pull` to a restart — so a commit that ADDS a
            # dependency restarted into a process that had never installed it,
            # producing a silent degradation (or a crash loop) on every
            # self-updating host. Only runs when requirements.txt actually
            # changed, so the normal update path stays fast.
            if _requirements_changed(self_repo, old_commit, new_commit):
                ok, pip_msg = _sync_dependencies()
                if not ok:
                    # Roll back to the last known good commit so the service keeps
                    # running on code whose dependencies are satisfied. Deliberately
                    # NOT added to failed_commits: a pip failure is often transient
                    # (network/index), and permanently blacklisting the commit would
                    # wedge a perfectly good update forever. The next hourly cycle
                    # retries it.
                    logger.error("Self-update: dependency sync failed (%s). Rolling back to %s.",
                                 pip_msg, old_commit[:7])
                    restore_checkout(old_commit)
                    return None, f"Update failed: dependency install failed ({pip_msg}). Rolled back to {old_commit[:7]}."

            # Publish only a closed, complete marker at the watchdog's observed pathname.
            marker_tmp = None
            try:
                with tempfile.NamedTemporaryFile(
                        mode="w", encoding="utf-8", dir=CONFIG_DIR,
                        prefix="update_pending.", suffix=".tmp", delete=False) as f:
                    marker_tmp = f.name
                    f.write(new_commit)
                os.replace(marker_tmp, os.path.join(CONFIG_DIR, "update_pending"))
                outcome = "restart"
            except Exception as e:
                logger.error("Could not publish update_pending signal: %s", e)
                if marker_tmp is not None:
                    try:
                        os.remove(marker_tmp)
                    except FileNotFoundError:
                        pass
                    except OSError as cleanup_error:
                        logger.error("Could not remove pending-update temp file: %s", cleanup_error)
                try:
                    restore_checkout(old_commit)
                except Exception as rollback_error:
                    logger.error("Pending-update rollback failed: %s", rollback_error)
                    return None, f"Update failed: could not publish update_pending ({e}); rollback failed: {rollback_error}."
                return None, f"Update failed: could not publish update_pending ({e}). Rolled back to {old_commit[:7]}."
            _UPDATE_RECOVERY_COMMIT = None
            logger.info("Update pending signal created. Triggering restart...")

            # Signal the dedicated restart_worker to apply the restart. This is decoupled
            # from the scan cycle (and from state["paused"]) so the running process reliably
            # reloads the new code; the watchdog enforces it as a durable backstop.
            state["restart_pending"] = True
            logger.info("Restart scheduled — restart_worker will apply it shortly.")
            return True, f"Update found ({old_commit[:7]} -> {new_commit[:7]}). Restarting..."

        # Already up to date.
        _UPDATE_RECOVERY_COMMIT = None
        return None, "No updates available."
    # Any other failure: report it.
    except Exception as e:
        logger.warning(f"Self-update check failed: {e}")
        return None, f"Update check failed: {e}"
    finally:
        if reserved:
            if outcome != "restart" and _UPDATE_RECOVERY_COMMIT is not None:
                outcome = "recovery"
            fix_update_guard.finish_update(outcome)
        _UPDATE_CHECK_LOCK.release()

def _requirements_changed(self_repo, old_commit, new_commit):
    """True if requirements.txt differs between the two commits (best-effort:
    on any git error assume it DID change, so a dependency sync is attempted
    rather than silently skipped)."""
    try:
        # List the changed files and look for requirements.txt.
        changed = self_repo.git.diff("--name-only", old_commit, new_commit)
        return any(line.strip().endswith("requirements.txt")
                   for line in (changed or "").splitlines())
    except Exception as e:  # noqa: BLE001
        logger.warning("Self-update: could not diff requirements.txt (%s); syncing anyway.", e)
        return True


def _sync_dependencies(timeout=600):
    """Install requirements.txt into the venv this process is running from.

    Uses ``sys.executable -m pip`` so it always targets AppBuilder's own
    interpreter rather than whatever "pip" happens to be on PATH (the systemd
    unit runs with a minimal PATH that excludes the venv's bin dir).
    Returns (ok, message).
    """
    # No requirements file: nothing to install.
    req = os.path.join(os.getcwd(), "requirements.txt")
    if not os.path.isfile(req):
        return True, "no requirements.txt"
    logger.info("Self-update: requirements.txt changed — syncing dependencies...")
    # Run pip with this interpreter; timeouts and launch errors are failures.
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-r", req, "-q"],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, "pip install timed out"
    except Exception as e:  # noqa: BLE001
        return False, f"pip install could not run: {e}"
    # pip failed: return its last few output lines.
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        return False, "; ".join(detail[-3:]) or f"pip exited {proc.returncode}"
    logger.info("Self-update: dependencies synced.")
    return True, "ok"


# How often the updater checks for new code.
UPDATER_INTERVAL_SECONDS = 300  # 5 minutes — was 3600 (hourly), which let the
                                 # fleet drift stale on `main` for up to an hour
                                 # after a merge before anyone noticed.

# Repo labels only feed the Settings label picker, so re-listing them (one
# GitHub call per repo) every poll cycle is wasted API quota.
LABEL_DISCOVERY_TTL_S = 6 * 3600
# Cached repo labels and when they were fetched.
_label_cache = {"at": 0.0, "repos": None}

def updater_worker():
    """Dedicated worker to check for updates every 5 minutes.

    Stamps ``last_update_check_ts`` in update_state.json on every cycle
    (success or failure) so watchdog.py can detect a wedged/dead thread —
    an uncaught exception here would otherwise silently stop checks forever
    with no external signal.
    """
    # Check for updates forever, logging the outcome of each check.
    while True:
        try:
            logger.info("Checking for self-updates...")
            updated, msg = check_for_updates()
            if updated is not False:
                _log_restart_event("auto_update", msg, ok=bool(updated))
        except Exception as e:
            logger.error(f"Updater worker error: {e}")
        # Always record the check time so the watchdog can see the thread is alive.
        finally:
            try:
                update_state = load_update_state()
                update_state["last_update_check_ts"] = datetime.now().isoformat()
                save_update_state(update_state)
            except Exception as e:  # noqa: BLE001
                logger.error(f"Updater worker: could not stamp last_update_check_ts: {e}")
        time.sleep(UPDATER_INTERVAL_SECONDS)

def _log_restart_event(kind, message, ok=True):
    """Append a bounded entry to state["restart_log"] for the Diagnostics panel."""
    # Build the log entry and append it to the restart log.
    try:
        entry = {"at": datetime.now().isoformat(), "kind": kind,
                 "result": "ok" if ok else "failed", "message": str(message)[:200]}
        log = state.get("restart_log", [])
        log.append(entry)
        # keep only the most recent 20
        del log[:-20]
        state["restart_log"] = log
    except Exception:
        pass

# File the watchdog reads to restart the service for us.
RESTART_REQUEST_FILE = os.path.join(CONFIG_DIR, "restart_request")


def _watchdog_active():
    """True if ab-watchdog.service is active (so a delegated restart request
    will actually be consumed). None/False on error → caller falls back to a
    hard exit. Mirrors ollama_setup._watchdog_active."""
    # Ask systemd whether the watchdog is running.
    import subprocess as _sp
    try:
        r = _sp.run(["systemctl", "is-active", "--quiet", "ab-watchdog"], timeout=5)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return None


def _request_watchdog_restart():
    """Ask ab-watchdog (the unrestricted privileged arm) to restart us, by
    writing a request file it consumes. Returns True if the request was queued to
    an ACTIVE watchdog; False otherwise (caller hard-exits instead). Mirrors the
    ollama-setup delegation — ab.service is cap-locked and can't restart
    itself, but the watchdog can."""
    # A stopped watchdog would never see the request.
    if _watchdog_active() is False:
        return None
    # Write the request file.
    try:
        with open(RESTART_REQUEST_FILE, "w") as f:
            json.dump({"requested_at": time.time()}, f)
        return True
    except Exception as e:  # noqa: BLE001
        logger.error("restart: could not write watchdog restart request (%s)", e)
        return None


def _spawn_restart():
    """Restart ab, robust to the cap-locked service.

    As root (dev/standalone): a direct detached `systemctl restart ab`.

    As the svc_bg service user, ab.service is locked to
    CAP_NET_BIND_SERVICE, so sudo can't setgid(0) ("unable to change to root gid:
    Operation not permitted") and the old `sudo -n /usr/local/bin/ab-self-restart`
    path fails every time (noisy ERROR + only recovered via a hard exit). Instead we
    DELEGATE to ab-watchdog — the unrestricted privileged arm that already runs
    ollama-setup on our behalf — via a request file it consumes to run the restart.
    If the watchdog isn't active to pick it up, hard-exit so systemd Restart=always
    revives us regardless (the manual Restart button can never silently no-op)."""
    import subprocess as _sp
    # Root: restart the service directly, hard-exiting if that fails.
    if os.geteuid() == 0:
        try:
            _sp.Popen(["systemctl", "restart", "ab"], start_new_session=True,
                      stdout=_sp.DEVNULL, stderr=_sp.DEVNULL, close_fds=True)
        except Exception as e:  # noqa: BLE001
            logger.error("restart: root systemctl restart failed (%s) — hard-exiting", e)
            _exit_for_systemd_restart()
        return
    # Non-root: delegate to the watchdog, else hard-exit.
    if _request_watchdog_restart():
        logger.info("restart: delegated to ab-watchdog (privileged arm); "
                    "it will `systemctl restart ab` shortly.")
        return
    logger.warning("restart: ab-watchdog not active — hard-exiting so systemd "
                   "Restart=always revives us.")
    _exit_for_systemd_restart()


def _exit_for_systemd_restart():
    """Last-resort restart: flush logs, then hard-exit. ab.service is
    Restart=always / RestartSec=10, so systemd revives the process — no sudo, no
    cgroup race. Used when the detached restart path fails so the manual Restart
    button (and cert-install restarts) can never silently no-op."""
    # Flush every log handler, ignoring errors, then exit.
    try:
        import logging as _l
        for _h in _l.getLogger().handlers:
            try:
                _h.flush()
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass
    os._exit(0)

def restart_worker():
    """Applies a pending restart independent of scan-cycle completion and paused state.

    Watches state["restart_pending"]; when set, consumes the flag, waits a short grace
    window so in-flight git clone / LLM calls can reach a commit point or fail cleanly
    (SIGTERM mid-op is already classified as a non-bug by the self-diagnosis filter),
    then spawns a detached `systemctl restart ab`. Best-effort verifies health
    post-restart and retries the spawn once. The authoritative post-restart verification
    is the watchdog's restart-then-verify flow; this worker is the fast path and the
    on-disk update_pending file is the durable backstop."""
    # Wait time, health-check limits and the local health URL.
    GRACE_SECONDS = 15
    VERIFY_TIMEOUT = 60
    VERIFY_INTERVAL = 3
    HEALTH_URL = _local_health_url()
    # Check every 2 seconds for a pending restart.
    while True:
        try:
            if state.get("restart_pending"):
                # Clear the flag, wait the grace period, then restart.
                state["restart_pending"] = False
                logger.info(f"restart_worker: applying restart (grace window {GRACE_SECONDS}s).")
                time.sleep(GRACE_SECONDS)
                _spawn_restart()
                _log_restart_event("restart", "restart spawned", ok=True)
                # The current process will receive SIGTERM from systemd within ~1s. If by
                # some reason we are still alive after VERIFY_TIMEOUT, retry the spawn once.
                # Poll the health URL until it answers ok or the time runs out.
                t0 = time.time()
                healthy = False
                while time.time() - t0 < VERIFY_TIMEOUT:
                    try:
                        r = requests.get(HEALTH_URL, timeout=2, verify=False)
                        if r.status_code == 200 and r.json().get("status") == "ok":
                            healthy = True
                            break
                    except Exception:
                        pass
                    time.sleep(VERIFY_INTERVAL)
                # Still not healthy: log it and try once more.
                if not healthy:
                    logger.error("restart_worker: post-restart health not observed; retrying spawn.")
                    _log_restart_event("restart", "post-restart health failed; retrying", ok=False)
                    _spawn_restart()
            else:
                time.sleep(2)
        # Errors: log and wait before checking again.
        except Exception as e:
            logger.error(f"restart_worker error: {e}")
            time.sleep(5)




# Static module_type -> repo map for heartbeat triage. Each spoke advertises a
# logical module_type (e.g. "firewall", "hypervisor") at Hub auth time; this maps
# that type to the repo whose issues a missing/stale heartbeat should land in.
# "hub" covers the Hub itself. Falls back to module_repo_map / resolve_module_repo
# / resolve_self_diagnosis_repo at runtime so every module gets triaged somewhere.










# Stored statuses that wait on GitHub. RepoScan only reads OPEN issues, so
# without this sync an issue closed on GitHub stays failed/non-actionable/pending
# in the AB feed forever. When closed on GitHub, any active/open status transitions
# to closed so the local state reflects GitHub reality automatically.
_GITHUB_SYNC_STATUSES = (
    "failed",
    "pr_opened",
    "non-actionable",
    "ops-alert",
    "awaiting_human",
    "triaged",
    "feature_flagged",
    "feature_classify_retry",
    "feature_needs_info",
    "feature_built",
    "feature_failed",
    "fixed",
)
GITHUB_SYNC_PER_CYCLE = 100


def _github_issue_status(gh_current, issue_id, repos):
    """"closed", "ops-alert" or "open" for a "owner/repo:number" id. A 404
    (deleted, or the number is a PR the token cannot see) counts as closed."""
    repo_name, _, number = issue_id.rpartition(":")
    try:
        if repo_name not in repos:
            repos[repo_name] = gh_current.get_repo(repo_name)
        issue = repos[repo_name].get_issue(int(number))
    except GithubException as e:
        if e.status == 404:
            return "closed"
        raise
    if issue.state == "closed":
        return "closed"
    if any(lbl.name == "ops-alert" for lbl in issue.labels):
        return "ops-alert"
    return "open"


def sync_github_issue_state(gh_current, limit=GITHUB_SYNC_PER_CYCLE, shared=None):
    """Check up to ``limit`` waiting records against GitHub, least recently
    checked first. Closed or gone -> "closed"; open with the ops-alert label ->
    "ops-alert", which takes it out of the Failed/Non-Actionable buckets.
    ``shared`` is the cycle's in-memory store; it gets the same updates, so a
    later save of it does not undo them."""
    processed = load_processed()
    waiting = [k for k, v in processed.items() if v.get("status") in _GITHUB_SYNC_STATUSES]
    waiting.sort(key=lambda k: processed[k].get("github_checked_at") or processed[k].get("timestamp") or "")
    if not waiting:
        return []
    repos = {}
    found = {}
    for issue_id in waiting[:limit]:
        try:
            found[issue_id] = _github_issue_status(gh_current, issue_id, repos)
        except Exception as e:  # noqa: BLE001 - one bad record must not stop the sync
            logger.debug(f"GitHub state sync skipped {issue_id}: {e}")

    now = datetime.now().isoformat()

    def apply_observations(current):
        """Apply observations only to still-waiting records, never old snapshots."""
        changed, applied = [], {}
        for issue_id, gh_status in found.items():
            rec = current.get(issue_id)
            if not rec or rec.get("status") not in _GITHUB_SYNC_STATUSES:
                continue
            rec["github_checked_at"] = now
            if gh_status == "closed":
                rec.update(status_before_close=rec["status"], status="closed", closed_at=now)
                changed.append(issue_id)
            elif gh_status == "ops-alert" and rec["status"] != "ops-alert":
                rec.update(status_before_ops_alert=rec["status"], status="ops-alert")
                changed.append(issue_id)
            applied[issue_id] = dict(rec)
        return changed, applied

    changed, applied = update_processed(apply_observations)
    if shared is not None:
        shared.update(applied)
    if changed:
        logger.info(f"GitHub state sync: updated {len(changed)} record(s): {', '.join(changed)}")
    return changed


# A failed or non-actionable issue whose error keeps recurring is re-run once
# every failed_retry_hours, at most failed_retry_max times; the re-run replays
# the previous reviewer/QA feedback (fix_engine._prior_failure_context). After
# the cap it is labelled ab-needs-human once. Before this, a failed issue was
# skipped forever while its error kept recurring (lm#1931, netbox#290).
FAILED_RETRY_STATUSES = ("failed", "non-actionable")
NEEDS_HUMAN_LABEL = "ab-needs-human"
NONRECURRING_FIX_FAILURES = frozenset({
    "no_json", "no_edits", "edit_anchor_miss", "review_rejected", "held_no_model",
    "pr_closed_unmerged",
})
# Transient infrastructure failures that should retry with backoff, never needs_human.
# git_infra covers UNSTAMPED git/disk failures (the generic process_single_issue
# handler records them with no failure_kind); sandbox_unavailable and
# clone_disk_full are stamped kinds that are equally infra, not code, failures.
TRANSIENT_INFRA_FAILURES = frozenset({
    "empty_response", "lm_pool_deferred", "provider_timeout", "rate_limited",
    "git_infra", "sandbox_unavailable", "clone_disk_full",
})
# Git/disk infrastructure failures recorded WITHOUT a failure_kind (the generic
# error handler in process_single_issue does not stamp one). Classified from the
# stored error text so existing stuck records re-enter the retry lane without a
# data migration: a clone/push that failed on a full disk (exit 128 / ENOSPC)
# is transient — once space is reclaimed the same clone succeeds.
_GIT_INFRA_RE = re.compile(
    r"git (clone|push|checkout|reset|fetch)|No space left on device|errno 28|ENOSPC",
    re.IGNORECASE)


def _transient_infra_kind(rec):
    """The transient-infra failure kind for a record, or None.

    Recognizes both stamped kinds (TRANSIENT_INFRA_FAILURES) and UNSTAMPED
    git/disk infra errors via the stored error/reason text. Without this, a
    git clone/push failure recorded with no failure_kind and no recurrence
    stamp is neither "recurred" nor "recoverable" and waits forever — the
    stuck mode behind the bulk of the failed bucket."""
    kind = rec.get("failure_kind")
    if kind in TRANSIENT_INFRA_FAILURES:
        return kind
    text = str(rec.get("error") or rec.get("reason") or "")
    if text and _GIT_INFRA_RE.search(text):
        return "git_infra"
    return None


def failed_retry_decision(rec, config, now=None):
    """"retry", "needs_human" or "wait" for a failed/non-actionable record.
    A known failed fix may retry without recurrence; other failures must recur.
    Transient infra failures retry with backoff, never needs_human.
    The wait runs from the last run's timestamp."""
    # Retries switched off.
    cap = int(float(config.get("failed_retry_max", 2) or 0))
    hours = float(config.get("failed_retry_hours", 24) or 0)
    if cap <= 0:
        return "wait"
    # Known model/fix failures are retryable even when the report has not recurred.
    try:
        failed_at = datetime.fromisoformat(str(rec.get("timestamp")))
    except ValueError:
        return "wait"
    if rec.get("needs_human_at"):
        return "wait"
    try:
        recurred_at = datetime.fromisoformat(str(rec.get("last_recurrence_at")))
    except ValueError:
        recurred_at = None
    recurred = recurred_at is not None and recurred_at > failed_at
    infra_kind = _transient_infra_kind(rec)
    recoverable = rec.get("status") == "failed" and (
        rec.get("failure_kind") in (NONRECURRING_FIX_FAILURES | TRANSIENT_INFRA_FAILURES)
        or infra_kind is not None)
    if not recurred and not recoverable:
        return "wait"
    # Transient infra failures: retry with backoff, never needs_human.
    if infra_kind is not None:
        if int(rec.get("auto_retries") or 0) >= cap:
            # Apply backoff: hours * 3600 or minimum 3600s
            backoff = max(int(hours * 3600), 3600) if hours > 0 else 3600
            if ((now or datetime.now()) - failed_at).total_seconds() < backoff:
                return "wait"
            return "retry"
        # Under cap: retry immediately if past failed_retry_hours
        if ((now or datetime.now()) - failed_at).total_seconds() >= hours * 3600:
            return "retry"
        return "wait"
    # Budget spent: hand it to a person once.
    if int(rec.get("auto_retries") or 0) >= cap:
        return "wait" if rec.get("needs_human_at") else "needs_human"
    # At most one retry per failed_retry_hours.
    if ((now or datetime.now()) - failed_at).total_seconds() < hours * 3600:
        return "wait"
    return "retry"


def _hand_to_human(issue, rec):
    """Comment on a failed issue with a short summary of why, then label it ab-needs-human.
    True when both the comment and the label were posted.
    The comment goes first: if it fails, the label is never applied, so the next scan
    does not skip the issue and can retry the handoff."""
    runs = 1 + int(rec.get("auto_retries") or 0)
    why = main.redact_identity(str(rec.get("error") or rec.get("reason") or "unknown")[:600])
    try:
        main._ensure_label(issue.repository, NEEDS_HUMAN_LABEL)
        issue.create_comment(
            f"🧑‍⚖️ **AppBuilder — needs a human**\n\nAppBuilder could not fix this issue "
            f"in {runs} run(s) ({rec.get('failure_kind') or rec.get('status')}).\n\n"
            f"**Last result:** {why}\n\nAdd guidance here. Then remove the ab-needs-human label "
            f"and press Retry in AppBuilder, or close the issue if the error is expected.")
        issue.add_to_labels(NEEDS_HUMAN_LABEL)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Could not hand #{issue.number} to a human: {e}")
        return False


HELD_NO_MODEL_REASON = "no configured model meets this fix's requirements"


def requeue_stale_holds(processed, any_llm_online, config, limit=3):
    """Hand issues held with "no configured model meets" back to the bounded retry lane.

    Such a hold is written when every model was unusable (an outage, the pool starting) and
    nothing ever retried it. While an endpoint is online now, up to ``limit`` of them per
    scan (matched to the few pool workers) become ``failed`` with a later recurrence stamp, so
    failed_retry_decision re-runs them after failed_retry_hours, at most failed_retry_max
    times, and then labels them ab-needs-human. Returns the ids requeued."""
    if any_llm_online is not True or not config.get("held_requeue_enabled", True):
        return []
    if int(float(config.get("failed_retry_max", 2) or 0)) <= 0:
        return []  # retries off: a failed record would never be retried, so keep the hold visible
    done = []

    def requeue(current):
        """Convert up to ``limit`` eligible held records, keeping their other fields."""
        for issue_id, rec in current.items():
            if len(done) >= limit:
                break
            if rec.get("status") != "awaiting_human" or rec.get("reason") != HELD_NO_MODEL_REASON:
                continue
            if rec.get("needs_human_at"):
                continue  # already escalated to a human; keep that handoff
            try:
                held_at = datetime.fromisoformat(str(rec.get("timestamp")))
            except ValueError:
                continue
            rec.update({"status": "failed", "failure_kind": "held_no_model", "error": HELD_NO_MODEL_REASON,
                        "last_recurrence_at": (held_at + timedelta(seconds=1)).isoformat()})
            done.append(issue_id)
        return {i: dict(current[i]) for i in done}

    for issue_id, rec in update_processed(requeue).items():
        processed[issue_id] = rec
        logger.info(f"{issue_id}: held with no usable model and an LLM is online now; requeued for retry.")
    return done


def _clear_needs_human_label(gh, issue_id):
    """Remove the stale ab-needs-human label from a requeued issue ("owner/repo:N"), best effort,
    so a retry that succeeds does not leave the issue marked as needing a human."""
    try:
        repo_name, number = issue_id.rsplit(":", 1)
        gh.get_repo(repo_name).get_issue(int(number)).remove_from_labels(NEEDS_HUMAN_LABEL)
    except Exception as e:  # noqa: BLE001 - label may be absent or the issue gone
        logger.debug(f"{issue_id}: could not clear {NEEDS_HUMAN_LABEL}: {e}")


def close_ghost_issues(repo_obj, any_llm_online):
    """Close open log-detected issues that are ghosts (see log_scan.ghost_reason), with a
    comment saying why and the ab-closed label, and mark their record closed so no retry
    lane picks them up. A real recurrence reopens them through the usual recurrence path.
    Best effort: one bad issue must not stop the scan. Returns the issue numbers closed."""
    closed = []
    try:
        issues = repo_obj.get_issues(labels=["log-detected"], state="open")
    except Exception as e:  # noqa: BLE001 - the sweep is optional
        logger.warning(f"Ghost sweep skipped for {repo_obj.full_name}: {e}")
        return closed
    for issue in issues:
        try:
            if getattr(issue, "pull_request", None):
                continue  # the issues API also lists PRs
            why = main.ghost_reason(issue.body, any_llm_online)
            if not why:
                continue
            issue_id = f"{repo_obj.full_name}:{issue.number}"
            issue.create_comment("🤖 **AppBuilder Triage**\n\nClosing as a ghost alert: " + why
                                 + ". If it comes back as a real fault the recurrence check reopens it.")
            main._apply_closed_label(repo_obj, issue, issue_id)
            issue.edit(state="closed")
            stamp = datetime.now().isoformat()

            def close(current, issue_id=issue_id, why=why):
                """Record the close, keeping the issue's other fields."""
                current[issue_id] = {**(current.get(issue_id) or {}), "status": "closed",
                                     "timestamp": stamp, "reason": "Ghost alert: " + why}

            update_processed(close)
            closed.append(issue.number)
            logger.info(f"Closed ghost alert {issue_id}: {why}")
        except Exception as e:  # noqa: BLE001 - one bad issue must not stop the sweep
            logger.warning(f"Ghost check skipped #{getattr(issue, 'number', '?')}: {e}")
    return closed


def _update_record(issue_id, processed, **fields):
    """Set fields on an issue's record in both the saved and the cycle's store."""
    def patch(current):
        """A missing record is not an invitation to restore the cycle's old copy."""
        rec = current.get(issue_id)
        if rec is None or rec.get("status") not in FAILED_RETRY_STATUSES:
            return None
        rec.update(fields)
        return dict(rec)

    rec = update_processed(patch)
    if rec is None:
        processed.pop(issue_id, None)
    else:
        processed[issue_id] = rec
    return rec


def _retry_failed_issue(issue, issue_id, processed, config):
    """True when a failed/non-actionable issue is due a re-run this cycle (see
    failed_retry_decision). The retry is only counted when it is dispatched
    (_count_retry), so a gate that drops it this cycle costs nothing."""
    rec = load_processed().get(issue_id) or {}
    decision = failed_retry_decision(rec, config)
    if decision == "needs_human" and _hand_to_human(issue, rec):
        _update_record(issue_id, processed, needs_human_at=datetime.now().isoformat())
    return decision == "retry"


def _count_retry(issue_id, processed, config):
    """Charge one automatic retry to an issue that is being dispatched."""
    def charge(current):
        """Increment from fresh authority, and skip removed or completed records."""
        rec = current.get(issue_id)
        if not rec or rec.get("status") not in FAILED_RETRY_STATUSES:
            return None
        rec["auto_retries"] = int(rec.get("auto_retries") or 0) + 1
        rec["_auto_retry_in_flight"] = True
        return dict(rec)

    rec = update_processed(charge)
    if rec is None:
        processed.pop(issue_id, None)
        return False
    processed[issue_id] = rec
    n = rec["auto_retries"]
    logger.info(f"{issue_id}: automatic retry "
                f"{n}/{config.get('failed_retry_max', 2)} with the previous feedback.")
    return True


# Fleet PRs merge into dev and are promoted to main later, and GitHub only
# auto-closes an issue from a PR into the default branch, so a built feature's
# issue stayed open after it shipped (cs#257, lm#1898). Each repo of a
# multi-repo feature has its own issue and record, so each closes on its own.
SHIPPED_CHECK_PER_CYCLE = 20
_PR_URL_RE = re.compile(r"github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")


def _pr_on_deployed_branch(repo, pr, config):
    """True when merged PR *pr* has reached the repo's deployed branch."""
    if not pr.merged or not pr.merge_commit_sha:
        return False
    branch = config.get("post_deploy_branch") or repo.default_branch or "main"
    if pr.base.ref == branch:
        return True
    return repo.compare(branch, pr.merge_commit_sha).status in ("behind", "identical")


def close_shipped_features(gh_current, config, limit=SHIPPED_CHECK_PER_CYCLE, shared=None):
    """Close the issue of every built feature whose PR is on the deployed
    branch, with a comment linking the PR; the record becomes "resolved".
    Checks up to ``limit`` records per cycle, least recently checked first."""
    processed = load_processed()
    built = [k for k, v in processed.items()
             if v.get("status") == "feature_built" and _PR_URL_RE.search(str(v.get("pr_url") or ""))]
    built.sort(key=lambda k: processed[k].get("shipped_checked_at") or "")
    shipped, checked = {}, []
    for issue_id in built[:limit]:
        checked.append(issue_id)
        try:
            pr_repo_name, pr_num = _PR_URL_RE.search(processed[issue_id]["pr_url"]).groups()
            pr_repo = gh_current.get_repo(pr_repo_name)
            pr = pr_repo.get_pull(int(pr_num))
            if not _pr_on_deployed_branch(pr_repo, pr, config):
                continue
            repo_name, _, number = issue_id.rpartition(":")
            repo = pr_repo if repo_name == pr_repo_name else gh_current.get_repo(repo_name)
            issue = repo.get_issue(int(number))
            if issue.state != "closed":
                issue.create_comment(
                    f"✅ **AppBuilder** — shipped: {pr.html_url} is on "
                    f"`{config.get('post_deploy_branch') or repo.default_branch}`. Closing.")
                main._apply_closed_label(repo, issue, issue_id)
                issue.edit(state="closed")
            shipped[issue_id] = pr.html_url
        except Exception as e:  # noqa: BLE001 - one bad record must not stop the sweep
            logger.debug(f"Shipped-feature check skipped {issue_id}: {e}")

    now = datetime.now().isoformat()

    def apply_shipped(current):
        """Do not resolve a deleted/replaced record or a different newly built PR."""
        changed, applied = [], {}
        for issue_id in checked:
            rec = current.get(issue_id)
            if (not rec or rec.get("status") != "feature_built"
                    or rec.get("pr_url") != processed[issue_id].get("pr_url")):
                continue
            rec["shipped_checked_at"] = now
            if issue_id in shipped:
                rec.update(status="resolved", resolution="feature_shipped", closed_at=now)
                changed.append(issue_id)
            applied[issue_id] = dict(rec)
        return changed, applied

    changed, applied = update_processed(apply_shipped)
    if shared is not None:
        shared.update(applied)
    if changed:
        logger.info(f"Closed {len(changed)} shipped feature issue(s): {', '.join(changed)}")
    return sorted(changed)


# Record statuses of a published AI Fix whose PR merge closes (or resolves) the issue.
# "pending_verification" is gone: the LLM review panel verifies inline now, so a
# published fix is "pr_opened" (PR, not yet merged) or "fixed" (direct commit).
_AI_FIX_PR_STATUSES = ("pr_opened", "fixed", "resolved")
# Of those, the states that still wait on the PR: one closed unmerged goes back to retry.
_AI_FIX_PR_AWAITING = ("pr_opened",)
# Fields that identify a record's decision. The sweep reads the record, then talks to
# GitHub; it changes the record only if none of these moved meanwhile (a new
# publication, an operator's decision or the state sync), so a newer decision wins.
_FIX_RECORD_IDENTITY = ("status", "status_before_close", "pr_url", "commit", "timestamp",
                        "issue_closed_at", "needs_human_at")


def _fix_record_identity(rec):
    """The decision-identifying fields of a processed record, for a compare-and-set."""
    return tuple((rec or {}).get(k) for k in _FIX_RECORD_IDENTITY)


def close_merged_ai_fixes(gh_current, config, limit=SHIPPED_CHECK_PER_CYCLE, shared=None):
    """Close open GitHub issues for merged AI Fix PRs and reconcile resolved zombies.

    Finds two candidate sets without issue_closed_at:
      (a) Records with status in (pr_opened, fixed, resolved)
          and pr_url matching _PR_URL_RE, where PR is merged to dev or deployed branch.
          Also records whose status is "closed" by the GitHub state sync while the
          fix PR was still open (status_before_close is one of those statuses).
      (b) Records with status == "resolved" and no pr_url (already_fixed/zombie records).

    For (a): fetch PR, check if merged to dev/deployed branch, fetch issue, close if open.
    An issue that is already closed is never reopened or edited: its record is only
    reconciled to "resolved", because the merged PR is what fixed it.
    A PR closed WITHOUT merging, on a record still waiting for it with its issue
    open, sends the record back to the failed-retry lane ("pr_closed_unmerged"):
    the scanner would otherwise skip the issue forever (pr_opened with a
    commit), and failed_retry_decision bounds the retries and hands it to a human.
    For (b): fetch issue, close if open with comment.

    Every record change is a compare-and-set: it applies only while the record's
    decision fields (_FIX_RECORD_IDENTITY) still equal the ones this sweep read,
    so a new publication, an operator's decision or the state sync made meanwhile
    is never overwritten; the next sweep looks again.
    Atomically persist fix_close_checked_at (and issue_closed_at/status for closed).
    Returns sorted list of closed issue_ids.
    """
    processed = load_processed()
    candidates = []
    now = datetime.now().isoformat()

    # (a) PR-based candidates and (b) resolved records without pr_url (excluding already closed)
    for issue_id, rec in processed.items():
        if rec.get("issue_closed_at"):
            continue
        status = rec.get("status")
        pr_url = rec.get("pr_url")
        # A record the state sync closed before its PR merged still awaits that PR.
        pr_status = rec.get("status_before_close") if status == "closed" else status
        if (pr_status in _AI_FIX_PR_STATUSES
                and pr_url and _PR_URL_RE.search(str(pr_url))):
            candidates.append((issue_id, dict(rec), "pr_based"))
        elif status == "resolved" and not pr_url:
            candidates.append((issue_id, dict(rec), "zombie"))

    # Sort PR-based candidates ahead of zombies, then by oldest unset
    # fix_close_checked_at within each group. A pr_based record is waiting on its
    # merged PR to close its issue; a zombie is already resolved with no PR. When
    # the candidate count exceeds the per-cycle limit, stamping the checked records
    # (fix_close_checked_at) re-sorts them to the back, so a flat age sort can
    # starve a pr_based record forever behind older zombies/zombies it already
    # checked (netbox:350/354, ab:1016 sat at idx 53-56 of 57 while their PRs sat
    # merged and unclosed). Prioritising pr_based guarantees a merged-PR close is
    # never starved; zombies are revisited once the pr_based group drains.
    candidates.sort(key=lambda x: (0 if x[2] == "pr_based" else 1,
                                   x[1].get("fix_close_checked_at") or ""))

    closed_issues = []
    reconciled = []
    unmerged = {}  # issue_id -> the closed PR's url
    checked_ids = []
    seen = {}  # issue_id -> the record identity this sweep acted on

    def unchanged(issue_id):
        """True while the stored record still has the identity this sweep read."""
        return _fix_record_identity(load_processed().get(issue_id)) == seen[issue_id]

    for issue_id, rec, kind in candidates[:limit]:
        checked_ids.append(issue_id)
        seen[issue_id] = _fix_record_identity(rec)
        try:
            if kind == "pr_based":
                # Fetch PR from pr_url
                match = _PR_URL_RE.search(str(rec.get("pr_url", "")))
                if not match:
                    continue
                pr_repo_name, pr_num = match.groups()
                pr_repo = gh_current.get_repo(pr_repo_name)
                pr = pr_repo.get_pull(int(pr_num))

                # Not merged: a PR closed unmerged frees an issue still waiting on it.
                if not pr.merged:
                    # Effective status of this record (not the candidate-time pr_status): a
                    # state-synced closed record still awaits its PR when status_before_close says so.
                    rec_status = rec.get("status_before_close") if rec.get("status") == "closed" else rec.get("status")
                    if ((getattr(pr, "state", "") or "").lower() == "closed"
                            and rec_status in _AI_FIX_PR_AWAITING):
                        repo_name, _, number = issue_id.rpartition(":")
                        repo = pr_repo if repo_name == pr_repo_name else gh_current.get_repo(repo_name)
                        if repo.get_issue(int(number)).state == "open":
                            unmerged[issue_id] = getattr(pr, "html_url", None) or rec.get("pr_url")
                    continue

                # Determine if PR is on dev or deployed branch
                branch_config = config.get("close_ai_fix_on_dev_merge", True)
                pr_on_deployed = _pr_on_deployed_branch(pr_repo, pr, config)

                if not (branch_config and pr.base.ref == "dev") and not pr_on_deployed:
                    continue

                # Fetch the issue and close if open
                repo_name, _, number = issue_id.rpartition(":")
                repo = pr_repo if repo_name == pr_repo_name else gh_current.get_repo(repo_name)
                issue = repo.get_issue(int(number))

                if issue.state != "closed":
                    # A record changed since it was read (a newer decision): leave it.
                    if not unchanged(issue_id):
                        continue
                    # Post concise comment
                    issue.create_comment(
                        f"✅ **AppBuilder** — merged: {pr.html_url} to `{pr.base.ref}`. "
                        f"Closing issue.")
                    main._apply_closed_label(repo, issue, issue_id)
                    issue.edit(state="closed")
                    # The fix landed only now: tell an LM bug report it is fixed (best effort).
                    from fix_engine import _notify_bug_fixed
                    _notify_bug_fixed(issue)
                    closed_issues.append(issue_id)
                    # Update record
                    rec["issue_closed_at"] = now
                    rec["status"] = "resolved"
                else:
                    # Already closed (before the merge, or by a person): record the
                    # merge without reopening, commenting on or relabelling it.
                    reconciled.append(issue_id)
            elif kind == "zombie":
                # Fetch issue and close if open
                repo_name, _, number = issue_id.rpartition(":")
                repo = gh_current.get_repo(repo_name)
                issue = repo.get_issue(int(number))

                if issue.state != "closed":
                    # A record changed since it was read (a newer decision): leave it.
                    if not unchanged(issue_id):
                        continue
                    # Post concise comment
                    issue.create_comment(
                        f"✅ **AppBuilder** — resolved: {rec.get('resolution') or 'resolved'}. "
                        f"Closing issue.")
                    main._apply_closed_label(repo, issue, issue_id)
                    issue.edit(state="closed")
                    closed_issues.append(issue_id)
                    # Update record
                    rec["issue_closed_at"] = now
                    rec["status"] = "resolved"
        except Exception as e:  # noqa: BLE001 - one bad record must not stop the sweep
            logger.debug(f"AI Fix close skipped {issue_id}: {e}")

    if not checked_ids:
        return []

    # Atomically persist changes
    def apply_closed(current):
        """Record check timestamps, then apply each outcome only to the record it was read from."""
        changed, requeued, applied = [], [], {}
        for issue_id in checked_ids:
            rec = current.get(issue_id)
            if not rec:
                continue
            rec["fix_close_checked_at"] = now
            # Compare-and-set: a decision made since the read is never overwritten.
            if _fix_record_identity(rec) != seen[issue_id]:
                if issue_id in closed_issues or issue_id in reconciled or issue_id in unmerged:
                    logger.info(f"AI Fix sweep: {issue_id} changed while it was checked; "
                                f"keeping the newer state")
            elif issue_id in closed_issues or issue_id in reconciled:
                rec["issue_closed_at"] = now
                rec["status"] = "resolved"
                changed.append(issue_id)
            elif issue_id in unmerged:
                rec.update({"status": "failed", "failure_kind": "pr_closed_unmerged",
                            "error": f"fix PR {unmerged[issue_id]} was closed without merging",
                            "timestamp": now, "pr_closed_unmerged_at": now})
                # The PR died unmerged: its deferred review follow-ups are
                # skipped (a retry re-reviews and defers fresh ones).
                rec["review_followups_pending"] = []
                requeued.append(issue_id)
            applied[issue_id] = dict(rec)
        return changed, requeued, applied

    changed, requeued, applied = update_processed(apply_closed)
    if shared is not None:
        shared.update(applied)
    if changed:
        logger.info(f"Closed or reconciled {len(changed)} AI Fix issue(s): {', '.join(changed)}")
    # Say so on each requeued issue (best effort; the record already holds the state).
    for issue_id in requeued:
        logger.info(f"AI Fix PR for {issue_id} closed without merging; back in the retry lane")
        try:
            repo_name, _, number = issue_id.rpartition(":")
            gh_current.get_repo(repo_name).get_issue(int(number)).create_comment(
                f"↩️ **AppBuilder** — the fix PR {unmerged[issue_id]} was closed without "
                f"merging. This issue goes back to the automatic retry lane "
                f"(up to `failed_retry_max` retries, at most one per `failed_retry_hours`); "
                f"label it `ab-dismissed` or close it to stop.")
        except Exception as e:  # noqa: BLE001 - the comment is informational
            logger.debug(f"AI Fix requeue comment skipped for {issue_id}: {e}")
    # The parent fix PR just merged: file the review follow-ups that were
    # deferred while it awaited merge (best effort — a filing failure never
    # undoes the close, and the next sweep would find nothing pending only if
    # the flush cleared the list; it clears it on success).
    landed = [i for i in closed_issues + reconciled
              if (processed.get(i) or {}).get("review_followups_pending")]
    if landed:
        from fix_engine import _flush_pending_review_followups
        for issue_id in landed:
            try:
                _flush_pending_review_followups(gh_current, issue_id)
            except Exception as e:  # noqa: BLE001 - one bad record must not stop the sweep
                logger.debug(f"Deferred follow-up filing skipped for {issue_id}: {e}")
    return sorted(closed_issues)


# --- Stale-issue reaper ------------------------------------------------------
# The monitor that watches the backlog (scripts/ab_pipeline_monitor.py) only
# resets its stagnant counter when the OPEN-issue count drops or a PR merges.
# Two classes of issue therefore never close through ANY existing sweep, so the
# count the monitor tracks stops dropping and it fires "BACKLOG_NOT_CLOSING"
# forever even while AppBuilder is otherwise healthy and approving panels:
#   * an issue AppBuilder could not fix and handed to a human (needs_human_at
#     set, status failed/non-actionable/awaiting_human) that nobody acted on and
#     which has stopped recurring;
#   * an issue whose fix PR was CLOSED UNMERGED (superseded/duplicate/CI-gated)
#     and whose record still points at that dead PR with no live fix in flight.
# Both are stale, and a real recurrence re-opens the issue through the normal
# recurrence path (main.py: "Searching recently-closed issues lets us REOPEN the
# original instead"), so dismissing a stale one is reversible. This sweep closes
# exactly that idle, unactionable, no-open-PR tail — a comment, the ab-closed
# label and a "resolved/stale_reap" record — so the count actually drains. It is
# gated (stale_issue_reap_enabled), age-gated (stale_issue_reap_hours, 30d
# default), capped (STALE_REAP_PER_CYCLE), best-effort, and it never touches an
# issue that still has an open PR or a fresh recurrence.
STALE_REAP_PER_CYCLE = 10
_STALE_REAP_HOURS = 720          # 30 days default grace window


def _stale_record_age(rec, now):
    """Idle seconds since a record's most recent activity (escalation,
    recurrence or run), or None when it has no usable timestamp. The reap gate
    is the window since the LATEST of these, so a fresh recurrence or a recent
    escalation never ages out. Timezone-aware stamps are normalised to naive so
    the subtraction can never raise."""
    latest = None
    for key in ("needs_human_at", "last_recurrence_at", "timestamp"):
        raw = rec.get(key)
        if raw in (None, ""):
            continue
        try:
            at = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            continue
        if at.tzinfo is not None:
            at = at.replace(tzinfo=None)
        if latest is None or at > latest:
            latest = at
    if latest is None:
        return None
    now_naive = now.replace(tzinfo=None) if now.tzinfo is not None else now
    return (now_naive - latest).total_seconds()


def _pr_from_record(repo, rec, gh_current):
    """Best-effort fetch of the PR a record's pr_url points at, or None."""
    m = _PR_URL_RE.search(str(rec.get("pr_url") or ""))
    if not m:
        return None
    pr_repo_name, pr_num = m.groups()
    pr_repo = repo if pr_repo_name == repo.full_name else gh_current.get_repo(pr_repo_name)
    return pr_repo.get_pull(int(pr_num))


def _stale_reap_comment(rec, kind, grace_hours):
    """The closing comment: says why and that a recurrence re-opens the issue."""
    days = int(grace_hours // 24)
    if kind == "stale_pr":
        pr_url = rec.get("pr_url") or "(no PR url recorded)"
        return ("🤖 **AppBuilder — stale reap**\n\n"
                f"The fix PR {pr_url} was closed without merging and this issue has had no "
                f"live fix in flight for {days}+ day(s), so it is closed as stale. If the "
                f"fault recurs it re-opens through the normal recurrence check.")
    return ("🤖 **AppBuilder — stale reap**\n\n"
            f"This issue needed a human and has had no further recurrence for {days}+ day(s) "
            f"with no one acting, so it is closed as stale. It re-opens automatically if the "
            f"error recurs.")


def reap_stale_issues(gh_current, config, limit=STALE_REAP_PER_CYCLE, shared=None, now=None):
    """Close the idle, unactionable, no-open-PR tail that no other sweep drains.

    Two candidate classes:
      (a) Records AppBuilder handed to a human and left — status
          failed/non-actionable/awaiting_human with needs_human_at set — whose
          most-recent activity is older than the grace window, so nobody acted
          and the issue stopped recurring.
      (b) Records still pointing at a fix PR that was CLOSED UNMERGED (a
          superseded/duplicate/CI-gated PR) with no live PR in flight.
    Both are stale: a real recurrence re-opens the issue through the normal
    recurrence path, so dismissing a stale one is reversible. Each close posts a
    comment, applies the ab-closed label and marks the record resolved with
    resolution "stale_reap". Gated by stale_issue_reap_enabled, age-gated by
    stale_issue_reap_hours, bounded by ``limit`` per cycle, best-effort (one bad
    record must not stop the sweep), and it never touches an issue that still has
    an open PR or a fresh recurrence. Returns the sorted issue ids it closed."""
    if not config.get("stale_issue_reap_enabled", True):
        return []
    grace_hours = float(config.get("stale_issue_reap_hours", _STALE_REAP_HOURS) or 0)
    if grace_hours <= 0:
        return []
    grace = grace_hours * 3600.0
    now_dt = now or datetime.now()

    processed = load_processed()
    candidates = []
    for issue_id, rec in processed.items():
        if rec.get("issue_closed_at"):
            continue
        status = rec.get("status")
        if status in ("failed", "non-actionable", "awaiting_human"):
            # Only what AppBuilder already handed to a human (escalated, retry
            # budget spent). A still-retrying failure or a freshly held issue is
            # left for its own retry/requeue lane.
            if not rec.get("needs_human_at"):
                continue
            candidates.append((issue_id, rec, "needs_human"))
        elif status in ("pr_opened", "pending_verification"):
            if not rec.get("pr_url"):
                continue
            candidates.append((issue_id, rec, "stale_pr"))

    # Longest-idle first, so the most-abandoned issues drain first when the
    # per-cycle cap truncates. Negated age sorts oldest-first; records with no
    # usable timestamp sort last (inf) so the cap's slots go to records that
    # can actually age out (those fail the grace check anyway).
    def _idle(rec):
        age = _stale_record_age(rec, now_dt)
        return -age if age is not None else float("inf")
    candidates.sort(key=lambda c: _idle(c[1]))

    closed_issues = []
    checked_ids = []
    for issue_id, rec, kind in candidates[:limit]:
        checked_ids.append(issue_id)
        # Idle past the grace window, measured from the record's most recent
        # activity — a fresh recurrence or a recent escalation never ages out.
        age = _stale_record_age(rec, now_dt)
        if age is None or age < grace:
            continue
        try:
            repo_name, _, number = issue_id.rpartition(":")
            repo = gh_current.get_repo(repo_name)
            issue = repo.get_issue(int(number))
            # A live PR means a fix is in flight: leave it for real. The GitHub
            # REST API has no "pull requests for this issue" endpoint (linked
            # PRs are GraphQL-only) and PyGithub's Issue has no get_pulls();
            # an earlier draft of this sweep called issue.get_pulls(), whose
            # AttributeError was swallowed by the fail-closed guard and made
            # the entire sweep a silent no-op. Instead check the PR the record
            # itself names: open or merged -> a live/landed fix owns this
            # issue, skip; no readable PR -> we cannot prove the absence of a
            # live fix, so fail closed and skip. Only a CLOSED-UNMERGED PR is
            # "stuck" (a merged PR is owned by close_merged_ai_fixes).
            pr = _pr_from_record(repo, rec, gh_current)
            if pr is None or pr.state == "open" or pr.merged:
                continue
            if issue.state != "open":
                continue
            main._apply_closed_label(repo, issue, issue_id)
            issue.create_comment(_stale_reap_comment(rec, kind, grace_hours))
            issue.edit(state="closed")
            closed_issues.append(issue_id)
        except Exception as e:  # noqa: BLE001 - one bad record must not stop the sweep
            logger.debug(f"Stale-issue reap skipped {issue_id}: {e}")

    if not checked_ids:
        return []

    now_iso = now_dt.isoformat()

    def apply_closed(current):
        """Record the check/reap stamps and mark reaped issues resolved."""
        changed, applied = [], {}
        for issue_id in checked_ids:
            rec = current.get(issue_id)
            if not rec:
                continue
            rec["stale_reap_checked_at"] = now_iso
            if issue_id in closed_issues:
                rec.update(status="resolved", resolution="stale_reap",
                           issue_closed_at=now_iso, stale_reaped_at=now_iso)
                changed.append(issue_id)
            applied[issue_id] = dict(rec)
        return changed, applied

    changed, applied = update_processed(apply_closed)
    if shared is not None:
        shared.update(applied)
    if changed:
        logger.info(f"Reaped {len(changed)} stale issue(s): {', '.join(changed)}")
    return sorted(closed_issues)


def _can_attempt_local_issue(config):
    """Local hub tasks are independent of the cloud-provider cooldown gate."""
    from llm_client import DEFAULT_LM_TASKS
    mapping = config.get("lm_llm_tasks")
    if not isinstance(mapping, dict):
        mapping = DEFAULT_LM_TASKS
    return any(mapping.get(key) for key in ("triage", "identify_files", "fix"))


def _fifo_apply(config, critical_to_fix, bug_to_fix, to_fix):
    """Order each fix tier oldest-first (FIFO) when the knob is on (default).

    GitHub returns issues newest-first, so without this the per-cycle cap
    (MAX_ISSUES_PER_CYCLE) always picks the NEWEST issues and the oldest stuck
    records — an awaiting_local wait from a hub outage, a bounded failed retry —
    never get a slot; 151 records sat for 13+ days while newer issues cycled
    ahead of them. Sorting each tier by issue number (a stable proxy for
    creation time) makes the longest-waiting work dispatch first. Critical stays
    outside the cap; bugs still take cap slots ahead of normal. The lists are
    sorted in place; a no-op when the knob is off.
    """
    if not config.get("fix_fifo_oldest_first", True):
        return
    for tier in (critical_to_fix, bug_to_fix, to_fix):
        tier.sort(key=lambda t: t[1])


def scan_repo_issues(gh_current, config, processed):
    """Phase: Scan monitored repos for issues and attempt fixes concurrently."""
    global state
    # Junk-artifact close for the on-sight sweep below. Lazy: fix_engine is
    # loaded through main, so a module-level import here would be circular
    # (same pattern as _notify_bug_fixed / _flush_pending_review_followups).
    from fix_engine import _is_junk_review_followup, _close_junk_review_followup
    # Our bot account, the repos to scan and the fix concurrency limit.
    bot_user = gh_current.get_user().login

    monitored_repos = main.get_monitored_repos(config)
    max_workers = int(config.get("MAX_CONCURRENT_FIXES", 5))
    # Issues held for want of a model during an outage go back to the retry lane, a few per scan.
    try:
        for issue_id in requeue_stale_holds(processed, state.get("any_llm_online"), config):
            _clear_needs_human_label(gh_current, issue_id)
    except Exception as e:  # noqa: BLE001 - the requeue is optional
        logger.warning(f"Held-issue requeue skipped: {e}")

    # Scan each monitored repo in turn.
    try:
        for repo_name in monitored_repos:
            update_task_state(task_id="RepoScan", task_name=f"Checking {repo_name}", action="start")
            logger.info(f"Scanning repository: {repo_name}")
            try:
                # Fetch the open issues with the monitored labels ("NONE" skips, "ANY" means all).
                repo_obj = gh_current.get_repo(repo_name)
                is_owner = repo_obj.owner.login == bot_user
                labels = config.get("monitored_labels", ["automated-fix"])
                if "NONE" in labels:
                    continue
                # Performance findings filed as ops-alert belong to the fixer.
                try:
                    main.reclassify_ops_alerts(repo_obj, config.get("slow_findings_to_ops", True),
                                         config.get("ops_alerts_auto_dismiss", True))
                except Exception as e:  # noqa: BLE001 - relabelling must not stop the scan
                    logger.warning(f"ops-alert reclassification skipped for {repo_name}: {e}")
                # Ghost alerts (AB's own refused edits, an LLM outage that is over) are closed.
                if config.get("ghost_close_enabled", True):
                    close_ghost_issues(repo_obj, state.get("any_llm_online"))
                if "ANY" in labels:
                    issues = repo_obj.get_issues(state="open")
                else:
                    issues = repo_obj.get_issues(labels=labels, state="open")

                # Is the scheduler window open, and which label marks critical issues?
                sched = _schedule_check(config)
                critical_label = (config.get("SCHEDULER_CRITICAL_LABEL") or "").strip()

                # Sort the issues into critical, bug and normal lists.
                to_fix = []           # log-detected / generic automated-fix issues
                critical_to_fix = []  # SCHEDULER_CRITICAL_LABEL — always run, first, uncapped
                bug_to_fix = []       # bug-label (human-filed Bug) — run before log-detected
                retrying = set()      # failed issues due an automatic retry
                                      # and bypass the scheduler window (processed now, not at
                                      # the next allowed slot). Subject to the per-cycle cap,
                                      # but takes cap slots ahead of log-detected.
                bug_label = (config.get("SCHEDULER_BUG_LABEL") or "bug").strip()
                # Triage each open issue; one bad issue must not stop the rest.
                for issue in issues:
                    try:
                        # Skip closed issues and pull requests.
                        if issue.state != 'open' or issue.pull_request:
                            continue

                        # Skip issues carrying the 'ab-dismissed' label — they were
                        # intentionally marked as not real. Remove the label to resume processing.
                        if any(lbl.name == "ab-dismissed" for lbl in issue.labels):
                            logger.debug(f"Skipping {repo_name}#{issue.number} — 'ab-dismissed' label present.")
                            continue
                        # Operational faults (log_scan.OPS_ALERT_LABEL) need a person or a
                        # device fixed, not a code edit; the fixer only failed on them.
                        if any(lbl.name == "ops-alert" for lbl in issue.labels):
                            continue
                        if any(lbl.name == NEEDS_HUMAN_LABEL for lbl in issue.labels):
                            continue

                        # Skip LM-filed feature requests — feature_drive.py owns these via its
                        # own single-label query (see that module's docstring for why it can't
                        # just be added to monitored_labels). Both pipelines key `processed` by
                        # the same "repo:number" id, so without this guard a feature request
                        # that also happens to carry a monitored label (e.g. an operator using
                        # monitored_labels=["ANY"]) could be picked up by BOTH triage loops.
                        if "<!-- report-type: feature -->" in (issue.body or ""):
                            continue

                        # Skip finished or human-held work (awaiting_review may resume).
                        issue_id = f"{repo_name}:{issue.number}"
                        # A junk review-followup artifact (GitHub #1084 family, #1113)
                        # can never be fixed, and the bounded retry lane below waits on
                        # it forever: an artifact the filer no longer files never
                        # restamps a recurrence, so the junk check inside
                        # process_single_issue never runs for it again. Close it on
                        # sight — whatever its record says — with the same canonical
                        # close the dispatch path uses; a refused close retries next
                        # cycle. The check precedes the record gate on purpose.
                        if _is_junk_review_followup(issue):
                            junk_why = _close_junk_review_followup(repo_obj, issue, issue_id)[1]
                            logger.info(f"{issue_id}: junk review-followup sweep — {junk_why}")
                            continue
                        if issue_id in processed:
                            status = processed[issue_id].get("status")
                            if status in FAILED_RETRY_STATUSES:
                                if not _retry_failed_issue(issue, issue_id, processed, config):
                                    continue
                                retrying.add(issue_id)
                            elif status in ["fixed", "awaiting_prod_verification", "awaiting_human"]:
                                continue
                            elif status == "processing":
                                # Already claimed by a live worker this cycle (or an
                                # interrupted run awaiting reconciliation); re-collecting
                                # it only burns a claim slot. The _processing_unfinished
                                # reconciliation in process_single_issue owns it.
                                continue
                            elif status == "pr_opened" and processed[issue_id].get("commit"):
                                continue
                            else:
                                # Hold a record whose fix PR is still awaiting reconciliation.
                                # close_merged_ai_fixes runs at the end of this scan and handles
                                # open, merged and closed-unmerged PRs; dispatching first would
                                # duplicate the fix or bypass the bounded retry. A state-sync
                                # closed record counts by its status_before_close.
                                _rec = processed[issue_id]
                                _eff = _rec.get("status_before_close") if status == "closed" else status
                                if (_eff in _AI_FIX_PR_AWAITING and not _rec.get("issue_closed_at")
                                        and _PR_URL_RE.search(str(_rec.get("pr_url") or ""))):
                                    continue
                            if status == "awaiting_local":
                                pass
                            # For awaiting_review, we let it proceed to check the 1-hour timer in process_single_issue

                        # Case-INSENSITIVE label match: AppBuilder files with "Bug",
                        # but GitHub applies the repo's EXISTING lowercase "bug"
                        # label, so an exact match misses it and a real LM bug report
                        # drops into the log-detected tier — which fix_logdetected_
                        # enabled can gate OFF. Match lower-cased so LM bug reports
                        # always land in bug_to_fix (bypass scheduler + that gate).
                        issue_label_names = {lbl.name for lbl in issue.labels}
                        _labels_lc = {n.lower() for n in issue_label_names}
                        if critical_label and critical_label.lower() in _labels_lc:
                            critical_to_fix.append((repo_name, issue.number))
                        elif bug_label and bug_label.lower() in _labels_lc:
                            bug_to_fix.append((repo_name, issue.number))
                        elif config.get("fix_logdetected_enabled", False):
                            # Log-detected / automated-fix issues are auto-FIXED only
                            # when enabled (Settings, default OFF) — so the fixer
                            # stops churning on log-scraped issues. Critical + Bug
                            # (incl. LM bug reports) always fix.
                            to_fix.append((repo_name, issue.number))
                    # Log triage errors and carry on.
                    except Exception as e:
                        logger.exception(f"Failed to triage issue {issue_id}: {e}")

                # Normal (log-detected) issues respect the scheduler; critical AND
                # bug-label issues always run — bugs bypass the window so a human-filed
                # bug is processed immediately, not at the next allowed slot.
                if not sched["allowed"] and to_fix:
                    logger.info(
                        f"Scheduler: deferring {len(to_fix)} issue(s) in {repo_name} — {sched['reason']}"
                    )
                    to_fix = []
                if critical_to_fix:
                    logger.info(
                        f"Critical-label override: processing {len(critical_to_fix)} critical issue(s) "
                        f"in {repo_name} regardless of schedule."
                    )
                if bug_to_fix and not sched["allowed"]:
                    logger.info(
                        f"Bug-label override: processing {len(bug_to_fix)} bug(s) in {repo_name} "
                        f"regardless of schedule (bugs bypass the scheduler)."
                    )
                # FIFO within each tier: GitHub returns issues newest-first, so
                # without this the per-cycle cap always picks the NEWEST issues and
                # the oldest stuck records (awaiting_local from a hub outage, a
                # failed retry) never get a slot — 151 records sat for 13+ days
                # while newer issues cycled ahead of them.
                _fifo_apply(config, critical_to_fix, bug_to_fix, to_fix)

                # Critical first, then bugs, then normal issues.
                all_to_fix = critical_to_fix + bug_to_fix + to_fix

                # Fix them if any LLM provider is free.
                if all_to_fix:
                    available, soonest_s = _any_provider_available(config)
                    if not available and _can_attempt_local_issue(config):
                        available = True
                    if not available:
                        eta_min = round(soonest_s / 60, 1)
                        logger.warning(
                            f"All LLM providers are in cooldown — skipping {len(all_to_fix)} issue(s) "
                            f"in {repo_name}. Soonest provider available in ~{eta_min} min. "
                            f"Will retry on next scan cycle."
                        )
                    else:
                        # Apply the per-cycle cap, logging how many were deferred.
                        max_per_cycle = int(config.get("MAX_ISSUES_PER_CYCLE") or 15)
                        # Bugs take the per-cycle cap ahead of log-detected (bugs first when
                        # capacity is limited). Critical is outside the cap entirely.
                        capped_bugs = bug_to_fix[:max_per_cycle]
                        remaining = max(0, max_per_cycle - len(capped_bugs))
                        capped_normal = to_fix[:remaining]
                        deferred = (len(bug_to_fix) - len(capped_bugs)) + (len(to_fix) - len(capped_normal))
                        if deferred > 0:
                            logger.info(
                                f"Found {len(all_to_fix)} issues in {repo_name} — processing "
                                f"{len(critical_to_fix)} critical + {len(capped_bugs)} bug + "
                                f"{len(capped_normal)} normal this cycle, {deferred} deferred."
                            )
                        else:
                            logger.info(f"Found {len(all_to_fix)} issues to process in {repo_name} (max workers={max_workers}).")
                        # Fix the batch in parallel and wait for all of them.
                        batch = critical_to_fix + capped_bugs + capped_normal
                        batch = [(r, n) for r, n in batch
                                 if f"{r}:{n}" not in retrying
                                 or _count_retry(f"{r}:{n}", processed, config)]
                        with ThreadPoolExecutor(max_workers=max_workers) as executor:
                            futures = [
                                executor.submit(
                                    main.process_single_issue, r, n,
                                    preserve_cloud_attempts=(f"{r}:{n}" not in retrying),
                                )
                                for r, n in batch
                            ]
                            for future in futures:
                                future.result()

            # 404: the repo is missing or we lack access; other errors are just logged.
            except GithubException as ge:
                if ge.status == 404:
                    logger.error(
                        f"Monitored repository '{repo_name}' not found or inaccessible (404). "
                        f"Remove it from monitored_repos or verify GITHUB_TOKEN access. Skipping."
                    )
                else:
                    logger.exception(f"GitHub API error while processing {repo_name}: {ge}")
            except Exception as e:
                logger.exception(f"Unexpected error while processing {repo_name}: {e}")
        try:
            sync_github_issue_state(gh_current, shared=processed)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"GitHub state sync failed: {e}")
        try:
            close_shipped_features(gh_current, config, shared=processed)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Shipped-feature sweep failed: {e}")
        try:
            close_merged_ai_fixes(gh_current, config, shared=processed)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"AI Fix close sweep failed: {e}")
        try:
            reap_stale_issues(gh_current, config, shared=processed)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Stale-issue reap sweep failed: {e}")
    except Exception as e:
        logger.exception(f"scan_repo_issues failed: {e}")
    # Always mark the scan task as finished.
    finally:
        update_task_state(task_id="RepoScan", action="end")

def resolve_self_diagnosis_repo(config):
    """Resolves the target repository for self-diagnosis issues.

    Priority:
      1. Explicit 'self_diagnosis_repo' config key (preferred, user-configurable).
      2. Git remote origin URL of the running AppBuilder checkout (best-effort).

    Returns the normalized 'owner/repo' string, or None if no valid target could
    be determined. Callers MUST handle a None return by skipping self-diagnosis
    instead of attempting to create issues against a hardcoded fallback that may
    not exist (which previously caused 404 errors every scan cycle).
    """
    # Use the configured repo name first.
    self_repo_name = (config.get("self_diagnosis_repo") or "").strip()

    # Else read it from this checkout's origin remote.
    if not self_repo_name:
        try:
            repo = git.Repo(os.getcwd())
            remote_url = repo.remotes.origin.url
            import re
            match = re.search(r'github\.com[:/]([^/]+/[^./]+)', remote_url)
            if match:
                self_repo_name = match.group(1).replace('.git', '')
        except Exception as e:
            logger.debug(f"Could not determine self-repo name from git remote: {e}")

    # No repo found.
    if not self_repo_name:
        return None

    # Return it in owner/repo form.
    return main.clean_repo_name(self_repo_name)

def _file_inode(path):
    """Returns the inode of a file, or None if it cannot be stat'd."""
    # Stat the file.
    try:
        return os.stat(path).st_ino
    except Exception:
        return None

def load_self_scan_offset():
    """Returns (offset, inode) of the last self-scan read position, or (None, None)."""
    # Read the saved offset and inode; missing or bad file means none.
    try:
        with open(SELF_SCAN_OFFSET_FILE, "r") as f:
            data = json.load(f)
        return data.get("offset"), data.get("inode")
    except Exception:
        return None, None

def save_self_scan_offset(offset, inode):
    """Persists the last-read byte offset and inode for incremental self-scans."""
    # Save atomically; failures only matter for the next scan.
    try:
        _atomic_write_json(SELF_SCAN_OFFSET_FILE, {"offset": offset, "inode": inode}, indent=None)
    except Exception as e:
        logger.debug(f"Could not save self-scan offset: {e}")











def scan_self_logs(gh_current, config):
    """Scans AppBuilder's own logs and creates GitHub issues for internal errors.

    The target repository for self-diagnosis issues is resolved via
    resolve_self_diagnosis_repo(), which honors the 'self_diagnosis_repo' config
    key. If no valid repository can be determined, or if the resolved repository
    is not accessible (e.g., 404), self-diagnosis is skipped gracefully rather
    than crashing or spamming the logs with 404 errors every cycle.
    """
    global state
    # Mark the self-scan task as started.
    update_task_state(task_id="SelfScan", task_name="Scanning Self Logs", action="start")
    logger.info("Scanning internal AppBuilder logs for errors...")

    # Resolve and validate the target repository for self-diagnosis issues.
    self_repo_name = resolve_self_diagnosis_repo(config)

    # No repo configured: warn and stop.
    if not self_repo_name:
        logger.warning(
            "Self-diagnosis repository is not configured. Set 'self_diagnosis_repo' in the "
            "AppBuilder settings (https://<this-host>/settings) to a valid, accessible "
            "'owner/repo' GitHub repository where self-diagnosis issues should be filed. "
            "Skipping self-log scan until configured."
        )
        update_task_state(task_id="SelfScan", action="end")
        return

    # Pre-validate that the target repository exists and is accessible with the
    # configured token. We catch 404 (and other GitHubExceptions) explicitly so a
    # misconfigured or inaccessible repo does not produce recurring 404 errors
    # in the logs every scan cycle.
    try:
        repo_obj = gh_current.get_repo(self_repo_name)
    except GithubException as ge:
        if ge.status == 404:
            logger.error(
                f"Self-diagnosis target repository '{self_repo_name}' was not found or is "
                f"inaccessible (404 Not Found). The configured GITHUB_TOKEN may lack access, "
                f"or the repository does not exist. Update 'self_diagnosis_repo' in the "
                f"AppBuilder settings (https://<this-host>/settings) to point at a valid, "
                f"accessible repository. Skipping self-log scan."
            )
        else:
            logger.error(
                f"Cannot access self-diagnosis repository '{self_repo_name}' "
                f"(GitHub API status {ge.status}): {ge}. Skipping self-log scan."
            )
        update_task_state(task_id="SelfScan", action="end")
        return
    # Any other access error: log it and stop.
    except Exception as e:
        logger.error(
            f"Cannot access self-diagnosis repository '{self_repo_name}': {e}. "
            f"Skipping self-log scan."
        )
        update_task_state(task_id="SelfScan", action="end")
        return

    # No log file yet: nothing to scan.
    log_path = get_log_path()
    if not os.path.exists(log_path):
        logger.warning(f"AppBuilder log file not found at {log_path}")
        update_task_state(task_id="SelfScan", action="end")
        return

    try:
        # Only analyze log lines appended SINCE the last self-scan, not the
        # entire historical log. Previously this read the whole file every
        # cycle, so stale errors (old 500s/401s, already-fixed exceptions) were
        # re-analyzed and re-filed as new GitHub issues every single cycle — the
        # "self-diagnosis issue storm" (#400-#409 etc.). We persist a byte offset
        # + inode; on first run or log rotation we skip straight to the current
        # end so historical content is never reported.
        current_size = os.path.getsize(log_path)
        current_inode = _file_inode(log_path)
        last_offset, last_inode = load_self_scan_offset()

        # Pick where to start reading this time.
        if last_inode is None or last_offset is None or last_inode != current_inode:
            # First ever scan, or the log was rotated/recreated: start at the
            # current end so we only capture errors logged from now on.
            start_offset = current_size
        elif last_offset > current_size:
            # Same file but it shrank (truncated in place): skip to the new end.
            start_offset = current_size
        else:
            start_offset = last_offset

        # Read everything new since that point.
        with open(log_path, "r") as f:
            f.seek(start_offset)
            new_text = f.read()

        # Persist the END OF WHAT WE ACTUALLY READ, not a fresh getsize(). If we
        # saved getsize() here, any lines appended between the read() above and
        # the getsize() call would be skipped forever (the next scan starts past
        # them). start_offset + bytes-read is exactly the position we consumed to,
        # so nothing written after our read is lost. Saved immediately after
        # reading so a crash or filing failure never re-reads the same lines.
        next_offset = start_offset + len(new_text.encode("utf-8", "replace"))
        save_self_scan_offset(next_offset, current_inode)

        # Patterns that are transient/expected and should never become GitHub issues.
        _SELF_SCAN_SKIP = (
            "exit code(-15)",   # SIGTERM from a planned restart — not a real bug
            "exit code(-9)",    # SIGKILL (watchdog kill) — symptom not cause
            "GitCommandError",  # git killed by restart signal (covered by -15 above)
            "systemctl restart",
            "Update pending signal",
            "Triggering restart",
            # Hub agent lifecycle — expected during onboarding/approval/rotation,
            # not a AppBuilder bug.
            "Hub agent",
            "APPROVAL_REQUIRED",
            "pending admin approval",
            "Hub rejected secret",
            "zero-touch",
            "reconnect",
            "Hub connection",
        )

        # Keep only new ERROR/CRITICAL lines that are not on the skip list.
        formatted_logs = []
        for line in new_text.splitlines():
            # Match AppBuilder's actual log format ("<ts> - AppBuilder - ERROR - ...")
            # AND the legacy "[ERROR]" bracket form. The bracket-only check missed
            # every real error (the format uses " - ERROR - "), so AppBuilder never
            # surfaced its own errors as bugs — including 500s logged as
            # "UNCAUGHT EXCEPTION". Now it does (→ self-diagnosis repo).
            if (" - ERROR - " in line or " - CRITICAL - " in line
                    or "[ERROR]" in line or "[CRITICAL]" in line):
                if any(skip in line for skip in _SELF_SCAN_SKIP):
                    continue
                ts = line[:23] if len(line) > 23 else "Unknown"
                formatted_logs.append({
                    "module": "ab-core",
                    "timestamp": ts,
                    "log": line.strip()
                })

        # Log how much was read and how many errors were found.
        logger.info(
            f"Self-scan read {len(new_text)} new byte(s) from offset {start_offset} "
            f"(file size {current_size}, inode {current_inode}); "
            f"{len(formatted_logs)} new error line(s) this cycle."
        )

        # No new errors: done.
        if not formatted_logs:
            update_task_state(task_id="SelfScan", action="end")
            return

        # Dedupe + cap recurring self-errors before LLM analysis: the same
        # error is logged many times per cycle, and sending every copy bloats
        # the prompt and yields duplicate issues.
        scrubbed_self_logs = main.filter_error_logs(formatted_logs)
        logger.info(
            f"Self logs scrubbed: {len(formatted_logs)} -> {len(scrubbed_self_logs)} "
            f"unique error entries for LLM analysis."
        )
        # Ask the LLM which errors need an issue; stop if none do.
        actionable_errors = main.analyze_logs_for_errors(scrubbed_self_logs)
        if not actionable_errors:
            update_task_state(task_id="SelfScan", action="end")
            return

        # File an issue for each actionable error in the self-diagnosis repo.
        monitored_repos = main.get_monitored_repos(config)
        for error in actionable_errors:
            # Defensive: ensure error is a dict before mutation and access.
            if not isinstance(error, dict):
                logger.warning(f"Skipping non-dict self-diagnosis error: {error!r}")
                continue
            error['repo'] = self_repo_name
            if not error.get('body') or not str(error.get('body')).strip():
                logger.warning(f"Skipping self-diagnosis error with no body specified: {error.get('title')}")
                continue
            # File the issue; a 404 means the repo vanished or access was lost.
            try:
                main.create_automated_issue(gh_current, monitored_repos, repo_obj, error)
                logger.info(f"Handled self-diagnosis issue for AppBuilder: {error.get('title')}")
            except GithubException as ge:
                if ge.status == 404:
                    logger.error(
                        f"Self-diagnosis repository '{self_repo_name}' returned 404 while "
                        f"creating issue for '{error.get('title')}'. Repository may have been "
                        f"deleted or token access revoked. Skipping."
                    )
                else:
                    logger.error(f"Failed to create self-diagnosis issue: {ge}")
            except Exception as e:
                logger.error(f"Failed to create self-diagnosis issue: {e}")

    # Log any scan failure.
    except Exception as e:
        logger.error(f"Error during self-log scan: {e}")
    # Always mark the self-scan task as finished.
    finally:
        update_task_state(task_id="SelfScan", action="end")

def _is_triage_only():
    """Return True when AppBuilder should analyse issues but not push any fix commits."""
    # Blackout always means triage only.
    if state.get("blackout"):
        return True
    # Otherwise follow the config setting.
    config = load_config()
    return bool(config.get("TRIAGE_ONLY_MODE"))


def _schedule_check(config):
    """Return the current scheduler status.

    Returns a dict:
      allowed      – bool: whether a full scan cycle should run
      mode         – "full" | "restricted" | "paused_work_cap" | "paused_budget"
      reason       – human-readable explanation
      is_work_hours– bool
      is_weekend   – bool
      daily_used   – int: issues fixed today
      daily_cap    – int: effective cap right now (work-cap or full budget)
      daily_budget – int: total daily budget
    """
    # Scheduler off: always allowed.
    if not config.get("SCHEDULER_ENABLED"):
        return {
            "allowed": True, "mode": "full", "reason": "Scheduler disabled",
            "is_work_hours": False, "is_weekend": False,
            "daily_used": state.get("daily_fixes_count", 0),
            "daily_cap": 0, "daily_budget": 0,
        }

    # Is it a weekend, and does the weekend run at full rate?
    now = datetime.now()
    is_weekend = now.weekday() >= 5  # Saturday=5, Sunday=6
    weekend_full = config.get("SCHEDULER_WEEKEND_FULL", True)

    # Work hours (not counted on full weekends).
    work_start = int(config.get("SCHEDULER_WORK_START_HOUR", 7))
    work_end   = int(config.get("SCHEDULER_WORK_END_HOUR", 18))
    # Work-hours restriction is lifted on weekends when weekend_full is on.
    is_work_hours = (work_start <= now.hour < work_end) and not (is_weekend and weekend_full)

    # Daily budget and the smaller work-hours cap.
    daily_budget  = max(1, int(config.get("SCHEDULER_DAILY_BUDGET", 50) or 50))
    work_cap_pct  = max(1, min(100, int(config.get("SCHEDULER_WORK_CAP_PCT", 25) or 25)))
    work_cap      = max(1, int(daily_budget * work_cap_pct / 100))

    # Reset daily counter if it's a new day.
    today_str = now.strftime("%Y-%m-%d")
    if state.get("daily_budget_date") != today_str:
        state["daily_budget_date"] = today_str
        state["daily_fixes_count"] = 0

    # Today's fix count and the cap that applies now.
    daily_used  = state.get("daily_fixes_count", 0)
    current_cap = work_cap if is_work_hours else daily_budget

    # Daily budget used up: pause.
    if daily_used >= daily_budget:
        mode = "paused_budget"
        state["scheduler_mode"] = mode
        return {
            "allowed": False, "mode": mode,
            "reason": f"Daily budget reached ({daily_used}/{daily_budget} issues today)",
            "is_work_hours": is_work_hours, "is_weekend": is_weekend,
            "daily_used": daily_used, "daily_cap": current_cap, "daily_budget": daily_budget,
        }

    # Work-hours cap used up: pause until after hours.
    if is_work_hours and daily_used >= work_cap:
        mode = "paused_work_cap"
        state["scheduler_mode"] = mode
        return {
            "allowed": False, "mode": mode,
            "reason": f"Work-hours cap reached ({daily_used}/{work_cap} — {work_cap_pct}% of {daily_budget} daily budget)",
            "is_work_hours": is_work_hours, "is_weekend": is_weekend,
            "daily_used": daily_used, "daily_cap": current_cap, "daily_budget": daily_budget,
        }

    # Otherwise allowed, restricted during work hours.
    mode = "restricted" if is_work_hours else "full"
    state["scheduler_mode"] = mode
    return {
        "allowed": True, "mode": mode, "reason": "OK",
        "is_work_hours": is_work_hours, "is_weekend": is_weekend,
        "daily_used": daily_used, "daily_cap": current_cap, "daily_budget": daily_budget,
    }


_SCAN_CYCLE_LOCK = threading.Lock()

# Held while a background PR review pass runs, so overlapping launches coalesce
# instead of piling up. pr_review.scan_open_prs keeps its own _scan_lock against
# the promotion fast lane; this guard only keeps the spawn single-flight.
_PR_REVIEW_LAUNCH_LOCK = threading.Lock()


def spawn_pr_review_scan(gh, config):
    """Fire pr_review.scan_open_prs on a dedicated daemon thread so a slow PR
    review (hours on a repo with many open PRs) never blocks the scan cycle —
    and therefore never blocks scan_repo_issues / auto_fix dispatching.

    Single-flight: if a pass is already in flight this skips (returns False)
    rather than queueing a second one. The pass stays gated by pr_review_enabled
    and by the caller's gh-backoff check; pr_review's own _scan_lock still keeps
    it apart from the promotion fast lane. Never raises."""
    if not _PR_REVIEW_LAUNCH_LOCK.acquire(blocking=False):
        logger.info("PR review already in flight; skipping duplicate launch.")
        return False

    def _run():
        try:
            from pr_review import scan_open_prs  # gated by pr_review_enabled (default off)
            scan_open_prs(gh, config)
        except Exception as e:  # noqa: BLE001 — never let a pass crash the poller
            logger.error("PR review background pass failed: %s", e)
        finally:
            _PR_REVIEW_LAUNCH_LOCK.release()

    t = threading.Thread(target=_run, daemon=True, name="pr-review-scan")
    t.start()
    return True


def run_scan_cycle():
    """Performs a single complete cycle of: Auth -> Label Discovery -> Prod Verification -> Scanning."""
    global state
    # Reload .env and config, mark the cycle as started and load processed issues.
    if not _SCAN_CYCLE_LOCK.acquire(blocking=False):
        logger.info("Scan cycle already running; skipping duplicate request.")
        return
    try:
        load_dotenv(override=True)
        config = load_config()

        state["last_run"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        state["status"] = "Scanning"
        processed = load_processed()

        # A GitHub token is required.
        token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")
        if not token:
            raise Exception("Configuration Pending: Please enter your GitHub Token in Settings")
        # Log in to GitHub; a 401 means the token is bad.
        gh_current = Github(token)
        try:
            logger.info("Attempting to authenticate with GitHub API...")
            bot_user = gh_current.get_user().login
            logger.info(f"Authenticated as GitHub user: {bot_user}")
        except GithubException as ge:
            if ge.status == 401:
                logger.error("GitHub Authentication Failed: 401 Unauthorized. Please check your token.")
                raise Exception("Invalid GitHub Token (401 Unauthorized)")
            logger.error(f"GitHub API Error: {ge.status} - {ge.data}")
            raise ge
        except Exception as e:
            logger.exception(f"Unexpected error during GitHub authentication: {e}")
            raise e

        # The repos to scan.
        monitored_repos = main.get_monitored_repos(config)
        if not monitored_repos:
            logger.warning("No monitored repositories configured. Skipping scan.")

        # Re-discover repo labels when missing, stale or the repo list changed.
        if (not state.get("available_labels")
                or _label_cache["repos"] != sorted(monitored_repos)
                or time.time() - _label_cache["at"] >= LABEL_DISCOVERY_TTL_S):
            update_task_state(task_id="Discovery", task_name="Discovering Labels", action="start")
            state["available_labels"] = main.discover_labels(gh_current, monitored_repos)
            _label_cache.update(at=time.time(), repos=sorted(monitored_repos))
            logger.info(f"Discovered {len(state['available_labels'])} unique labels across monitored repos.")
            update_task_state(task_id="Discovery", action="end")

        # Check whether fixes already shipped work in production.
        main.verify_production_fixes(gh_current, processed)

        # Self-log scan is ON by default (self-diagnosis: scan AppBuilder's own
        # logs for errors + file them in self_diagnosis_repo). The Settings
        # "Self-monitor AppBuilder logs" toggle turns it OFF so AppBuilder stops
        # monitoring/filing its own logs. Default True preserves existing
        # behavior for installs that never saved the key.
        if config.get("self_log_scan_enabled", True):
            scan_self_logs(gh_current, config)

        # Load project skills ("agents") from the LM repo (.claude/skills) so fixes
        # follow their recipes + boundaries. Best-effort, cached with a TTL.
        try:
            from skills_loader import load_skills
            state["skills"] = sorted(load_skills(Github(token), config).keys())
        except Exception as _se:  # noqa: BLE001
            logger.debug(f"skills load skipped: {_se}")

        # Scan hub logs, repo issues and feature requests in parallel. PR
        # pre-review is spawned separately below on its own single-flight thread
        # so a multi-hour review never blocks this cycle.
        state["status"] = "Scanning"
        from feature_drive import scan_feature_requests  # feature auto-drive — gated by feature_drive_enabled (default off)
        # During a GitHub Actions outage every push lands a PR whose checks can
        # never run, so back off the work that commits, opens PRs or merges.
        # Hub-log scanning (files issues only) keeps going.
        import gh_actions_health
        gh_down, gh_why = gh_actions_health.outage(config)
        state["gh_backoff"] = gh_why if gh_down else ""
        # PR pre-review on its own single-flight daemon thread: same gating as
        # before (only when GitHub Actions is up), but it no longer joins the
        # futures this cycle waits on — run_scan_cycle returns promptly even if
        # the review runs for hours.
        if not gh_down:
            spawn_pr_review_scan(Github(token), config)
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(main.scan_hub_logs, Github(token), config)]
            if not gh_down:
                futures += [
                    executor.submit(scan_repo_issues, Github(token), config, processed),
                    executor.submit(scan_feature_requests, Github(token), config),
                ]
            for future in futures:
                future.result()
        # Performance/health review of the hub (interval-gated, default on).
        try:
            from health_check import scan_health
            scan_health(config)
        except Exception as _he:  # noqa: BLE001
            logger.debug(f"health check skipped: {_he}")
        # Cycle done.
        state["status"] = ("Backing off: %s" % gh_why) if gh_down else "Idle"
        state["last_run"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # Failure: log it, show it, and close any task still marked running.
    except Exception as e:
        logger.exception(f"Critical poller error: {e}")
        state["status"] = f"Error: {str(e)}"
        for cleanup_id in ("Discovery", "HubScan", "RepoScan", "SelfScan"):
            try:
                update_task_state(task_id=cleanup_id, action="end")
            except Exception as cleanup_err:
                logger.debug(f"Cleanup for {cleanup_id} failed: {cleanup_err}")
    finally:
        _SCAN_CYCLE_LOCK.release()

# Captured at import (≈ process boot / post-restart). Used for the startup grace so
# AppBuilder doesn't hammer a not-yet-ready ollama (404 /api/chat) right after a reboot.
_BOOT_TIME = time.time()


def _startup_grace_remaining():
    """Seconds left in the post-boot grace window (0 once elapsed / disabled). During
    it, LLM-dependent work is deferred so ollama + services can finish coming up.
    Configurable via startup_grace_seconds (default 300); 0 disables."""
    # Read the grace length (default 300s); 0 or less disables it.
    try:
        grace = int(load_config().get("startup_grace_seconds", 300))
    except (TypeError, ValueError):
        grace = 300
    if grace <= 0:
        return 0
    # Time left since boot.
    remaining = grace - (time.time() - _BOOT_TIME)
    return int(remaining) if remaining > 0 else 0


def _ollama_answers(base, timeout=4):
    """True if the ollama server responds on /api/tags right now."""
    try:
        # Any answer under 300 counts as up.
        return requests.get(f"{base}/api/tags", timeout=timeout).status_code < 300
    except Exception:  # noqa: BLE001 — not up yet
        return None


def preload_ollama_models(config):
    """Load each local ensemble model into ollama memory (with keep_alive) so the first
    fix doesn't pay the cold-load cost and mid-ensemble switches don't reload from disk.
    Loads the SAME set the ensemble uses (P1 local, min-size filtered) at the configured
    num_ctx. Best-effort. Needs OLLAMA_MAX_LOADED_MODELS>=N on the ollama server for all
    N to stay resident at once."""
    # Imported here to avoid import cycles at load time.
    from llm_client import _get_provider_config, _is_ollama
    from ollama_setup import _ollama_models_detailed  # lives in ollama_setup, not llm_client
    import model_registry
    # Only applies when slot 1 is an ollama provider.
    provider, _k, _m, url = _get_provider_config(1, config)
    if not _is_ollama(provider):
        return
    # The models to preload; none means nothing to do.
    base = _ollama_base_url(provider, url).rstrip("/")
    names = model_registry.local_models_for_preload(_ollama_models_detailed(base), config)
    if not names:
        return
    # Context size and keep-alive to load them with.
    try:
        num_ctx = int(config.get("ollama_num_ctx", 32768) or 32768)
    except (TypeError, ValueError):
        num_ctx = 32768
    _ka = str(config.get("ollama_keep_alive", "-1") or "-1").strip()
    ka_val = int(_ka) if _ka.lstrip("-").isdigit() else _ka
    # Load timeout, separate from LLM_TIMEOUT (which bounds INFERENCE). A cold load
    # is disk -> RAM plus a num_ctx-sized KV allocation, and on a CPU-only box a
    # 14B at 32k context legitimately exceeds the old hardcoded 900s — so the
    # preload "failed" on a model that would have finished, then every later call
    # paid the cold-load cost anyway. Configurable via ollama_preload_timeout_s.
    try:
        load_timeout = max(60, int(config.get("ollama_preload_timeout_s", 3600) or 3600))
    except (TypeError, ValueError):
        load_timeout = 3600
    # Load each model with one generate call, logging how long it took.
    logger.info(f"Preloading {len(names)} ensemble model(s) into ollama memory "
                f"(load timeout {load_timeout}s each): {names}")
    for name in names:
        _t0 = time.time()
        try:
            logger.info(f"  preloading {name}…")
            requests.post(f"{base}/api/generate",
                          json={"model": name, "keep_alive": ka_val, "options": {"num_ctx": num_ctx}},
                          timeout=load_timeout)
            logger.info(f"  ✓ {name} resident ({time.time() - _t0:.0f}s)")
        except Exception as e:  # noqa: BLE001
            # Report how long it actually took: distinguishes "needs a bigger
            # timeout" from "will never load on this hardware".
            logger.warning(f"  preload {name} failed after {time.time() - _t0:.0f}s "
                           f"(timeout {load_timeout}s): {e}")


def model_preload_worker():
    """One-shot: after the startup grace (so ollama is up), warm all ensemble models into
    memory. Off via ollama_preload_models=false."""
    # Start as soon as ollama ANSWERS, rather than waiting out the whole grace.
    # The grace exists so LLM work doesn't hit a server that is still starting —
    # but ollama does not preload anything on boot (it loads on first request), so
    # sitting out the full startup_grace_seconds (default 300) before even asking
    # just delays residency by however long the grace exceeds ollama's actual boot.
    # With scans now gated on residency, that delay is paid by every scan. The
    # grace remains the ceiling: if ollama never answers we fall through to the old
    # behaviour rather than blocking here.
    try:
        _cfg0 = load_config()
        _p0, _k0, _m0, _u0 = _get_provider_config(1, _cfg0)
        _probe_base = _ollama_base_url(_p0, _u0).rstrip("/") if _is_ollama(_p0) else None
    except Exception:  # noqa: BLE001
        _probe_base = None
    if _probe_base:
        while _startup_grace_remaining():
            if _ollama_answers(_probe_base):
                logger.info("ollama is answering — starting model preload without waiting "
                            "out the remaining ~%ds of startup grace.", _startup_grace_remaining())
                break
            time.sleep(5)
    else:
        # Not ollama: just wait out the grace.
        while _startup_grace_remaining():
            time.sleep(15)
    # No extra sleep here: this used to wait 5s after the grace expired, which
    # handed the Ollama queue to poller_worker (it resumes the instant the grace
    # ends). The first CPU build then occupied the single OLLAMA_NUM_PARALLEL slot
    # and the preload sat behind it for the whole build — so models became
    # resident long AFTER work started, defeating the point of preloading.
    try:
        cfg = load_config()
        if cfg.get("ollama_preload_models", True):
            preload_ollama_models(cfg)
        else:
            logger.info("model preload disabled (ollama_preload_models=false).")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"model preload worker error: {e}")
    finally:
        # ALWAYS publish completion, including on failure or when disabled: the
        # scan gate below waits on this flag, and a preload that cannot succeed
        # must never hold work forever.
        state["models_preloaded"] = True
        logger.info("Model preload phase complete — scans may proceed.")


def poller_worker():
    """Run scan cycles forever, waiting for start-up grace and model preload first."""
    global state
    _gate_t0 = [None]   # first time we started waiting on model residency
    # Each loop: wait out the grace, then the model gate, then scan and sleep.
    while True:
        cfg = load_config()
        _grace = _startup_grace_remaining()
        if _grace:
            logger.info(f"Startup grace: holding scans ~{_grace}s more so ollama/services finish starting.")
            time.sleep(min(_grace, 30))
            continue
        # Gate work on models actually being RESIDENT, not merely on the grace
        # clock expiring. Ollama serialises requests (OLLAMA_NUM_PARALLEL=1), so a
        # scan that starts first puts a multi-minute CPU build in the single slot
        # and the preload queues behind it — models finish loading long after the
        # work that needed them. Bounded so a preload that can never succeed does
        # not wedge the poller; on timeout we proceed and say so.
        if cfg.get("gate_scans_on_model_preload", True) and not state.get("models_preloaded"):
            # How long to wait for preload at most.
            try:
                _cap = max(60, int(cfg.get("model_gate_max_wait_s",
                                           cfg.get("ollama_preload_timeout_s", 3600)) or 3600))
            except (TypeError, ValueError):
                _cap = 3600
            # Start the clock on the first wait; keep waiting while under the cap.
            if _gate_t0[0] is None:
                _gate_t0[0] = time.time()
            _waited = time.time() - _gate_t0[0]
            if _waited < _cap:
                logger.info("Holding scans: waiting for ensemble model(s) to become resident "
                            "(%.0fs elapsed, cap %ds).", _waited, _cap)
                time.sleep(10)
                continue
            # Waited too long: carry on anyway.
            logger.warning("Proceeding WITHOUT confirmed model residency after %.0fs (cap %ds) — "
                           "the first LLM call may pay a cold-load cost.", _waited, _cap)
            state["models_preloaded"] = True   # stop re-warning every cycle
        if not state["paused"]:
            # Always run the scan cycle — triage, hub logs, prod verification, label discovery
            # all run regardless of scheduler state.  The schedule/blackout gates are applied
            # per-issue inside scan_repo_issues.
            run_scan_cycle()
            # Restart handling moved to the dedicated restart_worker (decoupled from the
            # scan cycle and from state["paused"]), so updates reliably reload the running
            # process even while busy or paused.
            sched = _schedule_check(cfg)
            # Poll interval: the work-hours setting if set, else the normal one.
            if sched.get("is_work_hours") and cfg.get("SCHEDULER_WORK_POLL_INTERVAL"):
                interval = int(cfg.get("SCHEDULER_WORK_POLL_INTERVAL") or 3600)
            else:
                interval = int(cfg.get("POLL_INTERVAL_SECONDS") or os.getenv("POLL_INTERVAL_SECONDS", 3600))
        # Paused: skip the scan.
        else:
            logger.debug("Poller worker is paused. Skipping scan cycle.")
            interval = int(cfg.get("POLL_INTERVAL_SECONDS") or os.getenv("POLL_INTERVAL_SECONDS", 3600))
        # When the next scan cycle (issues and the PR scan) starts, for the dashboard;
        # none while paused, since no scan will run.
        state["next_poll_at"] = None if state.get("paused") else time.time() + interval
        time.sleep(interval)


def pr_review_fast_worker():
    """Review new promotion-PR heads every ``pr_review_fast_interval_s`` seconds.

    The hourly scan cycle reviews every open PR; this lane only picks up
    promotion PRs whose current head has not been reviewed, so a promotion is
    reviewed (and auto-merged if it qualifies) within minutes. 0 disables it;
    the worker then re-reads the config every minute so it can be turned back on.
    All gates live in pr_review.scan_promotion_prs."""
    from pr_review import scan_promotion_prs
    # Each loop: reload config, run one fast pass if enabled, then sleep.
    while True:
        try:
            cfg = load_config()
            interval = int(cfg.get("pr_review_fast_interval_s", 300) or 0)
        except Exception as e:  # noqa: BLE001 — a bad config read must not kill the loop
            logger.error("PR review fast lane: could not load config: %s", e)
            time.sleep(60)
            continue
        if interval <= 0:
            time.sleep(60)
            continue
        token = cfg.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")
        if token:
            try:
                scan_promotion_prs(Github(token), cfg)
            except Exception as e:  # noqa: BLE001 — never let a pass crash the worker
                logger.error("PR review fast lane: pass failed: %s", e)
        time.sleep(max(60, interval))


def _retry_lane_due(processed, now=None, threshold_s=3600):
    """(issue_id, age_seconds) pairs whose review-retry timer has expired, oldest first.

    Mirrors the gate in fix_engine.process_single_issue: only ``awaiting_review``
    records are the clock's to resume. ``awaiting_spend_gate`` resumes when the
    spend gate reopens, ``awaiting_local`` when its tracked dispatch finishes,
    and terminal statuses are finished work. Unparseable timestamps, malformed
    records and ids that are not "repo:number" are skipped rather than guessed
    at — a junk id must not consume one of the lane's resume slots."""
    now = now or datetime.now()
    due = []
    for issue_id, rec in (processed or {}).items():
        if not isinstance(rec, dict) or rec.get("status") != "awaiting_review":
            continue
        repo_name, _, num = issue_id.rpartition(":")
        if not repo_name or not num.isdigit():
            continue
        try:
            age = (now - datetime.fromisoformat(rec["timestamp"] or "")).total_seconds()
        except (KeyError, TypeError, ValueError):
            continue
        if age >= threshold_s:
            due.append((issue_id, age))
    due.sort(key=lambda item: -item[1])
    return due


def retry_lane_pass(processed, max_resume=3):
    """Resume up to ``max_resume`` due queued fixes; return how many were resumed.

    One tick of the retry lane, oldest first. Each resume goes through
    process_single_issue's own claim guard, so a resume racing the main scan
    cycle for the same issue is skipped, not doubled — and the saved retry
    budget travels with the record, so the lane cannot spend attempts the
    pipeline already refused. One issue's failure must not stop the rest."""
    resumed = 0
    for issue_id, age in _retry_lane_due(processed)[:max_resume]:
        repo_name, _, num = issue_id.rpartition(":")
        logger.info("Retry lane: resuming %s — review retry due %.1fh after queueing.",
                    issue_id, age / 3600)
        try:
            main.process_single_issue(repo_name, int(num))
            resumed += 1
        except Exception as e:  # noqa: BLE001 — one issue must not stop the lane
            logger.error("Retry lane: resume of %s failed: %s", issue_id, e)
    return resumed


def retry_lane_worker():
    """Resume fixes queued for review retry the moment their 1-hour timer expires.

    The "retry in 1 hour" promise in process_single_issue was only ever
    evaluated when a full scan cycle happened to reach the issue — and scan
    cycles are long (a capped batch of slow local-model fixes), sleep
    POLL_INTERVAL_SECONDS between runs, and MAX_ISSUES_PER_CYCLE can defer a
    retry past a whole cycle when more issues are open than the cap allows.
    Measured result: retries fired ~12-14h late instead of 1h, so queued
    fixes (lm:2463/2477 and friends) sat idle overnight. This lane checks the
    processed store every ``retry_lane_poll_s`` (default 300) and resumes any
    issue whose timer has expired — bypassing the batch cap and the cycle.
    0 disables it; the worker re-reads the config every minute so it can be
    turned back on."""
    while True:
        try:
            cfg = load_config()
            interval = int(cfg.get("retry_lane_poll_s", 300) or 300)
        except Exception as e:  # noqa: BLE001 — a bad config read must not kill the loop
            logger.error("Retry lane: could not load config: %s", e)
            time.sleep(60)
            continue
        if interval <= 0:
            time.sleep(60)
            continue
        token = cfg.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")
        # Honor the operator's pause and the same startup gates the poller
        # honors: a resumed fix must not pay a cold-load cost the poller is
        # specifically waiting to avoid.
        if not token or state.get("paused") or _startup_grace_remaining() or (
                cfg.get("gate_scans_on_model_preload", True)
                and not state.get("models_preloaded")):
            time.sleep(max(60, interval))
            continue
        try:
            resumed = retry_lane_pass(load_processed())
            if resumed:
                logger.info("Retry lane: resumed %d queued fix(es) this tick.", resumed)
        except Exception as e:  # noqa: BLE001 — never let a pass crash the worker
            logger.error("Retry lane: pass failed: %s", e)
        time.sleep(max(60, interval))


def promote_scheduler_worker():
    """Open promotion PRs on a fixed cadence (dev->qa and, if enabled, qa->main).

    Off by default. When ``promote_schedule_enabled`` is set, this wakes every
    ``promote_schedule_check_interval_min`` minutes and asks promote_ops which
    routes are due (per their configured interval-in-hours); each due route is
    dispatched exactly like the WebUI promotion buttons — it OPENS a PR into the
    next branch and never merges. AppBuilder's own pre-review then runs on that
    PR, which is the "run the changes through AB" step. See promote_ops for the
    decision logic and the shared dispatch."""
    # Imported here because only this worker needs timezone-aware times.
    from datetime import datetime, timezone
    # Each loop: reload config, open any due promotion PRs, then sleep.
    while True:
        try:
            cfg = load_config()
        except Exception as e:  # noqa: BLE001 — a bad config read must not kill the loop
            logger.error("promote scheduler: could not load config: %s", e)
            time.sleep(1800)
            continue
        # How often to check, in minutes (at least 1).
        interval_min = max(1, int(cfg.get("promote_schedule_check_interval_min", 30) or 30))
        if cfg.get("promote_schedule_enabled"):
            try:
                from promote_ops import run_scheduled_promotions
                summary = run_scheduled_promotions(cfg, now=datetime.now(timezone.utc))
                if summary.get("dispatched"):
                    logger.warning("promote scheduler: opened %d promotion PR dispatch(es) this cycle",
                                   summary["dispatched"])
            except Exception as e:  # noqa: BLE001 — never let a cycle crash the worker
                logger.error("promote scheduler: cycle failed: %s", e)
        time.sleep(interval_min * 60)


def codemap_worker():
    """Refresh tools/CODEMAP.md on a built-in nightly cadence.

    Gated by ``codemap_nightly_enabled`` (default on). While enabled this wakes
    every ``codemap_ops.CHECK_INTERVAL_S`` and regenerates the map through
    ``tools/codemap_scanner.py`` whenever ``codemap_ops.codemap_due`` says it is
    due -- every ``codemap_interval_hours`` (default 24), or once a day at
    ``codemap_nightly_hour`` when that is configured. The output file's mtime is
    the last-run signal, so a restart never triggers a redundant scan. The
    scanner runs as a subprocess; a scanner failure is logged, never fatal here.
    """
    # Imported lazily so this module loads even if the codemap helper is absent.
    from codemap_ops import (CHECK_INTERVAL_S, DEFAULT_OUT, codemap_due,
                             codemap_last_run, run_codemap_refresh)
    # Each loop: reload config, refresh the map if due, then sleep.
    while True:
        try:
            cfg = load_config()
        except Exception as e:  # noqa: BLE001 — a bad config read must not kill the loop
            logger.error("codemap worker: could not load config: %s", e)
            time.sleep(CHECK_INTERVAL_S)
            continue
        try:
            if codemap_due(cfg, codemap_last_run(DEFAULT_OUT), datetime.now()):
                run_codemap_refresh()
        except Exception as e:  # noqa: BLE001 — never let a cycle crash the worker
            logger.error("codemap worker: cycle failed: %s", e)
        time.sleep(CHECK_INTERVAL_S)


def _model_fetch_reason(e):
    """Reduce a requests/HTTP exception to a short, UI-displayable reason."""
    # HTTPError from raise_for_status() carries the response object.
    resp = getattr(e, "response", None)
    if resp is not None and getattr(resp, "status_code", None):
        return f"HTTP {resp.status_code}"
    # Otherwise classify by the error text.
    name = type(e).__name__
    s = str(e).lower()
    if "refused" in s:
        return "connection refused (wrong host/port, or server not running)"
    if "getaddrinfo" in s or "name or service not known" in s or "nodename nor servname" in s or "name resolution" in s:
        return "host not found (DNS/name resolution failed)"
    if "timed out" in s or "timeout" in name.lower():
        return "timed out"
    if "missing schema" in s or "missing schema" in name.lower():
        return "bad URL (missing http://)"
    return f"{name}: {str(e)[:100]}"


def _fetch_models_for_provider(provider, api_key, base_url):
    """Fetch available model names from a provider's API using live credentials.

    Returns ``{"models": [{"name": str, "details": str}], "error": str}``.
    ``error`` is empty on success; on failure it holds a short, UI-displayable
    reason (including the attempted URL) so the dropdown can show *why* no
    models came back instead of a silent empty list. Every failure is logged
    at WARNING with the attempted URL and exception type.
    """
    # Normalise the provider name (default openai).
    p = (provider or "openai").lower().strip()
    # claude_cli needs no API key — return the current Claude model roster.
    if p == "claude_cli":
        return {"models": [
            {"name": "claude-opus-5",             "details": "Claude Opus 5"},
            {"name": "claude-sonnet-4-6",         "details": "Claude Sonnet 4.6"},
            {"name": "claude-opus-4-8",            "details": "Claude Opus 4.8"},
            {"name": "claude-haiku-4-5-20251001",  "details": "Claude Haiku 4.5"},
        ], "error": ""}
    if (p or "").startswith("copilot"):
        # Copilot: exchange the stored GitHub token for a Copilot token, list its models.
        out, error = [], ""
        try:
            from llm_client import _copilot_api_token, _copilot_headers, COPILOT_API_BASE
            tok = _copilot_api_token(api_key)
            resp = requests.get(f"{COPILOT_API_BASE}/models", headers=_copilot_headers(tok), timeout=15)
            resp.raise_for_status()
            for m in resp.json().get("data", []):
                if m.get("id"):
                    out.append({"name": m["id"], "details": "GitHub Copilot"})
        except Exception as e:  # noqa: BLE001
            error = f"Copilot models — {_model_fetch_reason(e)}"
            logger.warning(f"Copilot model fetch failed: {error} [{type(e).__name__}]")
        return {"models": out, "error": error}
    if _is_lm_pool(p):
        # The models are the pool tasks the hub's AppBuilder work rule can allow.
        return {"models": [{"name": t, "details": "LM worker pool"} for t in LM_POOL_TASKS], "error": ""}
    if _is_lmstudio(p):
        # LM Studio exposes /v1/models (OpenAI-compatible); no auth key needed.
        base = _normalize_lmstudio_url(base_url).rstrip("/")
        attempted = f"{base}/models"
        out = []
        error = ""
        try:
            resp = requests.get(attempted, timeout=10)
            resp.raise_for_status()
            for m in resp.json().get("data", []):
                out.append({"name": m.get("id", ""), "details": "LM Studio (local)"})
        except Exception as e:
            error = f"{attempted} — {_model_fetch_reason(e)}"
            logger.warning(f"LM Studio model fetch failed: {error} [{type(e).__name__}]")
        return {"models": out, "error": error}
    if _is_ollama(p):
        # Ollama exposes /api/tags; a self-hosted instance needs no auth key.
        # Put this BEFORE the api_key gate so a local (no-key) ollama shows its
        # models as a selectable option — without this, a no-key ollama fell
        # through to the "api_key required" empty-list branch and never appeared.
        # Ollama Cloud (https://ollama.com) takes a key, sent as a Bearer header
        # when present. Default base_url: ollama.com for the `ollama_cloud` slot,
        # localhost for every self-hosted slot (_ollama_base_url).
        base = _ollama_base_url(p, base_url).rstrip("/")
        # Send the key as a bearer token if one is set.
        headers = {}
        if api_key:
            clean = api_key.strip().replace("Bearer ", "").strip()
            headers["Authorization"] = f"Bearer {clean}"
        # List the pulled models, trimming bf16 names and using the family as details.
        attempted = f"{base}/api/tags"
        out = []
        error = ""
        try:
            resp = requests.get(attempted, headers=headers, timeout=10)
            resp.raise_for_status()
            for m in resp.json().get("models", []):
                name = m.get("name", "")
                if "bf16" in name:
                    name = name[:name.find("bf16") + 4]
                details = m.get("details", "")
                if isinstance(details, dict):
                    details = details.get("family", str(details))
                out.append({"name": name, "details": str(details)})
        except Exception as e:
            error = f"{attempted} — {_model_fetch_reason(e)}"
            logger.warning(f"Ollama model fetch failed: {error} [{type(e).__name__}]")
        return {"models": out, "error": error}
    # Every other provider needs a key.
    if not api_key:
        return {"models": [], "error": ""}
    # Results, any error, and the URL tried.
    models = []
    error = ""
    attempted = ""
    # Call the provider's model-list endpoint and keep usable models.
    try:
        if p == "anthropic":
            base = (base_url or ANTHROPIC_BASE_URL).rstrip("/")
            headers = {"x-api-key": api_key, "anthropic-version": ANTHROPIC_API_VERSION}
            attempted = f"{base}/models"
            resp = requests.get(attempted, headers=headers, timeout=10)
            resp.raise_for_status()
            for m in resp.json().get("data", []):
                models.append({"name": m.get("id", ""), "details": m.get("display_name", "")})
        elif p == "google":
            base = (base_url or GOOGLE_BASE_URL).rstrip("/")
            attempted = f"{base}/v1beta/models"
            resp = requests.get(attempted, headers={"x-goog-api-key": api_key}, timeout=10)
            resp.raise_for_status()
            for m in resp.json().get("models", []):
                name = m.get("name", "").replace("models/", "")
                # Only models that actually support generateContent are usable
                # here. The endpoint also returns embedding / tuning-only models,
                # and offering one of those yields a 404 at call time that reads
                # as "the model does not exist" rather than "wrong method".
                methods = m.get("supportedGenerationMethods") or []
                if methods and "generateContent" not in methods:
                    continue
                if "gemini" in name or "gemma" in name:
                    models.append({"name": name, "details": m.get("displayName", "")})
        elif p == "groq":
            base = (base_url or "https://api.groq.com/openai/v1").rstrip("/")
            headers = {"Authorization": f"Bearer {api_key}"}
            attempted = f"{base}/models"
            resp = requests.get(attempted, headers=headers, timeout=10)
            resp.raise_for_status()
            for m in resp.json().get("data", []):
                models.append({"name": m.get("id", ""), "details": m.get("owned_by", "")})
        elif p == "openrouter":
            # No gpt/o1/o3/o4 substring filter (unlike the generic openai-compat
            # branch below): OpenRouter ids are vendor-prefixed
            # ("anthropic/claude-3.5-sonnet", "meta-llama/llama-3.1-70b-instruct",
            # ...) — that filter would drop nearly every one of them.
            base = (base_url or OPENROUTER_BASE_URL).rstrip("/")
            headers = {"Authorization": f"Bearer {api_key}"}
            attempted = f"{base}/models"
            resp = requests.get(attempted, headers=headers, timeout=10)
            resp.raise_for_status()
            for m in resp.json().get("data", []):
                models.append({"name": m.get("id", ""), "details": (m.get("name") or m.get("owned_by") or "")})
            # "openrouter/free" (the Free Models Router — routes each request to a
            # random available :free model, filtered for the features it needs)
            # does NOT appear in OpenRouter's own /models listing (confirmed live:
            # that endpoint returns only "openrouter/auto-beta", a DIFFERENT, paid
            # router) even though it's a valid, documented model id. Inject it and
            # pin it first so it's always selectable and easy to find.
            models = [m for m in models if m.get("name") != "openrouter/free"]
            models.insert(0, {"name": "openrouter/free",
                              "details": "Free Models Router — random available :free model"})
        elif p == "nvidia":
            # NVIDIA NIM serves vendor-prefixed ids (nvidia/..., mistralai/...,
            # moonshotai/...) — do not filter to OpenAI's gpt/o1/o3/o4 substrings.
            base = (base_url or NVIDIA_BASE_URL).rstrip("/")
            headers = {"Authorization": f"Bearer {api_key}"}
            attempted = f"{base}/models"
            resp = requests.get(attempted, headers=headers, timeout=10)
            resp.raise_for_status()
            for m in resp.json().get("data", []):
                mid = m.get("id", "")
                if mid:
                    models.append({"name": mid, "details": (m.get("owned_by") or "")})
        else:  # openai (and openai-compatible)
            base = (base_url or OPENAI_BASE_URL).rstrip("/")
            headers = {"Authorization": f"Bearer {api_key}"}
            attempted = f"{base}/models"
            resp = requests.get(attempted, headers=headers, timeout=10)
            resp.raise_for_status()
            for m in resp.json().get("data", []):
                mid = m.get("id", "")
                if any(k in mid for k in ("gpt", "o1", "o3", "o4")):
                    models.append({"name": mid, "details": m.get("owned_by", "")})
    # Failure: report the reason with the URL tried.
    except Exception as e:
        error = f"{attempted} — {_model_fetch_reason(e)}" if attempted else _model_fetch_reason(e)
        logger.warning(f"Model fetch failed for provider {p!r}: {error} [{type(e).__name__}]")
    return {"models": models, "error": error}







def _diag_origin_head():
    """Best-effort origin HEAD from locally-cached remote refs (no network fetch)."""
    try:
        # Use the tracked branch name, else main.
        repo = git.Repo(os.getcwd())
        branch = "main"
        try:
            branch = repo.active_branch.tracking_branch().name.split("/")[-1]
        except Exception:
            pass
        # Read origin's commit from local refs.
        try:
            return repo.commit(f"origin/{branch}").hexsha
        except Exception:
            try:
                return repo.remotes.origin.refs[f"{branch}"].commit.hexsha
            except Exception:
                return None
    except Exception:
        return None


def _diag_origin_version():
    """Best-effort VERSION file content at origin HEAD (no network fetch).

    Companion to _diag_origin_head: returns the version string the
    Diagnostics panel shows for "Origin" instead of a commit SHA."""
    try:
        # Use the tracked branch name, else main.
        repo = git.Repo(os.getcwd())
        branch = "main"
        try:
            branch = repo.active_branch.tracking_branch().name.split("/")[-1]
        except Exception:
            pass
        # Read VERSION at origin's head from local refs.
        try:
            return repo.git.show(f"origin/{branch}:VERSION").strip() or None
        except Exception:
            return None
    except Exception:
        return None

































# ---------------------------------------------------------------------------
# One-click local (CPU-only) LLM setup
#
# Installs Ollama (if missing), pulls a model, applies CPU tuning (systemd
# override + a context-tuned derived model), wires it into AppBuilder provider
# slot 4, restarts the ollama service, and verifies. Streams staged progress
# into state["active_tasks"]["LocalLLMSetup"] so the UI can poll
# /api/task-details?task_id=LocalLLMSetup. Idempotent: each stage skips when
# its end state is already present, so it is safe to click repeatedly.
# ---------------------------------------------------------------------------


# Re-export every name this module defines (public + underscore worker helpers)
# so ``from workers import *`` in main preserves the full `from main import ...`
# surface used by routes.py and the sibling modules.
__EXCLUDE = {"git", "json", "os", "py_compile", "requests", "time",
             "ThreadPoolExecutor", "datetime", "load_dotenv", "Github",
             "GithubException", "main",
             "ANTHROPIC_API_VERSION", "ANTHROPIC_BASE_URL", "GOOGLE_BASE_URL",
             "OPENAI_BASE_URL", "CONFIG_DIR", "SELF_SCAN_OFFSET_FILE",
             "LM_POOL_TASKS", "_any_provider_available", "_get_provider_config", "_is_lm_pool", "_is_lmstudio", "_is_ollama",
             "_llm_cb_snapshot", "_local_health_url", "_normalize_lmstudio_url",
             "_provider_configured", "_provider_credit_cb_snapshot",
             "_set_update_cooldown", "get_log_path", "get_version", "load_config",
             "load_processed", "load_update_state", "logger", "update_config",
             "save_update_state", "state", "update_task_state"}
# Export every name defined here except the ones above.
__all__ = [__n for __n in dir() if not __n.startswith("__") and __n not in __EXCLUDE]
