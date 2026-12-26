"""Persist local request identities so a lost AB process never implies permission to replay."""
import hashlib
import inspect
import json
import os
import logging
import re
import threading
import time
import uuid

import worker_activity
from config_store import CONFIG_DIR, ProcessedStoreError, _atomic_write_json

PATH = os.path.join(CONFIG_DIR, "local_requests.json")
_LOCK = threading.RLock()

logger = logging.getLogger("AppBuilder")

#: A hub restart erases in-flight request state, and "a hub restart remains
#: unknown" (see reconcile) would otherwise defer every update check forever --
#: the fix-journal deadlock observed 2026-12-19 (8 stale receipts, no self-update
#: since Dec 14). A tracked receipt the hub explicitly reports as "unknown" for
#: longer than this window cannot be running work: FILE the corner case (an issue
#: keeps it on record) and retire the receipt instead of deferring. "running",
#: transport failures and empty replies keep the normal fail-closed deferral.
STALE_UNKNOWN_GRACE_S = 48 * 3600


def inconclusive(result):
    """Return True when a reply proves only that a wait ended, not that inference finished.

    The hub wraps its own lost-response timeout as ``request_state: done`` with
    ``code: dispatch_outcome_unknown``; a worker may still be computing. Such a
    reply is never a completed result: it is not replayed, consumed or counted
    as settled, and its request stays queryable by status."""
    return isinstance(result, dict) and (result.get("code") == "dispatch_outcome_unknown"
                                         or result.get("request_state") == "unknown")


def settled(row):
    """Return True when a journal row holds a confirmed terminal result."""
    return isinstance(row, dict) and "result" in row and not inconclusive(row["result"])


_TERMINAL_CODES = ("no_capacity", "no_hub", "not_configured", "invalid_request",
                   "truncated_response", "invalid_response", "invalid_python", "inference_failed",
                   "inference_timeout")


def definitive(reply):
    """Return True only for a confirmed terminal reply, the one test a cached result is keyed on.

    Running, unknown and inconclusive replies are never terminal, so an unrecognized outcome
    cannot clear observations."""
    if not isinstance(reply, dict) or inconclusive(reply) or reply.get("request_state") in ("running", "unknown"):
        return False
    return (reply.get("request_state") == "done" or reply.get("status") == "SUCCESS"
            or reply.get("code") in _TERMINAL_CODES)


class ReceiptScope(str):
    """Carry request-specific deliveries across an owner's worker threads, not between runs."""

    def __new__(cls, value):
        """Retain string scope compatibility with history, logging and existing callers."""
        instance = super().__new__(cls, value)
        instance.delivered = set()
        return instance


def _read():
    """Unreadable receipts fail closed; they are not an empty queue."""
    try:
        with open(PATH, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ProcessedStoreError("Local request journal is unreadable") from exc
    if not isinstance(data, dict):
        raise ProcessedStoreError("Local request journal is not an object")
    # Validate all scopes: corruption must never make an old dispatch disappear.
    for key, row in data.items():
        if (not re.fullmatch(r"[a-f0-9]{64}", key) or not isinstance(row, dict)
                or not isinstance(row.get("scope"), str) or not isinstance(row.get("task"), str)
                or not isinstance(row.get("request_id"), str)
                or not re.fullmatch(r"[0-9]{10}-[a-f0-9]{32}", row["request_id"])
                or ("result" in row and not isinstance(row["result"], dict))
                or ("inconclusive" in row and not isinstance(row["inconclusive"], dict))):
            raise ProcessedStoreError("Invalid local request journal row")
    # Older builds cached an unknown-outcome envelope as a result. Keep it only as
    # evidence, so the row stays unresolved and status-queryable (never replayed).
    for row in data.values():
        if "result" in row and inconclusive(row["result"]):
            row["inconclusive"] = row.pop("result")
    return data


def _change(edit, *, observe_key=None):
    """Serialize strict atomic updates independently of mutable issue history.

    After a successful write, still under the lock, worker activity observes what was committed.
    Observation can never change this edit's result or raise into the caller."""
    with _LOCK:
        rows = _read()
        before = {key: (row["scope"], row["request_id"]) for key, row in rows.items()}
        result = edit(rows)
        try:
            _atomic_write_json(PATH, rows)
        except OSError as exc:
            raise ProcessedStoreError("Could not persist local request identity") from exc
        _observe(before, rows, observe_key)
        return result


def _observe(before, rows, observe_key):
    """Tell worker activity what this committed write decided; a failure is logged, never raised."""
    try:
        def identity(row):
            """The journal identity worker activity keys its observations by."""
            return (row["scope"], row["request_id"])
        after = {identity(row) for row in rows.values()}
        # A receipt that left the journal, or holds a confirmed result, is terminal.
        clear = [pair for pair in before.values() if pair not in after]
        clear += [identity(row) for row in rows.values() if settled(row)]
        # Bind only an unresolved receipt; a settled one is cleared above, never re-bound.
        bind = None
        if observe_key in rows and "result" not in rows[observe_key]:
            bind = identity(rows[observe_key])
        worker_activity.observe_journal(bind=bind, clear=clear)
    except Exception as exc:  # noqa: BLE001 - telemetry must never change a journal outcome
        logging.getLogger("AppBuilder").warning("Local request observation skipped (%s)", type(exc).__name__)


def pending(scope):
    """Return only this operation's unresolved requests; never infer completion from age."""
    with _LOCK:
        return {key: row for key, row in _read().items() if row.get("scope") == str(scope)}


def evidence(scope):
    """Identify completed inference observations so a crash cannot count one failure twice."""
    with _LOCK:
        return sorted(scope.delivered) if isinstance(scope, ReceiptScope) else []


def consume(scope, request_ids=None):
    """Remove only results delivered to this owner stage, after its safe host boundary."""
    # Hold the lock from selecting exact IDs through the durable removal.
    with _LOCK:
        ids = set(evidence(scope) if request_ids is None else request_ids)
        if not ids:
            return
        keys = {key for key, row in pending(scope).items()
                if row["request_id"] in ids and "result" in row}
        if not keys:
            return

        def remove(rows):
            """Parallel or recovered results not yet handed to the owner remain durable."""
            for key in keys:
                row = rows.get(key)
                if (row and row["scope"] == str(scope)
                        and row["request_id"] in ids and "result" in row):
                    del rows[key]

        _change(remove)
        if isinstance(scope, ReceiptScope):
            scope.delivered.difference_update(ids)


def retire_completed(scope):
    """Retire an owner's completed phase; its durable host marker must still protect restart."""
    with _LOCK:
        consume(scope, [row["request_id"] for row in pending(scope).values() if "result" in row])


def _status(client, row):
    """A status lookup cannot start inference, even on an older hub."""
    return client.request_sync("LLM_COMPLETE", {
        "operation": "status", "task": row["task"], "request_id": row["request_id"],
    }, timeout=30, report_failure=True)


def _supports_progress(client):
    """True when client.request_sync accepts on_progress/max_total_timeout kwargs."""
    fn = getattr(client, "request_sync", None)
    if not callable(fn):
        return False
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return "on_progress" in params


def _notify_progress(on_progress, info):
    """Best-effort delivery of a queue/running status dict to on_progress; replies are cached proof."""
    if not callable(on_progress) or not isinstance(info, dict):
        return
    try:
        with worker_activity.cached_status():
            on_progress(info)
    except Exception:  # noqa: BLE001 — progress notifications are best-effort
        pass


def complete(client, payload, scope, timeout, *, on_progress=None, max_total_timeout=None):
    """Save identity before dispatch; an unresolved identical turn is queried, never resubmitted."""
    # Receipt key depends strictly on logical scope + payload (never wire-only notify_progress).
    key = hashlib.sha256(json.dumps([str(scope), payload], sort_keys=True).encode()).hexdigest()

    def claim(rows):
        """Allocate once per unresolved logical turn, before touching the network."""
        if key in rows:
            return rows[key], False
        if any(old["scope"] == str(scope) and "result" not in old for old in rows.values()):
            return None, False
        if len(rows) >= 4096:
            raise ProcessedStoreError("Local request journal is full of unresolved work")
        row = {"scope": str(scope), "task": payload["task"],
               "request_id": f"{int(time.time())}-{uuid.uuid4().hex}"}
        rows[key] = row
        return row, True

    for _ in range(2):
        row, fresh = _change(claim, observe_key=key)
        if row is not None:
            break
        outcome = reconcile(scope, client)
        if outcome != "done":
            code = {"running": "request_running", "unavailable": "request_status_unavailable"}
            return {"status": "ERROR", "code": code.get(outcome, "dispatch_outcome_unknown")}
    else:
        return {"status": "ERROR", "code": "dispatch_outcome_unknown"}
    if "result" in row:
        reply = row.get("result")
    elif fresh:
        wire_payload = {**payload, "request_id": row["request_id"]}
        req_kw = {"timeout": timeout, "report_failure": True}
        if _supports_progress(client):
            wire_payload["notify_progress"] = True
            if on_progress is not None:
                req_kw["on_progress"] = on_progress
            if max_total_timeout is not None:
                req_kw["max_total_timeout"] = max_total_timeout
        reply = client.request_sync("LLM_COMPLETE", wire_payload, **req_kw)
    else:
        reply = _status(client, row)
    if not isinstance(reply, dict):
        return {"status": "ERROR", "code": "dispatch_outcome_unknown"}
    state = reply.get("request_state")
    if state == "running":
        if reply.get("queue_state"):
            _notify_progress(on_progress, {
                "state": reply["queue_state"],
                "task": row["task"],
                "request_id": row["request_id"],
                **{k: reply[k] for k in ("queued", "waited_s", "queue_scope",
                                        "worker_state", "worker_name", "model",
                                        "worker_age_s", "queue_age_s") if k in reply},
            })
        return {"status": "ERROR", "code": "request_running"}
    if (state == "unknown" or inconclusive(reply)
            or (not fresh and "result" not in row and state != "done")):
        # Not cached: the row stays unresolved, so status can still recover a late result.
        return {"status": "ERROR", "code": "dispatch_outcome_unknown"}
    # Legacy hubs can finish a new request, but cannot reconcile a lost one.
    if definitive(reply):
        def cache(rows):
            """The result is durable before returning it; only its owner can consume it."""
            if key in rows:
                if reply.get("code") in ("no_capacity", "no_hub", "not_configured", "invalid_request"):
                    # Admission refusal ran no model and has no output for a host to consume.
                    del rows[key]
                else:
                    rows[key]["result"] = reply
        _change(cache)
        with _LOCK:
            if isinstance(scope, ReceiptScope) and key in pending(scope):
                scope.delivered.add(row["request_id"])
    return reply


def reconcile(scope, client):
    """Only explicit terminal receipts permit recovery; a hub restart remains unknown."""
    rows = pending(scope)
    if not rows:
        return "untracked"
    if client is None and any("result" not in row for row in rows.values()):
        return "unavailable"
    states = []
    for key, row in rows.items():
        if "result" in row:
            states.append("done")
            continue
        try:
            reply = _status(client, row)
        except Exception as exc:
            # Status is read-only. Transport failures are not evidence of model failure.
            logging.getLogger("AppBuilder").warning("Local request status unavailable (%s)", type(exc).__name__)
            return "unavailable"
        state = reply.get("request_state") if isinstance(reply, dict) else None
        if state == "done" and inconclusive(reply):
            # The hub's wait ended without an outcome; the worker may still be running it.
            state = "unknown"
        elif state == "done":
            def cache(current, key=key, reply=reply):
                """Retain proof and result until the original turn consumes it or its inputs change."""
                if key in current:
                    current[key]["result"] = reply
            _change(cache)
        states.append(state)
    # Known-running work dominates, so an unknown sibling row can never let an
    # acknowledgement discard a request that is still computing.
    if "running" in states:
        return "running"
    return "done" if all(state == "done" for state in states) else "unknown"


def status(scope):
    """Query through the existing authenticated hub connection, never a new endpoint."""
    from workers import _get_hub_agent_client
    return reconcile(scope, _get_hub_agent_client())


def _is_tracked_fix_row(row):
    """True for fix/PR-fix receipts the update gate must not update over."""
    if not isinstance(row, dict) or "result" in row:
        return False
    scope = row.get("scope", "")
    return bool(re.fullmatch(r"[^:/]+/[^:]+:\d+", scope)
                or re.fullmatch(r"pr-fix:[^:]+#[0-9]+", scope))


def _retire_stale_unknown(client):
    """File-and-retire tracked receipts the hub no longer knows past the grace window.

    Only an explicit "unknown" request_state qualifies: a dead hub raises and a
    running request answers "running", and both keep the normal fail-closed
    deferral. The filing is best-effort -- a GitHub outage is logged, never
    allowed to recreate the deadlock. Returns the retired rows' descriptions.
    """
    retired = []
    with _LOCK:
        rows = _read()
    for key, row in rows.items():
        if not _is_tracked_fix_row(row):
            continue
        try:
            epoch = int(row["request_id"].split("-", 1)[0])
        except (ValueError, IndexError):
            continue
        if time.time() - epoch <= STALE_UNKNOWN_GRACE_S:
            continue
        try:
            reply = _status(client, row)
        except Exception:  # noqa: BLE001 - transport failure is not evidence
            continue
        state = reply.get("request_state") if isinstance(reply, dict) else None
        if state != "unknown":
            continue
        detail = (f"stale receipt retired: scope={row['scope']} task={row['task']} "
                  f"request_id={row['request_id']}")
        try:
            from log_scan import file_escalated_issue
            ok, filed = file_escalated_issue(
                "hub", detail,
                "The hub erased this in-flight request (restart or expiry); the receipt "
                "exceeded the stale-unknown grace window and was retired so update "
                "checks stop deferring.", "escalate")
            logger.warning("%s -- filing %s", detail, "succeeded" if ok else filed)
        except Exception as exc:  # noqa: BLE001 - never deadlock over a filing outage
            logger.error("%s -- filing FAILED (%s); retired anyway", detail, exc)
        _change(lambda current: current.pop(key, None))
        retired.append(detail)
    return retired


def unresolved_fix_status():
    """Check at most one unresolved fix receipt; unknown or unreadable fails closed.

    Called while fix admissions are reserved, so no fix can create a receipt
    between this snapshot and the update. Ordinary PR-review receipts are not
    fixes. Cache a confirmed result, as reconcile does, for the next check.
    Hub-unknown receipts older than STALE_UNKNOWN_GRACE_S are filed and retired
    first (corner-case rule), so a hub restart cannot defer updates forever.
    """
    with _LOCK:
        rows = _read()
    unresolved = [(key, row) for key, row in rows.items() if _is_tracked_fix_row(row)]
    if not unresolved:
        return "clear"
    from workers import _get_hub_agent_client
    client = _get_hub_agent_client()
    if client is None:
        return "unavailable"
    if _retire_stale_unknown(client):
        with _LOCK:
            rows = _read()
        unresolved = [(key, row) for key, row in rows.items() if _is_tracked_fix_row(row)]
        if not unresolved:
            return "clear"
    key, row = unresolved[0]
    try:
        reply = _status(client, row)
    except Exception:  # noqa: BLE001 - uncertain work must defer the update
        return "unavailable"
    status = reply.get("request_state") if isinstance(reply, dict) else None
    if status != "done" or inconclusive(reply):
        return status if status == "running" else "unknown"

    def cache(current):
        """Only store the terminal result against the same request identity."""
        existing = current.get(key)
        if existing and existing["request_id"] == row["request_id"]:
            existing["result"] = reply

    _change(cache)
    return "checking" if len(unresolved) > 1 else "clear"


def acknowledge_stopped(scope, request_ids=None):
    """Discard only an operator-confirmed stopped operation, never from an automatic retry.

    With ``request_ids``, only those unresolved rows of the scope are removed; its
    confirmed results and any other request stay. Returns the number removed."""
    removed = []

    def remove(rows):
        """Other operations' identities and results remain untouched."""
        for key, row in list(rows.items()):
            if row["scope"] != str(scope):
                continue
            if request_ids is not None and (row["request_id"] not in request_ids or settled(row)):
                continue
            del rows[key]
            removed.append(key)
    with _LOCK:
        if pending(scope):
            _change(remove)
    return len(removed)
