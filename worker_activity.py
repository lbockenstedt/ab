"""Private, process-local observations, never a worker scheduler or recovery ledger."""
import logging
import math
import re
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar

logger = logging.getLogger("AppBuilder")
_LOCK = threading.Lock()
# Canonical rows: a provisional call token, or a journal receipt (scope, request_id) once bound.
_ROWS = {}
# Live observer token -> canonical key of its row. Private; never in a snapshot.
_TOKENS = {}
STALE_SECONDS = 90
_MAX_DETACHED = 512
_CATEGORIES = ("local", "cloud", "unknown")
_STATES = ("requesting", "waiting", "queued", "assigned", "executing", "unknown")
_PROOF = ("queued", "assigned", "executing")
_PROOF_FIELDS = ("state", "updated_at", "model", "worker_name", "queued", "queue_scope", "_src", "_cap")
# The pool call whose journal writes this observer may bind to; set only inside an enabled pool.
_POOL_TOKEN = ContextVar("worker_activity_pool_token", default=None)
# True only while a hub status reply is replayed to on_progress.
_CACHED = ContextVar("worker_activity_cached_status", default=False)
_UUID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}", re.IGNORECASE)


def _label(value, *, node=False):
    """Keep only bounded display labels, never addresses, URLs or opaque identities."""
    if not value:
        return ""
    pattern = r"[A-Za-z][A-Za-z0-9 ._-]{0,79}" if node else r"[A-Za-z0-9][A-Za-z0-9._:/ +()-]{0,119}"
    if (not isinstance(value, str) or not re.fullmatch(pattern, value)
            or "://" in value or _UUID.search(value)
            or re.search(r"\b[a-f0-9]{32,64}\b", value, re.IGNORECASE)
            or (node and re.search(r"(?:\d{1,3}\.){3}\d{1,3}", value))):
        logger.debug("Worker activity ignored an invalid %s label", "node" if node else "model/provider")
        return ""
    return value


def _new(owner, provider, model, state, category):
    """Start a provisional row keyed by its own token until a receipt binds it."""
    token = uuid.uuid4().hex
    model = _label(model)
    with _LOCK:
        _ROWS[token] = {"owner": owner, "provider": _label(provider),
                        "model": model, "_model": model,
                        "category": category if category in _CATEGORIES else "unknown",
                        "state": state if state in _STATES else "unknown",
                        "updated_at": time.time(), "_observers": {token}, "_src": None, "_cap": None}
        _TOKENS[token] = token
    return token


def begin(owner, provider, model="", *, state="requesting", category="unknown", unowned=False):
    """Allocate one observation per completion seat, not per model or physical host.

    ``unowned`` lets an LM pool call start before its subject is known; its receipt names the owner later."""
    if not owner and not unowned:
        return None
    return _new(str(owner) if owner else None, provider, model, state, category)


def _fresh(timestamp, now):
    """Return True inside the freshness window; a missing, non-finite or future-dated time never is."""
    return (type(timestamp) in (int, float) and math.isfinite(timestamp)
            and -5 <= now - timestamp < STALE_SECONDS)


def _reset(row, state, updated_at):
    """Move a row to a new phase: it cannot inherit a node, serving model or queue count."""
    for field in ("worker_name", "queued", "queue_scope"):
        row.pop(field, None)
    row.update(state=state, updated_at=updated_at, model=row["_model"])


def _accept(row, state, info, source, cached):
    """Apply one positive observation dated by its source time, unless a newer one is already held."""
    # An older status cannot replace newer progress, model or node.
    if row["_src"] is not None and source < row["_src"]:
        return
    row["_src"] = source
    # Live progress always starts a fresh expiry. A cached replay may start one only when none
    # exists, so polling a fixed age again can never renew it.
    if not cached or row["_cap"] is None:
        row["_cap"] = source + STALE_SECONDS
    _reset(row, state, row["_cap"] - STALE_SECONDS)
    if state == "executing":
        row["model"] = _label(info.get("model"))
        row["worker_name"] = _label(info.get("worker_name"), node=True)
    elif state == "queued":
        count, scope = info.get("queued"), info.get("queue_scope")
        if scope in ("tenant", "requester") and type(count) is int and 0 <= count < 2**53:
            row.update(queued=count, queue_scope=scope)
        elif count is not None:
            logger.debug("Worker activity ignored an unscoped or invalid queue count")


def _bind(token, key):
    """Attach one observer to its receipt's canonical row, folding in any provisional row it had."""
    old_key = _TOKENS.get(token)
    old = _ROWS.get(old_key)
    if old is None or old_key == key:
        return
    old["_observers"].discard(token)
    if not old["_observers"]:
        del _ROWS[old_key]
    target = _ROWS.get(key)
    if target is None:
        target = _ROWS[key] = dict(old, _observers=set())
    elif old["_src"] is not None and (target["_src"] is None or old["_src"] > target["_src"]):
        # Two observers of one receipt: keep the newest positive observation.
        for field in _PROOF_FIELDS:
            if field in old:
                target[field] = old[field]
            else:
                target.pop(field, None)
    # The committed receipt scope wins over a provisional or mutable caller subject.
    target["owner"] = key[0]
    target["_observers"].add(token)
    _TOKENS[token] = key


def _age(info, field):
    """Validate cached-observation ages without accepting bool, infinity or NaN."""
    value = info.get(field, 0)
    if (type(value) not in (int, float) or value < 0
            or (type(value) is float and not math.isfinite(value))):
        logger.debug("Worker activity ignored an invalid cached observation age")
        return None
    return min(value, STALE_SECONDS)


def update(token, info):
    """Allowlist one request's progress; legacy dispatch and keepalives prove no execution.

    A live report without an age means "now". A replayed status reply (see ``cached_status``)
    must state its age, and cannot renew the expiry of a proof it has already started."""
    if not isinstance(info, dict):
        return
    cached = _CACHED.get()
    state = info.get("state") or info.get("queue_state")
    if state == "running":
        state = "executing" if info.get("worker_state") == "executing" else "assigned"
    elif state not in ("queued", "requesting", "waiting"):
        return
    # A cached assignment has no trustworthy age; other cached proof must carry its own field.
    field = {"executing": "worker_age_s", "queued": "queue_age_s"}.get(state)
    if state == "assigned":
        age = None if cached else 0
    elif field:
        age = _age(info, field) if (not cached or field in info) else None
    else:
        age = 0
    now = time.time()
    with _LOCK:
        row = _ROWS.get(_TOKENS.get(token))
        if row is None:
            return
        if state in _PROOF and age is not None:
            _accept(row, state, info, now - age, cached)
            return
        # Uncertain, invalid or non-positive reports never erase a fresh proof.
        if row["state"] in _PROOF and _fresh(row["updated_at"], now):
            return
        _reset(row, "unknown" if state in _PROOF else state, now)


def finish(token, *, unknown=False):
    """End one observer. A definitive terminal clears its receipt and every alias.

    An uncertain end only detaches this observer. A row another observer still holds is left
    alone. When the last observer leaves, a fresh positive observation keeps its original time;
    anything else becomes unknown, never stopped or zero."""
    now = time.time()
    with _LOCK:
        key = _TOKENS.get(token)
        if key is None:
            return
        if not unknown:
            _clear(key)
            return
        # Drop only this wait's alias; the receipt's proof can outlive the wait.
        _TOKENS.pop(token)
        row = _ROWS.get(key)
        if row is None:
            return
        row["_observers"].discard(token)
        if not row["_observers"]:
            if not (row["state"] in _PROOF and _fresh(row["updated_at"], now)):
                _reset(row, "unknown", now)
            _trim()


def _clear(key):
    """Remove a canonical row and every observer alias of it, so late tokens match nothing."""
    row = _ROWS.pop(key, None)
    if row is not None:
        for token in row["_observers"]:
            _TOKENS.pop(token, None)


def _trim():
    """Bound detached rows of any state to _MAX_DETACHED; rows with a live observer are never evicted."""
    # Sort by timestamp only: canonical keys mix tuples and token strings, which do not compare.
    detached = sorted(((row["updated_at"], key) for key, row in _ROWS.items() if not row["_observers"]),
                      key=lambda item: item[0])
    for _, key in detached[:-_MAX_DETACHED]:
        del _ROWS[key]


def _suppress(token):
    """Drop one observer outright after a telemetry fault, fabricating neither proof nor unknown work."""
    key = _TOKENS.pop(token, None)
    for row in _ROWS.values():
        row["_observers"].discard(token)
    row = _ROWS.get(key)
    if row is not None and not row["_observers"]:
        del _ROWS[key]


def observe_journal(bind=None, clear=()):
    """Apply one committed journal change to the observations; a fault only suppresses this observer.

    Called by local_requests under its journal lock after a successful write. ``clear`` holds
    receipts that reached a terminal state. ``bind`` is the unresolved receipt the current pool
    call waits on. The registry never reads the journal, so the lock order runs one way."""
    token = _POOL_TOKEN.get()
    try:
        with _LOCK:
            for scope, request_id in clear:
                _clear((str(scope), request_id))
            if bind is not None and token is not None:
                _bind(token, (str(bind[0]), bind[1]))
    except Exception as exc:  # noqa: BLE001 - telemetry must never change a journal outcome
        logger.warning("Worker activity skipped a local request observation (%s)", type(exc).__name__)
        if token is not None:
            with _LOCK:
                _suppress(token)


@contextmanager
def cached_status():
    """Mark callbacks that replay a hub status reply, so they need an explicit age and cannot renew proof."""
    reset = _CACHED.set(True)
    try:
        yield
    finally:
        _CACHED.reset(reset)


@contextmanager
def pool_scope(token):
    """Expose one pool call's observer to the journal writes made during that call."""
    reset = _POOL_TOKEN.set(token)
    try:
        yield
    finally:
        _POOL_TOKEN.reset(reset)


def snapshot():
    """Return copies without internal tokens, endpoints, prompts or recovery receipts."""
    with _LOCK:
        return [{key: value for key, value in row.items() if not key.startswith("_")}
                for row in _ROWS.values()]


def summary(rows, owners, *, now=None, held=False):
    """Summarize exact owners; unknown or stale evidence is never a zero-worker claim."""
    now = time.time() if now is None else now
    owners = set(owners)
    result = {"observed": False, "requests": dict.fromkeys(_CATEGORIES, 0),
              "executing": 0, "unknown": 0, "entries": []}
    for row in rows:
        if row.get("owner") not in owners:
            continue
        result["observed"] = True
        fresh = _fresh(row.get("updated_at"), now)
        state = row.get("state") if fresh else "stale"
        if state not in _STATES:
            state = "stale" if not fresh else "unknown"
        category = row.get("category") if row.get("category") in _CATEGORIES else "unknown"
        entry = {"category": category, "state": state, "provider": row.get("provider", ""),
                 "model": "", "worker_name": "", "queued": None, "queue_scope": ""}
        # Count completion requests separately from worker-confirmed active jobs.
        if state in ("unknown", "stale"):
            result["unknown"] += 1
        else:
            result["requests"][category] += 1
            entry["model"] = row.get("model", "")
            if state == "executing":
                result["executing"] += 1
                entry["worker_name"] = row.get("worker_name", "")
            elif state == "queued" and row.get("queue_scope") in ("tenant", "requester"):
                entry.update(queued=row.get("queued"), queue_scope=row["queue_scope"])
        result["entries"].append(entry)
    if held:
        result["unknown"] = max(1, result["unknown"])
    return result
