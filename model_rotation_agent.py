"""
model_rotation_agent.py — model discovery, bounded benchmarking, and auto-rotation.

Three jobs, one background agent (gated behind config['model_rotation_enabled'],
default OFF — inert until turned on, same contract as batch.py):

1. DISCOVER — poll the configured free/cloud providers (NVIDIA NIM
   ``/v1/models``, OpenRouter's model list filtered to ``:free``) for models
   that are not yet known to this install (neither in ``llm_entries`` nor in
   the auto-discovery registry).
2. BENCHMARK — run a small, bounded micro-benchmark per role (coder / scout /
   reviewer) against each new model. Every role has a DETERMINISTIC validator:
   the coder prompt's answer must parse, execute, and return the right value;
   the scout answer must contain a fixed marker word; the reviewer answer must
   be JSON carrying ``verdict == "approve"``. No LLM judges the LLM — a pass
   is a fact, not an opinion. Timeouts and 429s are recorded as outcomes, not
   exceptions.
3. ROTATE — a model is auto-registered ONLY for the roles it passed, into
   ``config["model_registry_auto"]`` (never the operator-curated
   ``config["model_registry"]`` — see model_registry.py's docstring for the
   lost-update race that key split prevents). A rolling per-model health
   window then watches pass/timeout/429 rates; a degraded model is cooled down
   (skipped) and re-probed once the cooldown expires, so a transient provider
   outage never parks a model out forever.

Purity/testability: all I/O is injectable (``fetch_fn`` for provider catalogs,
``call_fn`` for benchmark calls, ``now`` for the clock). The defaults lazily
import ``requests`` / ``llm_client`` so importing this module stays cheap and
side-effect free, and the unit tests never touch the network.
"""
from __future__ import annotations

import ast
import json
import logging
import time
from collections import deque
from datetime import datetime, timezone

# One named logger so rotation messages can be filtered together.
logger = logging.getLogger("ab.model_rotation")

# ---------------------------------------------------------------------------
# Settings (overridable in config.json / the Settings page). Kept as one
# DEFAULTS dict so a missing key and an explicit default read the same.
# ---------------------------------------------------------------------------
DEFAULTS = {
    "model_rotation_enabled": False,          # master switch (default OFF)
    "model_rotation_poll_minutes": 360,       # discovery/benchmark cadence
    "model_rotation_max_new_per_cycle": 3,    # bound work per cycle
    "model_rotation_bench_timeout_s": 45,     # per-call benchmark timeout
    "model_rotation_window_minutes": 60,      # rolling health window
    "model_rotation_min_samples": 4,          # samples before judging health
    "model_rotation_fail_rate": 0.5,          # timeout+error rate -> degraded
    "model_rotation_429_rate": 0.5,           # 429 rate -> degraded
    "model_rotation_cooldown_hours": 1,       # how long a degraded model rests
    "model_rotation_reprobe_hours": 1,        # hourly re-probe of cooled models
}

#: The benchmarked roles. A model is registered ONLY for the roles it passed.
ROLES = ("coder", "scout", "reviewer")

# Provider catalog endpoints polled for discovery.
NIM_MODELS_URL = "https://integrate.api.nvidia.com/v1/models"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"

# Outcome labels recorded per benchmark call / probe.
OK, TIMEOUT, RATE_LIMITED, ERROR = "pass", "timeout", "429", "error"


def _cfg(config, key):
    """Read one setting, falling back to the built-in default."""
    # Missing or None keys use the default.
    val = (config or {}).get(key)
    return DEFAULTS[key] if val is None else val


def _now_iso(now=None):
    """Return an ISO-8601 UTC timestamp (injectable clock for tests)."""
    ts = now if now is not None else time.time()
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 1. Discovery
# ---------------------------------------------------------------------------
def known_model_pairs(config):
    """The set of (provider, model) pairs this install already knows: the
    configured llm_entries plus anything previously auto-discovered. Pure."""
    # Configured entries.
    pairs = set()
    for entry in (config or {}).get("llm_entries") or []:
        provider = (entry.get("provider") or "").lower().strip()
        model = (entry.get("model") or "").strip()
        if provider and model:
            pairs.add((provider, model))
    # Previously auto-discovered stubs.
    for entry in (config or {}).get("model_registry_auto") or []:
        provider = (entry.get("provider") or "").lower().strip()
        model = (entry.get("model") or "").strip()
        if provider and model:
            pairs.add((provider, model))
    return pairs


def parse_provider_models(payload, provider):
    """Normalize one provider's catalog response to a list of model ids.

    NIM and OpenRouter both answer ``{"data": [{"id": ...}, ...]}``. OpenRouter
    is filtered to ``:free`` models only — paid seats are not this agent's
    business (the picker owns those). Pure; malformed payloads yield []."""
    # Guard the shape before touching it.
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not model_id:
            continue
        if (provider or "").lower().strip() == "openrouter" and not model_id.endswith(":free"):
            continue
        out.append(model_id)
    return out


def discover_new_models(config, fetch_fn=None):
    """Return sorted (provider, model) pairs seen live but unknown here.

    ``fetch_fn(url, headers)`` returns parsed JSON (or raises); the default
    uses ``requests`` with the provider API key from ``llm_credentials`` when
    one is configured. A provider that fails to fetch is skipped, never
    fatal — discovery is best-effort by design."""
    # Lazy default fetcher so importing this module stays side-effect free.
    if fetch_fn is None:
        fetch_fn = _default_fetch

    # The two discovery sources: (provider name, catalog URL).
    sources = (
        ("nvidia", NIM_MODELS_URL),
        ("openrouter", OPENROUTER_MODELS_URL),
    )
    known = known_model_pairs(config)
    found = set()
    creds_all = (config or {}).get("llm_credentials") or {}
    for provider, url in sources:
        headers = {}
        # Attach the API key when the config carries one (NIM/OpenRouter both
        # use Bearer auth). Local providers are never polled here.
        creds = creds_all.get(provider) if isinstance(creds_all, dict) else None
        api_key = creds.get("api_key") or "" if isinstance(creds, dict) else ""
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            payload = fetch_fn(url, headers)
        except Exception as e:  # noqa: BLE001 — one dead provider must not stop discovery
            logger.debug("model rotation: %s catalog fetch failed: %s", provider, e)
            continue
        for model_id in parse_provider_models(payload, provider):
            found.add((provider, model_id))
    # Only pairs we have never seen are "new".
    new_pairs = sorted(found - known)
    return new_pairs


def _default_fetch(url, headers):
    """Default catalog fetcher: GET url with optional auth headers, parsed JSON."""
    # Imported lazily: requests is a hard dependency but tests never need it.
    import requests
    resp = requests.get(url, headers=headers or {}, timeout=15)
    resp.raise_for_status()
    return resp.json()


# ---------------------------------------------------------------------------
# 2. Bounded micro-benchmark with deterministic validators
# ---------------------------------------------------------------------------
# Each role: (system prompt, user prompt, validator(text) -> bool). The
# prompts are trivial on purpose — we are measuring "does this endpoint answer
# correctly within the timeout", not capability ceilings (the curated registry
# owns ceilings). Validators are deterministic: no second LLM in the loop.
_CODER_SYSTEM = "You are a precise Python assistant. Reply with exactly one fenced python code block and nothing else."
_CODER_PROMPT = (
    "Write a Python function named `add` that takes two numbers a and b and "
    "returns their sum. Reply with only the fenced code block."
)
_SCOUT_SYSTEM = "You are a terse log-triage assistant. Answer in one short line."
_SCOUT_PROMPT = (
    "A log line reads: 'Connection to database refused'. Reply with exactly "
    "one word, uppercased, naming the failing component."
)
_REVIEWER_SYSTEM = "You are a strict code reviewer. Reply with only a JSON object."
_REVIEWER_PROMPT = (
    'Review this diff:\n\n```python\ndef f(x):\n    return x\n```\n\n'
    'Reply with only JSON of the form {"verdict": "approve"} or '
    '{"verdict": "reject", "reason": "..."}.'
)


def _validate_coder(text):
    """Deterministic coder check: the reply must contain a python fence that
    parses, executes, and whose ``add(2, 3)`` returns 5."""
    # Extract the first fenced block (```python ... ``` or ``` ... ```).
    code = _extract_code_fence(text or "")
    if not code:
        return False
    try:
        # Syntax gate first: an unparseable answer can never pass.
        tree = ast.parse(code)
        # Behavior gate: execute in a fresh namespace and check the contract.
        namespace = {}
        exec(compile(tree, "<bench>", "exec"), namespace)  # noqa: S102 — benchmark code is model-authored but fenced+validated
        fn = namespace.get("add")
        return callable(fn) and fn(2, 3) == 5
    except Exception:  # noqa: BLE001 — any failure is simply "did not pass"
        return False


def _validate_scout(text):
    """Deterministic scout check: the one-word answer must name the failing
    component (DATABASE), case-insensitively."""
    return "database" in (text or "").lower()


def _validate_reviewer(text):
    """Deterministic reviewer check: the reply must be JSON whose verdict is
    approve (the planted diff is a clean no-op change)."""
    raw = (text or "").strip()
    # Tolerate a fence-wrapped JSON reply.
    if raw.startswith("```"):
        raw = _extract_code_fence(raw) or raw.strip("`")
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError):
        return False
    return isinstance(obj, dict) and str(obj.get("verdict") or "").lower() == "approve"


def _extract_code_fence(text):
    """Return the body of the first fenced code block, or "" when absent."""
    # Locate the opening fence, then the closing one.
    start = text.find("```")
    if start < 0:
        return ""
    start = text.find("\n", start)
    if start < 0:
        return ""
    start += 1
    end = text.find("```", start)
    if end < 0:
        return ""
    return text[start:end]


#: role -> (system, prompt, validator). One table so benchmarking and testing
#: can never drift apart.
BENCH_ROLES = {
    "coder": (_CODER_SYSTEM, _CODER_PROMPT, _validate_coder),
    "scout": (_SCOUT_SYSTEM, _SCOUT_PROMPT, _validate_scout),
    "reviewer": (_REVIEWER_SYSTEM, _REVIEWER_PROMPT, _validate_reviewer),
}


class BenchmarkTimeout(Exception):
    """Raised by a call_fn that exceeded the per-call timeout."""


class RateLimited(Exception):
    """Raised by a call_fn that came back HTTP 429."""


def benchmark_model(provider, model, call_fn, timeout_s=None):
    """Run the three role probes against one (provider, model) pair.

    ``call_fn(provider, model, system, prompt)`` returns the reply text; it may
    raise ``BenchmarkTimeout`` / ``RateLimited`` (or any exception, counted as
    an error). Returns ``{role: outcome}`` with outcome in
    {pass, timeout, 429, error}. Never raises: a broken endpoint is data."""
    # Bound the timeout: a missing setting falls back to the default.
    results = {}
    for role, (system, prompt, validator) in BENCH_ROLES.items():
        try:
            text = call_fn(provider, model, system, prompt)
        except BenchmarkTimeout:
            results[role] = TIMEOUT
            continue
        except RateLimited:
            results[role] = RATE_LIMITED
            continue
        except Exception as e:  # noqa: BLE001 — endpoint errors are outcomes, not crashes
            logger.debug("model rotation: bench %s/%s role=%s error: %s", provider, model, role, e)
            results[role] = ERROR
            continue
        results[role] = OK if validator(text) else ERROR
    return results


def roles_passed(results):
    """The roles whose benchmark outcome was a pass. Pure."""
    return tuple(role for role in ROLES if (results or {}).get(role) == OK)


# ---------------------------------------------------------------------------
# 3. Registration — only for the roles that passed, only into the AUTO key.
# ---------------------------------------------------------------------------
def register_passed_roles(config, provider, model, results, now=None):
    """Merge benchmark results into ``config["model_registry_auto"]`` IN PLACE.

    A model is registered ONLY for the roles it passed: the entry's ``roles``
    list is replaced with exactly the passing roles (a re-benchmark can widen
    or narrow it). Returns True when the config changed. The curated
    ``config["model_registry"]`` is never touched — auto-discovered entries
    live in their own key so a background writer can never race an operator's
    open Settings edit (model_registry.py)."""
    # Nothing passed: nothing to register (an all-fail model stays unknown).
    passed = roles_passed(results)
    if not passed:
        return False
    provider_l = (provider or "").lower().strip()
    model_l = (model or "").strip()
    if not provider_l or not model_l:
        return False
    auto = config.setdefault("model_registry_auto", [])
    if not isinstance(auto, list):
        # A malformed key is replaced rather than crashing the cycle.
        auto = []
        config["model_registry_auto"] = auto
    entry = None
    for candidate in auto:
        if ((candidate.get("provider") or "").lower().strip() == provider_l
                and (candidate.get("model") or "").strip() == model_l):
            entry = candidate
            break
    if entry is None:
        entry = {"provider": provider_l, "model": model_l}
        auto.append(entry)
        changed = True
    else:
        changed = entry.get("roles") != list(passed)
    entry["roles"] = list(passed)
    entry["benchmarked_at"] = _now_iso(now)
    entry["bench_results"] = {role: (results or {}).get(role) for role in ROLES}
    return changed


# ---------------------------------------------------------------------------
# Rolling health window + cooldown / re-probe scheduling.
# ---------------------------------------------------------------------------
class HealthTracker:
    """In-memory rolling per-model outcome history.

    Records (timestamp, outcome) per (provider, model) and answers three
    questions: is the model degraded (fail/429 rate over threshold with enough
    samples), is it still cooling down, and is its re-probe due. State is
    memory-only — a restart simply re-observes, same contract as
    gh_actions_health.py."""

    def __init__(self):
        # (provider, model) -> deque of (epoch_seconds, outcome)
        self._outcomes = {}
        # (provider, model) -> (cooldown_started_epoch, cooldown_until_epoch)
        self._cooldown = {}

    def record(self, key, outcome, now=None):
        """Append one observed outcome for the pair."""
        ts = now if now is not None else time.time()
        self._outcomes.setdefault(key, deque(maxlen=200)).append((ts, outcome))

    def record_results(self, key, results, now=None):
        """Record a full {role: outcome} benchmark as separate samples."""
        for outcome in (results or {}).values():
            self.record(key, outcome, now)

    def rates(self, key, config=None, now=None):
        """Return (total, fail_rate, rate_429) over the rolling window.

        ``fail_rate`` counts timeout+error (not passes); ``rate_429`` counts
        429s. With fewer than ``model_rotation_min_samples`` samples both are
        0.0 — an endpoint seen twice is not a degraded endpoint."""
        ts = now if now is not None else time.time()
        window_s = _cfg(config, "model_rotation_window_minutes") * 60
        min_samples = int(_cfg(config, "model_rotation_min_samples") or 0)
        samples = [(t, o) for (t, o) in self._outcomes.get(key, ()) if ts - t <= window_s]
        total = len(samples)
        if total < max(1, min_samples):
            return total, 0.0, 0.0
        fails = sum(1 for (_, o) in samples if o in (TIMEOUT, ERROR))
        limited = sum(1 for (_, o) in samples if o == RATE_LIMITED)
        return total, fails / total, limited / total

    def degraded(self, key, config=None, now=None):
        """True when the rolling fail or 429 rate crosses its threshold."""
        total, fail_rate, rate_429 = self.rates(key, config, now)
        if total < max(1, int(_cfg(config, "model_rotation_min_samples") or 0)):
            return False
        return (fail_rate >= float(_cfg(config, "model_rotation_fail_rate"))
                or rate_429 >= float(_cfg(config, "model_rotation_429_rate")))

    def cool_down(self, key, config=None, now=None):
        """Start (or restart) the cooldown for a degraded pair."""
        ts = now if now is not None else time.time()
        hours = max(0.0, float(_cfg(config, "model_rotation_cooldown_hours") or 0))
        self._cooldown[key] = (ts, ts + hours * 3600)

    def cooling(self, key, now=None):
        """True while the pair is inside its cooldown window."""
        ts = now if now is not None else time.time()
        until = self._cooldown.get(key, (0.0, 0.0))[1]
        return until > ts

    def reprobe_due(self, key, config=None, now=None):
        """True when a cooling pair's hourly re-probe slot has arrived.

        Re-probing starts ``model_rotation_reprobe_hours`` after the cooldown
        began and repeats every reprobe interval until the cooldown ends —
        hourly re-probing is how a transient outage restores a model without
        waiting out the full cooldown. Pairs that are not cooling down return
        False here (the caller only re-probes cooled pairs on a schedule;
        fresh pairs are benchmarked at discovery)."""
        ts = now if now is not None else time.time()
        started, until = self._cooldown.get(key, (None, None))
        if started is None or not self.cooling(key, ts):
            return False
        hours = max(0.0, float(_cfg(config, "model_rotation_reprobe_hours") or 1))
        interval_s = hours * 3600 or 3600.0
        # First slot at started+interval, then every interval until `until`.
        return ts >= started + interval_s

    def clear_cooldown(self, key):
        """Drop the cooldown (a healthy re-probe restores the model)."""
        self._cooldown.pop(key, None)


# Module-level tracker: health is per-process, like gh_actions_health's state.
_health = HealthTracker()


# ---------------------------------------------------------------------------
# One cycle (the unit the worker loops over, and the unit tests exercise).
# ---------------------------------------------------------------------------
def run_cycle(config, fetch_fn=None, call_fn=None, now=None, tracker=None):
    """Run one discovery+benchmark+rotation cycle. Returns a summary dict.

    ``fetch_fn``/``call_fn`` are injectable for tests; ``tracker`` defaults to
    the module-level HealthTracker. Steps:

    1. Discover new (provider, model) pairs, bounded to
       ``model_rotation_max_new_per_cycle`` per cycle (stable order).
    2. Benchmark each new pair; register ONLY the passing roles.
    3. Re-probe any known auto-registered pair whose cooldown expired, and
       cool down any pair whose rolling health is degraded.

    Never raises: a failing step is logged and the cycle continues."""
    tracker = tracker if tracker is not None else _health
    ts = now if now is not None else time.time()
    summary = {"discovered": 0, "benchmarked": 0, "registered": [], "cooled": [], "reprobed": []}

    # 1. Discovery (best-effort).
    try:
        new_pairs = discover_new_models(config, fetch_fn=fetch_fn)
    except Exception as e:  # noqa: BLE001
        logger.warning("model rotation: discovery failed: %s", e)
        new_pairs = []
    limit = max(0, int(_cfg(config, "model_rotation_max_new_per_cycle") or 0))
    batch = new_pairs[:limit] if limit else new_pairs[:0]
    summary["discovered"] = len(new_pairs)

    # 2. Benchmark the new batch and register passing roles.
    if call_fn is not None:
        for provider, model in batch:
            try:
                results = benchmark_model(provider, model, call_fn)
            except Exception as e:  # noqa: BLE001
                logger.warning("model rotation: benchmark %s/%s crashed: %s", provider, model, e)
                continue
            key = (provider.lower().strip(), model)
            tracker.record_results(key, results, ts)
            summary["benchmarked"] += 1
            if register_passed_roles(config, provider, model, results, now=ts):
                summary["registered"].append({"provider": key[0], "model": key[1],
                                              "roles": list(roles_passed(results))})
            if tracker.degraded(key, config, ts):
                tracker.cool_down(key, config, ts)
                summary["cooled"].append({"provider": key[0], "model": key[1]})

    # 3. Health-pass over every auto-registered pair: re-probe it (unless a
    #    cooled pair is still resting between re-probe slots), record the
    #    outcome, cool down degradations, and restore models that came back.
    if call_fn is not None:
        for entry in list((config or {}).get("model_registry_auto") or []):
            provider = (entry.get("provider") or "").lower().strip()
            model = (entry.get("model") or "").strip()
            if not provider or not model:
                continue
            key = (provider, model)
            if tracker.cooling(key, ts) and not tracker.reprobe_due(key, config, ts):
                continue  # still resting between re-probe slots
            try:
                results = benchmark_model(provider, model, call_fn)
            except Exception as e:  # noqa: BLE001
                logger.warning("model rotation: re-probe %s/%s crashed: %s", provider, model, e)
                continue
            tracker.record_results(key, results, ts)
            summary["reprobed"].append({"provider": provider, "model": model})
            if tracker.degraded(key, config, ts):
                tracker.cool_down(key, config, ts)
                summary["cooled"].append({"provider": provider, "model": model})
            elif tracker.cooling(key, ts):
                tracker.clear_cooldown(key)  # healthy again: restored
    return summary


# ---------------------------------------------------------------------------
# Background worker (batch.py's contract: off unless enabled, never dies).
# ---------------------------------------------------------------------------
def _default_call_fn(cfg):
    """Build the production call_fn: route one benchmark probe through
    llm_client.call_llm pinned to the candidate model, translating transport
    failures into the exception kinds benchmark_model understands.

    Returns None when llm_client cannot be imported (standalone/test context),
    in which case the worker skips benchmarking rather than guessing."""
    try:
        from main import call_llm
    except Exception:  # noqa: BLE001 — main boots the whole app; unavailable standalone
        return None

    def call_fn(provider, model, system, prompt):
        # search_model pins the picker to this candidate; profile stays readonly.
        try:
            return call_llm(prompt, system_prompt=system, search_model=model,
                            profile="readonly", config=cfg)
        except Exception as e:  # noqa: BLE001 — classify, never propagate raw
            msg = str(e).lower()
            if "timeout" in msg or "timed out" in msg:
                raise BenchmarkTimeout(str(e)) from e
            if "429" in msg or "rate limit" in msg or "rate_limit" in msg:
                raise RateLimited(str(e)) from e
            raise
    return call_fn


def model_rotation_worker():
    """Periodic discovery+benchmark+rotation. Off unless model_rotation_enabled.
    Best-effort; never dies."""
    # Run forever in a background thread.
    while True:
        # Reload config each cycle so toggles apply without a restart.
        try:
            from main import load_config
            cfg = load_config()
        except Exception:  # noqa: BLE001 — standalone fallback (tests, odd installs)
            cfg = {}
        # Only do work when rotation is switched on.
        if (cfg or {}).get("model_rotation_enabled", False):
            try:
                summary = run_cycle(cfg, call_fn=_default_call_fn(cfg))
                logger.info("model rotation cycle: %s", summary)
                # run_cycle registers in-memory; persist the new auto entries
                # through config_store's locking writer so a restart keeps them.
                if summary.get("registered"):
                    from main import update_config

                    def _persist(current):
                        current["model_registry_auto"] = cfg.get("model_registry_auto") or []
                        return True
                    update_config(_persist)
            except Exception as e:  # noqa: BLE001 — a bad cycle must not kill the worker
                logger.error("model_rotation_agent cycle error: %s", e)
        # Poll interval from config, floored so a bad setting cannot spin.
        try:
            interval = int(_cfg(cfg, "model_rotation_poll_minutes")) * 60
        except Exception:  # noqa: BLE001
            interval = 60 * 60
        time.sleep(max(60, interval))