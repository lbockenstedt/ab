"""Private, process-local observations, never a worker scheduler or recovery ledger."""
import logging
import math
import re
import threading
import time
import uuid

logger = logging.getLogger("AppBuilder")
_LOCK = threading.Lock()
_ROWS = {}
STALE_SECONDS = 90
_CATEGORIES = ("local", "cloud", "unknown")
_STATES = ("requesting", "waiting", "queued", "assigned", "executing", "unknown")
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


def begin(owner, provider, model="", *, state="requesting", category="unknown"):
    """Allocate one observation per completion seat, not per model or physical host."""
    if not owner:
        return None
    token = uuid.uuid4().hex
    model = _label(model)
    with _LOCK:
        _ROWS[token] = {"owner": str(owner), "provider": _label(provider),
                        "model": model, "_model": model,
                        "category": category if category in _CATEGORIES else "unknown",
                        "state": state if state in _STATES else "unknown",
                        "updated_at": time.time()}
    return token


def _age(info, field):
    """Validate cached-observation ages without accepting bool, infinity or NaN."""
    value = info.get(field, 0)
    if (type(value) not in (int, float) or value < 0
            or (type(value) is float and not math.isfinite(value))):
        logger.debug("Worker activity ignored an invalid cached observation age")
        return None
    return min(value, STALE_SECONDS)


def update(token, info):
    """Allowlist one request's progress; legacy dispatch and keepalives prove no execution."""
    if not isinstance(info, dict):
        return
    state = info.get("state") or info.get("queue_state")
    if state == "running":
        state = "executing" if info.get("worker_state") == "executing" else "assigned"
    elif state not in ("queued", "requesting", "waiting"):
        return
    age = _age(info, "worker_age_s" if state == "executing" else "queue_age_s") if (
        state in ("queued", "executing")) else 0
    with _LOCK:
        row = _ROWS.get(token)
        if row is None:
            return
        # A phase transition cannot inherit a node, serving model or queue count.
        for field in ("worker_name", "queued", "queue_scope"):
            row.pop(field, None)
        row.update(state=state if age is not None else "unknown",
                   updated_at=time.time() - (age or 0), model=row["_model"])
        if age is None:
            return
        if state == "executing":
            row["model"] = _label(info.get("model"))
            row["worker_name"] = _label(info.get("worker_name"), node=True)
        elif state == "queued":
            count, scope = info.get("queued"), info.get("queue_scope")
            if scope in ("tenant", "requester") and type(count) is int and 0 <= count < 2**53:
                row.update(queued=count, queue_scope=scope)
            elif count is not None:
                logger.debug("Worker activity ignored an unscoped or invalid queue count")


def finish(token, *, unknown=False):
    """Retain uncertain outcomes without implying the remote request has stopped."""
    with _LOCK:
        if token not in _ROWS:
            return
        if not unknown:
            del _ROWS[token]
            return
        _ROWS[token].update(state="unknown", updated_at=time.time())
        # Bound only retained uncertainty; currently owned calls are never evicted.
        uncertain = sorted((row["updated_at"], key) for key, row in _ROWS.items()
                           if row["state"] == "unknown")
        for _, key in uncertain[:-512]:
            del _ROWS[key]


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
        timestamp = row.get("updated_at")
        fresh = (type(timestamp) in (int, float) and math.isfinite(timestamp)
                 and -5 <= now - timestamp < STALE_SECONDS)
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
