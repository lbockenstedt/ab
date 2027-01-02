"""Multi-provider LLM routing + circuit breakers for AppBuilder.

Extracted verbatim from main.py (highest-value split): the provider constants,
message converters, per-provider config/rpm helpers, credit-exhaustion
and rate-limit circuit breakers, the shared LLM semaphore, the retry-aware POST
wrapper, the per-provider request functions, _call_provider, and call_llm. Pure
move, no behavior change.

main.py re-exports these via ``from llm_client import *`` placed early (right
after config_store) so the sibling modules keep resolving ``from main import
call_llm / _get_provider_config / validate_llm_config_on_startup`` etc.

The one adaptation: the shared ``state`` dict lives in app_state.py, which main
imports *after* llm_client (app_state builds `state` using this module's
_llm_cb_snapshot/_provider_credit_cb_snapshot). llm_client therefore cannot bind
`state` at import time; it references it lazily as ``main.state`` (resolved at
call time, by which point main has re-exported app_state's `state`).
"""
import collections
import contextlib
import contextvars
import dataclasses
import json
import os
import random
import re
import shutil
import threading
import time
import uuid
from datetime import datetime

import requests

import main  # lazy access to the shared app_state dict via main.state
from main import logger, load_config
import ai_spend
import claude_cli_native_tools
import config_store
import llm_perf
import model_registry
import model_selection
import repo_tools
import request_activity

# Timeout support: Python 3.9 uses threading, Python 3.11+ uses contextlib.timeout
try:
    from contextlib import timeout
    _TIMEOUT_AVAILABLE = True
except ImportError:
    _TIMEOUT_AVAILABLE = False

# ============================================================================
# Multi-Provider LLM Routing
# ============================================================================

# Base URLs and API version for the hosted providers.
OPENAI_BASE_URL = "https://api.openai.com/v1"
ANTHROPIC_BASE_URL = "https://api.anthropic.com/v1"
GOOGLE_BASE_URL = "https://generativelanguage.googleapis.com"
# OpenRouter: a single OpenAI-compatible endpoint that routes to many backends —
# the "model" field is vendor-prefixed (e.g. "anthropic/claude-3.5-sonnet",
# "meta-llama/llama-3.1-70b-instruct"), which is why it needs its own model-listing
# branch (see _fetch_models_for_provider) instead of the generic openai one (that
# filters to gpt/o1/o3/o4 substrings and would drop nearly every OpenRouter model
# id). HTTP-Referer/X-Title are OpenRouter-specific attribution headers (optional,
# improve OpenRouter's own dashboard/rate-limit attribution — not required to work).
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_HEADERS = {
    "HTTP-Referer": "https://github.com/lbockenstedt/ab",
    "X-Title": "AppBuilder",
}
# NVIDIA NIM: OpenAI-compatible hosted endpoint serving vendor-prefixed model
# ids (e.g. "nvidia/nemotron-3-ultra-550b-a55b", "mistralai/mistral-large-4-1t-a52b"),
# so it needs its own model-listing branch (without OpenAI's gpt/o1/o3/o4 filter)
# and its own circuit-breaker / credit-exhaustion bucket.
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
# LM Studio's default local server.
LMSTUDIO_BASE_URL = "http://localhost:1234/v1"  # LM Studio local OpenAI-compatible server
LMSTUDIO_DEFAULT_PORT = 1234
ANTHROPIC_API_VERSION = "2023-06-01"

# Copilot OAuth client id, endpoints and editor version headers.
# GitHub Copilot: OAuth device-flow → a long-lived GitHub OAuth token (stored as the
# provider's api_key) → exchanged for a short-lived Copilot API token → used against the
# OpenAI-compatible Copilot chat endpoint. Client id is the public VS Code / Copilot one.
COPILOT_CLIENT_ID = "Iv1.b507a08c87ecfe98"
GITHUB_DEVICE_CODE_URL = "https://github.com/login/device/code"
GITHUB_OAUTH_TOKEN_URL = "https://github.com/login/oauth/access_token"
COPILOT_TOKEN_URL = "https://api.github.com/copilot_internal/v2/token"
COPILOT_API_BASE = "https://api.githubcopilot.com"
COPILOT_EDITOR_VERSION = "vscode/1.95.0"
COPILOT_PLUGIN_VERSION = "copilot-chat/0.22.0"
# gh_token -> (copilot_api_token, expires_at_epoch). The exchanged token is short-lived
# (~30 min) so we cache + refresh transparently.
_COPILOT_TOKEN_CACHE = {}
_COPILOT_TOKEN_LOCK = threading.Lock()


def _chat_defaults():
    """Lazily resolve CHAT_CONFIG_DEFAULTS. llm_client is imported *before*
    config_store (main import order), so a module-level import would be circular;
    at call time config_store is fully loaded."""
    # Import at call time; fall back to a minimal default.
    try:
        from config_store import CHAT_CONFIG_DEFAULTS
        return CHAT_CONFIG_DEFAULTS
    except Exception:  # noqa: BLE001
        return {"FIX_MAX_OUTPUT_TOKENS": 8192}


def _normalize_lmstudio_url(base_url):
    """Normalize an LM Studio base URL to a full ``http://<host>:<port>/v1`` form.

    Why: the Settings vault stores whatever the user typed into the Base URL
    field. For LM Studio that is frequently a bare LAN IP ('192.168.1.50') or
    host:port ('192.168.1.50:1234') with no scheme and no ``/v1`` path. Passing
    that straight to requests.get('192.168.1.50/models') raises MissingSchema and
    silently yields zero models — which the UI then misreports as
    '— save credential first —'. LM Studio needs no API key, so the real fix is
    to build the URL the user meant: prepend http://, default port 1234, and
    force the OpenAI-compatible ``/v1`` mount point.

    Accepts a bare host/IP, host:port, or full URL and always returns a URL
    ending in ``/v1`` (without trailing slash).
    """
    from urllib.parse import urlsplit, urlunsplit

    # Empty: use the default. Add http:// when no scheme was given.
    base = (base_url or "").strip()
    if not base:
        return LMSTUDIO_BASE_URL
    if "://" not in base:
        base = "http://" + base
    # Split out host and port, defaulting the port.
    parts = urlsplit(base)
    host = parts.hostname or ""
    port = parts.port
    if not port:
        port = LMSTUDIO_DEFAULT_PORT
    # LM Studio serves its OpenAI-compatible API under /v1. If the user
    # already included /v1 keep it; otherwise force it (any other path is
    # not a valid LM Studio endpoint).
    path = parts.path or ""
    if not path.rstrip("/").endswith("/v1"):
        path = "/v1"
    else:
        path = path.rstrip("/")
    # Rebuild the URL.
    netloc = f"{host}:{port}" if host else f":{port}"
    return urlunsplit((parts.scheme or "http", netloc, path, "", ""))


def _is_lmstudio(provider):
    """True for any LM Studio provider (``lmstudio``, ``lmstudio2``, ...).

    All LM Studio instances expose an OpenAI-compatible ``/v1`` API on a local
    server and need no API key. The vault keys credentials by provider name, so
    each ``lmstudio<N>`` carries its own base_url — letting multiple LM Studio
    servers coexist (e.g. a workstation instance and a second box). Matching by
    prefix means adding further instances needs no code change here.
    """
    # Prefix match on the provider name.
    return (provider or "").lower().strip().startswith("lmstudio")


def _is_ollama(provider):
    """True for any Ollama provider (``ollama``, ``ollama2``, ...).

    Ollama exposes a no-key local/LAN HTTP API (``/api/chat``, ``/api/tags``).
    A self-hosted instance needs no API key; Ollama Cloud (``https://ollama.com``)
    does take a key, but the key is optional at the configured-check layer so the
    local self-hosted case isn't forced to invent a dummy key. The vault keys
    credentials by provider name, so each ``ollama<N>`` carries its own base_url —
    letting a local instance and a remote instance coexist (e.g. ``ollama`` →
    ``http://localhost:11434`` for the box running ab, ``ollama2`` → a
    remote host on the LAN/cloud). Matching by prefix means adding further
    instances needs no code change here.
    """
    # Prefix match on the provider name.
    return (provider or "").lower().strip().startswith("ollama")


#: Ollama Cloud (https://ollama.com) — the hosted Ollama service. Same wire API
#: as a self-hosted instance, so every ``_is_ollama`` prefix check already covers
#: it; what differs is that it REQUIRES an API key and defaults to a remote base
#: URL instead of localhost.
OLLAMA_CLOUD_PROVIDER = "ollama_cloud"
OLLAMA_CLOUD_BASE_URL = "https://ollama.com"


def _is_ollama_cloud(provider):
    """True for the hosted Ollama Cloud provider slot.

    Distinct from the no-key local/LAN instances that ``_is_ollama`` also matches:
    ollama.com authenticates with a Bearer key, so a key-less cloud slot is NOT
    usable and must be reported unconfigured rather than being tried and 401ing on
    every call. Kept as an exact-name check (not a prefix) so a self-hosted slot
    can never be accidentally forced to carry a key.
    """
    # Exact name match.
    return (provider or "").lower().strip() == OLLAMA_CLOUD_PROVIDER


def _ollama_base_url(provider, base_url):
    """Resolve the endpoint for an Ollama slot: an explicit per-entry ``base_url``
    always wins; otherwise Ollama Cloud defaults to ollama.com and a self-hosted
    slot to localhost."""
    # An explicit URL wins; otherwise cloud or localhost.
    if base_url:
        return base_url
    return (OLLAMA_CLOUD_BASE_URL if _is_ollama_cloud(provider)
            else "http://localhost:11434")


#: Where Claude Code lands when it is NOT on the service PATH. ab.service
#: sets User= but no Environment=PATH=, so it inherits systemd's minimal default
#: (/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin). Claude Code's
#: native installer puts the binary under ~/.local/bin and npm/nvm installs land
#: in a user prefix — all invisible to the service even though `which claude`
#: succeeds in an interactive root shell. Probing these turns a confusing "not
#: found in PATH" into a working slot without hand-editing the unit file.
_CLAUDE_FALLBACK_PATHS = (
    "/usr/local/bin/claude",
    "/usr/bin/claude",
    "/opt/claude/bin/claude",
    "~/.local/bin/claude",
    "~/.npm-global/bin/claude",
    "~/.local/share/claude/bin/claude",
    "/root/.local/bin/claude",
)


def claude_bin(config=None):
    """Resolve the ``claude`` executable, or None when it genuinely isn't installed.

    Order: an explicit ``claude_binary`` config override (Settings) → PATH →
    the well-known install locations above. Returning an ABSOLUTE path means the
    subprocess no longer depends on the service's PATH matching an operator's
    interactive shell, which is the usual reason this slot reports "not found"
    on a box where Claude Code is plainly installed.
    """
    # A configured path wins.
    cfg = config if config is not None else load_config()
    override = str((cfg or {}).get("claude_binary") or "").strip()
    if override:
        p = os.path.expanduser(override)
        # Honour the override even if not executable so the UI can report WHY.
        return p if os.path.exists(p) else None
    # Then PATH.
    found = shutil.which("claude")
    if found:
        return found
    # Finally the well-known install paths.
    for cand in _CLAUDE_FALLBACK_PATHS:
        p = os.path.expanduser(cand)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def claude_bin_or_raise(config=None):
    """``claude_bin`` but raising the operator-facing error when unresolved."""
    # Resolve it, or raise an error explaining where we looked.
    p = claude_bin(config)
    if not p:
        raise Exception(
            "'claude' binary not found. Looked on PATH (%s) and in: %s. Note the service "
            "runs as its own user with systemd's minimal PATH, so a binary that works in "
            "your shell may still be invisible here — set 'claude_binary' in Settings to "
            "the absolute path, or symlink it into /usr/local/bin."
            % (os.environ.get("PATH", "") or "unset", ", ".join(_CLAUDE_FALLBACK_PATHS)))
    return p


def _is_copilot(provider):
    """True for any GitHub Copilot provider (``copilot``, ``copilot2``, …)."""
    # Prefix match on the provider name.
    return (provider or "").lower().strip().startswith("copilot")


def _copilot_headers(bearer):
    """Headers the Copilot API requires (it rejects requests without the editor +
    integration identifiers)."""
    # Bearer token plus the editor and integration headers.
    return {
        "Authorization": f"Bearer {bearer}",
        "Content-Type": "application/json",
        "Editor-Version": COPILOT_EDITOR_VERSION,
        "Editor-Plugin-Version": COPILOT_PLUGIN_VERSION,
        "Copilot-Integration-Id": "vscode-chat",
        "User-Agent": "GitHubCopilotChat/0.22.0",
    }


class CopilotTokenRateLimited(Exception):
    """The Copilot token exchange answered 429: the account is alive but throttled."""


def _copilot_api_token(gh_token):
    """Exchange the stored GitHub OAuth token for a short-lived Copilot API token,
    cached until ~1 min before expiry. Raises on failure (e.g. no Copilot subscription)."""
    # Need a GitHub token.
    if not gh_token:
        raise Exception("Copilot not authenticated — sign in with GitHub (device flow) first.")
    # Use the cached token if it has more than a minute left.
    with _COPILOT_TOKEN_LOCK:
        cached = _COPILOT_TOKEN_CACHE.get(gh_token)
        if cached and cached[1] - 60 > time.time():
            return cached[0]
    # Otherwise exchange the GitHub token for a new one.
    resp = requests.get(COPILOT_TOKEN_URL, headers={
        "Authorization": f"token {gh_token}",
        "Editor-Version": COPILOT_EDITOR_VERSION,
        "User-Agent": "GitHubCopilotChat/0.22.0",
    }, timeout=20)
    if resp.status_code == 429:
        raise CopilotTokenRateLimited(f"Copilot token exchange rate-limited (429): {resp.text[:200]}")
    if resp.status_code != 200:
        raise Exception(f"Copilot token exchange failed ({resp.status_code}): {resp.text[:200]} "
                        "— is a GitHub Copilot subscription active for this account?")
    # Read the token and expiry (default about 25 minutes).
    data = resp.json()
    token = data.get("token")
    expires = int(data.get("expires_at") or (time.time() + 1500))
    if not token:
        raise Exception("Copilot token exchange returned no token.")
    # Cache it.
    with _COPILOT_TOKEN_LOCK:
        _COPILOT_TOKEN_CACHE[gh_token] = (token, expires)
    return token


#: Pool tasks an entry may use as its model (the hub's AppBuilder work rule must allow each).
LM_POOL_TASKS = ("scout", "summary", "pr_summary", "coding", "reasoning", "review", "review_deep", "orchestrator")


def _is_lm_pool(provider):
    """True for the LM worker-pool provider (``lm_pool``).

    The pool is reached through the hub (LLM_COMPLETE), not an HTTP endpoint; an
    entry's model is the pool task name (scout, review, coding, ...)."""
    return (provider or "").lower().strip() == "lm_pool"


def _provider_is_nokey(provider):
    """True when ``provider`` authenticates without an API key: claude_cli (session
    auth), LM Studio and self-hosted Ollama (local/LAN servers). Ollama Cloud is
    explicitly excluded — it is the one ``ollama*`` slot that DOES need a key, and
    treating it as no-key would mark a key-less cloud slot 'configured' only for
    every call to 401."""
    # claude_cli, LM Studio and self-hosted Ollama need no key.
    return (provider == "claude_cli"
            or _is_lm_pool(provider)
            or _is_lmstudio(provider)
            or (_is_ollama(provider) and not _is_ollama_cloud(provider)))


def _provider_configured(provider, key, model):
    """A provider is usable when it has a model, and either an API key or is a no-key
    provider (claude_cli session auth, LM Studio / self-hosted Ollama). Centralizes
    the no-key exception so every configured-check site agrees on what "configured"
    means."""
    # Needs a model, and a key unless the provider needs none.
    return bool(model and (key or _provider_is_nokey(provider)))


def _record_provider_result(n, status, reason=""):
    """Record the last failover outcome for provider slot n.

    Surfaces silent skips (e.g. ``not_configured``) and per-provider failure reasons in
    the Diagnostics panel so they are visible without reading CLI logs. Best-effort:
    never raises into the failover path.
    """
    # Save the status, reason and time for this slot.
    try:
        main.state["provider_last_result"][n] = {
            "status": status,
            "reason": (str(reason)[:300]) if reason else "",
            "at": datetime.now().isoformat(),
        }
    except Exception:
        pass


def _find_claude_cli_slot(config):
    """Return the first usable claude_cli slot (1-4), or None."""
    # Check slots 1-4.
    for n in (1, 2, 3, 4):
        provider, key, model, _ = _get_provider_config(n, config)
        if provider == "claude_cli" and _provider_configured(provider, key, model):
            return n
    return None


# Task kinds and slot numbers for the code, log and review pools.
#: Task kinds that are LOG analysis rather than code work. Log review wants a
#: different model from code repair — summarising noisy operational text is not
#: the same job as writing a patch — so it gets its own provider pool instead of
#: competing for the code slots.
_LOG_TASK_KINDS = frozenset({"log_review", "log_analysis"})
#: Slots 1-4 serve code work (build / review / triage). Slots 5-6 are reserved
#: for log analysis and are NEVER used for code, so a model chosen for reading
#: logs can't be dragged into writing a fix.
_CODE_SLOTS = (1, 2, 3, 4)
_LOG_SLOTS = (5, 6)
#: Slots 7-8 are the REVIEW pool: judging a fix wants the strongest model
#: available, but a strong model on a code slot also gets spent on triage,
#: file identification and PR summaries — minor work that a cheap model does
#: just as well. Keeping review on its own pool makes those models structurally
#: unreachable from that work rather than merely discouraged.
_REVIEW_SLOTS = (7, 8)
#: Tasks that are a judgement call on someone else's output, not production of
#: it. Both are worth a strong model; neither is high-volume.
_REVIEW_TASK_KINDS = frozenset({"review", "pr_confidence"})
#: Every slot the app knows about — circuit breakers and rate limiters are keyed
#: over this, not over a hardcoded 1-4.
_ALL_SLOTS = _CODE_SLOTS + _LOG_SLOTS + _REVIEW_SLOTS


# Cache of model lists, how long entries last, and its lock.
#: Live model catalogue per (provider, base_url), so routing can check whether a
#: model actually EXISTS on this account before spending a call on it. Cached:
#: the listing is a network round-trip and routing runs on every task.
_MODEL_CATALOG: "dict" = {}
_MODEL_CATALOG_TTL_S = 3600
_MODEL_CATALOG_LOCK = threading.Lock()


def _live_models(provider, api_key, base_url):
    """Model names this provider/account can actually serve, or None if unknown.

    None means "could not determine" (no network, no key, provider has no listing
    endpoint) and callers MUST treat it as "do not block" — refusing to route on
    a failed lookup would be worse than the 404 it is trying to avoid.
    """
    # Return the cached list if still fresh.
    key = ((provider or "").lower().strip(), (base_url or "").strip())
    now = time.time()
    with _MODEL_CATALOG_LOCK:
        hit = _MODEL_CATALOG.get(key)
        if hit and (now - hit[0]) < _MODEL_CATALOG_TTL_S:
            return hit[1]
    # Otherwise fetch the provider's model names.
    try:
        # Lazy import: workers imports llm_client, so a module-level import here
        # would be a cycle.
        from workers import _fetch_models_for_provider
        res = _fetch_models_for_provider(provider, api_key, base_url) or {}
        names = {m.get("name") for m in (res.get("models") or []) if m.get("name")}
        names = names or None          # empty list == could not determine
    except Exception as e:  # noqa: BLE001 — never let a lookup break routing
        logger.debug("live model lookup failed for %s: %s", provider, e)
        names = None
    # Cache the result, even None.
    with _MODEL_CATALOG_LOCK:
        _MODEL_CATALOG[key] = (now, names)
    return names


# Dead routed models and their lock.
#: Routed models that have 404'd for a provider — (provider, model) pairs.
#: A router tier default the account cannot reach 404s on EVERY task of that
#: tier. The retry-on-configured-model fallback below keeps the work flowing, but
#: without remembering the failure every single small-tier task pays a wasted
#: round-trip to the same dead model first. Remembered process-wide (cleared on
#: restart, which is also when config/model access may have changed).
_ROUTED_404: "set" = set()
_ROUTED_404_LOCK = threading.Lock()


def _routed_model_dead(provider, model) -> bool:
    """True if this (provider, model) has already returned 404 when routed to."""
    # Missing names never count as dead.
    if not provider or not model:
        return False
    with _ROUTED_404_LOCK:
        return ((provider or "").lower().strip(), model) in _ROUTED_404


def _mark_routed_model_dead(provider, model) -> None:
    """Remember that this (provider, model) returned 404."""
    # Ignore missing names.
    if not provider or not model:
        return
    with _ROUTED_404_LOCK:
        _ROUTED_404.add(((provider or "").lower().strip(), model))


def _get_provider_config(n, config):
    """Return (provider, api_key, model, base_url) for slot n.

    Supports the new vault-based config (llm_credentials + llm_entries + llm_slots)
    with a transparent fallback to the legacy flat LLM_PROVIDER_N / LLM_API_KEY_N keys.
    """
    # New config: find the entry assigned to this slot.
    slots = config.get("llm_slots") or {}
    entry_id = slots.get(str(n))
    if entry_id:
        entries_list = config.get("llm_entries") or []
        credentials = config.get("llm_credentials") or {}
        entry = next((e for e in entries_list if e.get("id") == entry_id), None)
        if entry:
            # Read provider and model, and the provider's shared credentials.
            provider = (entry.get("provider") or "openai").lower().strip()
            model = (entry.get("model") or "").strip()
            cred = credentials.get(provider) or {}
            # Per-ENTRY base_url/api_key take precedence over the shared per-provider
            # credential, so multiple entries of the same provider can target
            # different endpoints — e.g. three `ollama` entries pointing at local CPU
            # (localhost), a remote-GPU box on the LAN, and Ollama Cloud. Falls back
            # to the shared credential when the entry doesn't override.
            api_key = (entry.get("api_key") or cred.get("api_key") or "").strip()
            base_url = (entry.get("base_url") or cred.get("base_url") or "").strip()
            return provider, api_key, model, base_url

    # Legacy flat config fallback.
    provider = (config.get(f"LLM_PROVIDER_{n}") or os.getenv(f"LLM_PROVIDER_{n}", "openai")).lower().strip()
    api_key = (config.get(f"LLM_API_KEY_{n}") or os.getenv(f"LLM_API_KEY_{n}", "")).strip()
    model = (config.get(f"LLM_MODEL_{n}") or os.getenv(f"LLM_MODEL_{n}", "")).strip()
    base_url = (config.get(f"LLM_BASE_URL_{n}") or os.getenv(f"LLM_BASE_URL_{n}", "")).strip()
    return provider, api_key, model, base_url


def _get_provider_rpm(n, config):
    """Return RPM cap for slot n, from vault entry or legacy LLM_RPM_N key."""
    # Use the slot's entry rpm if there is one, else the legacy key.
    slots = config.get("llm_slots") or {}
    entry_id = slots.get(str(n))
    if entry_id:
        for e in (config.get("llm_entries") or []):
            if e.get("id") == entry_id:
                return int(e.get("rpm") or 0)
    return int(config.get(f"LLM_RPM_{n}") or 0)


def _parse_retry_after(retry_after_header, backoff_base, backoff_max, attempt):
    """Parse a Retry-After header into a wait time in seconds."""
    # Retry-After may be seconds or an HTTP date; cap it at backoff_max.
    if retry_after_header:
        try:
            return min(float(retry_after_header), backoff_max)
        except ValueError:
            try:
                from email.utils import parsedate_to_datetime
                retry_date = parsedate_to_datetime(retry_after_header)
                if retry_date:
                    wait = retry_date.timestamp() - datetime.now().timestamp()
                    return min(max(0, wait), backoff_max)
            except Exception:
                pass
    # No header: exponential backoff with jitter.
    return min(backoff_base ** attempt, backoff_max) * random.uniform(0.5, 1.0)


# Gemini's function-calling `parameters` accepts only an OpenAPI-3.0 subset —
# NOT full JSON Schema. Keys like `$schema`, `additionalProperties`,
# `propertyNames`, `const`, and `exclusiveMinimum` make the API 400 ("Unknown
# name ... Cannot find field"), and an array-valued `type` (e.g.
# ``["string","null"]``) 400s with "Proto field is not repeating, cannot start
# list" — both took down every tool-using call routed to Gemini. Recursively
# strip the unsupported keys, collapse a union `type` list to a single string
# (+ `nullable`), and translate the constructs with a direct equivalent
# (`const X` -> `enum: [X]`; `oneOf`/`allOf` -> `anyOf`) so the same tool schema
# that OpenAI/Anthropic accept verbatim also works on Gemini.
_GEMINI_SCHEMA_DROP_KEYS = frozenset({
    "$schema", "$id", "$ref", "$defs", "$comment", "definitions",
    "additionalProperties", "unevaluatedProperties", "propertyNames",
    "patternProperties", "dependencies", "dependentSchemas", "dependentRequired",
    "not", "if", "then", "else", "additionalItems", "unevaluatedItems",
    "contains", "minContains", "maxContains", "prefixItems", "readOnly",
    "writeOnly", "deprecated", "examples", "const",
    # Numeric validators Gemini's OpenAPI subset rejects (it keeps only
    # minimum/maximum): exclusive bounds and multipleOf 400 as unknown fields.
    "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
})


def _gemini_type(v):
    """Collapse a JSON-Schema `type` to what Gemini accepts: a single string.

    Gemini rejects an array-valued `type` ("Proto field is not repeating").
    Returns ``(type_str_or_None, nullable)`` — the first non-"null" member and
    whether "null" was among the members (surfaced as OpenAPI `nullable`)."""
    # A list: take the first non-null type and note whether null was present.
    if isinstance(v, (list, tuple)):
        nullable = "null" in v
        non_null = [t for t in v if t != "null"]
        return (non_null[0] if non_null else None), nullable
    return v, False


def _sanitize_gemini_schema(node):
    """Return a copy of a JSON-Schema node keeping only Gemini-accepted fields."""
    # Recurse into lists; leave scalars alone.
    if isinstance(node, list):
        return [_sanitize_gemini_schema(n) for n in node]
    if not isinstance(node, dict):
        return node
    # Copy each key, dropping or translating the ones Gemini rejects.
    out = {}
    for k, v in node.items():
        if k in _GEMINI_SCHEMA_DROP_KEYS:
            # `const` has a direct Gemini equivalent: a single-value enum.
            if k == "const":
                out["enum"] = [v]
            continue
        if k == "type":
            # A union `type` (e.g. ["string","null"]) must become a single
            # string; a present "null" member maps to OpenAPI `nullable`.
            t, nullable = _gemini_type(v)
            if t is not None:
                out["type"] = t
            if nullable:
                out["nullable"] = True
        elif k in ("oneOf", "allOf"):
            # Gemini only understands anyOf; treat the alternatives as such.
            out["anyOf"] = [_sanitize_gemini_schema(n) for n in (v or [])]
        elif k == "properties" and isinstance(v, dict):
            out[k] = {pk: _sanitize_gemini_schema(pv) for pk, pv in v.items()}
        # Recurse into nested values.
        elif isinstance(v, (dict, list)):
            out[k] = _sanitize_gemini_schema(v)
        else:
            out[k] = v
    return out


def _tool_spec(t):
    """Normalize one tool entry to its flat {name, description, parameters} spec.

    Two shapes coexist in the codebase: the legacy flat one (chat.py's
    CHAT_TOOLS: {"name": ..., "description": ..., "parameters": ...}) and the
    standard OpenAI-nested one (fix_engine.py's _REVIEW_TOOLS:
    {"type": "function", "function": {"name": ..., ...}} — the shape Ollama's
    API itself expects, since _request_ollama passes `tools` through as-is).
    The converters below used to assume only the flat shape and did `t["name"]`
    directly, which KeyError'd('name') on every nested tool — breaking every
    non-Ollama reviewer (copilot, openai, anthropic, google) whenever the PR
    pre-review panel's fetch_repo_file tool was in play (ab#727)."""
    # Unwrap the nested "function" shape.
    fn = t.get("function")
    return fn if isinstance(fn, dict) else t


def _tools_to_openai(tools):
    """Convert either tool-schema shape (see _tool_spec) to OpenAI function-calling format."""
    # Wrap each tool in OpenAI's function format.
    return [
        {"type": "function", "function": {"name": (fn := _tool_spec(t)).get("name", ""),
                                          "description": fn.get("description", ""),
                                          "parameters": fn.get("parameters", {})}}
        for t in (tools or [])
    ]


def _tools_to_anthropic(tools):
    """Convert either tool-schema shape (see _tool_spec) to Anthropic tool format."""
    # Use Anthropic's input_schema field.
    return [
        {"name": (fn := _tool_spec(t)).get("name", ""), "description": fn.get("description", ""),
         "input_schema": fn.get("parameters", {"type": "object", "properties": {}, "required": []})}
        for t in (tools or [])
    ]


def _tools_to_responses(tools):
    """Convert either tool-schema shape (see _tool_spec) to Responses API format.

    The Responses API takes FLAT entries -- name/description/parameters sit
    directly on the tool object rather than nested under a "function" key as
    chat/completions requires. Sending the nested shape is rejected outright.
    """
    # Flat function entries.
    return [
        {"type": "function", "name": (fn := _tool_spec(t)).get("name", ""),
         "description": fn.get("description", ""),
         "parameters": fn.get("parameters", {})}
        for t in (tools or [])
    ]


def _responses_tool_calls(data):
    """Tool calls from a Responses API body, in this codebase's internal shape.

    `output` is a LIST OF ITEMS (see _responses_output_text): the function calls
    are {"type": "function_call"} entries sitting alongside reasoning/message
    items, and they carry `call_id`/`name`/`arguments` flat rather than nested.
    Returns None rather than [] when there are none, because the caller uses
    "no tool calls" to decide the turn is final.
    """
    # Need a dict with an output list.
    if not isinstance(data, dict):
        return None
    out = data.get("output")
    if not isinstance(out, list):
        return None
    # Collect each function_call item in our shape.
    calls = []
    for i, item in enumerate(out):
        if not isinstance(item, dict) or item.get("type") != "function_call":
            continue
        calls.append({
            "id": item.get("call_id") or item.get("id") or "call_%d" % i,
            "function": {"name": item.get("name") or "",
                         "arguments": item.get("arguments") or "{}"},
        })
    return calls or None


def _to_openai_messages(messages):
    """Adapt internal messages for the OpenAI API (normalises tool roles and tool_calls)."""
    # Convert each message by role.
    result = []
    for m in messages:
        role = m.get("role")
        # Tool results need a tool_call_id.
        if role == "tool":
            result.append({
                "role": "tool",
                "tool_call_id": m.get("tool_call_id") or m.get("name") or "unknown",
                "content": m.get("content") or "",
            })
        # Assistant tool calls need an id and JSON-string arguments.
        elif role == "assistant" and m.get("tool_calls"):
            tcs = []
            for idx, tc in enumerate(m["tool_calls"]):
                fn = tc.get("function") or {}
                args = fn.get("arguments") or {}
                if isinstance(args, dict):
                    args = json.dumps(args)
                tcs.append({
                    "id": tc.get("id") or f"call_{fn.get('name', 'unknown')}_{idx}",
                    "type": "function",
                    "function": {"name": fn.get("name") or "", "arguments": args},
                })
            result.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": tcs})
        # Everything else: role and content.
        else:
            result.append({"role": role, "content": m.get("content") or ""})
    return result


def _to_anthropic_messages(messages):
    """Convert internal messages to Anthropic format. Returns (system_str, messages_list)."""
    # Collect system text separately and convert the rest.
    system = ""
    converted = []
    i = 0
    while i < len(messages):
        m = messages[i]
        role = m.get("role")
        if role == "system":
            system += ("\n" if system else "") + (m.get("content") or "")
            i += 1
            continue
        # Assistant: text plus a tool_use block per tool call.
        if role == "assistant":
            content = m.get("content") or ""
            tcs = m.get("tool_calls") or []
            if tcs:
                parts = []
                if content:
                    parts.append({"type": "text", "text": content})
                for tc in tcs:
                    fn = tc.get("function") or {}
                    args = fn.get("arguments") or {}
                    # Arguments may be a JSON string; parse them.
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    parts.append({
                        "type": "tool_use",
                        "id": tc.get("id") or f"toolu_{uuid.uuid4().hex[:8]}",
                        "name": fn.get("name") or "",
                        "input": args,
                    })
                converted.append({"role": "assistant", "content": parts})
            else:
                converted.append({"role": "assistant", "content": content})
            i += 1
        # Group consecutive tool results into one user message.
        elif role == "tool":
            tool_results = []
            while i < len(messages) and messages[i].get("role") == "tool":
                tm = messages[i]
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tm.get("tool_call_id") or tm.get("name") or "unknown",
                    "content": tm.get("content") or "",
                })
                i += 1
            # Merge into a preceding user block list if there is one.
            if converted and converted[-1].get("role") == "user" and isinstance(converted[-1].get("content"), list):
                converted[-1]["content"].extend(tool_results)
            else:
                converted.append({"role": "user", "content": tool_results})
        # Everything else: role and content.
        else:
            converted.append({"role": role, "content": m.get("content") or ""})
            i += 1
    return system, converted


def _to_google_contents(messages):
    """Convert internal messages to Google Gemini contents format. Returns (system_text, contents)."""
    # Collect system text separately and convert the rest.
    system_text = ""
    contents = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            system_text += ("\n" if system_text else "") + (m.get("content") or "")
            continue
        # Assistant becomes "model", with functionCall parts for tool calls.
        if role == "assistant":
            tcs = m.get("tool_calls") or []
            if tcs:
                parts = []
                if m.get("content"):
                    parts.append({"text": m["content"]})
                for tc in tcs:
                    fn = tc.get("function") or {}
                    args = fn.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    parts.append({"functionCall": {"name": fn.get("name") or "", "args": args}})
                contents.append({"role": "model", "parts": parts})
            else:
                contents.append({"role": "model", "parts": [{"text": m.get("content") or ""}]})
        # Tool results become functionResponse parts.
        elif role == "tool":
            contents.append({"role": "user", "parts": [{"functionResponse": {
                "name": m.get("name") or m.get("tool_call_id") or "unknown",
                "response": {"content": m.get("content") or ""},
            }}]})
        elif role == "user":
            contents.append({"role": "user", "parts": [{"text": m.get("content") or ""}]})
    return system_text, contents


def validate_llm_config_on_startup():
    """Validates that at least one LLM provider is fully configured."""
    # Check slots 1 and 2.
    config = load_config()
    ok = False
    for n in (1, 2):
        provider, api_key, model, _ = _get_provider_config(n, config)
        # claude_cli, lmstudio and SELF-HOSTED ollama don't need an API key
        # (session auth / local server); Ollama Cloud does — see _provider_is_nokey.
        if _provider_configured(provider, api_key, model):
            logger.info(f"LLM Provider {n}: provider={provider!r} model={model!r} — configured.")
            ok = True
        else:
            logger.info(f"LLM Provider {n}: not fully configured (provider={provider!r} model={model!r} key_set={bool(api_key)}).")
    # Neither configured: log setup instructions.
    if not ok:
        logger.warning(
            "\n" + "=" * 78 + "\n"
            "!!  LLM CONFIGURATION WARNING  !!\n"
            "Neither LLM provider is fully configured.\n"
            "HOW TO FIX:\n"
            "  1. Open the AppBuilder dashboard: https://<this-host>/settings\n"
            "  2. Set LLM_PROVIDER_1, LLM_API_KEY_1, and LLM_MODEL_1\n"
            "  3. Optionally set LLM_PROVIDER_2, LLM_API_KEY_2, LLM_MODEL_2 for failover.\n"
            + "=" * 78
        )
    return ok

# ============================================================================
# LLM Circuit Breaker & Credit-Exhaustion Tracker
# ============================================================================

class LLMCreditExhausted(Exception):
    """Raised immediately (no retry) when a provider signals billing/credit exhaustion."""
    def __init__(self, status_code, body, provider):
        """Record the status code, response body and provider."""
        # Keep the details for callers.
        self.status_code = status_code
        self.body = body
        self.provider = provider
        super().__init__(f"Provider '{provider}' credit exhausted (HTTP {status_code}): {body[:200]}")


class LlmHumanEscalationNeeded(Exception):
    """Raised by _call_llm_with_requirements instead of silently falling to the
    rule-based safety floor, when the caller's requirements.must_escalate_to_human
    is True and select_model() found NOTHING that satisfies them (every tier
    exhausted). Only one call site opts into this today (fix_engine.py's fix
    generation, per the LLM Selection Redesign plan's requirement table) — every
    other requirements= call site still falls through to the safety floor
    exactly as before. Distinguishes "nothing capable enough exists right now"
    (terminal, should surface to a human) from "nothing at all is configured"
    (the existing bare "No LLM providers configured" exception)."""
    pass


# Message phrases that mean credits or quota ran out.
_CREDIT_MSG_KEYWORDS = frozenset({
    "credit balance is too low", "credit balance too low",
    "insufficient credits", "insufficient_quota",
    "billing_hard_limit_reached", "billing not enabled",
    "quota exceeded", "out of credits", "payment required",
    "upgrade or purchase credits",
})

def _is_credit_exhaustion(status_code, body_text, provider):
    """Return True if the HTTP error indicates billing/quota exhaustion, not just rate limiting.

    Provider-specific signals:
      All            — HTTP 402 Payment Required
      OpenAI/Ollama  — error.code/type in {insufficient_quota, billing_hard_limit_reached}
      Anthropic      — error.type in {credit_balance_too_low, billing_error}
                       OR any error message containing credit/billing keywords
                       (Anthropic wraps credit errors as invalid_request_error)
      Google         — RESOURCE_EXHAUSTED with billing/quota keyword in message
    """
    # 402 always means billing.
    if status_code == 402:
        return True

    # Parse the error body, if JSON.
    try:
        body = json.loads(body_text) if body_text else {}
    except Exception:
        body = {}

    # Provider name and error message.
    p = (provider or "openai").lower().strip()
    err = body.get("error") if isinstance(body.get("error"), dict) else {}
    err_msg = (err.get("message") or "").lower()

    # OpenAI-compatible providers: error codes, types or message phrases.
    if p in ("openai", "ollama", "openrouter", "nvidia"):
        if err.get("code") in {"insufficient_quota", "billing_hard_limit_reached"}:
            return True
        if err.get("type") in {"insufficient_quota", "billing_not_active"}:
            return True
        # OpenAI-compat providers sometimes put it in the message too. OpenRouter
        # proxies whichever upstream backend it routed to, so its error body
        # shape varies — the universal HTTP 402 check above already covers
        # OpenRouter's own "Insufficient credits" response; this keyword
        # fallback catches a proxied upstream credit error surfaced at a
        # different status code.
        if any(k in err_msg for k in _CREDIT_MSG_KEYWORDS):
            return True

    if p == "anthropic":
        # Anthropic sometimes uses credit_balance_too_low as error.type directly,
        # but also wraps it as invalid_request_error with the reason in the message.
        if err.get("type") in {"credit_balance_too_low", "billing_error"}:
            return True
        if body.get("type") in {"credit_balance_too_low", "billing_error"}:
            return True
        if any(k in err_msg for k in _CREDIT_MSG_KEYWORDS):
            return True

    # Google: RESOURCE_EXHAUSTED mentioning quota or billing.
    if p == "google":
        if err.get("status") == "RESOURCE_EXHAUSTED":
            msg = (err.get("message") or "").lower()
            if any(k in msg for k in ("quota", "billing", "budget", "credit", "payment")):
                return True

    return False


# Per-provider 1-hour credit-exhaustion cooldown (independent of the global rate-limit CB)
_PROVIDER_CREDIT_CB_LOCK = threading.Lock()
# Keyed by SLOT, but each entry records the PROVIDER that earned it. A slot is a
# position an operator can reassign at any time, so a cooldown that outlives the
# provider which caused it is simply wrong: swapping slot 1 from google (429ed,
# 60-min credit cooldown) to a local ollama left the local model — which has no
# credits and cannot be rate-limited — sitting out the remainder of Google's
# penalty, logged as "Provider 1 (ollama) skipped ... (tripped by: Provider
# 'google' credit exhausted)". _provider_credit_cb_remaining voids the cooldown
# when the occupant changes.
_PROVIDER_CREDIT_CB = {
    n: {"cooldown_until": 0.0, "tripped_at": None, "reason": None, "cause": None,
        "provider": None}
    for n in _ALL_SLOTS
}
# Cooldown lengths.
_CREDIT_COOLDOWN_SECONDS = 3600   # 1 hour for credit exhaustion
_RATELIMIT_COOLDOWN_SECONDS = 600  # 10 minutes for sustained 429 storms
_OPENROUTER_FREE_COOLDOWN_SECONDS = 300      # 5 minutes default for exhausted OpenRouter :free model
_OPENROUTER_FREE_MIN_COOLDOWN_SECONDS = 60   # 1 minute floor
_OPENROUTER_FREE_MAX_COOLDOWN_SECONDS = 900  # 15 minute cap so AB retries OpenRouter :free promptly
_OPENROUTER_FREE_MAX_ATTEMPTS = 4            # cap :free rotation per call before LM-worker fallback


def provider_priority_order(config):
    """The configured free-pool provider priority — ("free_cloud", "lm_pool") or
    ("lm_pool", "free_cloud") — or () when the setting is absent/invalid.

    Backward compatible: () means the picker keeps its legacy performance
    ordering (and the legacy ``openrouter_free_first`` knob keeps governing the
    free-first shortcuts). See config_store.normalize_provider_priority_order."""
    return config_store.normalize_provider_priority_order((config or {}).get("provider_priority_order"))


def openrouter_free_first_enabled(config):
    """True unless the operator explicitly disabled OpenRouter :free-first routing."""
    return bool((config or {}).get("openrouter_free_first", True))


def _openrouter_free_max_attempts(config):
    """Maximum OpenRouter :free candidates tried per call before falling back to LM workers."""
    try:
        return max(1, int((config or {}).get("openrouter_free_max_attempts", _OPENROUTER_FREE_MAX_ATTEMPTS)))
    except (TypeError, ValueError):
        return _OPENROUTER_FREE_MAX_ATTEMPTS


def _is_openrouter_account_402(ce):
    """True when an OpenRouter LLMCreditExhausted signals an account-wide HTTP 402."""
    if getattr(ce, "status_code", None) == 402:
        return True
    msg = str(ce or "").lower()
    return (bool(re.search(r"\bhttp\s*402\b", msg))
            or "payment required" in msg
            or "negative balance" in msg
            or "insufficient credits" in msg)


def _is_openrouter_free_model(provider, model, caps=None):
    """True when (provider, model) is an OpenRouter free-tier model."""
    if (provider or "").lower().strip() != "openrouter":
        return False
    if isinstance(caps, dict) and caps.get("cost_tier") == "free":
        return True
    m = (model or "").lower().strip()
    return m.endswith(":free") or m == "openrouter/free"


def _openrouter_free_cooldown_s(err_str=""):
    """Short bounded cooldown for an exhausted OpenRouter :free model (Retry-After or 5m, capped 15m)."""
    m = re.search(r"retry[- ]?after[\"' :=]+(\d+(?:\.\d+)?)", str(err_str or ""), re.IGNORECASE)
    if m:
        try:
            secs = float(m.group(1))
            return max(_OPENROUTER_FREE_MIN_COOLDOWN_SECONDS,
                       min(secs, _OPENROUTER_FREE_MAX_COOLDOWN_SECONDS))
        except (TypeError, ValueError):
            pass
    return _OPENROUTER_FREE_COOLDOWN_SECONDS


def _provider_credit_cb_trip(n, reason, duration_s=None, cause="credit", provider=None):
    """Put slot n into cooldown (credit exhaustion or a rate-limit storm), unless the provider is a
    self-hosted server. Records who caused it so a later provider swap voids the cooldown.
    """
    # A self-hosted server has no billing to exhaust and no quota to exceed, so a
    # CREDIT cooldown on one is always a mistake — either mis-attributed from
    # another provider or a misread error body. Parking a local model for an hour
    # over "credit" removes the one provider that is always available, exactly
    # when the paid ones are rate-limited and it is needed most. Rate-limit trips
    # are still honoured: a local server under load can legitimately push back.
    if cause == "credit" and provider and _provider_is_nokey(provider):
        logger.warning(
            "Ignoring CREDIT cooldown for provider %s (%s): it is a local/no-key "
            "provider with no billing to exhaust. Reason was: %s",
            n, provider, str(reason)[:160])
        return
    # Cooldown end time (default one hour).
    secs = duration_s if duration_s is not None else _CREDIT_COOLDOWN_SECONDS
    cd = time.time() + secs
    # Record the cooldown and its cause.
    with _PROVIDER_CREDIT_CB_LOCK:
        _PROVIDER_CREDIT_CB[n]["cooldown_until"] = cd
        _PROVIDER_CREDIT_CB[n]["tripped_at"] = datetime.now().isoformat()
        _PROVIDER_CREDIT_CB[n]["reason"] = reason
        _PROVIDER_CREDIT_CB[n]["cause"] = cause
        # Bind the penalty to its owner so reassigning the slot clears it.
        _PROVIDER_CREDIT_CB[n]["provider"] = provider
    # Log it: a warning for rate limits, an error for credit.
    until_str = datetime.fromtimestamp(cd).strftime("%H:%M:%S")
    if cause == "rate_limit":
        logger.warning(
            f"Provider {n} RATE-LIMITED — pausing for {secs//60} min "
            f"(until ~{until_str}). Reason: {reason}"
        )
    else:
        logger.error(
            f"Provider {n} CREDIT EXHAUSTED — pausing for {secs//60} min "
            f"(until ~{until_str}). Reason: {reason}"
        )


def _provider_credit_cb_remaining(n, provider=None):
    """Seconds remaining on credit/rate-limit cooldown for provider n (0 if clear).

    ``provider`` is the slot's CURRENT occupant. If it differs from the one that
    tripped the cooldown, the slot was reassigned and the penalty no longer
    applies — clear it and report 0 rather than punishing the new provider for
    the old one's quota.
    """
    # Clear the cooldown if a different provider now holds the slot.
    with _PROVIDER_CREDIT_CB_LOCK:
        entry = _PROVIDER_CREDIT_CB[n]
        owner = entry.get("provider")
        if (provider and owner and provider != owner
                and entry["cooldown_until"] > time.time()):
            logger.info(
                "Provider %s reassigned %s -> %s; clearing the %s cooldown it "
                "inherited (cooldowns follow the provider, not the slot).",
                n, owner, provider, entry.get("cause") or "credit")
            entry.update({"cooldown_until": 0.0, "tripped_at": None,
                          "reason": None, "cause": None, "provider": None})
            return 0.0
        # Otherwise the seconds left.
        return max(0.0, entry["cooldown_until"] - time.time())


def _provider_credit_cb_snapshot():
    """Cooldown state for every slot, for the dashboard."""
    # Build one entry per slot.
    result = {}
    with _PROVIDER_CREDIT_CB_LOCK:
        # _ALL_SLOTS: the map is keyed over every slot, and the dashboard reads
        # this per slot. Reporting only 1-4 left a log or review slot sitting in
        # a credit cooldown with nothing on screen to say so.
        for n in _ALL_SLOTS:
            rem = max(0.0, _PROVIDER_CREDIT_CB[n]["cooldown_until"] - time.time())
            result[n] = {
                "active": rem > 0,
                "cooldown_remaining_s": rem,
                "cooldown_remaining_min": round(rem / 60, 1),
                "tripped_at": _PROVIDER_CREDIT_CB[n]["tripped_at"],
                "reason": _PROVIDER_CREDIT_CB[n]["reason"],
                "cause": _PROVIDER_CREDIT_CB[n]["cause"],
            }
    return result


def _any_provider_available(config):
    """Return (available: bool, soonest_free_s: float).

    available=True  → at least one configured provider is not in cooldown.
    soonest_free_s  → seconds until the soonest cooldown expires (0 if available).
    """
    # Track whether any slot is free and the soonest cooldown end.
    soonest = float("inf")
    any_free = False
    # Check slots 1-4.
    for n in (1, 2, 3, 4):
        provider, key, model, _ = _get_provider_config(n, config)
        configured = _provider_configured(provider, key, model)
        if not configured:
            continue  # not configured
        rem = _provider_credit_cb_remaining(n, provider)
        if rem <= 0:
            any_free = True
            soonest = 0.0
        else:
            soonest = min(soonest, rem)

    # Entry registry (the modern routable set). The 8 fixed provider slots are
    # retired — an operator may configure ONLY llm_entries, leaving the slot
    # loop above empty. Without this, the scheduler gate would report "no LLM
    # available" and defer every fix even though call_llm routes fine. Mirror
    # _enumerate_candidates' availability logic over the entries so this gate
    # matches what routing can actually reach.
    try:
        for cand in _enumerate_candidates(config):
            if cand.get("available"):
                any_free = True
                soonest = 0.0
                continue
            reason = cand.get("unavailable_reason")
            if reason == "credit_cooldown":
                rem = _cb_remaining(_ENDPOINT_CREDIT_CB, _endpoint_key(cand["provider"], cand["base_url"]))
            elif reason == "rate_limited":
                rem = _cb_remaining(_MODEL_RATE_CB, cand["key"])
            elif reason == "spend_gate":
                rem = ai_spend.seconds_left_today()
            else:
                rem = 0.0  # dead_model / unknown: not a timed recovery
            if rem > 0:
                soonest = min(soonest, rem)
    except Exception:
        logger.exception("_any_provider_available: entry enumeration failed")

    # Nothing configured: report 0.
    if soonest == float("inf"):
        soonest = 0.0  # no providers configured at all
    return any_free, soonest


# Global breaker state and its lock.
_LLM_CB_LOCK = threading.Lock()
# Trips are counted in TWO classes, because they mean opposite things and want
# opposite responses:
#   rate_limit — the provider answered 429/5xx. Backing off genuinely helps.
#   transient  — a timeout / connection drop. NOTHING was rate-limited; on a local
#                Ollama it means the model is too slow for LLM_TIMEOUT (too big a
#                num_ctx, CPU inference, swapping). Backing off does not help; the
#                fix is tuning or a smaller model.
# Folding both into consecutive_429s/total_429s reported "429" against a local
# server that never rate-limits anything, which sends you looking for a quota
# problem that does not exist. The 429 keys are RETAINED (same meaning, now
# rate-limit-only) so existing snapshot consumers keep working.
_LLM_CB = {
    "cooldown_until": 0.0,
    "consecutive_429s": 0,
    "total_429s": 0,
    "consecutive_transient": 0,
    "total_transient": 0,
    "last_trip_reason": None,
    "last_trip_time": None,
    "last_trip_kind": None,
    "last_trip_provider": None,
}

def _llm_cb_wait(provider=None):
    """Honour the global cooldown — but ONLY for the provider that caused it.

    This breaker paused every LLM thread regardless of which provider tripped it,
    so one unreachable endpoint stalled calls to all the others and defeated the
    failover it sits in front of: a local ollama that is simply down would delay
    the paid cloud slots that were about to serve the request. A provider's
    trouble is evidence about that provider, not about the others.

    Passing no provider preserves the old fleet-wide behaviour for callers that
    genuinely want it.
    """
    # Loop until the cooldown has passed.
    while True:
        with _LLM_CB_LOCK:
            cd = _LLM_CB["cooldown_until"]
            owner = _LLM_CB.get("last_trip_provider")
        # Different provider than the one being penalised → not our cooldown.
        if provider and owner and provider != owner:
            return
        # Done: add a short random delay so threads don't all start at once.
        remaining = cd - time.time()
        if remaining <= 0:
            time.sleep(random.uniform(0, 1.5))
            return
        # Wait in chunks of up to 5 seconds.
        sleep_chunk = min(remaining, 5.0)
        # Name the ACTUAL cause. This said "rate-limit cooldown" unconditionally,
        # so a local endpoint that was simply down reported a rate limit that no
        # one had imposed — the same conflation the split counters fixed on the
        # trip side.
        with _LLM_CB_LOCK:
            _kind = _LLM_CB.get("last_trip_kind") or "rate_limit"
        _why = "endpoint-unreachable" if _kind == "transient" else "rate-limit"
        logger.warning(
            f"LLM circuit breaker active — pausing {sleep_chunk:.1f}s "
            f"({remaining:.1f}s remaining) to respect the {_why} cooldown."
        )
        time.sleep(sleep_chunk)

def _llm_cb_trip(wait_time, reason="429", kind="rate_limit", provider=None):
    """Trip the global breaker. ``kind`` is 'rate_limit' (provider said 429/5xx) or
    'transient' (timeout / connection drop — nothing was rate-limited)."""
    # Clamp the wait, and choose which counters to bump.
    wait_time = max(0.5, min(wait_time, 3600.0))
    kind = "transient" if kind == "transient" else "rate_limit"
    _c_key = "consecutive_transient" if kind == "transient" else "consecutive_429s"
    _t_key = "total_transient" if kind == "transient" else "total_429s"
    # Extend the cooldown and record the trip.
    with _LLM_CB_LOCK:
        new_cd = max(_LLM_CB["cooldown_until"], time.time() + wait_time)
        _LLM_CB["cooldown_until"] = new_cd
        _LLM_CB[_c_key] += 1
        _LLM_CB[_t_key] += 1
        _LLM_CB["last_trip_reason"] = reason
        _LLM_CB["last_trip_kind"] = kind
        _LLM_CB["last_trip_provider"] = provider
        _LLM_CB["last_trip_time"] = datetime.now().isoformat()
        consecutive = _LLM_CB[_c_key]
        total = _LLM_CB[_t_key]
    # Log it with a hint about the likely cause.
    _label = "consecutive_timeouts" if kind == "transient" else "consecutive_429s"
    _tlabel = "total_timeouts" if kind == "transient" else "total_429s"
    if kind != "transient":
        _hint = ""
    elif any(t in str(reason) for t in ("ConnectionError", "NewConnectionError",
                                       "Connection refused", "RemoteDisconnected")):
        # Refused/closed means nothing is listening — model size and timeouts are
        # irrelevant, and pointing at them sends the operator tuning a server that
        # is not running.
        _hint = (" — nothing is LISTENING on that endpoint (is the server running? "
                 "e.g. `systemctl status ollama`); not a rate limit and not a "
                 "model-size problem")
    else:
        _hint = (" — the endpoint did not answer in time; nothing was rate-limited "
                 "(check LLM_TIMEOUT / ollama_num_ctx / model size)")
    logger.warning(
        f"LLM circuit breaker TRIPPED for {wait_time:.1f}s (reason={reason}){_hint}. "
        f"{_label}={consecutive}, {_tlabel}={total}. "
        f"All LLM threads will pause."
    )

def _llm_cb_reset():
    """Clear the consecutive failure counters after a successful request."""
    # Only log and reset if there were consecutive failures.
    with _LLM_CB_LOCK:
        if _LLM_CB["consecutive_429s"] > 0 or _LLM_CB["consecutive_transient"] > 0:
            logger.info(
                f"LLM circuit breaker reset after successful request "
                f"(was consecutive_429s={_LLM_CB['consecutive_429s']}, "
                f"total_429s={_LLM_CB['total_429s']}, "
                f"consecutive_timeouts={_LLM_CB['consecutive_transient']}, "
                f"total_timeouts={_LLM_CB['total_transient']})."
            )
            _LLM_CB["consecutive_429s"] = 0
            _LLM_CB["consecutive_transient"] = 0

def _llm_cb_snapshot():
    """Current state of the global breaker, for the dashboard."""
    # Read the state under the lock.
    with _LLM_CB_LOCK:
        cd = _LLM_CB["cooldown_until"]
        return {
            "active": cd > time.time(),
            "cooldown_remaining_s": max(0, cd - time.time()),
            "consecutive_429s": _LLM_CB["consecutive_429s"],
            "total_429s": _LLM_CB["total_429s"],
            # Timeouts/connection drops, counted apart from real rate limits.
            "consecutive_timeouts": _LLM_CB["consecutive_transient"],
            "total_timeouts": _LLM_CB["total_transient"],
            "last_trip_reason": _LLM_CB["last_trip_reason"],
            "last_trip_kind": _LLM_CB["last_trip_kind"],
            "last_trip_provider": _LLM_CB["last_trip_provider"],
            "last_trip_time": _LLM_CB["last_trip_time"],
        }


# One semaphore per pool, created on first use.
#: Per-CATEGORY (CODE / LOG / REVIEW) concurrency cap, sized from
#: LLM_MAX_CONCURRENT — this used to be ONE global limiter; now each pool gets
#: its OWN semaphore of that size, so N jobs can run in CODE and, independently,
#: a separate N in LOG and N in REVIEW at the same time. If LLM_MAX_CONCURRENT
#: exceeds a pool's configured slot count, the semaphore alone can't guarantee a
#: free slot — call_llm's busy-wait-and-rescan loop covers that case.
_CATEGORY_SEMAPHORES = {}
_CATEGORY_SEM_LOCK = threading.Lock()


def _get_category_semaphore(pool_name):
    """Get (or create) the concurrency semaphore for a pool, sized from LLM_MAX_CONCURRENT."""
    # Create the semaphore on first use.
    with _CATEGORY_SEM_LOCK:
        sem = _CATEGORY_SEMAPHORES.get(pool_name)
        if sem is None:
            try:
                cfg = load_config()
                max_conc = int(cfg.get("LM_POOL_MAX_CONCURRENT", 6) if pool_name == "PICKER_POOL"
                               else cfg.get("LLM_MAX_CONCURRENT", 1))
            except Exception:
                max_conc = 1
            sem = threading.Semaphore(max(1, max_conc))
            _CATEGORY_SEMAPHORES[pool_name] = sem
            logger.info(f"LLM {pool_name} pool concurrency limiter initialised: max_concurrent={max(1, max_conc)}")
        return sem


def _reset_llm_semaphore():
    """Drop every cached per-category concurrency semaphore so each is rebuilt
    from the (possibly changed) LLM_MAX_CONCURRENT setting on next use. Name
    kept unchanged for the existing /save_settings caller in routes.py — it now
    resets all three category gates (CODE/LOG/REVIEW) instead of one global
    one; slot locks need no reset, they aren't sized by config."""
    global _CATEGORY_SEMAPHORES
    # Clear the cache under the lock.
    with _CATEGORY_SEM_LOCK:
        _CATEGORY_SEMAPHORES = {}

#: Headers whose value is a credential. A provider error body can echo the
#: request back at you, so the key is stripped before the body reaches a log
#: line or the UI -- surfacing the reason for a 403 must not leak the key.
_SECRETISH_HEADERS = ("authorization", "x-api-key", "x-goog-api-key", "api-key")


def _redact_secrets(text, headers=None):
    """Remove request credentials from a provider error body."""
    # Nothing to redact.
    if not text:
        return text
    # Replace each credential header's value (with and without "Bearer ") in the text.
    t = str(text)
    for name, val in (headers or {}).items():
        if not val or str(name).lower() not in _SECRETISH_HEADERS:
            continue
        for tok in (str(val), str(val).replace("Bearer ", "").strip()):
            # Short values cannot be a key and could be a common substring.
            if len(tok) >= 8:
                t = t.replace(tok, "***REDACTED***")
    return t


def _llm_retry_post(endpoint, payload, headers, config, stream=False, provider="openai"):
    """POST to endpoint with retry/backoff. Returns the response object on success.

    Raises LLMCreditExhausted immediately (no retry) when the provider signals
    billing/credit exhaustion so call_llm() can trip the per-provider 1-hour CB.
    """
    max_retries = int(config.get("LLM_MAX_RETRIES", 5))
    # 5xx (esp. 503 "model overloaded / high demand") won't clear in a few seconds
    # of backoff — a DIFFERENT provider is the fix. Cap same-provider 5xx retries
    # low so call_llm's failover moves to the next provider fast instead of
    # hammering the overloaded one through the full 429 retry budget. (429 = rate
    # limit still uses the full max_retries, since waiting genuinely helps there.)
    max_5xx = int(config.get("LLM_5XX_MAX_RETRIES", 1))
    # Backoff and timeout settings.
    backoff_base = float(config.get("LLM_BACKOFF_BASE", 2.0))
    backoff_max = float(config.get("LLM_BACKOFF_MAX", 60.0))
    timeout_val = int(config.get("LLM_TIMEOUT", 900))

    # Try up to max_retries + 1 times, waiting out any breaker first.
    last_exception = None
    for attempt in range(max_retries + 1):
        is_last = attempt == max_retries
        _llm_cb_wait(provider)
        try:
            # Concurrency gating happens one layer up now (call_llm holds a
            # per-CATEGORY semaphore + this slot's lock for the whole
            # _try_provider call) — this is just the bare HTTP attempt.
            resp = requests.post(endpoint, json=payload, headers=headers, timeout=timeout_val, stream=stream)

            # Credit exhaustion check — happens before any retry logic so we don't
            # waste retries against a billing wall.
            if resp.status_code in (400, 402, 403, 429):
                body_preview = ""
                try:
                    body_preview = resp.text[:2000]
                except Exception:
                    pass
                if _is_credit_exhaustion(resp.status_code, body_preview, provider):
                    resp.close()
                    raise LLMCreditExhausted(resp.status_code, body_preview, provider)

            # 429: wait (Retry-After or backoff) and retry; raise on the last attempt.
            if resp.status_code == 429:
                wait_time = _parse_retry_after(resp.headers.get("Retry-After"), backoff_base, backoff_max, attempt)
                if is_last:
                    logger.error(f"LLM 429 at {endpoint} after {max_retries+1} attempts.")
                    resp.close()
                    resp.raise_for_status()
                logger.warning(f"LLM 429 at {endpoint}. Backing off {wait_time:.1f}s (attempt {attempt+1}/{max_retries+1}).")
                resp.close()
                time.sleep(wait_time)
                continue

            # 401: bad key.
            if resp.status_code == 401:
                logger.error(f"LLM 401 Unauthorized at {endpoint}. Check API key in settings.")
                resp.raise_for_status()

            if resp.status_code == 400:
                # Attach the provider's own explanation instead of the bare
                # "400 Client Error: Bad Request for url: ..." that
                # raise_for_status() produces. Ollama's 400 body carries the
                # actual reason (unsupported tools, prompt longer than context,
                # bad model tag) — discarding it left the proxy reporting only
                # "All LLM candidates failed. Last error: 400 Bad Request",
                # which says nothing an operator can act on.
                err_body = ""
                try:
                    err_body = _redact_secrets(resp.text[:1000], headers)
                except Exception:  # noqa: BLE001 — body is best-effort
                    pass
                logger.error(f"LLM 400 Bad Request at {endpoint}. Body: {err_body!r}")
                resp.close()
                if err_body:
                    raise requests.exceptions.HTTPError(
                        f"400 Client Error: {resp.reason} for url: {endpoint} — {err_body}",
                        response=resp)
                resp.raise_for_status()

            # 5xx: back off and retry a few times, then raise so call_llm fails over.
            if 500 <= resp.status_code < 600:
                # Give up after max_5xx same-provider attempts so call_llm fails over
                # to the next provider (a 503 "high demand" needs a different model,
                # not more retries against the overloaded one).
                give_up = is_last or attempt >= max_5xx
                wait_time = min(backoff_base ** attempt, backoff_max) * random.uniform(0.5, 1.5)
                _llm_cb_trip(wait_time, f"{resp.status_code} attempt {attempt+1}/{max_retries+1}", provider=provider)
                err_body = ""
                try:
                    err_body = resp.text[:1000]
                except Exception:
                    pass
                if give_up:
                    logger.warning(f"LLM {resp.status_code} at {endpoint} after {attempt+1} attempt(s) — failing over to the next provider. body={err_body!r}")
                    resp.close()
                    resp.raise_for_status()
                logger.warning(f"LLM {resp.status_code} at {endpoint}. Backing off {wait_time:.1f}s. body={err_body!r}")
                resp.close()
                time.sleep(wait_time)
                continue

            # 4xx: attach the provider's own explanation. raise_for_status()
            # produces only "403 Client Error: Forbidden for url: ...", which says
            # nothing actionable -- Google's body carries the actual reason
            # (SERVICE_DISABLED, API_KEY_HTTP_REFERRER_BLOCKED, a project/billing
            # problem, a model the key cannot use), and discarding it is why a 403
            # here has been indistinguishable from a 404. 5xx already logs its
            # body above; this is the same courtesy for the errors an operator can
            # actually fix.
            if 400 <= resp.status_code < 500:
                err_body = ""
                try:
                    err_body = _redact_secrets(resp.text[:600], headers)
                except Exception:  # noqa: BLE001 — body is best-effort
                    pass
                if err_body:
                    logger.warning(
                        f"LLM {resp.status_code} at {endpoint}. body={err_body!r}")
                    resp.close()
                    raise requests.exceptions.HTTPError(
                        f"{resp.status_code} Client Error: {resp.reason} for url: "
                        f"{endpoint} — {err_body}", response=resp)
            # Success: reset the breaker and return the response.
            resp.raise_for_status()
            _llm_cb_reset()
            return resp

        # HTTP errors: retry 429 and early 5xx; otherwise raise.
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else None
            _5xx_retry_ok = 500 <= (status or 0) < 600 and attempt < max_5xx
            if not is_last and status and (status == 429 or _5xx_retry_ok):
                wait_time = min(backoff_base ** attempt, backoff_max) * random.uniform(0.5, 1.5)
                _llm_cb_trip(wait_time, f"HTTPError {status}", provider=provider)
                logger.warning(f"LLM HTTPError {status} at {endpoint}. Backing off {wait_time:.1f}s.")
                last_exception = e
                time.sleep(wait_time)
                continue
            raise
        except LLMCreditExhausted:
            raise  # never retry a billing wall — propagate immediately
        # Connection drops and timeouts: trip the breaker as transient and retry.
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout, requests.exceptions.ChunkedEncodingError) as e:
            last_exception = e
            if not is_last:
                wait_time = min(backoff_base ** attempt, backoff_max) * random.uniform(0.5, 1.5)
                _llm_cb_trip(wait_time, f"transient {type(e).__name__}", kind="transient", provider=provider)
                logger.warning(f"LLM transient error at {endpoint} (attempt {attempt+1}): {e}. Retrying in {wait_time:.1f}s...")
                time.sleep(wait_time)
                continue
            raise
        # Anything else: retry with backoff, then raise.
        except Exception as e:
            last_exception = e
            if not is_last:
                wait_time = min(backoff_base ** attempt, backoff_max) * random.uniform(0.5, 1.5)
                logger.warning(f"LLM error at {endpoint} (attempt {attempt+1}): {e}. Retrying in {wait_time:.1f}s...")
                time.sleep(wait_time)
                continue
            raise

    # Out of attempts: raise the last error.
    if last_exception:
        raise last_exception
    raise Exception(f"LLM request to {endpoint} exhausted all {max_retries+1} attempts")


def _response_format_from_schema(json_schema):
    """Translate a JSON-Schema dict into an OpenAI-compatible ``response_format``.

    claude_cli enforces schemas natively via --json-schema, so a claude_cli fix
    response was VALID BY CONSTRUCTION. Every HTTP provider used to silently
    drop the caller's json_schema (see _call_provider), leaving the model merely
    *asked* in prose to "return JSON" — which is why switching the fix engine
    from claude_cli to Copilot produced the recurring "AI generated invalid JSON
    format for the fix." failures. Copilot's API is OpenAI-compatible and
    supports structured outputs, so pass the schema through.

    ``strict`` is deliberately False: strict mode additionally requires
    ``additionalProperties: false`` on every object and every property listed in
    ``required``, which AppBuilder's existing schemas do not satisfy. Non-strict
    still constrains the response to the schema's shape, which is all the
    downstream json.loads needs.
    """
    # No schema: nothing to send.
    if not json_schema:
        return None
    # Accept a JSON string or a dict.
    schema = json_schema
    if isinstance(schema, str):
        try:
            schema = json.loads(schema)
        except (ValueError, TypeError):
            return None
    if not isinstance(schema, dict):
        return None
    # Non-strict json_schema response format.
    return {"type": "json_schema",
            "json_schema": {"name": "ab_response", "schema": schema, "strict": False}}


# Error text that means response_format isn't supported.
# Substrings that mark a 4xx as "this endpoint/model doesn't accept
# response_format" rather than a real problem with the request.
_UNSUPPORTED_SCHEMA_HINTS = (
    "response_format", "json_schema", "structured output", "structured_output",
    "unsupported_api_for_model", "unsupported parameter", "unknown parameter",
    "invalid parameter", "not supported",
)


# Error bodies that say nothing useful.
#: Bodies that are just a restatement of the HTTP status — they name no
#: parameter, no model and no code, so nothing can be attributed to them.
#: Compared after lower-casing and stripping surrounding whitespace/punctuation.
_OPAQUE_4XX_BODIES = frozenset((
    "", "bad request", "400 bad request", "400", "client error",
    "invalid request", "error", "unprocessable entity", "not found",
))


def _is_uninformative_4xx_body(body):
    """True when a 4xx body tells us nothing we can attribute the failure to.

    Copilot's /chat/completions answers some rejections with the bare string
    "Bad Request\\n" — no code, no message, no mention of response_format and
    no mention of the model. That matches none of the hints above, so the
    schema-free retry below never fired and a call that would have succeeded
    without response_format failed outright (ab#263).

    Deliberately an exact match against a closed set of status restatements
    rather than a length heuristic: a short body can still be perfectly
    informative ("maximum context length exceeded" is 31 characters), and
    retrying that one would fail identically at double the cost.
    """
    # A known empty phrase counts as uninformative.
    low = (body or "").strip().strip(".!").lower()
    if low in _OPAQUE_4XX_BODIES:
        return True
    # A JSON error object always carries a reason, however terse.
    try:
        parsed = json.loads(body)
    except Exception:  # noqa: BLE001 — a non-JSON body is judged above
        return False
    if isinstance(parsed, dict):
        err = parsed.get("error")
        if isinstance(err, dict):
            return not (err.get("code") or err.get("message"))
        return not (err or parsed.get("message") or parsed.get("detail"))
    return False


def _post_maybe_structured(endpoint, payload, headers, config, stream, provider, json_schema):
    """POST via _llm_retry_post, asking for schema-constrained output when a
    json_schema is supplied.

    Not every model behind an OpenAI-compatible endpoint accepts
    response_format. Rather than maintaining a per-model capability table (which
    would go stale the moment a new model ships — exactly how "gpt-5.6-sol"
    silently broke), this degrades: on a 4xx that looks like an
    unsupported-parameter complaint, it retries ONCE without response_format,
    which is precisely the old behaviour. Any other error propagates unchanged.

    Handles opaque 4xx bodies (e.g. "Bad Request\n") by retrying without schema
    enforcement if the body gives no attributable reason.
    """
    # No schema, or tools in use: plain POST.
    rf = _response_format_from_schema(json_schema)
    if not rf or payload.get("tools"):
        # Tool-calling and forced-JSON are mutually exclusive on most backends;
        # the tools path has its own structured contract already.
        return _llm_retry_post(endpoint, payload, headers, config, stream=stream, provider=provider)
    # Try with response_format.
    attempt = dict(payload)
    attempt["response_format"] = rf
    try:
        return _llm_retry_post(endpoint, attempt, headers, config, stream=stream, provider=provider)
    except requests.exceptions.HTTPError as e:
        resp = getattr(e, "response", None)
        status = getattr(resp, "status_code", None)
        # "" means two very different things and they must not be conflated:
        # the server genuinely returned an empty body (opaque — a retry is the
        # whole point), or we could not READ the body (decode error, connection
        # reset mid-read). In the second case we know nothing about the
        # rejection, so treating it as opaque fires the schema-free retry that
        # this function's docstring specifically warns costs double and fails
        # identically. Only a successful read may be judged opaque.
        body = ""
        body_readable = False
        try:
            body = (resp.text or "")[:600].lower() if resp is not None else ""
            body_readable = resp is not None
        except Exception:  # noqa: BLE001
            body = ""
            body_readable = False
        # Unsupported-schema hint or an empty body: retry once without response_format.
        detail = (body or str(e).lower())
        uninformative = body_readable and _is_uninformative_4xx_body(body)
        if status in (400, 404, 422) and (
            any(h in detail for h in _UNSUPPORTED_SCHEMA_HINTS) or uninformative
        ):
            if uninformative:
                logger.info("llm: %s/%s had uninformative 4xx body — retrying without schema enforcement.",
                            provider, payload.get("model"))
            else:
                logger.info("llm: %s/%s rejected response_format — retrying without schema enforcement.",
                            provider, payload.get("model"))
            return _llm_retry_post(endpoint, payload, headers, config, stream=stream, provider=provider)
        raise


def _request_openai(model, api_key, base_url, messages, tools, effective_stream, task_id, config,
                    provider_name="openai", extra_headers=None, usage_out=None, json_schema=None):
    """Call an OpenAI-compatible endpoint. Returns text string or tool-call dict.

    ``provider_name``/``extra_headers`` let an OpenAI-compatible-but-distinct
    provider (currently OpenRouter) reuse this function while still getting its
    own circuit-breaker/credit-exhaustion key (instead of silently sharing
    "openai"'s) and its own attribution headers. Every existing call site omits
    both and is unaffected."""
    # Endpoint and headers, adding the key and any extra headers.
    base = (base_url or OPENAI_BASE_URL).rstrip("/")
    endpoint = f"{base}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra_headers:
        headers.update(extra_headers)

    # Convert messages; tool calls are never streamed.
    msgs = _to_openai_messages(messages)
    use_stream = False if tools else effective_stream
    payload = {"model": model, "messages": msgs, "stream": use_stream}
    # Output token limit from config.
    # Explicit max_tokens gives the model room to return a complete JSON object
    # (matches the anthropic path's 8192). Without it, some OpenAI-compatible
    # backends (ollama) truncate mid-object → "Response ended prematurely" and
    # the fix JSON then fails to parse ("unmatched '}'").
    try:
        out_tok = int((config or {}).get("FIX_MAX_OUTPUT_TOKENS", _chat_defaults()["FIX_MAX_OUTPUT_TOKENS"]) or _chat_defaults()["FIX_MAX_OUTPUT_TOKENS"])
    except Exception:
        out_tok = _chat_defaults()["FIX_MAX_OUTPUT_TOKENS"]
    if out_tok > 0:
        payload["max_tokens"] = out_tok
    # Add tools in OpenAI format.
    if tools:
        payload["tools"] = _tools_to_openai(tools)

    # Send it, with the schema if one was given.
    resp = _post_maybe_structured(endpoint, payload, headers, config, use_stream, provider_name, json_schema)

    if not use_stream:
        # A non-streamed request (tools always forces this, but a caller can also
        # pass effective_stream=False directly — the provider-diagnostics probe
        # does, for a fast bounded check) gets back ONE JSON object with
        # choices[].message.content, never choices[].delta.content. The SSE loop
        # below only understands delta chunks — parsing a non-streamed response
        # with it silently produced an empty string (surfaced as "provider
        # returned an empty response" in the diag probe for any provider hitting
        # this path with streaming off, e.g. openrouter/groq/lmstudio).
        data = resp.json()
        _usage_from_openai_json(data, usage_out)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        text = msg.get("content") or ""
        # Plain text when no tools were sent.
        if not tools:
            return text
        # Convert any tool calls to our shape.
        raw_tcs = msg.get("tool_calls") or None
        tool_calls = None
        if raw_tcs:
            tool_calls = [
                {"id": tc.get("id") or f"call_{i}", "function": {
                    "name": (tc.get("function") or {}).get("name") or "",
                    "arguments": (tc.get("function") or {}).get("arguments") or "{}",
                }}
                for i, tc in enumerate(raw_tcs)
            ]
        return {"text": text, "tool_calls": tool_calls}

    # Streaming without tools: usage is not observed here (would need
    # stream_options={"include_usage":true} in the payload, which some
    # OpenAI-compatible servers 400 on as an unrecognized key — left as a
    # follow-up rather than risking every streaming chat call in this pass).
    # usage_out simply stays unpopulated; a latency sample is still recorded
    # by the caller regardless, so this only costs tok/s coverage, not the
    # exhaustion/ranking signal.
    full_response = ""
    # Read the SSE stream, adding each delta's text and publishing progress to the UI state.
    for line in resp.iter_lines():
        if not line:
            continue
        line = line.decode("utf-8") if isinstance(line, bytes) else line
        if line.startswith("data: "):
            line = line[6:]
        if line.strip() == "[DONE]":
            break
        try:
            chunk = json.loads(line)
            for ch in chunk.get("choices", []):
                full_response += (ch.get("delta") or {}).get("content") or ""
            main.state["llm_stream"] = full_response
            if task_id and task_id in main.state.get("active_tasks", {}):
                main.state["active_tasks"][task_id]["stream"] = full_response
        except json.JSONDecodeError:
            pass
    return full_response


def _usage_from_openai_json(data, usage_out):
    """Shared by _request_openai and _request_copilot (identical response
    shape). Best-effort: an absent/malformed usage block leaves usage_out
    untouched rather than raising — telemetry must never fail an LLM call."""
    # Nothing to fill in.
    if usage_out is None:
        return
    # Copy token counts if present.
    try:
        usage = data.get("usage") or {}
        out_tok = usage.get("completion_tokens")
        in_tok = usage.get("prompt_tokens")
        if out_tok is not None or in_tok is not None:
            usage_out.update({"output_tokens": out_tok, "input_tokens": in_tok, "source": "api"})
            # Cached input is part of prompt_tokens; the spend gate prices it lower.
            cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
            if cached:
                usage_out["cached_input_tokens"] = cached
    except Exception:  # noqa: BLE001 — telemetry is never fatal
        pass


def _request_anthropic(model, api_key, base_url, messages, tools, effective_stream, task_id, config, usage_out=None):
    """Call the Anthropic Messages API. Returns text string or tool-call dict."""
    # Endpoint and headers.
    base = (base_url or ANTHROPIC_BASE_URL).rstrip("/")
    endpoint = f"{base}/messages"
    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key or "",
        "anthropic-version": ANTHROPIC_API_VERSION,
    }

    # Convert messages; tool calls are never streamed.
    system, msgs = _to_anthropic_messages(messages)
    use_stream = False if tools else effective_stream
    payload = {"model": model, "max_tokens": 8192, "stream": use_stream}
    # ── Prompt caching ────────────────────────────────────────────────────────
    # Mark the stable prefix (system instruction + the leading user context) with
    # cache_control so repeat calls — retries, same-model re-reviews, a reused big
    # fix/diff/log context — bill those cached tokens at ~10%. GA feature (no beta
    # header). SAFE: a breakpoint on a prefix below the model's min cacheable size
    # is silently ignored. Toggle: prompt_caching_enabled (default on).
    if config.get("prompt_caching_enabled", True):
        if system:
            payload["system"] = [{"type": "text", "text": system,
                                  "cache_control": {"type": "ephemeral"}}]
        cached_msgs = [dict(m) for m in msgs]
        for _m in cached_msgs:
            if _m.get("role") == "user":
                _c = _m.get("content")
                if isinstance(_c, str) and _c:
                    _m["content"] = [{"type": "text", "text": _c,
                                      "cache_control": {"type": "ephemeral"}}]
                elif isinstance(_c, list):
                    for _blk in reversed(_c):
                        if isinstance(_blk, dict) and _blk.get("type") == "text":
                            _blk["cache_control"] = {"type": "ephemeral"}
                            break
                break  # cache through the FIRST user message (the stable context)
        payload["messages"] = cached_msgs
    else:
        payload["messages"] = msgs
        if system:
            payload["system"] = system
    # Add tools in Anthropic format.
    if tools:
        payload["tools"] = _tools_to_anthropic(tools)

    # Send it.
    resp = _llm_retry_post(endpoint, payload, headers, config, stream=use_stream, provider="anthropic")

    # Non-streamed: read usage, then text and tool_use blocks.
    if tools or not use_stream:
        data = resp.json()
        try:
            usage = data.get("usage") or {}
            out_tok = usage.get("output_tokens")
            in_tok = usage.get("input_tokens")
            if usage_out is not None and (out_tok is not None or in_tok is not None):
                usage_out.update({"output_tokens": out_tok, "input_tokens": in_tok, "source": "api"})
        except Exception:  # noqa: BLE001 — telemetry is never fatal
            pass
        content_blocks = data.get("content") or []
        text = ""
        tool_calls = []
        for block in content_blocks:
            if block.get("type") == "text":
                text += block.get("text") or ""
            elif block.get("type") == "tool_use":
                tool_calls.append({
                    "id": block.get("id") or f"toolu_{uuid.uuid4().hex[:8]}",
                    "function": {"name": block.get("name") or "", "arguments": block.get("input") or {}},
                })
        # Return tool calls, or publish and return the text.
        if tools:
            return {"text": text, "tool_calls": tool_calls or None}
        main.state["llm_stream"] = text
        if task_id and task_id in main.state.get("active_tasks", {}):
            main.state["active_tasks"][task_id]["stream"] = text
        return text

    # Streamed: read SSE events, adding text and token counts.
    full_response = ""
    for line in resp.iter_lines():
        if not line:
            continue
        line = line.decode("utf-8") if isinstance(line, bytes) else line
        if not line.startswith("data: "):
            continue
        try:
            chunk = json.loads(line[6:])
            full_response += (chunk.get("delta") or {}).get("text") or ""
            # Usage arrives on two different event types, never with the text
            # deltas: message_start carries input_tokens (the prompt side);
            # message_delta carries the running output_tokens total (the
            # generation side) — read both rather than the text-delta events,
            # which never contain a "usage" key at all.
            if usage_out is not None:
                try:
                    ctype = chunk.get("type")
                    if ctype == "message_start":
                        in_tok = ((chunk.get("message") or {}).get("usage") or {}).get("input_tokens")
                        if in_tok is not None:
                            usage_out["input_tokens"] = in_tok
                            usage_out["source"] = "api"
                    elif ctype == "message_delta":
                        out_tok = (chunk.get("usage") or {}).get("output_tokens")
                        if out_tok is not None:
                            usage_out["output_tokens"] = out_tok
                            usage_out["source"] = "api"
                except Exception:  # noqa: BLE001 — telemetry is never fatal
                    pass
            main.state["llm_stream"] = full_response
            if task_id and task_id in main.state.get("active_tasks", {}):
                main.state["active_tasks"][task_id]["stream"] = full_response
        except json.JSONDecodeError:
            pass
    return full_response


def _request_google(model, api_key, base_url, messages, tools, effective_stream, task_id, config, usage_out=None):
    """Call the Google Gemini API. Returns text string or tool-call dict."""
    # Default model, endpoint and headers.
    if not model:
        model = "gemini-1.5-pro"
    base = (base_url or GOOGLE_BASE_URL).rstrip("/")
    endpoint = f"{base}/v1beta/models/{model}:generateContent"
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}

    # Convert messages and add the system prompt and tools.
    system_text, contents = _to_google_contents(messages)
    payload = {"contents": contents}
    if system_text:
        payload["systemInstruction"] = {"parts": [{"text": system_text}]}
    if tools:
        payload["tools"] = [{"function_declarations": [
            {"name": (fn := _tool_spec(t)).get("name", ""), "description": fn.get("description", ""),
             "parameters": _sanitize_gemini_schema(fn.get("parameters", {}))}
            for t in tools
        ]}]

    # Send it (no streaming) and read token usage.
    resp = _llm_retry_post(endpoint, payload, headers, config, stream=False, provider="google")
    data = resp.json()
    try:
        usage = data.get("usageMetadata") or {}
        out_tok = usage.get("candidatesTokenCount")
        in_tok = usage.get("promptTokenCount")
        if usage_out is not None and (out_tok is not None or in_tok is not None):
            usage_out.update({"output_tokens": out_tok, "input_tokens": in_tok, "source": "api"})
    except Exception:  # noqa: BLE001 — telemetry is never fatal
        pass
    # Text and function calls from the first candidate.
    candidates = data.get("candidates") or []
    parts = ((candidates[0].get("content") or {}) if candidates else {}).get("parts") or []

    text = ""
    tool_calls = []
    for part in parts:
        if "text" in part:
            text += part["text"]
        elif "functionCall" in part:
            fc = part["functionCall"]
            tool_calls.append({
                "id": f"call_{fc.get('name', 'fn')}_{uuid.uuid4().hex[:8]}",
                "function": {"name": fc.get("name") or "", "arguments": fc.get("args") or {}},
            })

    # Publish the text for the UI.
    main.state["llm_stream"] = text
    if task_id and task_id in main.state.get("active_tasks", {}):
        main.state["active_tasks"][task_id]["stream"] = text

    # Return tool calls or text.
    if tools:
        return {"text": text, "tool_calls": tool_calls or None}
    return text


#: How many recent generations feed the rolling tok/s average, per model. Small
#: enough to track a real change in box load, large enough that one unlucky
#: generation does not swing the number an operator is watching.
_TPS_WINDOW = 20
# Cache write interval and when we last saved.
#: Minimum seconds between cache writes (see _record_ollama_tps).
_TPS_SAVE_INTERVAL = 60
_tps_last_save = 0.0


def _record_ollama_tps(model, payload):
    """Record one generation's tokens/sec from an Ollama response.

    Ollama returns ``eval_count`` (tokens generated) and ``eval_duration``
    (nanoseconds spent generating) on the final object of both the streaming and
    non-streaming paths, so this is free -- no extra call, no timing of our own,
    and no clock skew from network or queueing because the duration covers
    GENERATION ONLY. That is what makes the average "when busy": idle time is
    never part of it.

    Never raises: throughput telemetry must not be able to fail an LLM call.
    """
    try:
        # Need eval_count and a positive eval_duration.
        if not isinstance(payload, dict):
            return
        n = payload.get("eval_count")
        ns = payload.get("eval_duration")
        if not n or not ns or ns <= 0:
            return
        # Tokens per second of generation.
        tps = float(n) / (float(ns) / 1e9)
        # A nonsensical value means the fields were not what we assumed; drop it
        # rather than poison the average.
        if not (0 < tps < 100000):
            return
        # Add the sample to this model's rolling window.
        import main
        store = main.state.setdefault("llm_tps", {})
        key = str(model or "unknown")
        samples = store.setdefault(key, [])
        samples.append(round(tps, 2))
        if len(samples) > _TPS_WINDOW:
            del samples[:-_TPS_WINDOW]
        # Persist so the panel is warm after a restart. DEBOUNCED: this runs on
        # every completed generation, and rewriting the file each time would be
        # pointless disk churn for a number that barely moves. At most one write
        # per _TPS_SAVE_INTERVAL means the cache can lag by a few samples, which
        # costs nothing -- it is a warm-start hint, not an audit trail.
        global _tps_last_save
        now = time.time()
        if now - _tps_last_save >= _TPS_SAVE_INTERVAL:
            _tps_last_save = now
            try:
                import config_store
                config_store.save_llm_tps(store)
            except Exception:  # noqa: BLE001 — persistence is best-effort
                pass
    except Exception:  # noqa: BLE001 — telemetry is never fatal
        pass

def _usage_from_ollama_payload(payload, usage_out):
    """Shared by both _request_ollama return paths. Ollama's eval_count
    (tokens generated) / eval_duration (nanoseconds spent generating) is
    server-measured — no network/queue skew, unlike a wall-clock figure —
    the same data _record_ollama_tps already reads for the legacy panel;
    this is the new store's copy of that same read, not a second call."""
    # Nothing to fill in.
    if usage_out is None or not isinstance(payload, dict):
        return
    # Copy generated tokens and generation time (server-measured), and prompt tokens.
    try:
        eval_count = payload.get("eval_count")
        eval_duration_ns = payload.get("eval_duration")
        if eval_count is not None:
            usage_out["output_tokens"] = eval_count
            usage_out["source"] = "server"
        if eval_duration_ns:
            usage_out["gen_duration_ms"] = eval_duration_ns / 1e6
            usage_out["source"] = "server"
        prompt_eval_count = payload.get("prompt_eval_count")
        if prompt_eval_count is not None:
            usage_out["input_tokens"] = prompt_eval_count
    except Exception:  # noqa: BLE001 — telemetry is never fatal
        pass


def _request_ollama(model, api_key, base_url, messages, tools, effective_stream, task_id, config,
                    provider="ollama", usage_out=None):
    """Call an Ollama-compatible API (local or Ollama Cloud). Uses /api/chat natively.

    ``provider`` only selects the DEFAULT endpoint when no per-entry base_url is
    set (ollama.com for the cloud slot, localhost otherwise); the wire protocol is
    identical either way."""
    # Endpoint, plus a Bearer header if there is a key.
    base = _ollama_base_url(provider, base_url).rstrip("/")
    endpoint = f"{base}/api/chat"
    headers = {}
    if api_key:
        clean_key = api_key.strip().strip('"').strip("'").replace("Bearer ", "").strip()
        headers["Authorization"] = f"Bearer {clean_key}"

    # Tool calls are never streamed.
    use_stream = False if tools else effective_stream
    # Ollama defaults num_ctx to ~2048, which the fix prompt (windowed file + issue body
    # + context) blows past → 400 "prompt is longer than the context length". These
    # coder models support 32k+, so raise the window. Configurable via ollama_num_ctx
    # (default 32768 — comfortably fits fix/log prompts; raise for very large ones).
    #
    # Cloud is derived from the model registry instead of that flat local default.
    # num_ctx is what actually bounds the usable window, while the registry's
    # context_window is a HARD selection filter in model_selection — so if the two
    # disagree the picker either skips an endpoint that would have fit (window under-
    # stated) or picks one whose prompt is then silently truncated (overstated). Reading
    # the resolved capability here makes the registry the single source of truth and
    # keeps them in sync by construction. Local ollama keeps the flat default: those
    # models share one box whose memory is the real constraint, so a large num_ctx there
    # is a resource decision, not a model-capability one.
    _explicit_cloud_ctx = config.get("ollama_cloud_num_ctx")
    if _is_ollama_cloud(provider) and not _explicit_cloud_ctx:
        try:
            _caps = model_registry.resolve(provider, model, config)
            _num_ctx = int(_caps.get("context_window") or 0) or 32768
        except Exception:  # noqa: BLE001 — capability lookup must never fail a call
            _num_ctx = 32768
    else:
        _raw_ctx = _explicit_cloud_ctx if (_is_ollama_cloud(provider) and _explicit_cloud_ctx) \
            else config.get("ollama_num_ctx", 32768)
        try:
            _num_ctx = int(_raw_ctx or 32768)
        except (TypeError, ValueError):
            _num_ctx = 32768
    # Context window option.
    _options = {"num_ctx": _num_ctx}
    # CPU thread count. On a CPU box the big models (e.g. 32b) are slow; give ollama more
    # threads (up to physical cores) to speed inference. 0 = let ollama decide (its
    # default is ~physical core count). Configurable via ollama_num_thread.
    try:
        _num_thread = int(config.get("ollama_num_thread", 0) or 0)
    except (TypeError, ValueError):
        _num_thread = 0
    # Set threads only if configured.
    if _num_thread > 0:
        _options["num_thread"] = _num_thread
    # Request body (Ollama needs at least one message).
    payload = {
        "model": model,
        "messages": messages if messages else [{"role": "user", "content": ""}],
        "stream": use_stream,
        "options": _options,
    }
    # Keep the model resident so the ensemble's constant model-switching doesn't
    # reload 10-20GB from disk each swap. -1 = keep loaded forever (default); a Go
    # duration string ("2h") also works. Pair with OLLAMA_MAX_LOADED_MODELS>=3 on the
    # ollama SERVER so all ensemble models can stay in memory at once.
    _ka = str(config.get("ollama_keep_alive", "-1") or "-1").strip()
    payload["keep_alive"] = int(_ka) if _ka.lstrip("-").isdigit() else _ka
    # Ollama takes tools in OpenAI format as-is.
    if tools:
        payload["tools"] = tools

    # Send it.
    resp = _llm_retry_post(endpoint, payload, headers, config, stream=use_stream, provider="ollama")

    # Tool turn: read the single JSON reply, record throughput and usage.
    if tools:
        try:
            data = resp.json()
        except Exception as je:
            logger.warning(f"Ollama tool-turn response not JSON: {je}")
            data = {}
        msg = (data.get("message") or {}) if isinstance(data, dict) else {}
        text = msg.get("content") or ""
        raw_tcs = msg.get("tool_calls") or None
        tool_calls = raw_tcs if isinstance(raw_tcs, list) and raw_tcs else None
        _record_ollama_tps(model, data)
        _usage_from_ollama_payload(data, usage_out)
        return {"text": text, "tool_calls": tool_calls}

    # Streamed: one JSON object per line, adding each content chunk.
    full_response = ""
    for line in resp.iter_lines():
        if not line:
            continue
        try:
            chunk = json.loads(line.decode("utf-8") if isinstance(line, bytes) else line)
            content = chunk.get("message", {}).get("content") or chunk.get("response") or ""
            # The last object of a stream carries done=true plus the eval_*
            # counters for the whole generation; earlier chunks have neither.
            if chunk.get("done"):
                _record_ollama_tps(model, chunk)
                _usage_from_ollama_payload(chunk, usage_out)
            # Add the text and publish progress for the UI.
            full_response += content
            main.state["llm_stream"] = full_response
            if task_id and task_id in main.state.get("active_tasks", {}):
                main.state["active_tasks"][task_id]["stream"] = full_response
        except json.JSONDecodeError:
            pass
    return full_response


def _request_claude_cli(model, messages, task_id, config, repo_checkout_path=None,
                        json_schema=None, enable_native_tools=False, search_model=None,
                        profile="readonly", extra_add_dirs=None, usage_out=None):
    """Call the local `claude` CLI in non-interactive print mode.

    Uses the Claude Code session auth — no API key required. The claude binary
    must be in PATH.

    By default tool calling is NOT supported (unchanged legacy behavior): the
    full conversation is serialised into a single prompt string, same as
    always — the caller's `tools=` (the generic OpenAI-style function-schema
    parameter every OTHER provider consumes) is simply never wired here,
    because claude_cli has no such API param.

    ``enable_native_tools=True`` opts into a DIFFERENT, claude_cli-specific
    capability instead: the CLI's own REAL built-in tools (Read/Grep/Glob, plus
    a narrow git-history Bash allowlist), restricted to read-only exploration
    (see claude_cli_native_tools.ALLOWED_TOOLS/DISALLOWED_TOOLS) and scoped to
    ``repo_checkout_path`` via --add-dir (a real checkout the CLI can actually
    read — pass one or this degrades to no useful file access). A cheap-model
    search subagent (--agents, default haiku) handles the mechanical grep/
    file-hunting legwork so the (usually pricier) top-level `model` only
    spends tokens on judgment, not searching — mirrors how this session
    itself delegates exploration to lightweight agents.
    ``profile`` (default "readonly") selects WHICH allow/deny lists back
    ``enable_native_tools`` — see claude_cli_native_tools's module docstring.
    "build" adds Edit/Write/Skill and is used by exactly one caller,
    feature_build.py's agentic feature builder; every other caller must
    leave this at its default so the read-only reviewer guarantee holds.
    --permission-mode bypassPermissions is required for headless operation
    (no human to answer a tool-approval prompt); the allow/deny lists above
    are what actually keeps this safe, not the permission mode.

    ``json_schema`` (a dict or pre-serialized JSON string), when given, is
    passed as --json-schema — the CLI validates + returns a pre-parsed
    ``structured_output`` object, which this function then re-serializes as
    the returned string instead of the freeform ``result`` text. This is
    ALSO the fix for claude_cli's "JSON parse failed (Extra data: ...)"
    class of error: the caller's downstream `json.loads()` was tripping over
    stray prose/markdown fences around a freeform response; a schema-
    validated result has none of that by construction.
    """
    import subprocess

    # Build a plain-text conversation from the messages list.
    system_parts = [m["content"] for m in messages if m.get("role") == "system"]
    conv_lines = []
    for m in messages:
        role = m.get("role", "user")
        if role == "system":
            continue
        content = m.get("content", "")
        if isinstance(content, list):
            content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
        prefix = "Human" if role == "user" else "Assistant"
        conv_lines.append(f"{prefix}: {content}")

    # Put the first system message at the top.
    prompt = "\n\n".join(conv_lines)
    if system_parts:
        prompt = system_parts[0] + "\n\n" + prompt

    # Pass the prompt via stdin to avoid OS ARG_MAX limits on large conversations.
    cmd = claude_cli_native_tools.build_command(
        claude_bin_or_raise(config), model=model, repo_checkout_path=repo_checkout_path,
        json_schema=json_schema, enable_native_tools=enable_native_tools,
        search_model=search_model, profile=profile, extra_add_dirs=extra_add_dirs)

    # Run the CLI with the prompt on stdin, within the timeout.
    timeout_val = int(config.get("LLM_TIMEOUT", 900))
    try:
        proc = subprocess.run(
            cmd, input=prompt, capture_output=True, text=True, timeout=timeout_val,
            cwd=repo_checkout_path if (enable_native_tools and repo_checkout_path) else None,
        )
        # Collect its output.
        output = proc.stdout.strip()
        stderr = proc.stderr.strip()

        # Parse JSON response if possible.
        envelope_parsed = False
        try:
            data = json.loads(output)
            envelope_parsed = True
            # A schema-validated call returns structured_output pre-parsed —
            # re-serialize IT (guaranteed clean JSON) rather than trusting
            # the freeform `result` text, which is where "Extra data" parse
            # failures came from (stray prose/markdown around the JSON).
            text = claude_cli_native_tools.extract_text(data, json_schema=json_schema) or output
            # The CLI's --output-format json envelope carries its own
            # server-measured usage/timing (usage.input_tokens/output_tokens,
            # duration_ms covering the whole invocation, duration_api_ms the
            # API portion alone) — never read before this. Best-effort: an
            # envelope shape without these keys (or from a claude CLI
            # version that changed field names) just leaves usage_out empty.
            if usage_out is not None:
                try:
                    _usage = data.get("usage") or {}
                    out_tok = _usage.get("output_tokens")
                    in_tok = _usage.get("input_tokens")
                    if out_tok is not None or in_tok is not None:
                        usage_out.update({"output_tokens": out_tok, "input_tokens": in_tok, "source": "server"})
                    _dur = data.get("duration_api_ms", data.get("duration_ms"))
                    if _dur is not None:
                        usage_out["gen_duration_ms"] = _dur
                except Exception:  # noqa: BLE001 — telemetry is never fatal
                    pass
            combined_text = (text or "") + " " + stderr
            # Session-limit is NOT an auth failure — the CLI is authenticated but
            # has exhausted its per-session quota.  Raise a rate-limit style error
            # so _try_provider applies a short cooldown rather than demanding re-login.
            if "session limit" in combined_text.lower() or "resets " in combined_text.lower():
                import re as _re
                resets_match = _re.search(r"resets (.+?)[\s·]", combined_text, _re.IGNORECASE)
                resets_at = resets_match.group(1).strip() if resets_match else "soon"
                raise Exception(f"claude_cli_rate_limit:Session limit reached (resets {resets_at})")
            # Detect a CLI-level failure from the JSON envelope.
            #
            # `is_error` is the ONLY trustworthy trigger here. The previous
            # condition also fired on "Not logged in" or "/login" appearing in
            # `text` -- but `text` is the MODEL'S OWN GENERATED CONTENT, so any
            # review of authentication code was thrown away and reported as an
            # auth failure purely for quoting a login route. ab#17 is exactly
            # that: a complete, valid {"verdict": "Approve", "confidence": 0.91}
            # discarded and logged as "Claude CLI not authenticated".
            #
            # And when is_error IS set, it is not necessarily about auth, so the
            # sentinels now only decide WHICH error to report rather than
            # whether one occurred. They are matched against stderr plus the
            # error text the CLI itself produced.
            if data.get("is_error"):
                auth_blob = f"{text or ''} {stderr}".lower()
                if ("not logged in" in auth_blob or "/login" in auth_blob
                        or "invalid api key" in auth_blob):
                    raise Exception(
                        f"Claude CLI not authenticated on this server. "
                        f"Go to Settings → LLM Vault → claude_cli → Get Auth URL to log in. "
                        f"Raw: {(text or stderr)[:200]}"
                    )
                raise Exception(f"claude CLI reported an error: {(text or stderr)[:300]}")
        # Not JSON: use the raw output.
        except json.JSONDecodeError:
            text = output or stderr
            if "session limit" in text.lower():
                raise Exception(f"claude_cli_rate_limit:Session limit reached")

        # Non-zero exit: report a login problem or the error.
        if proc.returncode != 0:
            # Same contamination risk as above: `output` is the JSON envelope,
            # which CARRIES the model's content. Only scan it when it did NOT
            # parse -- then it is raw CLI text, not something the model wrote.
            exit_blob = stderr if envelope_parsed else (output + " " + stderr)
            if "Not logged in" in exit_blob or "/login" in exit_blob:
                raise Exception(
                    "Claude CLI not authenticated. Go to Settings → LLM Vault → claude_cli → Get Auth URL."
                )
            raise Exception(f"claude CLI exited {proc.returncode}: {stderr[:300]}")

        # Publish and return the text.
        main.state["llm_stream"] = text
        if task_id and task_id in main.state.get("active_tasks", {}):
            main.state["active_tasks"][task_id]["stream"] = text
        return text
    # Timeouts become a clear error.
    except subprocess.TimeoutExpired:
        raise Exception(f"claude CLI timed out after {timeout_val}s")
    except FileNotFoundError:
        # Reached only if the resolved path vanished between resolve and exec.
        raise Exception("'claude' binary disappeared after resolution — reinstall Claude Code "
                        "on this server, or set 'claude_binary' in Settings.")


# Copilot model endpoint cache, its age, lifetime and lock.
#: Endpoint support per Copilot model, from the live catalogue. GitHub is moving
#: its newer OpenAI models to the Responses API and REMOVING /chat/completions
#: from them -- as of this writing gpt-5.5 and all three gpt-5.6 variants list
#: only ['/responses', 'ws:/responses']. Calling chat/completions on one of those
#: returns 400 unsupported_api_for_model, which is indistinguishable at the call
#: site from "the model is broken", so route on the catalogue instead of guessing
#: from the model name: the split is a server-side decision that will keep moving.
_COPILOT_ENDPOINTS: "dict" = {}
_COPILOT_ENDPOINTS_TS = 0.0
_COPILOT_ENDPOINTS_TTL_S = 3600
_COPILOT_ENDPOINTS_LOCK = threading.Lock()


def _copilot_model_endpoints(bearer, model):
    """Endpoints `model` supports, or None when the catalogue can't be read.

    None means "unknown" and callers MUST fall back to chat/completions: refusing
    to call on a failed lookup would turn a transient catalogue hiccup into a
    total outage, which is strictly worse than the 400 it is trying to avoid.
    """
    global _COPILOT_ENDPOINTS_TS
    # Use the cached table if fresh.
    now = time.time()
    with _COPILOT_ENDPOINTS_LOCK:
        fresh = _COPILOT_ENDPOINTS and (now - _COPILOT_ENDPOINTS_TS) < _COPILOT_ENDPOINTS_TTL_S
        if fresh:
            return _COPILOT_ENDPOINTS.get(model)
    # Otherwise fetch the model list and map each id to its endpoints.
    try:
        r = requests.get(f"{COPILOT_API_BASE}/models", headers=_copilot_headers(bearer), timeout=20)
        r.raise_for_status()
        table = {}
        for m in (r.json() or {}).get("data") or []:
            if isinstance(m, dict) and m.get("id"):
                table[m["id"]] = m.get("supported_endpoints")
    except Exception as e:  # noqa: BLE001 — never let a lookup break routing
        logger.debug("copilot model catalogue lookup failed: %s", e)
        return None
    # Cache the new table.
    with _COPILOT_ENDPOINTS_LOCK:
        _COPILOT_ENDPOINTS.clear()
        _COPILOT_ENDPOINTS.update(table)
        _COPILOT_ENDPOINTS_TS = now
    return table.get(model)


def _copilot_wants_responses_api(bearer, model):
    """True only when the catalogue positively says chat/completions is gone and
    /responses is available. Unknown or ambiguous => False (stay on the old path)."""
    # Unknown: stay on chat/completions.
    eps = _copilot_model_endpoints(bearer, model)
    if not eps:
        return False
    return "/chat/completions" not in eps and "/responses" in eps


def _to_responses_input(messages):
    """Adapt internal messages to the Responses API. Returns (instructions, items).

    Three shape differences from chat/completions that the API rejects if you get
    them wrong: system prompts move out of the message list into a top-level
    `instructions` string; each message's text is wrapped in a typed content part
    whose type depends on the role -- "output_text" for assistant turns,
    "input_text" for everything else; and a tool exchange is NOT two annotated
    messages but two standalone items in the same flat list, `function_call` and
    `function_call_output`, correlated by `call_id`.

    That last point is why tool transcripts cannot simply be dropped here. The
    caller's tool loop replays the whole conversation on every turn, so a dropped
    call/result pair leaves the model looking at its own unanswered request --
    it then either repeats the call until the iteration budget runs out or
    answers without the file it asked for.
    """
    # System prompts go to instructions; everything else becomes an item.
    systems = []
    items = []
    for m in messages or ():
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        content = m.get("content") or ""
        if role == "system":
            systems.append(content)
            continue
        # Tool results become function_call_output items.
        if role == "tool":
            items.append({"type": "function_call_output",
                          # Must match the call_id emitted below; the API rejects
                          # an output that correlates to nothing.
                          "call_id": m.get("tool_call_id") or m.get("name") or "call_0",
                          "output": content})
            continue
        # Assistant turns with tool calls become function_call items.
        tool_calls = m.get("tool_calls") if role == "assistant" else None
        if not isinstance(tool_calls, (list, tuple)):
            tool_calls = None
        if role == "assistant" and tool_calls:
            # Any narration accompanying the calls stays a message item, but only
            # when non-empty: an empty output_text part is rejected.
            if content:
                items.append({"role": "assistant",
                              "content": [{"type": "output_text", "text": content}]})
            # One function_call item per call, with JSON-string arguments.
            for i, tc in enumerate(tool_calls):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                args = fn.get("arguments") if fn else tc.get("arguments")
                if not isinstance(args, str):
                    args = json.dumps(args) if args is not None else "{}"
                items.append({"type": "function_call",
                              "call_id": tc.get("id") or "call_%d" % i,
                              "name": (fn.get("name") if fn else None) or tc.get("name") or "",
                              "arguments": args})
            continue
        # Plain messages: wrap the text in the right content part type.
        part = "output_text" if role == "assistant" else "input_text"
        items.append({"role": role or "user",
                      "content": [{"type": part, "text": content}]})
    # Join the system prompts.
    instructions = "\n\n".join(s for s in systems if s) or None
    return instructions, items


def _responses_output_text(data):
    """Assistant text from a Responses API body.

    `output` is a LIST OF ITEMS, not a message: reasoning models emit one or more
    {"type": "reasoning"} items before the {"type": "message"} one, and the
    convenience `output_text` field is frequently null, so both have to be
    handled or the caller silently reads an empty completion as a refusal.
    """
    # Use the output_text shortcut if set.
    if not isinstance(data, dict):
        return ""
    shortcut = data.get("output_text")
    if isinstance(shortcut, str) and shortcut:
        return shortcut
    # Otherwise join output_text parts from message items.
    parts = []
    for item in data.get("output") or ():
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for c in item.get("content") or ():
            if isinstance(c, dict) and c.get("type") == "output_text" and c.get("text"):
                parts.append(c["text"])
    return "".join(parts)


def _usage_from_responses_json(data, usage_out):
    """Responses spells the usage counters differently from chat/completions
    (input_tokens/output_tokens, not prompt_tokens/completion_tokens)."""
    # Nothing to fill in.
    if usage_out is None:
        return
    # Copy the token counts if present.
    try:
        usage = data.get("usage") or {}
        out_tok = usage.get("output_tokens")
        in_tok = usage.get("input_tokens")
        if out_tok is not None or in_tok is not None:
            usage_out.update({"output_tokens": out_tok, "input_tokens": in_tok, "source": "api"})
            # Cached input is part of input_tokens; the spend gate prices it lower.
            cached = (usage.get("input_tokens_details") or {}).get("cached_tokens")
            if cached:
                usage_out["cached_input_tokens"] = cached
    except Exception:  # noqa: BLE001 — telemetry is never fatal
        pass


def _request_copilot_responses(model, bearer, base, messages, config, usage_out=None,
                               json_schema=None, tools=None):
    """Call the Copilot Responses API for models that no longer serve chat/completions.

    Non-streaming by design: this path exists to make otherwise-unreachable models
    usable at all, and a plain request/response is the smallest thing that does
    that.

    Tool calls ARE supported. They have to be: the reviewer always passes
    fetch_repo_file, so while this path could not carry tools, every model GitHub
    had moved off chat/completions was unreachable for reviews -- it 400ed on
    each attempt and was benched, which is what silently reduced the panel to
    same-vendor. The return contract matches _request_copilot's: a bare string
    when no tools were offered, else {"text", "tool_calls"}.
    """
    # Build the input items and instructions.
    payload = {"model": model, "input": []}
    instructions, items = _to_responses_input(messages)
    payload["input"] = items
    if instructions:
        payload["instructions"] = instructions
    # Output token limit from config.
    try:
        out_tok = int((config or {}).get("FIX_MAX_OUTPUT_TOKENS", _chat_defaults()["FIX_MAX_OUTPUT_TOKENS"]) or _chat_defaults()["FIX_MAX_OUTPUT_TOKENS"])
    except Exception:
        out_tok = _chat_defaults()["FIX_MAX_OUTPUT_TOKENS"]
    if out_tok > 0:
        payload["max_output_tokens"] = out_tok
    if json_schema:
        # Structured output moves under `text.format` and, unlike chat/completions,
        # carries the schema inline rather than nested under a "json_schema" key.
        payload["text"] = {"format": {"type": "json_schema", "name": "response",
                                      "schema": json_schema, "strict": False}}
    # Add tools in Responses format.
    if tools:
        payload["tools"] = _tools_to_responses(tools)
    # Send it and read usage and text.
    r = _llm_retry_post(f"{base}/responses", payload, _copilot_headers(bearer), config,
                        stream=False, provider="copilot")
    data = r.json()
    _usage_from_responses_json(data, usage_out)
    text = _responses_output_text(data)
    # Plain text, or text plus tool calls.
    if not tools:
        return text
    return {"text": text, "tool_calls": _responses_tool_calls(data)}


def _request_copilot(model, api_key, base_url, messages, tools, effective_stream, task_id, config, usage_out=None, json_schema=None):
    """Call the GitHub Copilot chat API (OpenAI-compatible). api_key is the stored GitHub
    OAuth token; we exchange it for a short-lived Copilot token and add the editor headers
    Copilot requires. Mirrors _request_openai's response handling."""
    # Get the Copilot token and base URL.
    bearer = _copilot_api_token(api_key)  # gh_token -> copilot token (cached)
    base = (base_url or COPILOT_API_BASE).rstrip("/")
    # Models GitHub has moved off chat/completions entirely can only be reached
    # through the Responses API, tools included. Tool-using calls used to be held
    # back here on the grounds that a tools-less Responses call would silently
    # ignore them -- but the reviewer ALWAYS passes fetch_repo_file, so the
    # practical effect was that every such model 400ed on every review and got
    # benched for 24h. Routing tools through instead (see the callee) keeps the
    # guarantee that a tool is never silently dropped, while making the models
    # reachable.
    if _copilot_wants_responses_api(bearer, model):
        return _request_copilot_responses(model, bearer, base, messages, config,
                                          usage_out=usage_out, json_schema=json_schema,
                                          tools=tools)
    # chat/completions endpoint, headers and messages; tool calls are never streamed.
    endpoint = f"{base}/chat/completions"
    headers = _copilot_headers(bearer)
    msgs = _to_openai_messages(messages)
    use_stream = False if tools else effective_stream
    payload = {"model": model, "messages": msgs, "stream": use_stream}
    # Output token limit from config.
    try:
        out_tok = int((config or {}).get("FIX_MAX_OUTPUT_TOKENS", _chat_defaults()["FIX_MAX_OUTPUT_TOKENS"]) or _chat_defaults()["FIX_MAX_OUTPUT_TOKENS"])
    except Exception:
        out_tok = _chat_defaults()["FIX_MAX_OUTPUT_TOKENS"]
    if out_tok > 0:
        # `max_completion_tokens`, NOT `max_tokens`. OpenAI deprecated max_tokens
        # for chat completions and the newer Copilot-hosted GPT models reject it
        # outright: gpt-5.4 answers a payload carrying max_tokens with a bare 400
        # (empty body, no error code), while the identical payload using
        # max_completion_tokens returns 200. Because the 400 carries no message,
        # this read as "the model is broken" rather than "the field is wrong",
        # and it silently cost us every OpenAI-family model on the panel -- the
        # allowlist's only non-Anthropic members -- which in turn made the
        # cross-vendor reviewer rule relax to same-vendor on every single PR.
        #
        # Verified against the live Copilot catalogue before changing: every
        # chat-capable model it serves (claude-*, gemini-*, gpt-3.5 through
        # gpt-5.4, gpt-5-mini) accepts max_completion_tokens, so this is
        # strictly wider compatibility, not a trade. Note this is the COPILOT
        # path only -- _request_openai still sends max_tokens, because it also
        # serves ollama/LM Studio backends that only understand that spelling.
        payload["max_completion_tokens"] = out_tok
    # Add tools in OpenAI format.
    if tools:
        payload["tools"] = _tools_to_openai(tools)
    # Send it, with the schema if one was given.
    resp = _post_maybe_structured(endpoint, payload, headers, config, use_stream, "copilot", json_schema)
    if not use_stream:
        # See _request_openai's matching branch: a non-streamed response is ONE
        # JSON object with choices[].message.content, not delta chunks — the SSE
        # loop below silently returned "" for any tools=None + effective_stream=
        # False call (e.g. the provider diagnostics probe).
        data = resp.json()
        _usage_from_openai_json(data, usage_out)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        text = msg.get("content") or ""
        # Plain text when no tools were sent.
        if not tools:
            return text
        # Convert any tool calls to our shape.
        raw_tcs = msg.get("tool_calls") or None
        tool_calls = None
        if raw_tcs:
            tool_calls = [
                {"id": tc.get("id") or f"call_{i}", "function": {
                    "name": (tc.get("function") or {}).get("name") or "",
                    "arguments": (tc.get("function") or {}).get("arguments") or "{}",
                }}
                for i, tc in enumerate(raw_tcs)
            ]
        return {"text": text, "tool_calls": tool_calls}
    # Read the SSE stream, adding each delta's text and publishing progress.
    full_response = ""
    for line in resp.iter_lines():
        if not line:
            continue
        line = line.decode("utf-8") if isinstance(line, bytes) else line
        if line.startswith("data: "):
            line = line[6:]
        if line.strip() == "[DONE]":
            break
        try:
            chunk = json.loads(line)
            for ch in chunk.get("choices", []):
                full_response += (ch.get("delta") or {}).get("content") or ""
            main.state["llm_stream"] = full_response
            if task_id and task_id in main.state.get("active_tasks", {}):
                main.state["active_tasks"][task_id]["stream"] = full_response
        except json.JSONDecodeError:
            pass
    return full_response


def _call_provider(provider, model, api_key, base_url, messages, tools, effective_stream, task_id, config,
                   repo_checkout_path=None, json_schema=None, enable_native_tools=False, search_model=None,
                   profile="readonly", extra_add_dirs=None, usage_out=None):
    """Dispatch to the correct provider implementation.

    ``repo_checkout_path``/``enable_native_tools``/``search_model``/``profile``/
    ``extra_add_dirs`` remain claude_cli-specific (see _request_claude_cli's
    docstring); they are not the generic `tools=` param.

    ``json_schema`` is NOT claude_cli-only. claude_cli enforces it natively via
    --json-schema; OpenAI-compatible providers (Copilot, OpenAI, Groq,
    OpenRouter, LM Studio) now receive it as ``response_format`` instead of
    having it silently discarded. Dropping it was why the fix engine's
    "AI generated invalid JSON format for the fix." failures appeared once the
    default provider moved off claude_cli — the schema was being passed by
    fix_engine.apply_ai_fix and thrown away here. Providers still without a
    structured-output path (anthropic, google, ollama) continue to ignore it.

    ``usage_out``, when given a dict, is populated IN PLACE by whichever
    `_request_*` function runs — {"output_tokens", "input_tokens", "source":
    "server"|"api", "gen_duration_ms"} — never via a return-value change (a
    uniform envelope return would ripple into every one of the 18 call
    sites' unpacking logic; a mutable out-param does not). Unlike a
    contextvar, a plain dict argument survives `asyncio.to_thread` (which
    copies context but not object references), so hub_agent.py's proxy path
    is covered too. Population is always best-effort — a provider whose
    response doesn't carry the fields it expects leaves usage_out untouched
    rather than raising; see each _request_*'s usage-capture comment."""
    # Pick the provider implementation by name; unknown names use the OpenAI path.
    p = (provider or "openai").lower().strip()
    if _is_copilot(p):
        return _request_copilot(model, api_key, base_url, messages, tools, effective_stream, task_id, config,
                                usage_out=usage_out, json_schema=json_schema)
    if p == "anthropic":
        return _request_anthropic(model, api_key, base_url, messages, tools, effective_stream, task_id, config,
                                  usage_out=usage_out)
    if p == "google":
        return _request_google(model, api_key, base_url, messages, tools, effective_stream, task_id, config,
                               usage_out=usage_out)
    if _is_ollama(p):
        return _request_ollama(model, api_key, base_url, messages, tools, effective_stream, task_id,
                               config, provider=p, usage_out=usage_out)
    if p == "groq":
        effective_url = base_url or "https://api.groq.com/openai/v1"
        return _request_openai(model, api_key, effective_url, messages, tools, effective_stream, task_id, config,
                               usage_out=usage_out, json_schema=json_schema)
    if p == "openrouter":
        effective_url = base_url or OPENROUTER_BASE_URL
        return _request_openai(model, api_key, effective_url, messages, tools, effective_stream, task_id, config,
                               provider_name="openrouter", extra_headers=OPENROUTER_HEADERS, usage_out=usage_out,
                               json_schema=json_schema)
    if p == "nvidia":
        effective_url = base_url or NVIDIA_BASE_URL
        return _request_openai(model, api_key, effective_url, messages, tools, effective_stream, task_id, config,
                               provider_name="nvidia", usage_out=usage_out, json_schema=json_schema)
    if _is_lm_pool(p):
        return _request_lm_pool(model, messages, task_id=task_id, tools=tools)
    if _is_lmstudio(p):
        # LM Studio exposes an OpenAI-compatible API; no auth key required.
        effective_url = _normalize_lmstudio_url(base_url)
        return _request_openai(model, api_key, effective_url, messages, tools, effective_stream, task_id, config,
                               usage_out=usage_out, json_schema=json_schema)
    if p == "claude_cli":
        return _request_claude_cli(model, messages, task_id, config,
                                   repo_checkout_path=repo_checkout_path, json_schema=json_schema,
                                   enable_native_tools=enable_native_tools, search_model=search_model,
                                   profile=profile, extra_add_dirs=extra_add_dirs, usage_out=usage_out)
    return _request_openai(model, api_key, base_url, messages, tools, effective_stream, task_id, config,
                           usage_out=usage_out, json_schema=json_schema)


# Lazily loaded perf store, its lock and debounced save timing.
# ============================================================================
# Performance telemetry (llm_perf.py-backed) — the future model picker's
# ranking/exhaustion signal. Recorded here, at the SAME choke point every
# provider already funnels through (_call_provider), so claude_cli
# (subprocess, never touches the HTTP layer) is covered exactly like every
# HTTP-based provider — instrumenting any lower layer would leave the single
# most expensive provider permanently unmeasured.
# ============================================================================
_LLM_PERF_STORE = None
_LLM_PERF_LOCK = threading.Lock()
_llm_perf_last_save = 0.0
_LLM_PERF_SAVE_INTERVAL = 60  # debounced, same rationale as the legacy _TPS_SAVE_INTERVAL


def _get_llm_perf_store():
    """Load the perf store once, thread-safely."""
    global _LLM_PERF_STORE
    if _LLM_PERF_STORE is None:
        with _LLM_PERF_LOCK:
            if _LLM_PERF_STORE is None:
                _LLM_PERF_STORE = llm_perf.load(config_store.LLM_PERF_FILE)
    return _LLM_PERF_STORE


def get_llm_perf_snapshot():
    """{ModelKey: {"n", "tps", "latency_ms"}} — the read side model_selection's
    select_model() consumes as its `perf` argument (wired in a later phase)."""
    return llm_perf.snapshot(_get_llm_perf_store())


def _model_key(provider, base_url, model):
    """Normalized (provider, base_url, model) key for health and perf tracking."""
    return ((provider or "").lower().strip(), (base_url or "").strip().rstrip("/"), model or "")


# Health table and its lock.
# ============================================================================
# Per-entry health — lightweight in-memory failure/success tracking, keyed by
# ModelKey. Feeds Settings' per-LLM-entry "failing" badge so a hard error a
# provider's API returns on EVERY call (e.g. a model/endpoint pairing it
# rejects outright, like GitHub Copilot 400ing a model unsupported on
# /chat/completions) is visible without reading ab.log — found via lm#452/
# #469/#444 sitting in an endless review-retry loop because one reviewer
# entry was permanently broken and nothing surfaced that in the UI.
#
# Deliberately in-memory only (cleared on restart), same scope as the rate/
# credit circuit breakers above — this answers "is it failing right now",
# not a historical audit trail.
# ============================================================================
_ENTRY_HEALTH_LOCK = threading.Lock()
_ENTRY_HEALTH = {}
# Consecutive failures, with no success in between, before an entry is
# reported unhealthy. >1 so a single transient blip (a network hiccup) never
# flags an otherwise-fine entry; a hard config error fails every call, so it
# crosses this within 2 attempts.
_ENTRY_UNHEALTHY_THRESHOLD = 2
# Once unhealthy, how long the picker keeps skipping the entry before trying
# it again on its own (matches _CREDIT_COOLDOWN_SECONDS and the fix-review
# retry cadence elsewhere in this app, so behavior stays consistent). Unlike
# a rate/credit cooldown, a hard failure has no server-reported "retry after"
# — this is a guess, not a real signal, so it errs long: a config error
# (wrong model name) needs an operator anyway, and a real outage is rare
# enough that checking hourly costs nothing.
_ENTRY_UNHEALTHY_RETRY_SECONDS = 3600
# A 400 that names the MODEL as the problem ("model X is not accessible via
# the /chat/completions endpoint", code unsupported_api_for_model) is not a
# transient failure and not a guess: the provider has told us this exact
# (provider, base_url, model) pairing can never serve this request. Retrying
# it hourly cannot succeed, and each retry costs a failed panel plus an ERROR
# that the self-log scan files as a NEW issue — which is how one mis-set
# reviewer model produced ab#119, #121, #125 and #135, all the same fact.
# Excluded on the FIRST such failure (no threshold: one is conclusive) and for
# far longer, since only an operator changing the entry can fix it.
#
# Safe against permanently stranding an entry, because health is keyed by
# _model_key(provider, base_url, model): correcting the model in Settings
# produces a DIFFERENT key that carries none of this state. The cooldown is
# long rather than infinite only so a provider that later starts serving the
# model recovers on its own.
_ENTRY_UNSUPPORTED_RETRY_SECONDS = 86400
#: Substrings that mark a 4xx as "this endpoint will never serve this model".
#: Deliberately narrow — a rejection we cannot attribute to the model itself
#: must keep the ordinary transient-failure path, not get locked out for a day.
_UNSUPPORTED_MODEL_MARKERS = (
    "unsupported_api_for_model",
    "is not accessible via the",
    "model_not_supported",
)


def _is_unsupported_model_error(err_str):
    """True when the provider blamed the model itself, not the request."""
    # Match any marker, case-insensitively.
    low = (err_str or "").lower()
    return any(m in low for m in _UNSUPPORTED_MODEL_MARKERS)


def _record_llm_success(key):
    """Reset an entry's health after a successful call."""
    with _ENTRY_HEALTH_LOCK:
        _ENTRY_HEALTH[key] = {"consecutive_failures": 0, "last_error": None,
                              "last_error_at": None, "last_ok_at": datetime.now().isoformat(),
                              "retry_after": 0.0}


def _record_llm_failure(key, exc):
    """Record a failed call and set a cooldown when warranted."""
    with _ENTRY_HEALTH_LOCK:
        # Bump the failure count and remember the error.
        entry = dict(_ENTRY_HEALTH.get(key) or {"consecutive_failures": 0, "last_ok_at": None})
        entry["consecutive_failures"] = entry.get("consecutive_failures", 0) + 1
        entry["last_error"] = str(exc)[:300]
        entry["last_error_at"] = datetime.now().isoformat()
        if _is_unsupported_model_error(str(exc)):
            # Conclusive on the first occurrence — see
            # _ENTRY_UNSUPPORTED_RETRY_SECONDS. Force the count to the
            # threshold so _entry_is_unhealthy (shared with the Settings
            # badge) agrees immediately instead of waiting for a second
            # failure that can only repeat the same rejection.
            was_excluded = entry.get("unsupported_model")
            entry["retry_after"] = time.time() + _ENTRY_UNSUPPORTED_RETRY_SECONDS
            entry["unsupported_model"] = True
            if not was_excluded:
                logger.error(
                    "LLM entry %s rejected its own model (%s). Excluding it from routing for %dh — "
                    "no retry can fix this. Change the model for this entry in "
                    "Settings -> Model Registry.",
                    key, entry["last_error"], _ENTRY_UNSUPPORTED_RETRY_SECONDS // 3600)
        # Enough failures in a row: start the ordinary cooldown.
        elif entry["consecutive_failures"] >= _ENTRY_UNHEALTHY_THRESHOLD:
            entry["retry_after"] = time.time() + _ENTRY_UNHEALTHY_RETRY_SECONDS
        _ENTRY_HEALTH[key] = entry


def _entry_is_unhealthy(key):
    """The single source of truth for "unhealthy" — shared by
    get_llm_entry_health (the Settings badge) and _enumerate_candidates (the
    picker). Sharing this, rather than each computing its own threshold
    check, is what makes routing self-healing rather than just visible:
    lm#452/#469/#444 kept re-selecting a permanently-broken Copilot entry
    every retry, because nothing EXCLUDED it from selection — a human had to
    notice the badge and disable it by hand. Now the same signal that lights
    the badge also removes the candidate from the picker's pool, the same
    way an existing rate/credit cooldown already does.

    TIMED, not permanent: past _ENTRY_UNHEALTHY_THRESHOLD consecutive
    failures, the entry stays excluded only until its retry_after elapses —
    excluding it from the pool means it can never be called again to record
    a success, so a purely one-shot exclusion would be permanent for the
    life of the process. After retry_after, one real attempt is allowed
    through; if it fails again, _record_llm_failure extends the cooldown."""
    # Read the entry; no record means healthy.
    with _ENTRY_HEALTH_LOCK:
        entry = _ENTRY_HEALTH.get(key)
    if not entry:
        return False
    # A model the endpoint refuses to serve needs no blip tolerance: one
    # rejection is the provider stating a fact, so this bypasses the
    # consecutive-failure threshold (the count stays truthful for the badge).
    if entry.get("unsupported_model"):
        return time.time() < entry.get("retry_after", 0.0)
    # Below the threshold is still healthy; otherwise excluded until the cooldown ends.
    if entry.get("consecutive_failures", 0) < _ENTRY_UNHEALTHY_THRESHOLD:
        return False
    return time.time() < entry.get("retry_after", 0.0)


def get_llm_entry_health(provider, base_url, model):
    """Public accessor for the Settings UI. Returns
    {"unhealthy": bool, "consecutive_failures": int, "last_error": str|None,
    "last_error_at": str|None} for the given (provider, base_url, model).
    An entry with no recorded calls yet reads as healthy, not unhealthy —
    silence isn't failure."""
    # Compute health and read the entry.
    key = _model_key(provider, base_url, model)
    unhealthy = _entry_is_unhealthy(key)
    with _ENTRY_HEALTH_LOCK:
        entry = _ENTRY_HEALTH.get(key)
    # No calls yet: report healthy.
    if not entry:
        return {"unhealthy": False, "consecutive_failures": 0, "last_error": None, "last_error_at": None}
    return {"unhealthy": unhealthy, "consecutive_failures": entry.get("consecutive_failures", 0),
            "last_error": entry.get("last_error"), "last_error_at": entry.get("last_error_at")}


def _call_provider_wrapper(provider, model, api_key, base_url, messages, tools, effective_stream, task_id, config,
                           usage_out, **kwargs):
    """Wrapper function for threading-based timeout in Python 3.9 compatibility.
    It captures the result from _call_provider into a mutable variable.

    Exceptions are captured too, not allowed to escape: this runs on a worker
    thread, where a raised exception would just kill that thread and be lost.
    _call_provider_timed re-raises it on the calling thread, so the contextlib
    (3.11+) and threading (3.9) branches behave identically. Without this a
    failing provider looks like a successful call returning None on 3.9, and
    _try_provider's failover/credit/rate-limit handling never sees the error."""
    # Run the call and stash its result or exception.
    try:
        usage_out["_result"] = _call_provider(provider, model, api_key, base_url, messages, tools, effective_stream,
                                              task_id, config, usage_out=usage_out, **kwargs)
    except BaseException as e:  # noqa: BLE001 — re-raised verbatim on the caller's thread
        usage_out["_exc"] = e


@request_activity.provider
def _call_provider_timed(provider, model, api_key, base_url, messages, tools, effective_stream, task_id, config,
                         **kwargs):
    """Wraps _call_provider with wire-latency timing + usage capture, then
    records one llm_perf sample on success. Every _try_provider call site
    (main attempt, tools-retry, routed-404-retry) routes through here rather
    than calling _call_provider directly, so a sample lands regardless of
    which retry branch actually wins.

    On failure this re-raises unchanged after recording the failure against
    the entry's health (see _record_llm_failure below, e.g. for Settings'
    per-entry "failing" badge) — _try_provider's existing credit/rate-limit
    bookkeeping is a separate, narrower signal (only trips on specific known
    causes) and doesn't cover a hard per-call error like a model/endpoint
    pairing the provider's API rejects outright.

    Also wraps the underlying _call_provider call with a timeout to prevent
    indefinite hangs on network or provider issues."""
    # Perf key, usage dict and start time.
    key = _model_key(provider, base_url, model)
    usage_out = {}
    t0 = time.monotonic()

    # Extract timeout from config, defaulting to 900 seconds if not present
    timeout_s = int(config.get("LLM_TIMEOUT", 900))
    if _is_lm_pool(provider):
        # CPU workers queue (with HUB_PROGRESS keepalives) and infer for far longer than a cloud call.
        timeout_s = max(timeout_s, LM_COMPLETE_TIMEOUT_S + 3610)

    # Fleet rule 1.10: no paid call once today's AI spend gate is closed. This
    # also stops a candidate chain or tool loop that began while it was open.
    # Checked before the try, so a closed gate does not mark the entry failing.
    if ai_spend.blocks(provider, model, config):
        raise ai_spend.GateClosed(f"spend_gate: today's AI spend gate is closed; {provider}/{model} is paid")

    try:
        # Wrap the actual LLM call with a timeout to prevent hanging
        # This catches cases where the provider never responds (stuck network,
        # rate-limit cooldown that isn't being reported, etc.)
        if _TIMEOUT_AVAILABLE:
            # Python 3.11+: use contextlib.timeout for clean timeout handling
            try:
                with timeout(timeout_s):
                    result = _call_provider(provider, model, api_key, base_url, messages, tools, effective_stream, task_id, config,
                                            usage_out=usage_out, **kwargs)
            except TimeoutError:
                if _is_lm_pool(provider):
                    raise LmPoolDispatchUnknown("LM pool %s timed out with unknown dispatch outcome" % model)
                logger.warning("%s/%s timed out after %d seconds — raising TimeoutError to trigger failover",
                               provider, model, timeout_s)
                raise TimeoutError(f"LLM call to {provider}/{model} timed out after {timeout_s} seconds")
        else:
            # Python 3.9: use threading-based timeout (fallback)
            # kwargs go through Thread's own `kwargs=` parameter — `**kwargs` cannot
            # appear inside the args tuple literal (that is a SyntaxError in every
            # Python version, which made this whole module un-importable).
            thread = threading.Thread(target=_call_provider_wrapper,
                                      args=(provider, model, api_key, base_url, messages, tools,
                                            effective_stream, task_id, config, usage_out),
                                      kwargs=kwargs,
                                      daemon=True)
            thread.start()
            thread.join(timeout=timeout_s)

            # Still running after the timeout: fail over.
            if thread.is_alive():
                if _is_lm_pool(provider):
                    raise LmPoolDispatchUnknown("LM pool %s timed out with unknown dispatch outcome" % model)
                logger.warning("%s/%s timed out after %d seconds — raising TimeoutError to trigger failover",
                               provider, model, timeout_s)
                thread.join()  # Give it a moment to clean up
                raise TimeoutError(f"LLM call to {provider}/{model} timed out after {timeout_s} seconds")
            # Re-raise the worker's exception, or take its result.
            if usage_out.get("_exc") is not None:
                raise usage_out.pop("_exc")
            result = usage_out.get("_result")
    # Record any failure against the entry, then re-raise.
    except BaseException as e:
        _record_llm_failure(key, e)
        raise

    # Success: mark healthy and measure wire latency.
    _record_llm_success(key)
    latency_ms_wire = (time.monotonic() - t0) * 1000.0
    # Record a perf sample, saving to disk at most once a minute.
    try:
        out_tok = usage_out.get("output_tokens")
        gen_ms = usage_out.get("gen_duration_ms")
        # Prefer the server-measured generation-only duration (ollama/
        # claude_cli) when available — it excludes network/queue time, so
        # it's the more honest tok/s denominator; wall-clock wire latency is
        # the fallback for every provider that only reports total tokens.
        duration_ms = gen_ms if gen_ms else latency_ms_wire
        tps = (out_tok / (duration_ms / 1000.0)) if (out_tok and duration_ms) else None
        source = usage_out.get("source", "api")
        store = _get_llm_perf_store()  # its own lock guards only the lazy-load, released before here
        with _LLM_PERF_LOCK:
            llm_perf.record(store, key, latency_ms_wire, tps=tps, source=source)
            global _llm_perf_last_save
            now = time.time()
            if now - _llm_perf_last_save >= _LLM_PERF_SAVE_INTERVAL:
                _llm_perf_last_save = now
                llm_perf.save(config_store.LLM_PERF_FILE, store)
    except Exception:  # noqa: BLE001 — telemetry must never fail an LLM call
        pass
    # Count a paid call's estimated cost toward today's AI spend gate.
    try:
        ai_spend.record(provider, model, usage_out, config, messages, result)
    except Exception:  # noqa: BLE001 — telemetry must never fail an LLM call
        logger.exception("AI spend gate: could not record %s/%s", provider, model)
    return result


# ============================================================================
# requirements= path (LLM Selection Redesign, Phase 4) — model_selection's
# select_model() picks ONE candidate; this section is the impure boundary
# around it (config reads, live env vars, capability resolution, credit/rate
# cooldowns) plus the identity-keyed circuit breakers/locks that replace the
# slot-keyed ones for this path specifically. Coexists with the slot/
# task_kind machinery below during the migration — see the plan's build
# sequencing: every one of the 18 call sites still uses task_kind today;
# they convert to requirements= one at a time in a later phase, and only
# once none remain does the old machinery get deleted.
# ============================================================================

def _endpoint_key(provider, base_url):
    """Normalized (provider, base_url) key for account-wide cooldowns."""
    return ((provider or "").lower().strip(), (base_url or "").strip().rstrip("/"))


# Two identity-keyed cooldown maps, split by scope per the plan: credit
# exhaustion is ACCOUNT-wide (running out of Anthropic credit kills every
# Anthropic model on that account — a per-model key would retry 5 models
# against the same wall), so it's keyed by (provider, base_url). A rate limit
# can be per-model on some providers, so it's keyed by the full ModelKey.
# Unlike the slot-keyed _PROVIDER_CREDIT_CB, neither needs "reassignment"
# invalidation logic — the key IS the identity here, it can't be reassigned.
_ENDPOINT_CB_LOCK = threading.Lock()
_ENDPOINT_CREDIT_CB = {}
_MODEL_RATE_CB = {}


def _cb_trip(cb_dict, cb_key, reason, duration_s, cause, provider):
    """Start a credit or rate-limit cooldown for a key and log it."""
    if cause == "credit" and provider and _provider_is_nokey(provider):
        logger.warning(
            "Ignoring CREDIT cooldown for %s (%s): a local/no-key provider has no "
            "billing to exhaust. Reason was: %s", cb_key, provider, str(reason)[:160])
        return
    # Work out when the cooldown ends and store it.
    secs = duration_s if duration_s is not None else _CREDIT_COOLDOWN_SECONDS
    cd = time.time() + secs
    with _ENDPOINT_CB_LOCK:
        cb_dict[cb_key] = {"cooldown_until": cd, "tripped_at": datetime.now().isoformat(),
                           "reason": reason, "cause": cause}
    # Log it with a readable end time.
    until_str = datetime.fromtimestamp(cd).strftime("%H:%M:%S")
    label = "RATE-LIMITED" if cause == "rate_limit" else "CREDIT EXHAUSTED"
    logger.warning("%s %s — pausing for %s min (until ~%s). Reason: %s",
                   cb_key, label, secs // 60, until_str, reason)


def _cb_remaining(cb_dict, cb_key):
    """Seconds left on a key's cooldown, or 0."""
    with _ENDPOINT_CB_LOCK:
        entry = cb_dict.get(cb_key)
        if not entry:
            return 0.0
        return max(0.0, entry["cooldown_until"] - time.time())


# Per-model locks and the lock guarding that table.
_MODEL_LOCKS_LOCK = threading.Lock()
_MODEL_LOCKS = {}


def _model_lock(key):
    """Lazily-created per-ModelKey lock — layer 3 of the plan's 3-layer
    concurrency design (global/per-endpoint semaphore is layer 1/2, reused
    from the existing per-category semaphore under a dedicated "PICKER"
    category below rather than building new untested sizing logic for a
    path with zero real traffic yet)."""
    # Create the lock on first use.
    with _MODEL_LOCKS_LOCK:
        lock = _MODEL_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _MODEL_LOCKS[key] = lock
        return lock


def _iter_configured_endpoints(config):
    """Every endpoint AppBuilder knows about, read LIVE on every call (never
    frozen/persisted): config["llm_entries"] (the modern vault) plus the
    legacy LLM_PROVIDER_N/LLM_API_KEY_N/LLM_MODEL_N/LLM_BASE_URL_N/LLM_RPM_N
    env-var slots — re-reading live (rather than one-shot converting) means
    a container configured purely via env vars keeps working after every
    restart, not just until the first one (confirmed with the user during
    planning). Yields (entry_id, provider, api_key, model, base_url, rpm)
    regardless of whether the endpoint is actually usable — callers decide
    what "usable" means for their purpose (_enumerate_candidates filters to
    configured+available; _configured_entries filters to configured only,
    for the safety floor)."""
    # Modern vault entries, skipping disabled ones; credentials fill in key and URL.
    credentials = config.get("llm_credentials") or {}
    for entry in (config.get("llm_entries") or []):
        if entry.get("enabled") is False:
            continue
        provider = (entry.get("provider") or "openai").lower().strip()
        model = (entry.get("model") or "").strip()
        cred = credentials.get(provider) or {}
        api_key = (entry.get("api_key") or cred.get("api_key") or "").strip()
        base_url = (entry.get("base_url") or cred.get("base_url") or "").strip()
        rpm = int(entry.get("rpm") or 0)
        yield entry.get("id"), provider, api_key, model, base_url, rpm

    # Then the legacy numbered env-var slots, from config or the environment.
    for n in _ALL_SLOTS:
        provider = (config.get(f"LLM_PROVIDER_{n}") or os.getenv(f"LLM_PROVIDER_{n}", "")).lower().strip()
        if not provider:
            continue
        api_key = (config.get(f"LLM_API_KEY_{n}") or os.getenv(f"LLM_API_KEY_{n}", "")).strip()
        model = (config.get(f"LLM_MODEL_{n}") or os.getenv(f"LLM_MODEL_{n}", "")).strip()
        base_url = (config.get(f"LLM_BASE_URL_{n}") or os.getenv(f"LLM_BASE_URL_{n}", "")).strip()
        rpm = int(config.get(f"LLM_RPM_{n}") or os.getenv(f"LLM_RPM_{n}", "0") or 0)
        yield f"legacy_{n}", provider, api_key, model, base_url, rpm


#: Frontier-capability floor: the picker must only ever SELECT a model whose
#: capability_rank (model_registry.capability_rank) is at least this strong —
#: i.e. no worse than the GPT-5(.5)-class / Claude Opus-class rules in
#: model_registry.DEFAULT_MODEL_RULES (both rank 85+ there). Applied by
#: _apply_capability_floor right before a candidate pool is handed to
#: model_selection.select_model / explain_selection — deliberately NOT baked
#: into _enumerate_candidates itself, since that list is also the source for
#: _configured_entries/safety_floor (the genuine last-resort path when NO
#: candidate is selectable at all) and for entry-health/credit/rate-limit
#: bookkeeping that must keep tracking every configured endpoint regardless
#: of how capable it is. OFF by default (0 — no filtering): routing behaviour
#: is unchanged unless an operator explicitly opts in via
#: config["min_capability_rank"] (e.g. 85, to match the GPT-5(.5)/Opus-class
#: rules above). capability_rank's own fallback table
#: (model_registry._CAPABILITY_RANK_BY_COMPLEXITY) tops out at 70, so a
#: nonzero floor here will exclude every rule that lacks an explicit
#: capability_rank — set with that in mind.
_MIN_CAPABILITY_RANK_DEFAULT = 0


def _min_capability_rank(config):
    """The configured capability floor, or 0 (off) when unset or invalid."""
    # Unset: floor is off.
    if "min_capability_rank" not in config:
        return _MIN_CAPABILITY_RANK_DEFAULT
    # Use it if it is an integer, else warn and turn the floor off.
    raw = config["min_capability_rank"]
    try:
        return int(raw)
    except (TypeError, ValueError):
        logger.warning("min_capability_rank=%r is not an integer; ignoring (floor disabled)", raw)
        return _MIN_CAPABILITY_RANK_DEFAULT


def _apply_capability_floor(candidates, config):
    """Filters an _enumerate_candidates() list down to only those meeting the
    frontier _min_capability_rank(config) floor, for the picker's OWN ranking
    pass. Deliberately NOT a hard failure when this empties the pool: the
    caller (_call_llm_with_requirements) already falls to
    model_selection.safety_floor when select_model resolves nothing, which is
    the existing, loudly-logged (logger.warning) last resort for "nothing
    else works" — this floor only changes what NORMAL routing may pick."""
    # Floor off: keep everything.
    min_rank = _min_capability_rank(config)
    if min_rank <= 0:
        return candidates
    # Keep only candidates at or above the floor.
    return [c for c in candidates
            if model_registry.capability_rank(c.get("caps") or {}) >= min_rank]


#: The unavailable_reason values _enumerate_candidates sets that end on their
#: own: the model is back in the pool once the cooldown or back-off elapses,
#: or, for "spend_gate", at local midnight or when a person reopens the gate.
#: "dead_model" is not one: a routed 404 is kept until AppBuilder restarts.
TIMED_UNAVAILABLE = frozenset({"credit_cooldown", "rate_limited", "hard_failing", "spend_gate"})


def _enumerate_candidates(config):
    """Every USABLE endpoint as plain dicts for model_selection.select_model
    — the impure boundary the redesign plan calls for: config reads, live
    env vars, capability resolution (model_registry.resolve), and credit/
    rate/dead-model checks all happen HERE, before the pure selection logic
    (model_selection.py, no I/O at all) ever runs. Deduplicated by ModelKey
    — the same (provider, base_url, model) reachable via both an llm_entries
    row and a legacy env var is one candidate, not two."""
    candidates = []
    seen_keys = set()
    # Fleet rule 1.10: is today's AI spend gate closed? Then paid models wait.
    gate_closed = ai_spend.closed(config)
    # Skip unconfigured endpoints and duplicates.
    for entry_id, provider, api_key, model, base_url, rpm in _iter_configured_endpoints(config):
        if not _provider_configured(provider, api_key, model):
            continue
        key = _model_key(provider, base_url, model)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        # Look up its capabilities.
        caps = model_registry.resolve(provider, model, config)
        # Mark it unavailable if gated, cooling down, dead or failing.
        available, unavailable_reason = True, None
        if gate_closed and ai_spend.metered(provider, model, config):
            available, unavailable_reason = False, "spend_gate"
        elif _cb_remaining(_ENDPOINT_CREDIT_CB, _endpoint_key(provider, base_url)) > 0:
            available, unavailable_reason = False, "credit_cooldown"
        elif _cb_remaining(_MODEL_RATE_CB, key) > 0:
            available, unavailable_reason = False, "rate_limited"
        elif _routed_model_dead(provider, model):
            available, unavailable_reason = False, "dead_model"
        elif _entry_is_unhealthy(key):
            # A hard error every call (e.g. a model/endpoint pairing the
            # provider's API rejects outright). Timed, like a rate or credit
            # cooldown: it stays out of the picker's pool until its
            # retry_after elapses, then one real call is let through (see
            # _entry_is_unhealthy's docstring, also for why this must share
            # state with the Settings badge rather than compute its own check).
            available, unavailable_reason = False, "hard_failing"
        # Add it either way, with availability and reason.
        candidates.append({
            "key": key, "provider": provider, "model": model, "base_url": base_url,
            "api_key": api_key, "rpm": rpm, "caps": caps,
            "available": available, "unavailable_reason": unavailable_reason,
        })
    return candidates


def _configured_entries(config):
    """Endpoint configuration status, before cooldown or capability filtering."""
    return [
        {"id": entry_id, "provider": provider, "model": model, "api_key": api_key,
         "base_url": base_url, "rpm": rpm, "_configured": _provider_configured(provider, api_key, model)}
        for entry_id, provider, api_key, model, base_url, rpm in _iter_configured_endpoints(config)
    ]


#: Substrings that mark a 400 as "this endpoint won't accept the tools payload"
#: rather than a genuine bad request. Kept deliberately narrow: a 400 we cannot
#: attribute to tool calling must still fail loudly instead of silently
#: downgrading a tool run into a plain completion.
_TOOL_400_MARKERS = (
    "tool", "function call", "function_call", "functions are not",
    "does not support tools", "unsupported_parameter",
)


def _is_tool_unsupported_400(err_str):
    """True when `err_str` looks like a 400 caused by the tools payload.

    _llm_retry_post folds the response body into the message, so the provider's
    own explanation ("model does not support tools", "unsupported_parameter:
    tools", ...) is available here."""
    # Must be a 400 that mentions tools.
    if "400" not in err_str:
        return False
    low = err_str.lower()
    return any(m in low for m in _TOOL_400_MARKERS)


@request_activity.candidate
def _try_candidate(candidate, messages, tools, effective_stream, task_id, config, **kwargs):
    """The requirements= path's per-candidate attempt. Covers credit
    exhaustion, rate-limit cooldown (incl. claude_cli session limits) and the
    tool-calling-400 retry-without-tools fallback, so nothing here can leave a
    dead endpoint retried forever or fail a whole run because one endpoint
    rejects a tools payload it advertised support for.

    The retry-without-tools branch was lost when the slot-based path
    (_try_provider) was retired and its provider-specific error handling was
    deleted rather than ported -- leaving it absent for EVERY provider. It is
    re-implemented here because a registry flag can only ever say whether an
    endpoint *should* accept tools; this is the runtime net for when it does
    not. Still missing from the old path and worth porting later: the ollama
    404/403 message detail and the routed-model retry."""
    # Unpack the candidate.
    provider, model, base_url, api_key = (candidate["provider"], candidate["model"],
                                          candidate["base_url"], candidate["api_key"])
    mk = candidate["key"]
    # One call per model at a time; record what is running, then call it.
    # LM-pool calls skip the per-model lock: the hub queues and balances its workers.
    with (contextlib.nullcontext() if (provider or "").lower().strip() == "lm_pool" else _model_lock(mk)):
        try:
            main.state["active_llm"] = model
            main.state["active_llm_slot"] = "picker"
            main.state["active_llm_provider"] = provider
            main.state["active_llm_at"] = time.time()
            result = _call_provider_timed(provider, model, api_key, base_url, messages, tools, effective_stream,
                                          task_id, config, **kwargs)
            return result, None
        # The AI spend gate closed: not a provider fault, so no breaker trips
        # and a person's Continue takes effect at once.
        except ai_spend.GateClosed:
            return None, "spend_gate"
        # Out of credit: pause the whole account (except OpenRouter :free models,
        # where an upstream free quota error should cool only that model so AB
        # rotates to the next :free model and retries within 5-15 min).
        except LLMCreditExhausted as ce:
            if _is_openrouter_free_model(provider, model, candidate.get("caps")):
                cd_s = _openrouter_free_cooldown_s(str(ce))
                if _is_openrouter_account_402(ce):
                    _cb_trip(_ENDPOINT_CREDIT_CB, _endpoint_key(provider, base_url),
                             f"OpenRouter account 402: {str(ce)[:120]}",
                             cd_s, "credit", provider)
                    return None, "credit_exhausted"
                _cb_trip(_MODEL_RATE_CB, mk, f"Free-model quota: {str(ce)[:120]}",
                         cd_s, "rate_limit", provider)
                return None, "rate_limited"
            _cb_trip(_ENDPOINT_CREDIT_CB, _endpoint_key(provider, base_url), str(ce), None, "credit", provider)
            return None, "credit_exhausted"
        except LmPoolDispatchUnknown:
            raise
        except Exception as e:
            err_str = str(e)
            # LM pool busy: overflow to the next candidate now and keep the
            # picker off the saturated pool briefly, so the following call does
            # not re-queue behind the same busy slots (chain keeps walking).
            if isinstance(e, LmPoolBusy):
                _cb_trip(_MODEL_RATE_CB, mk, f"LM pool busy: {err_str[:120]}",
                         LM_POOL_BUSY_COOLDOWN_S, "rate_limit", provider)
                return None, e
            # claude_cli session limit: pause this model.
            if err_str.startswith("claude_cli_rate_limit:"):
                reason = err_str[len("claude_cli_rate_limit:"):]
                _cb_trip(_MODEL_RATE_CB, mk, reason, 900, "rate_limit", provider)
                return None, "rate_limited"
            # 429: pause this model (short bounded cooldown for OpenRouter :free).
            if "429" in err_str:
                cd_s = (_openrouter_free_cooldown_s(err_str)
                        if _is_openrouter_free_model(provider, model, candidate.get("caps"))
                        else _RATELIMIT_COOLDOWN_SECONDS)
                _cb_trip(_MODEL_RATE_CB, mk, f"Rate-limited: {err_str[:120]}",
                         cd_s, "rate_limit", provider)
                return None, "rate_limited"
            if tools and _is_tool_unsupported_400(err_str):
                # One retry without the tools payload. Better a usable plain
                # answer than failing the run: callers that asked for tools
                # (fix_engine's review loop) already scrape tool calls out of
                # the TEXT when the structured field is absent, so the degraded
                # result can still drive their loop.
                logger.warning("%s/%s rejected the tools payload (400); retrying without tools. %s",
                               provider, model, err_str[:200])
                try:
                    degraded = _call_provider_timed(provider, model, api_key, base_url, messages, None,
                                                    effective_stream, task_id, config, **kwargs)
                except Exception as e2:  # noqa: BLE001 — the retry is best-effort
                    return None, e2
                # Preserve the tools-call CONTRACT: with tools= set, providers
                # return {"text", "tool_calls"}; without it they return a bare
                # string. Handing that string back would change the return type
                # under the caller purely because of a transport failure.
                if not isinstance(degraded, dict):
                    degraded = {"text": str(degraded or ""), "tool_calls": None}
                return degraded, None
            # Anything else: report the error.
            return None, e


def _call_llm_with_requirements(reqs, prompt, system_prompt, messages, tools, stream, task_id, config,
                                repo_checkout_path=None, json_schema=None, enable_native_tools=False,
                                search_model=None, profile="readonly", extra_add_dirs=None,
                                batch_kind=None, batch_context=None, used_model_out=None):
    """call_llm's requirements= branch. select_model() ranks every candidate;
    on failure the caller walks the Selection's `alternatives` (the rest of
    that ranked list — no re-invoking the picker mid-failover). The safety
    floor is used only when there was no initial selection. Fully independent of
    the slot/task_kind machinery in call_llm proper.

    batch_kind/batch_context: consumed here (not by model_selection —
    LlmRequirements.batch_ok is deliberately just a hint field, per its own
    docstring) when reqs.batch_ok is set. Routes the winning candidate through
    batch.py's fire-and-forget enqueue()/register_handler() path instead of a
    synchronous call — the caller gets "" back immediately (same contract as
    "the LLM yielded nothing"), and whatever register_handler(batch_kind, fn)
    was registered runs later, whenever the batch worker's poll picks up the
    result (minutes to hours). Only pr_summary (the one call site with
    batch_ok=True today) is genuinely fire-and-forget/discardable; every other
    batch-ELIGIBLE call site stays synchronous on purpose (parking a worker
    thread for up to batch_sync_max_wait_s, today's OTHER batch integration in
    _try_provider via batch.run_batched, is a real availability cost most
    callers can't absorb).

    used_model_out: an optional dict, populated IN PLACE (mirrors the
    usage_out= convention above) with the winning candidate's identity
    ({"key", "provider", "model", "base_url"}) once a candidate actually
    succeeds. Lets a caller that needs to know WHICH model built THIS
    particular result — e.g. fix_engine's escalation ladder excluding the
    just-used model from both the next attempt and the reviewer panel —
    learn that without call_llm's return-value contract changing for every
    other caller."""
    # Stream by default; build messages from the prompts if none were given.
    effective_stream = True if stream is None else bool(stream)
    _explicit_messages = messages is not None
    if messages is None:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ]

    # Gather candidates, perf and tuning, then let the picker choose.
    candidates = _enumerate_candidates(config)
    perf = get_llm_perf_snapshot()
    tuning = {}
    if config.get("model_slow_factor") is not None:
        tuning["slow_factor"] = config.get("model_slow_factor")
    if config.get("model_min_samples") is not None:
        tuning["min_samples"] = config.get("model_min_samples")
    picker_candidates = _apply_capability_floor(candidates, config)
    # Explicit provider priority order (Settings -> Models & Ladders): when the
    # operator set it, band the tier so the preferred free-pool group (free
    # cloud vs LM pool) is tried first and the other only as a fallback. An
    # absent/invalid setting yields () and leaves the legacy ordering untouched.
    _prio = provider_priority_order(config)
    if _prio and not reqs.provider_order:
        reqs = dataclasses.replace(reqs, provider_order=_prio)
    selection = model_selection.select_model(reqs, picker_candidates, perf, tuning)

    # Try the winner first, then the alternatives.
    if selection is not None:
        winning = next((c for c in candidates if c["key"] == selection.key), None)
        chain = ([winning] if winning else []) + list(selection.alternatives or [])
    # Nothing selectable: escalate if asked, else use the safety floor.
    else:
        # A floored-out pool can make select_model() come up empty even though
        # the requirements themselves are satisfiable — that's a policy
        # exclusion, not genuine unavailability. If the caller opted into
        # must_escalate_to_human, we honor that fail-safe by escalating with
        # a clear diagnostic message rather than silently dropping to a weak
        # safety floor. If not escalating to human, we fall to the safety floor.
        # Only worth the extra picker call when the floor actually removed something.
        floor_excluded_a_selection = False
        if len(picker_candidates) < len(candidates):
            floor_excluded_a_selection = model_selection.select_model(reqs, candidates, perf, tuning) is not None
        if reqs.must_escalate_to_human:
            if floor_excluded_a_selection:
                raise LlmHumanEscalationNeeded(
                    f"No candidate satisfies requirements with configured capability floor (min_capability_rank={_min_capability_rank(config)}, reqs={reqs!r}) — "
                    "caller opted into must_escalate_to_human rather than falling to the safety floor.")
            raise LlmHumanEscalationNeeded(
                f"No candidate satisfies requirements (reqs={reqs!r}) — the caller opted "
                "into must_escalate_to_human instead of the rule-based safety floor.")
        # Relax capability, not availability, explicit routing or run exclusions.
        floor_entry = model_selection.safety_floor(candidates, reqs)
        if floor_entry is None:
            if not candidates:
                raise Exception("No LLM providers configured")
            cooling = [dict(c, available=True) for c in candidates
                       if c.get("unavailable_reason") in TIMED_UNAVAILABLE]
            if model_selection.safety_floor(cooling, reqs) is not None:
                raise Exception("No matching LLM model available (providers cooling down)")
            raise Exception("No matching LLM model available")
        # Log why we fell to the floor.
        if floor_excluded_a_selection:
            logger.warning(
                "select_model: %d candidate(s) satisfied requirements but were excluded by the "
                "capability floor (min_capability_rank=%d) — falling to the safety floor: %s / %s",
                len(candidates) - len(picker_candidates), _min_capability_rank(config),
                floor_entry["provider"], floor_entry["model"])
        else:
            logger.warning("select_model resolved nothing for this call (reqs=%r) — falling to the safety "
                           "floor: %s / %s", reqs, floor_entry["provider"], floor_entry["model"])
        # Preserve the old fallback's plain-call behavior (no inferred tools).
        chain = [{k: floor_entry[k] for k in ("key", "provider", "model", "api_key", "base_url", "rpm")}]

    # No candidates at all.
    if not chain:
        raise Exception("No LLM providers configured")

    # Fire-and-forget batch routing (see docstring). Only attempted when the
    # caller both asked for it (reqs.batch_ok) and gave us somewhere to send
    # the eventual result (batch_kind) — never for a bare messages=[...] call,
    # since batch.enqueue needs a plain system/user string pair, not an
    # arbitrary message list.
    if (reqs.batch_ok and batch_kind and not _explicit_messages and not tools
            and config.get("batch_enabled", False)):
        top = chain[0]
        if (top.get("provider") or "").lower().strip() in ("anthropic", "google", "gemini"):
            try:
                from batch import enqueue as _batch_enqueue
                _batch_enqueue(batch_kind, batch_context or {}, top["provider"], top["model"],
                               system_prompt, prompt)
                logger.info("call_llm: queued %s via batch API (provider=%s model=%s)",
                           batch_kind, top["provider"], top["model"])
                return ""
            except Exception as e:  # noqa: BLE001
                logger.debug("call_llm: batch enqueue failed (%s) — falling back to a synchronous call", e)

    # Options passed to each attempt.
    kwargs = dict(repo_checkout_path=repo_checkout_path, json_schema=json_schema,
                  enable_native_tools=enable_native_tools, search_model=search_model,
                  profile=profile, extra_add_dirs=extra_add_dirs)
    # Is an agentic repo tool loop wanted, and can any candidate do it?
    agentic_repo_requested = bool(enable_native_tools and repo_checkout_path and not tools)
    agentic_repo_available = any(
        ((c.get("provider") or "").lower().strip() == "claude_cli")
        or bool((c.get("caps") or {}).get("supports_tools"))
        for c in chain
    ) if agentic_repo_requested else False
    # Iteration and output limits for the tool loop.
    try:
        agentic_repo_max_iter = int(config.get("FIX_AGENTIC_MAX_ITERATIONS", 8) or 8)
    except Exception:
        agentic_repo_max_iter = 8
    try:
        agentic_repo_max_chars = int(config.get("FIX_AGENTIC_TOOL_MAX_CHARS", 12000) or 12000)
    except Exception:
        agentic_repo_max_chars = 12000

    # Limit concurrent picker calls.
    # A chain made only of LM-pool entries has its own, wider limit (one slot per worker).
    sem = _get_category_semaphore(
        "PICKER_POOL" if chain and all((c.get("provider") or "").lower().strip() == "lm_pool" for c in chain) else "PICKER")
    sem.acquire()
    try:
        # Try each candidate in order.
        last_err = None
        for candidate in chain:
            provider = (candidate.get("provider") or "").lower().strip()
            # Skip candidates without tool support when one with it exists.
            if (agentic_repo_requested and agentic_repo_available
                    and provider != "claude_cli"
                    and not (candidate.get("caps") or {}).get("supports_tools")):
                last_err = "agentic repo tools requested but candidate has no tool support"
                continue

            if (agentic_repo_requested and provider != "claude_cli"
                    and (candidate.get("caps") or {}).get("supports_tools")):
                # The build loop drops response_format: forcing a JSON schema on
                # every turn steers models into answering with the summary
                # instead of calling the edit tools.
                agent_kwargs = dict(kwargs, json_schema=None) if profile == "build" else kwargs

                def _agent_call(agent_messages, agent_tools, _cand=candidate, _kw=agent_kwargs):
                    """Run one tool-loop turn on this candidate, raising on failure."""
                    result, err = _try_candidate(_cand, agent_messages, agent_tools, False,
                                                 task_id, config, **_kw)
                    if err is not None:
                        raise Exception(err)
                    return result

                try:
                    if profile == "build":
                        # Feature build on a function-calling API model (e.g.
                        # Copilot): the model edits the checkout through
                        # repo_tools.BUILD_TOOLS instead of claude_cli's
                        # native Edit/Write.
                        try:
                            build_max_iter = int(config.get("FEATURE_BUILD_MAX_ITERATIONS", 40) or 40)
                        except Exception:
                            build_max_iter = 40
                        logger.info("call_llm: build agent via %s/%s (tool loop, max %d steps)",
                                    candidate.get("provider"), candidate.get("model"), build_max_iter)
                        result = repo_tools.run_mutating_agent(
                            _agent_call, messages, repo_checkout_path,
                            max_iterations=build_max_iter,
                            max_result_chars=agentic_repo_max_chars,
                            logger=logger,
                        )
                    else:
                        # Otherwise run the read-only fix loop.
                        result = repo_tools.run_agentic_fix(
                            _agent_call, messages, repo_checkout_path,
                            max_iterations=agentic_repo_max_iter,
                            max_result_chars=agentic_repo_max_chars,
                            logger=logger,
                        )
                    # Report which model won, then return.
                    if used_model_out is not None:
                        used_model_out.update({"key": candidate["key"], "provider": candidate["provider"],
                                               "model": candidate["model"], "base_url": candidate["base_url"]})
                    return result
                except LmPoolDispatchUnknown:
                    raise
                except Exception as e:  # noqa: BLE001 - try the next routed candidate
                    last_err = e
                    if used_model_out is not None:
                        # Report a failed endpoint too, so a retry can exclude it.
                        used_model_out.setdefault("failed_keys", []).append(candidate["key"])
                    continue

            # Plain call; on success report the winner and return.
            result, err = _try_candidate(candidate, messages, tools, effective_stream, task_id, config, **kwargs)
            if err is None:
                if used_model_out is not None:
                    used_model_out.update({"key": candidate["key"], "provider": candidate["provider"],
                                           "model": candidate["model"], "base_url": candidate["base_url"]})
                return result
            # Remember the error and move on; all failed if we get here.
            last_err = err
            if used_model_out is not None:
                # Report a failed endpoint too, so a retry can exclude it.
                used_model_out.setdefault("failed_keys", []).append(candidate["key"])
        raise Exception(f"All LLM candidates failed. Last error: {last_err}")
    finally:
        sem.release()


# Shared LLM Utility
LM_COMPLETE_TIMEOUT_S = 7245  # the hub's bounded CPU queue wait plus inference
# AB task -> LM task, tried before any cloud provider. Settings may replace the map;
# an empty config["lm_llm_tasks"] turns local routing off. The hub still decides
# which tasks it allows, so an unconfigured hub answers not_configured and AB falls on.
DEFAULT_LM_TASKS = {
    "triage": "scout", "identify_files": "scout", "classify": "scout",
    "log_review": "summary", "log_analysis": "summary",
    "pr_summary": "pr_summary", "fix": "coding",
}


LM_PROMPT_MAX_BYTES = 160000  # the hub rejects prompts over 192 KiB; this leaves room in the 64k-token context for the reply


def _fit_lm_prompt(prompt):
    """Keep a prompt within the hub's size limit by dropping its middle (head and tail carry the task)."""
    raw = prompt.encode("utf-8", errors="replace")
    if len(raw) <= LM_PROMPT_MAX_BYTES:
        return prompt
    half = LM_PROMPT_MAX_BYTES // 2
    logger.info("LM prompt of %d bytes trimmed to fit the pool limit", len(raw))
    return (raw[:half].decode("utf-8", errors="ignore")
            + "\n\n[... middle of the prompt omitted to fit the local model limit ...]\n\n"
            + raw[-half:].decode("utf-8", errors="ignore"))


@request_activity.pool
def _lm_hub_request(task, prompt=None, response_format=None, request_scope=None, *,
                    task_id=None, on_progress=None, chat=None):
    """Send one LLM_COMPLETE job, distinguishing no hub from an unknown dispatch outcome.

    ``chat`` (a {"messages", "tools"} dict) switches the job to chat format: the
    hub validates the messages + tool schemas itself and dispatches LLM_CHAT to
    a supports_chat_v1 worker, replying with {"message": {...}} instead of
    {"text": ...}. Prompt-only callers never pass it."""
    import inspect
    from workers import _get_hub_agent_client
    client = _get_hub_agent_client()
    if not client:
        return {"status": "ERROR", "code": "no_hub"}
    if chat is not None:
        payload = {"task": task, "format": "chat", "chat": chat}
    else:
        payload = {"task": task, "prompt": prompt if response_format else _fit_lm_prompt(prompt)}
        if response_format:
            payload["format"] = response_format

    # Detect whether the hub client supports HUB_PROGRESS callbacks + rolling idle timers.
    req_sync = getattr(client, "request_sync", None)
    try:
        supports_progress = callable(req_sync) and "on_progress" in inspect.signature(req_sync).parameters
    except (TypeError, ValueError):
        supports_progress = False

    last_logged = [None]
    # Latest hub-reported queue state for this request; the dispatch wait below
    # watches it to abandon a job that is still queued past the queue budget.
    queue_watch = {"state": None, "since": None}

    def _handle_progress(info):
        """Log queue/running transitions and surface them on Mission Control's active task card."""
        if not isinstance(info, dict):
            return
        state = info.get("state") or info.get("queue_state")
        if state in ("queued", "running"):
            queue_watch["state"] = state
        if callable(on_progress):
            on_progress(info)
        if state == "queued":
            step = f"Waiting on LabManager LLM ({task}); queue rank unconfirmed"
        elif state == "running":
            step = (f"Worker reported an active job on LabManager LLM ({task})"
                    if info.get("worker_state") == "executing"
                    else f"Assigned on LabManager LLM ({task}); execution unconfirmed")
        else:
            return
        if state != last_logged[0]:
            last_logged[0] = state
            logger.info("LM pool progress thread=%s task=%s %s", threading.get_ident(), task, step)
        if task_id:
            try:
                from app_state import set_task_step
                set_task_step(task_id, step)
            except Exception:  # noqa: BLE001 — UI step updates are best-effort
                pass

    max_total = LM_COMPLETE_TIMEOUT_S + 3600

    def _dispatch():
        """One blocking hub wait. Runs on a daemon thread so the queue budget
        below can abandon a job that is still queued instead of idling here for
        the hub's full bounded queue wait."""
        if request_scope:
            import local_requests
            # Always hand over the callback: complete() puts it on the wire only when the client supports
            # it, but a status reply can still deliver cached proof through it.
            return local_requests.complete(client, payload, request_scope, LM_COMPLETE_TIMEOUT_S,
                                           on_progress=_handle_progress, max_total_timeout=max_total)
        if supports_progress:
            wire_payload = {**payload, "notify_progress": True}
            return client.request_sync(
                "LLM_COMPLETE", wire_payload, timeout=LM_COMPLETE_TIMEOUT_S, report_failure=True,
                on_progress=_handle_progress, max_total_timeout=max_total,
            )
        return client.request_sync("LLM_COMPLETE", payload,
                                   timeout=LM_COMPLETE_TIMEOUT_S, report_failure=True)

    box = {}
    done = threading.Event()

    def _run():
        try:
            box["reply"] = _dispatch()
        except BaseException as exc:  # noqa: BLE001 — re-raised on the calling thread
            box["error"] = exc
        finally:
            done.set()

    # Carry the caller's context (worker_activity's _POOL_TOKEN) into the wait
    # thread so journal writes made there still bind to this call's observer.
    _ctx = contextvars.copy_context()
    threading.Thread(target=lambda: _ctx.run(_run), name="lm-hub-dispatch",
                     daemon=True).start()
    budget_s = _lm_pool_queue_wait_s()
    # Hard safety cap: the wire wait ends on its own well before this; the loop
    # must never spin forever if a client misbehaves.
    deadline = time.monotonic() + max_total + 60
    while not done.wait(timeout=_LM_QUEUE_POLL_S):
        if queue_watch["state"] == "queued":
            if queue_watch["since"] is None:
                queue_watch["since"] = time.monotonic()
            waited = time.monotonic() - queue_watch["since"]
            if waited >= budget_s:
                raise LmPoolBusy(
                    "LM pool %s busy: job queued %.0fs (budget %.0fs); overflowing to free cloud"
                    % (task, waited, budget_s))
        if time.monotonic() > deadline:
            break
    if "error" in box:
        raise box["error"]
    reply = box.get("reply")
    if isinstance(reply, dict) and (reply.get("status") == "SUCCESS"
                                    or reply.get("code") in ("truncated_response", "invalid_response", "invalid_python")):
        metrics = reply.get("metrics")
        metrics = metrics if isinstance(metrics, dict) else {}
        numbers = {key: metrics[key] for key in ("num_predict", "eval_count", "prompt_eval_count", "response_chars")
                   if type(metrics.get(key)) is int and 0 <= metrics[key] < 2**53}
        reason = metrics.get("done_reason")
        reason = reason if reason in ("stop", "length") else "unknown"
        outcome = reply.get("code") if reply.get("code") in (
            "truncated_response", "invalid_response", "invalid_python") else "success"
        safe_task = task if task in ("scout", "summary", "pr_summary", "coding", "reasoning",
                                     "review", "review_deep", "docs", "orchestrator") else "other"
        msg = reply.get("message")
        text = msg.get("content") if isinstance(msg, dict) else reply.get("text")
        logger.info("LM completion diagnostics thread=%s task=%s outcome=%s done_reason=%s metrics=%s received_chars=%s",
                    threading.get_ident(), safe_task, outcome, reason, numbers,
                    len(text) if isinstance(text, str) else "unknown")
    return reply


def _lm_chat_messages(messages):
    """Normalize internal messages to the hub's strict chat contract.

    The hub (llm_chat.native_request) accepts only string content, OpenAI-shaped
    tool_calls ({"id", "type", "function"} with string JSON arguments) and
    {"role", "content", "tool_call_id"} tool results, and rejects anything else
    with an opaque "invalid chat". Coerce here so a slightly-off internal
    message degrades into a valid request instead of a dispatch failure."""
    out = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "")
        if role not in ("system", "user", "assistant", "tool"):
            continue
        if role == "tool":
            content = m.get("content")
            if not isinstance(content, str):
                continue
            out.append({"role": "tool", "content": content,
                        "tool_call_id": str(m.get("tool_call_id") or "")})
            continue
        content = m.get("content")
        if content is None:
            content = ""
        elif not isinstance(content, str):
            content = str(content)
        msg = {"role": role, "content": content}
        calls = m.get("tool_calls")
        if role == "assistant" and isinstance(calls, list) and calls:
            norm = []
            for i, tc in enumerate(calls):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                args = fn.get("arguments")
                if not isinstance(args, str):
                    try:
                        args = json.dumps(args if isinstance(args, dict) else {})
                    except (TypeError, ValueError):
                        args = "{}"
                else:
                    # The hub json.loads arguments and requires an object; anything
                    # else would fail the whole chat request, so degrade to {}.
                    try:
                        if not isinstance(json.loads(args), dict):
                            args = "{}"
                    except (TypeError, ValueError):
                        args = "{}"
                norm.append({"id": str(tc.get("id") or f"call_{i}"), "type": "function",
                             "function": {"name": str(fn.get("name") or ""), "arguments": args}})
            if norm:
                msg["tool_calls"] = norm
        out.append(msg)
    return out


def _request_lm_pool(model, messages, *, task_id=None, tools=None):
    """Run a chat on the LM worker pool; ``model`` is the pool task.

    Prompt-only when no ``tools`` were offered (the pool takes text); with tools
    the request goes out as a chat-format job the hub dispatches as LLM_CHAT to
    a supports_chat_v1 worker, and the return contract matches _request_copilot's:
    a bare string when no tools were offered, else {"text", "tool_calls"}.

    Unlike lm_complete, a miss raises, so the picker fails over to the next entry.
    """
    chat = None
    if tools:
        msgs = _lm_chat_messages(messages)
        if not msgs:
            raise Exception("LM pool chat request had no usable messages")
        chat = {"messages": msgs, "tools": _tools_to_openai(tools)}
    try:
        if chat is not None:
            opts = {"chat": chat}
            if task_id:
                opts["task_id"] = task_id
            reply = _lm_hub_request(model, None, **opts)
        else:
            # Flatten the chat into one prompt: the pool takes text, not messages.
            prompt = "\n\n".join(str(m.get("content") or "") for m in (messages or []) if isinstance(m, dict))
            opts = {"task_id": task_id} if task_id else {}
            reply = _lm_hub_request(model, prompt, **opts)
    except LmPoolBusy:
        # Already a typed busy signal (queue budget expired): let it overflow.
        raise
    except Exception as e:
        raise LmPoolDispatchUnknown("LM pool %s dispatch outcome unknown" % model) from e
    if not isinstance(reply, dict) or reply.get("status") != "SUCCESS":
        code = reply.get("code") or reply.get("error") if isinstance(reply, dict) else "no hub connection"
        if code == "dispatch_outcome_unknown" or reply is None:
            raise LmPoolDispatchUnknown("LM pool %s dispatch outcome unknown" % model)
        if _lm_busy_signal(code):
            # Admission refused / throttled: the picker overflows to free cloud
            # rather than retrying behind the same busy slots.
            raise LmPoolBusy("LM pool %s busy: %s" % (model, code))
        raise Exception(f"LM pool {model} unavailable: {code}")
    msg = reply.get("message")
    if isinstance(msg, dict):
        # Chat-format reply: {"role": "assistant", "content", "tool_calls"?}.
        text = msg.get("content")
        text = text if isinstance(text, str) else ("" if text is None else str(text))
        raw_tcs = msg.get("tool_calls")
        tool_calls = None
        if isinstance(raw_tcs, list) and raw_tcs:
            tool_calls = [
                {"id": tc.get("id") or f"call_{i}", "function": {
                    "name": (tc.get("function") or {}).get("name") or "",
                    "arguments": (tc.get("function") or {}).get("arguments") or "{}"}}
                for i, tc in enumerate(raw_tcs) if isinstance(tc, dict)]
        return {"text": text, "tool_calls": tool_calls or None}
    text = reply.get("text")
    if not isinstance(text, str) or not text.strip():
        raise Exception(f"LM pool {model} returned no text")
    return text


class LmPoolUnavailable(Exception):
    """The LM pool could not run a pool-only task; AB must not fall back to cloud."""


class LmPoolDispatchUnknown(LmPoolUnavailable):
    """A dispatched local request may still be running and must not be replayed automatically."""


class LmPoolDeferred(LmPoolUnavailable):
    """No eligible local capacity was available; the caller can queue this work."""


class LmPoolBusy(Exception):
    """The LM pool's worker slots are busy: the hub admitted the job to its queue
    (or answered a busy code / 429 / 503) and AB should NOT keep waiting there.

    Deliberately NOT a subclass of LmPoolUnavailable — the pool-only guards
    (feature_build, fix_engine) must not swallow it. The picker chain treats it
    as an ordinary per-candidate failure and overflows to the next seat
    (NVIDIA NIM / OpenRouter :free) instead of idling behind the hub queue."""


# Hub reply codes (and error-text markers) that mean "slots busy — overflow,
# don't queue". A job the hub already dispatched stays in the unknown-outcome
# lane (LmPoolDispatchUnknown); these are admission refusals / throttles.
_LM_BUSY_CODES = frozenset(("no_capacity", "pool_busy", "llm_pool_busy", "queue_full",
                            "workers_busy", "request_running"))
_LM_BUSY_MARKERS = ("429", "503")


def _lm_busy_signal(code):
    """True when a hub reply code / error text means the pool is busy."""
    s = str(code or "").lower()
    if s in _LM_BUSY_CODES:
        return True
    return any(marker in s for marker in _LM_BUSY_MARKERS)


# How long a job may sit in the hub queue before AB abandons the wait and
# overflows to free cloud (config: LM_POOL_QUEUE_WAIT_S; 0 overflows on the
# first queued heartbeat). The wire wait itself is unchanged — the abandoned
# daemon wait may still complete on the hub; a completion has no AB state to
# corrupt, so dropping it only costs the queued inference.
LM_POOL_QUEUE_WAIT_DEFAULT_S = 300
_LM_QUEUE_POLL_S = 0.5
# Keep the picker off a saturated pool this long after a busy overflow, so the
# next call does not re-queue behind the same busy slots (breaker-scoped).
LM_POOL_BUSY_COOLDOWN_S = 300


def _lm_pool_queue_wait_s():
    """The configured queue budget in seconds (never negative)."""
    try:
        cfg = load_config() or {}
    except Exception:  # noqa: BLE001 — a config read failure must not strand the pool
        cfg = {}
    try:
        value = float(cfg.get("LM_POOL_QUEUE_WAIT_S", LM_POOL_QUEUE_WAIT_DEFAULT_S))
    except (TypeError, ValueError):
        value = LM_POOL_QUEUE_WAIT_DEFAULT_S
    return max(0.0, value)


def _lm_try(target, prompt, response_format=None, request_scope=None, *, task_id=None):
    """One hub attempt: (text, code); text is None on any miss."""
    try:
        options = {}
        if response_format:
            options["response_format"] = response_format
        if request_scope:
            options["request_scope"] = request_scope
        if task_id:
            options["task_id"] = task_id
        reply = _lm_hub_request(target, prompt, **options)
    except LmPoolBusy:
        # Busy is a known, side-effect-free miss: report it as such so the
        # caller overflows to free cloud instead of treating it as unknown.
        return None, "pool_busy"
    except config_store.ProcessedStoreError:
        raise
    except Exception as e:  # noqa: BLE001
        logger.info("LM %s request failed with unknown outcome: %s", target, e)
        return None, "dispatch_outcome_unknown"
    if isinstance(reply, dict) and reply.get("status") == "SUCCESS":
        text = reply.get("text")
        if isinstance(text, str) and text.strip():
            return text, None
        return None, "empty"
    if isinstance(reply, dict) and reply.get("request_state") == "unknown":
        return None, "dispatch_outcome_unknown"
    return None, (reply.get("code") or "error") if isinstance(reply, dict) else "dispatch_outcome_unknown"


def lm_complete(lm_task, prompt, system_prompt, config, defer_local=False,
                *, response_format=None, repo_checkout_path=None, profile="readonly",
                checkpoint=None, resume_state=None, request_scope=None, task_id=None):
    """Run a local job, optionally using guarded checkout tools.

    The AB task maps through config["lm_llm_tasks"] ({ab_task: lm_task}); the hub
    decides the tenant and the allowed tasks from the AppBuilder client certificate.
    A pool miss returns None so the caller's normal chain runs and zero-cost work
    spills over to the unified free pool (free NVIDIA NIM and OpenRouter :free)
    automatically. A dispatch with an unknown outcome raises rather than replaying
    within this call. When defer_local is true, a known capacity or
    disconnected-hub miss raises LmPoolDeferred so the caller can queue this work
    instead of burning a synchronous wait.
    A checkout enables the existing bounded repository loop (LM_REPO_TOOLS
    defaults on). Its JSON turns never trim structured input, retry a failed
    completion, or fall back to cloud. Busy turns defer the whole local job.
    """
    mapping = (config or {}).get("lm_llm_tasks")
    if not isinstance(mapping, dict):
        mapping = DEFAULT_LM_TASKS
    target = mapping.get(lm_task)
    if not isinstance(target, str) or not target:
        return None
    if response_format not in (None, "json"):
        raise ValueError("Unsupported local completion format")
    effective_task_id = task_id or (str(request_scope) if request_scope else None)
    # Tools execute only on AB, inside the existing checkout-confined executor.
    if repo_checkout_path and (config or {}).get("LM_REPO_TOOLS", True):
        from local_repo_agent import POOL_TOOL_SYSTEM, run_pool_repo_agent

        def complete_turn(serialized):
            """Keep every tool turn local and propagate queue/unknown outcomes."""
            return lm_complete(lm_task, serialized, POOL_TOOL_SYSTEM, config,
                               defer_local=True, response_format="json",
                               request_scope=request_scope, task_id=effective_task_id)

        messages = [{"role": "system", "content": system_prompt or ""},
                    {"role": "user", "content": prompt}]
        return run_pool_repo_agent(
            complete_turn, messages, repo_checkout_path, logger=logger, profile=profile,
            max_iterations=40 if profile in ("build", "fix_edit") else 8,
            checkpoint=checkpoint, resume_state=resume_state)
    full = ("%s\n\n%s" % (system_prompt, prompt)) if system_prompt else prompt
    if response_format and len(full.encode("utf-8")) > LM_PROMPT_MAX_BYTES:
        raise ValueError("Local JSON conversation exceeds the pool prompt budget")
    options = {}
    if response_format:
        options["response_format"] = response_format
    if request_scope:
        options["request_scope"] = request_scope
    if effective_task_id:
        options["task_id"] = effective_task_id
    text, code = _lm_try(target, full, **options)
    if text is not None:
        return text
    if code == "dispatch_outcome_unknown":
        raise LmPoolDispatchUnknown("LM pool %s dispatch outcome unknown" % target)
    if code == "pool_busy":
        # Slots busy / queue budget expired: overflow to free cloud (None lets
        # call_llm fall through to the picker) instead of queue-waiting. A
        # defer_local caller (the repo-tool loop) gets the busy signal typed.
        if defer_local:
            raise LmPoolBusy("LM pool %s busy; queue work overflowed to free cloud" % target)
        return None
    if defer_local and code in (
            "no_capacity", "no_hub", "request_running", "request_status_unavailable"):
        raise LmPoolDeferred("Waiting for eligible local capacity for %s (%s)" % (target, code))
    return None


def _openrouter_free_sort_key(candidate):
    """Order OpenRouter :free candidates: Nemotron first (highest capability rank),
    then other *:free models, then the generic openrouter/free router last."""
    model = (candidate.get("model") or "").lower().strip()
    caps = candidate.get("caps") or {}
    rank = model_registry.capability_rank(caps)
    if "nemotron" in model:
        bucket = 0
    elif model == "openrouter/free":
        bucket = 2
    else:
        bucket = 1
    return (bucket, -rank, model)


def openrouter_free_candidates(config, exclude_models=(), requirements=None):
    """Return available OpenRouter free-tier candidates ordered Nemotron-first.

    Honors the ``openrouter_free_first`` config knob plus caller exclusions,
    routing gates (pin/restrict) and hard capability limits (complexity, context)."""
    if not openrouter_free_first_enabled(config):
        return []
    try:
        candidates = _enumerate_candidates(config)
    except Exception as e:  # noqa: BLE001 - discovery failure must not block fallback
        logger.debug("openrouter_free_candidates: enumeration failed: %s", e)
        return []
    out = []
    for c in candidates:
        if not c.get("available", True):
            continue
        if not _is_openrouter_free_model(c.get("provider"), c.get("model"), c.get("caps")):
            continue
        if exclude_models and model_selection.is_excluded(c, exclude_models):
            continue
        if requirements is not None:
            if model_selection._routing_exclusion(c, requirements) is not None:
                continue
            if not model_selection._passes_capability(c.get("caps") or {}, requirements):
                continue
        out.append(c)
    out.sort(key=_openrouter_free_sort_key)
    return out


def _rotate_free_candidates(cands, prompt, system_prompt, config, *, messages=None,
                            tools=None, task_id=None, used_model_out=None,
                            repo_checkout_path=None, enable_native_tools=False,
                            profile="readonly", json_schema=None, stream=False):
    """Try each free candidate in order, rotating on rate-limit/exhaustion, until
    one succeeds (returns its reply) or all are exhausted/cooling down (None).
    Shared by try_openrouter_free (the legacy OpenRouter-only shortcut) and
    try_free_cloud (the provider_priority_order-aware NIM + OpenRouter path)."""
    # Build chat messages when callers supply plain system/user prompts.
    if messages is None:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ]
    # Try each candidate in order, rotating on rate-limit/exhaustion.
    for c in cands:
        res, err = _try_candidate(
            c, messages, tools, bool(stream), task_id, config,
            repo_checkout_path=repo_checkout_path,
            enable_native_tools=enable_native_tools,
            profile=profile, json_schema=json_schema,
        )
        # Return immediately on a usable reply and record the winning model.
        if err is None and res is not None and (not isinstance(res, str) or res.strip()):
            if isinstance(used_model_out, dict):
                used_model_out.update(
                    key=c["key"], provider=c["provider"],
                    model=c["model"], base_url=c.get("base_url") or "",
                    cost_tier="free",
                )
            return res
        # Record the failed candidate key and short-circuit on account-wide 402.
        if isinstance(used_model_out, dict):
            used_model_out.setdefault("failed_keys", []).append(c["key"])
        if err == "credit_exhausted":
            logger.info("Account-level credit error on %s; falling back to the next free seat.",
                        c.get("model"))
            break
        logger.info("Free candidate %s unavailable (%s); rotating.",
                    c.get("model"), str(err)[:120])
    return None


def try_openrouter_free(prompt, system_prompt, config, *, messages=None, tools=None,
                        task_id=None, used_model_out=None, exclude_models=(),
                        requirements=None, repo_checkout_path=None,
                        enable_native_tools=False, profile="readonly",
                        json_schema=None, stream=False):
    """Try OpenRouter :free (Nemotron-first), rotating on exhaustion/429 until
    one succeeds or all :free candidates are exhausted/cooling down (returns None)."""
    # Honor the operator's opt-out knob before touching external free providers.
    if not openrouter_free_first_enabled(config):
        return None
    # Enumerate available OpenRouter :free candidates ordered Nemotron-first, capped per call.
    cands = openrouter_free_candidates(
        config, exclude_models=exclude_models, requirements=requirements,
    )[:_openrouter_free_max_attempts(config)]
    if not cands:
        return None
    return _rotate_free_candidates(
        cands, prompt, system_prompt, config, messages=messages, tools=tools,
        task_id=task_id, used_model_out=used_model_out,
        repo_checkout_path=repo_checkout_path, enable_native_tools=enable_native_tools,
        profile=profile, json_schema=json_schema, stream=stream,
    )


def _free_cloud_sort_key(candidate):
    """Priority order inside the free-cloud group: NVIDIA NIM first, then
    OpenRouter Nemotron :free, then other OpenRouter :free models, with the
    generic "openrouter/free" router last."""
    provider = (candidate.get("provider") or "").lower().strip()
    model = (candidate.get("model") or "").lower().strip()
    caps = candidate.get("caps") or {}
    rank = model_registry.capability_rank(caps)
    if provider == "nvidia":
        bucket = 0
    elif "nemotron" in model:
        bucket = 1
    elif model == "openrouter/free":
        bucket = 3
    else:
        bucket = 2
    return (bucket, -rank, model)


def free_cloud_candidates(config, exclude_models=(), requirements=None):
    """Return available FREE-CLOUD candidates — NVIDIA NIM plus OpenRouter :free
    models — ordered NIM-first, then OpenRouter Nemotron :free.

    This is the free-first seat list for an explicit ``provider_priority_order``
    of ("free_cloud", "lm_pool"): it honors caller exclusions, routing gates
    (pin/restrict) and hard capability limits, and returns [] when the LM pool
    is ordered first (the operator asked for the pool to be tried before any
    free cloud seat)."""
    if provider_priority_order(config) == ("lm_pool", "free_cloud"):
        return []
    try:
        candidates = _enumerate_candidates(config)
    except Exception as e:  # noqa: BLE001 - discovery failure must not block fallback
        logger.debug("free_cloud_candidates: enumeration failed: %s", e)
        return []
    out = []
    for c in candidates:
        if not c.get("available", True):
            continue
        if model_registry.provider_group(c.get("provider"), c.get("model")) != "free_cloud":
            continue
        if exclude_models and model_selection.is_excluded(c, exclude_models):
            continue
        if requirements is not None:
            if model_selection._routing_exclusion(c, requirements) is not None:
                continue
            if not model_selection._passes_capability(c.get("caps") or {}, requirements):
                continue
        out.append(c)
    out.sort(key=_free_cloud_sort_key)
    return out


def try_free_cloud(prompt, system_prompt, config, *, messages=None, tools=None,
                   task_id=None, used_model_out=None, exclude_models=(),
                   requirements=None, repo_checkout_path=None,
                   enable_native_tools=False, profile="readonly",
                   json_schema=None, stream=False):
    """Try the free-cloud seats (NVIDIA NIM, then OpenRouter :free Nemotron-first),
    rotating on exhaustion/429 until one succeeds or all are cooling down
    (returns None so the caller falls back to the LM pool)."""
    cands = free_cloud_candidates(
        config, exclude_models=exclude_models, requirements=requirements,
    )[:_openrouter_free_max_attempts(config)]
    if not cands:
        return None
    return _rotate_free_candidates(
        cands, prompt, system_prompt, config, messages=messages, tools=tools,
        task_id=task_id, used_model_out=used_model_out,
        repo_checkout_path=repo_checkout_path, enable_native_tools=enable_native_tools,
        profile=profile, json_schema=json_schema, stream=stream,
    )


def call_llm(prompt, system_prompt="You are a helpful AI assistant.", task_id=None, messages=None, tools=None, stream=None,
             repo_checkout_path=None, json_schema=None, enable_native_tools=False, search_model=None, profile="readonly",
             extra_add_dirs=None, requirements=None, batch_kind=None, batch_context=None, used_model_out=None,
             config=None, lm_task=None, defer_local=False):
    """Generic LLM caller. Routing is capability/cost-aware: the required
    ``requirements=<LlmRequirements>`` describes what the call needs (complexity,
    context size, structured output, restrict/exclude, escalation) and
    model_selection.select_model picks the cheapest capable candidate, with
    per-endpoint credit / per-model rate-limit awareness and identity-keyed
    failover — see _call_llm_with_requirements.

      batch_kind=/batch_context=      — only consulted when requirements.batch_ok
                                        is True (see _call_llm_with_requirements):
                                        routes the call through batch.py's
                                        fire-and-forget enqueue()/
                                        register_handler(batch_kind, fn) path
                                        instead of a synchronous call, returning
                                        "" immediately.
      used_model_out=                — when given a dict, is populated in place
                                        with the winning candidate's identity.

    ``repo_checkout_path`` + ``enable_native_tools`` enables either claude_cli's
    native Read/Grep/Glob path or, for tool-capable API providers, AppBuilder's
    local read-only repo-tool loop. ``json_schema``/``search_model`` remain
    claude_cli-specific. Distinct from the generic ``tools=`` param (an
    OpenAI-style function-schema every OTHER provider consumes; claude_cli has
    no such API param).

    Endpoints in a 1-hour credit-exhaustion cooldown are skipped automatically.
    Concurrency: LLM_MAX_CONCURRENT gates per selection category; a per-model
    lock serialises jobs against the same model.
    """
    # config override: interactive callers (the Anthropic proxy) pass a config
    # with short per-attempt timeouts / no retries so a slow or stuck upstream
    # fails over fast instead of blocking the client for minutes on the
    # autonomous-engine defaults (LLM_TIMEOUT=900, LLM_MAX_RETRIES=5). Defaults
    # to the on-disk config for every existing caller.
    config = config if config is not None else load_config()
    # Free-first for LM-routed tasks. An explicit provider_priority_order governs
    # when set: ("free_cloud", "lm_pool") tries the free-cloud seats (NVIDIA NIM +
    # OpenRouter :free) until exhausted/cooling down, then the LM pool;
    # ("lm_pool", "free_cloud") goes straight to the pool. Absent setting: the
    # legacy openrouter_free_first knob (OpenRouter-only) keeps governing.
    if lm_task and not (messages or tools or repo_checkout_path or enable_native_tools or stream):
        _prio = provider_priority_order(config)
        if _prio != ("lm_pool", "free_cloud"):
            _free_fn = None
            if _prio:
                _free_fn = try_free_cloud
            elif openrouter_free_first_enabled(config):
                _free_fn = try_openrouter_free
            if _free_fn is not None:
                text = _free_fn(
                    prompt, system_prompt, config, task_id=task_id,
                    used_model_out=used_model_out, requirements=requirements,
                )
                if text is not None:
                    return text
        text = lm_complete(lm_task, prompt, system_prompt, config, defer_local=defer_local, task_id=task_id)
        if text is not None:
            if isinstance(used_model_out, dict):
                used_model_out.update(provider="lm", model="lm:" + str(lm_task))
            return text
    # The picker path is the only one left.
    if requirements is None:
        raise ValueError("call_llm requires a requirements=LlmRequirements (the "
                         "capability/cost-aware picker path); legacy slot routing "
                         "was retired in the LLM Selection Redesign.")
    return _call_llm_with_requirements(requirements, prompt, system_prompt, messages, tools, stream, task_id,
                                       config, repo_checkout_path=repo_checkout_path, json_schema=json_schema,
                                       enable_native_tools=enable_native_tools, search_model=search_model,
                                       profile=profile, extra_add_dirs=extra_add_dirs,
                                       batch_kind=batch_kind, batch_context=batch_context,
                                       used_model_out=used_model_out)


def is_llm_cooldown_error(e) -> bool:
    """True if this exception is the 'every LLM provider is cooling down / rate-
    limited / out of credit' transient (raised by call_llm) — an EXPECTED deferral,
    not a fault. Callers that wrap call_llm use it to log at WARNING instead of
    ERROR so a routine billing cooldown doesn't read as a real failure."""
    # Match any cooldown marker.
    s = str(e).lower()
    return any(k in s for k in ("credit_cooldown", "credit_exhausted",
                                "rate_limited", "providers cooling down", "spend_gate"))


# Text and status-code markers of an auth failure.
_LLM_AUTH_MARKERS = ("not authenticated", "not logged in", "forbidden", "unauthorized",
                     "invalid api key", "invalid_api_key", "authentication_error",
                     "permission denied", "missing scope")
_LLM_AUTH_STATUS_RE = re.compile(r"\b(401|403)\b")


def is_llm_auth_error(e) -> bool:
    """True when an LLM call failed on CREDENTIALS or PERMISSIONS -- a provider
    that is not logged in, a token without access, a subscription that does not
    cover the model.

    These are operator-actionable configuration states, not AppBuilder defects.
    The panel already degrades gracefully when one reviewer is unavailable: the
    remaining reviewers carry the verdict. So a credential problem is a WARNING
    about configuration, not an ERROR about a fault -- and at ERROR it was
    harvested by AppBuilder's own log scanner and filed as a bug against
    AppBuilder (ab#17, ab#190), which no code change could ever close.

    A rate-limit / quota cooldown is deliberately excluded and left to
    is_llm_cooldown_error: it is a transient, and reporting it as an auth
    problem would send an operator to re-authenticate a provider that is
    perfectly well authenticated.

    The 401/403 codes are matched on word boundaries, so a token count or a
    commit SHA containing those digits is not mistaken for a status code."""
    # No error, or a cooldown: not an auth problem.
    if e is None:
        return False
    if is_llm_cooldown_error(e):
        return False
    # Match an auth marker or a 401/403 code.
    s = str(e).lower()
    return any(k in s for k in _LLM_AUTH_MARKERS) or bool(_LLM_AUTH_STATUS_RE.search(s))


# System prompt and input size cap for log analysis.
LOG_ANALYSIS_SYSTEM_PROMPT = (
    "You are a senior SRE reading application logs for the user. Be concise, "
    "specific, and calm. Do not invent problems that aren't in the logs."
)
_LOG_ANALYSIS_MAX_CHARS = 16000


def analyze_logs(log_text, title="logs", task_id=None, requirements=None):
    """Ask the configured LLM whether anything is wrong in `log_text`, what it means,
    and what to check — the shared brain behind AppBuilder's Log Analysis panel AND the
    LM hub's delegated ANALYZE_LOGS request. Returns the analysis string, which BEGINS
    with a machine-parseable `VERDICT: none|watch|escalate` line (see parse_log_verdict).
    Raises on LLM failure so callers can classify cooldown vs. error. Char-caps the tail.

    requirements=<LlmRequirements> is caller-supplied (LLM Selection Redesign Phase 5,
    site #17) rather than a single baked-in profile, because this function's two
    callers have opposite latency needs: routes.py's Log Analysis panel has a human
    watching (latency_sensitive=True), while hub_agent.py's delegated ANALYZE_LOGS
    request runs off the event loop with no one blocking on it. Defaults to a plain
    complexity="small" profile (latency_sensitive=False) if the caller doesn't pass
    one, so this never regresses to raising on a missing param."""
    # Keep only the newest part of long logs.
    text = log_text or ""
    if len(text) > _LOG_ANALYSIS_MAX_CHARS:
        text = text[-_LOG_ANALYSIS_MAX_CHARS:]
    # Ask for a VERDICT line, then a short plain answer.
    prompt = (
        f"These are the most recent {title}. Analyze them.\n\n"
        "Begin your reply with EXACTLY one of these lines (nothing before it):\n"
        "  VERDICT: none      — logs look healthy, no action needed\n"
        "  VERDICT: watch     — a minor issue worth noting, but no fix needed yet\n"
        "  VERDICT: escalate  — a real problem (ERROR-class, repeated, or novel) that "
        "should be investigated/fixed\n\n"
        "Then, on the following lines, answer:\n"
        "1. **Is there a problem?** yes/no up front.\n"
        "2. **If yes:** what is going wrong, in plain language — what it most likely "
        "means / what to check next. Quote the key log line(s) verbatim.\n"
        "3. **If healthy:** say so in one line and note anything minor worth watching.\n\n"
        "Prefer WARNING/ERROR/traceback lines. Reserve `escalate` for genuine faults, "
        "not routine warnings. Keep it under ~250 words.\n\n"
        f"----- LOGS -----\n{text}\n----- END LOGS -----"
    )
    # Default to a small model sized for the prompt.
    if requirements is None:
        requirements = model_selection.LlmRequirements(complexity="small",
                                                        min_context_tokens=len(prompt) // 4)
    # Call the LLM; an empty reply counts as healthy.
    result = call_llm(prompt, system_prompt=LOG_ANALYSIS_SYSTEM_PROMPT, task_id=task_id,
                      requirements=requirements, lm_task="log_analysis")
    return (result or "").strip() or "VERDICT: none\n(the LLM returned an empty analysis)"


# Finds the VERDICT line.
_LOG_VERDICT_RE = re.compile(r"VERDICT:\s*(none|watch|escalate)\b", re.IGNORECASE)


def parse_log_verdict(text):
    """Split an analyze_logs result into (verdict, cleaned_text). verdict is one of
    'none'|'watch'|'escalate' (defaults to 'none' if the model omitted the line).
    cleaned_text has the VERDICT line stripped for display."""
    # Read the verdict (default none) and strip that line from the text.
    s = text or ""
    m = _LOG_VERDICT_RE.search(s)
    verdict = m.group(1).lower() if m else "none"
    cleaned = _LOG_VERDICT_RE.sub("", s, count=1).strip() if m else s.strip()
    return verdict, cleaned


# Named requirement presets for the dry-run picker — grounded in the real
# LlmRequirements built at the pipeline's call sites (feature_build, fix_engine,
# chat, log_scan, github_ops, pr_review) so the diagnostic audits the routing
# operators actually get, not a synthetic one. Each is (label, description, kwargs).
_DIAG_PRESETS = [
    ("triage", "Issue triage / file identification (trivial, structured JSON)",
     dict(complexity="trivial", needs_structured_output=True)),
    ("log_scan", "Log / hub-log analysis (small, structured JSON)",
     dict(complexity="small", needs_structured_output=True, deprioritize_local=True)),
    ("fix_small", "Build a small fix (small, structured JSON)",
     dict(complexity="small", needs_structured_output=True)),
    ("fix_large", "Build a hard fix (large, structured JSON)",
     dict(complexity="large", needs_structured_output=True)),
    ("review", "Skeptical fix-review panel (large, structured JSON)",
     dict(complexity="large", needs_structured_output=True)),
    ("chat", "Dashboard chat reply (small, latency-sensitive)",
     dict(complexity="small", latency_sensitive=True)),
    ("chat_tools", "Chat with tool calling (medium, tools, latency-sensitive)",
     dict(complexity="medium", needs_tools=True, latency_sensitive=True)),
    ("feature_build", "Feature auto-build (large, mutating agent)",
     dict(complexity="large", needs_mutating_agent=True)),
    ("batch_summary", "PR-summary batch route (trivial, batch-eligible)",
     dict(complexity="trivial", batch_ok=True, deprioritize_local=True)),
]


def _diag_reqs(kwargs, overrides=None):
    """Build an LlmRequirements from a preset's kwargs, applying any UI
    overrides (only known field names, coerced to the field's type)."""
    # Apply only overrides that are real requirement fields, with the right type.
    merged = dict(kwargs)
    for k, v in (overrides or {}).items():
        if not hasattr(model_selection.LlmRequirements, k):
            continue
        if k in ("complexity", "restrict"):
            merged[k] = v or None if k == "restrict" else (v or "small")
        elif k == "pin_key":
            if v is not None and not isinstance(v, str):
                raise ValueError("pin_key must be a string or null")
            merged[k] = v or None
        elif k in ("exclude_models", "explicit_local_keys"):
            if not isinstance(v, (list, tuple)):
                raise ValueError(f"{k} must be a list or tuple")
            merged[k] = tuple(v)
        elif k in ("min_context_tokens",):
            try:
                merged[k] = int(v)
            except (TypeError, ValueError):
                pass
        else:  # boolean capability flags
            merged[k] = bool(v)
    # Build the requirements object.
    return model_selection.LlmRequirements(**merged)


def llm_diag(preset=None, overrides=None, config=None):
    """Dry-run the model picker for one or every requirement preset and report
    the ranked resolution — WITHOUT spending a token.

    The old llm_diag sent a real prompt to each of the 8 provider *slots*. Slots
    are gone: routing is now capability/cost-aware over the enumerated endpoint
    set (model_selection.select_model). So the useful diagnostic is no longer
    "can slot N answer" but "for requirement set X, which endpoint does the
    picker choose, and why is every other one an alternative or excluded". That
    is exactly what model_selection.explain_selection computes — purely, over the
    same _enumerate_candidates()/get_llm_perf_snapshot() inputs the live path
    uses — so this makes REAL routing legible and auditable at zero cost.

    Args:
        preset:     restrict the report to a single preset label; None = all.
        overrides:  optional dict of LlmRequirements field overrides applied to
                    every preset run (lets the UI build a custom requirement set).
        config:     config override (defaults to load_config()).

    Returns ``{"candidate_count": int, "presets": [{label, description,
    selected, permissive, rows:[...]}, ...]}``. Never raises: a preset that
    blows up is reported with an ``error`` field instead of a resolution.
    """
    # Load candidates and apply the capability floor, noting what it excluded.
    config = config or load_config()
    candidates = _enumerate_candidates(config)
    picker_candidates = _apply_capability_floor(candidates, config)
    picker_keys = {c["key"] for c in picker_candidates}
    floor_excluded = [c for c in candidates if c["key"] not in picker_keys]
    effective_min_rank = _min_capability_rank(config)
    # Perf data and the presets to run.
    perf = get_llm_perf_snapshot()
    wanted = [p for p in _DIAG_PRESETS if not preset or p[0] == preset]
    # Explain the picker's choice for each preset; errors are reported, not raised.
    out = []
    for label, description, kwargs in wanted:
        entry = {"label": label, "description": description}
        try:
            reqs = _diag_reqs(kwargs, overrides)
            # Mirror the live path: an explicit provider_priority_order bands
            # the picker the same way here, so the dry run stays truthful.
            _prio = provider_priority_order(config)
            if _prio and not reqs.provider_order:
                reqs = dataclasses.replace(reqs, provider_order=_prio)
            res = model_selection.explain_selection(reqs, picker_candidates, perf)
            entry.update(res)
        except Exception as ex:  # noqa: BLE001 — one bad preset never sinks the report
            entry["error"] = str(ex)[:400]
            entry["selected"] = None
            entry["rows"] = []
        finally:
            # Note which candidates the floor excluded.
            if effective_min_rank > 0 and floor_excluded:
                entry["capability_floor"] = {
                    "min_rank": effective_min_rank,
                    "excluded": [
                        {"model": c.get("model"), "provider": c.get("provider"),
                         "capability_rank": model_registry.capability_rank(c.get("caps") or {})}
                        for c in floor_excluded
                    ],
                }
        out.append(entry)
    # Return all results.
    return {"candidate_count": len(candidates), "presets": out}


# Re-export every name this module defines (public + underscore) so
# ``from llm_client import *`` in main preserves the full `from main import ...`
# surface, including underscore helpers a bare star-import would otherwise skip.
__EXCLUDE = {"collections", "json", "os", "random", "re", "threading", "time",
             "datetime", "requests",
             "main", "logger", "load_config"}
__all__ = [__n for __n in dir() if not __n.startswith("__") and __n not in __EXCLUDE]
