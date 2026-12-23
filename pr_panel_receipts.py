"""Durable receipts for the ordinary advisory PR panels (ab#735).

Each ordinary panel (panel 1 = skeptical review, panel 2 = state-logic review)
runs under a fixed owner scope, ``pr-review:<repo>#<n>:panel<k>``, so every
inference it journals in local_requests belongs to exactly one PR and panel.
Preflight queries only status; panel runners dispatch through the existing
review engine. Acknowledgement discards only the operator-confirmed stopped
request of one panel, leaving its other rows and the other panel's receipts
untouched. An unknown-outcome envelope (the hub's wait ended, the worker may
still run) is never a result: it holds the panel until status proves an
outcome or an operator confirms the request stopped. This is not automatic
recovery; a safe automatic retry needs worker-side proof the job stopped.
"""
import contextlib
import hashlib
import json
import logging
from datetime import datetime

import app_state
import local_requests
from app_state import ReviewPersistenceError

logger = logging.getLogger("AppBuilder")

#: The two ordinary panels, by number.
PANELS = (1, 2)

def panel_scope(repo, number, panel):
    """Return the fixed owner scope of one ordinary panel of one PR.

    The stable owner names the repo, PR and panel; acknowledgement additionally
    matches the particular unresolved request ID within that scope."""
    return local_requests.ReceiptScope("pr-review:%s#%s:panel%d" % (repo, number, panel))


def review_claim_id(repo, number):
    """Return the per-PR claim that serialises ordinary review operations.

    It is distinct from the pr-fix claim, so a review does not contend with a
    fix that holds its own claim while it acknowledges a hold."""
    return "pr-review:%s#%s" % (repo, number)


def reconcile(repo, number):
    """Return the journal state of both ordinary panels, using status queries only.

    A corrupt or unreadable journal reports "unknown" for every panel that
    could not be read, so the caller fails closed and never dispatches."""
    states = {}
    for panel in PANELS:
        scope = panel_scope(repo, number, panel)
        try:
            states[panel] = local_requests.status(scope) if local_requests.pending(scope) else "untracked"
        except Exception as exc:  # noqa: BLE001 - corrupt or unreadable journal fails closed
            logger.warning("pr_panel_receipts: panel %s state unreadable (%s)", panel, type(exc).__name__)
            states[panel] = "unknown"
    return states


def identity(pr, head_sha):
    """Hash the diff's head/base and the full title/body for staged result reuse.

    Hashing the whole description (not a prefix) means a tail-only edit beyond
    any prompt cap still changes the identity and so invalidates every checkpoint."""
    base = getattr(pr, "base", None)
    raw = json.dumps([head_sha or "", getattr(pr, "title", "") or "", getattr(pr, "body", "") or "",
                      getattr(base, "sha", "") or "", getattr(base, "ref", "") or ""],
                     sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()


def identity_line(pr, head_sha):
    """Return the prompt line that carries the exact identity, prepended to the panel brief.

    It sits at the head of the brief, so a prompt truncated from the tail still shows it."""
    return "REVIEW INPUT IDENTITY: head %s, sha256 %s\n\n" % (head_sha or "", identity(pr, head_sha))


@contextlib.contextmanager
def review_claim(repo, number):
    """Serialise one PR's review operations under the shared review claim.

    Raises ReviewPersistenceError when another review holds it, so the caller
    defers this PR to the next scan. The claim is always released on exit,
    including on errors, and is never held across remediation."""
    app_state.require_pr_state_owner()
    from fix_engine import _claim_issue, _release_issue
    claim = review_claim_id(repo, number)
    if not _claim_issue(claim):
        raise ReviewPersistenceError("PR %s#%s review is busy; deferred" % (repo, number))
    try:
        yield
    finally:
        _release_issue(claim)


def _record_key(repo, number):
    """Return the pr_reviews key of a PR."""
    return "%s#%s" % (repo, number)


def _unresolved(scope):
    """Return the request IDs of this scope's rows that have no durable result yet."""
    return sorted(row["request_id"] for row in local_requests.pending(scope).values()
                  if not local_requests.settled(row))


def _persist_hold(repo, number, panel, head_sha):
    """Record an unknown ordinary-panel dispatch in pr_reviews.local_hold, so the UI can acknowledge it.

    The marker is the exact unresolved request ID, with the scope metadata that
    acknowledge_panel_hold verifies. A fix's own hold is never overwritten; in
    that case the caller still blocks, because the journal keeps the receipt.
    Raises ReviewPersistenceError when the save fails, and restores memory."""
    # Select the unresolved identity before taking the shared review-state lock.
    scope = panel_scope(repo, number, panel)
    ids = _unresolved(scope)
    if not ids:
        return
    hold = {"id": ids[0], "scope": str(scope), "panel": panel, "head": head_sha or "",
            "at": datetime.now().isoformat(), "status": "dispatch_outcome_unknown"}
    key = _record_key(repo, number)
    with app_state._task_state_lock:
        reviews = app_state.state["pr_reviews"]
        created = key not in reviews
        rec = reviews.setdefault(key, {"repo": repo, "number": number})
        if rec.get("local_hold"):
            return
        rec["local_hold"] = hold
        try:
            app_state.save_pr_reviews(reviews)
        except Exception as e:
            rec.pop("local_hold", None)
            if created:
                reviews.pop(key, None)
            raise ReviewPersistenceError("Could not save unknown-dispatch hold") from e


def pending_rows(repo, number):
    """Return every journal row of both ordinary panels, or None when the journal is unreadable."""
    try:
        return [row for panel in PANELS
                for row in local_requests.pending(panel_scope(repo, number, panel)).values()]
    except Exception as exc:  # noqa: BLE001 - corrupt journal fails closed for the caller
        logger.warning("pr_panel_receipts: journal unreadable (%s)", type(exc).__name__)
        return None


def _tracked_done(scope, hold_id):
    """Return True when the hold's exact request has a durable terminal result in the journal."""
    try:
        rows = local_requests.pending(scope).values()
    except Exception:  # noqa: BLE001 - an unreadable journal is never proof
        return False
    return any(row["request_id"] == hold_id and local_requests.settled(row) for row in rows)


def _clear_hold(repo, number, hold):
    """Durably remove exactly this ordinary hold; return False (hold kept) when it changed or the save fails."""
    key = _record_key(repo, number)
    with app_state._task_state_lock:
        rec = (app_state.state.get("pr_reviews") or {}).get(key) or {}
        if rec.get("local_hold") != hold:
            return False
        rec.pop("local_hold", None)
        try:
            app_state.save_pr_reviews(app_state.state["pr_reviews"])
        except Exception as exc:  # noqa: BLE001 - keep the conservative hold
            rec["local_hold"] = hold
            logger.warning("pr_panel_receipts: resolved hold could not be saved (%s)", type(exc).__name__)
            return False
    return True


def preflight(repo, number, head_sha):
    """Reconcile BOTH ordinary panel scopes by status and return True when this PR must not dispatch.

    Runs on every scan, including force, head and body changes. It never starts
    inference. A running or unreachable panel blocks without a record change; an
    unknown one persists an ordinary hold; a done or untracked panel lets the
    review resume or start fresh. An existing ordinary hold is cleared only on
    explicit terminal proof: its panel is done and its exact request has a
    durable result. A hold whose request vanished, whose scope is not this
    PR's panel, or that is still unresolved stays held. A fix hold or an
    in-flight fix marker is never touched."""
    app_state.require_pr_state_owner()
    key = _record_key(repo, number)
    with app_state._task_state_lock:
        hold = ((app_state.state.get("pr_reviews") or {}).get(key) or {}).get("local_hold")
    # Status first for BOTH panels, so a done panel is never hidden behind a stale hold.
    states = reconcile(repo, number)
    if isinstance(hold, dict) and hold.get("scope"):
        panel = hold.get("panel")
        proven = (panel in PANELS and str(panel_scope(repo, number, panel)) == hold["scope"]
                  and states[panel] == "done"
                  and _tracked_done(panel_scope(repo, number, panel), hold.get("id")))
        if not proven or not _clear_hold(repo, number, hold):
            return True
        hold = None
    for panel in PANELS:
        state = states[panel]
        if state == "unknown":
            if hold:
                # A fix hold owns the slot; never overwrite it, and never dispatch meanwhile.
                return True
            _persist_hold(repo, number, panel, head_sha)
            return True
        if state in ("running", "unavailable"):
            return True
    return False


def _checkpoint(repo, number, panel, ident):
    """Return this panel's durable checkpoint when it was saved for exactly this identity, else None."""
    with app_state._task_state_lock:
        rec = (app_state.state.get("pr_reviews") or {}).get(_record_key(repo, number)) or {}
        entry = (rec.get("panel_receipts") or {}).get(str(panel))
    if isinstance(entry, dict) and entry.get("identity") == ident:
        return dict(entry)
    return None


def _save_checkpoint(repo, number, panel, ident, review, scope):
    """Durably save a terminal panel result, with its exact identity and delivered request IDs.

    Raises ReviewPersistenceError and restores memory when the save fails. The
    caller consumes the receipts only after this returns."""
    app_state.require_pr_state_owner()
    entry = {"identity": ident, "result": review, "request_ids": local_requests.evidence(scope)}
    key = _record_key(repo, number)
    with app_state._task_state_lock:
        reviews = app_state.state["pr_reviews"]
        created = key not in reviews
        rec = reviews.setdefault(key, {"repo": repo, "number": number})
        # Stage a replacement mapping so a failed write can restore the prior checkpoint.
        previous = rec.get("panel_receipts")
        receipts = dict(previous or {})
        receipts[str(panel)] = entry
        rec["panel_receipts"] = receipts
        try:
            # fsync: the receipts are retired next, so the result must survive a crash first.
            app_state.save_pr_reviews(reviews, durable=True)
        except Exception as e:
            if previous is None:
                rec.pop("panel_receipts", None)
            else:
                rec["panel_receipts"] = previous
            if created:
                reviews.pop(key, None)
            raise ReviewPersistenceError("Could not save panel %s checkpoint" % panel) from e
    return entry["request_ids"]


def run_panel(repo, number, panel, ident, runner, force=False):
    """Run one ordinary panel, reusing its durable checkpoint for the same exact identity.

    ``runner(scope)`` performs the review under the panel's fixed owner scope.
    A checkpoint is reused without network (receipts are consumed idempotently).
    A fresh terminal result is checkpointed BEFORE its receipts are consumed; a
    transient result (awaiting_local, unknown, unavailable) is never checkpointed.
    ``force`` never discards a staged checkpoint: its aggregate stays authoritative
    until the final strict record commits and drops it, so a forced scan cannot
    re-infer a panel the host has not yet committed. A changed head, base or full body
    changes the identity, which invalidates the checkpoint on its own."""
    app_state.require_pr_state_owner()
    scope = panel_scope(repo, number, panel)
    entry = _checkpoint(repo, number, panel, ident)
    if entry is not None:
        local_requests.consume(scope, entry.get("request_ids") or [])
        return entry.get("result")
    review = runner(scope)
    if isinstance(review, dict) and "verdict" in review and not review.get("status"):
        ids = _save_checkpoint(repo, number, panel, ident, review, scope)
        # Only now, after the owner boundary is durable, may the exact delivered receipts go.
        # Other settled-but-undelivered rows stay: broad retirement could drop unseen results.
        local_requests.consume(scope, ids)
    return review


def acknowledge_panel_hold(repo, number, marker_id):
    """Acknowledge one unknown ordinary-panel hold by its exact request ID; return False when it is not one.

    Returns False only when pr_reviews.local_hold is not an ordinary hold whose id
    equals ``marker_id``, so the caller's fix path continues unchanged. For an
    ordinary hold, the review claim is taken, the scope must match this PR and
    panel, the unresolved request ID must equal ``marker_id``, and status must be
    exactly "unknown" (no row of the scope running or unreachable). Then only that
    exact unresolved row is discarded, and the hold is removed and saved. A
    refused status, a busy claim or a failed save raises ReviewPersistenceError,
    changes nothing, and keeps the hold. A retry after a failed save is safe:
    the marker row is already gone, so only the hold is cleared. A cached
    unknown-outcome envelope counts as unresolved (local_requests.settled)."""
    app_state.require_pr_state_owner()
    key = _record_key(repo, number)
    with app_state._task_state_lock:
        hold = ((app_state.state.get("pr_reviews") or {}).get(key) or {}).get("local_hold")
    if not isinstance(hold, dict) or not hold.get("scope") or hold.get("id") != marker_id:
        return False
    panel = hold.get("panel")
    if panel not in PANELS or str(panel_scope(repo, number, panel)) != str(hold.get("scope")):
        raise ReviewPersistenceError("PR %s#%s hold does not name this PR's panel scope" % (repo, number))
    scope = panel_scope(repo, number, panel)
    with review_claim(repo, number):
        try:
            unresolved = _unresolved(scope)
        except Exception as exc:  # noqa: BLE001 - corrupt journal fails closed
            raise ReviewPersistenceError("panel %s journal unreadable" % panel) from exc
        # The marker is gone or has a confirmed result (a retry after a failed hold save, or a
        # late completion): only the hold goes. Any other unresolved row keeps its journal entry,
        # and the next preflight holds it again before any dispatch.
        if marker_id in unresolved:
            try:
                state = local_requests.status(scope)
            except Exception as exc:  # noqa: BLE001 - status failure is never evidence of stopped work
                raise ReviewPersistenceError("panel %s status unavailable" % panel) from exc
            # status() reports "running" or "unavailable" when ANY row of the scope is, so a
            # known-running sibling refuses the acknowledgement rather than being discarded.
            if state != "unknown":
                raise ReviewPersistenceError("panel %s is %s; not acknowledged" % (panel, state))
            try:
                # Only the exact marker row, and only while it is still unresolved; confirmed
                # results and other requests of this scope stay, so nothing is replayed.
                local_requests.acknowledge_stopped(scope, [marker_id])
            except Exception as exc:  # noqa: BLE001 - a failed removal keeps the hold
                raise ReviewPersistenceError("panel %s acknowledgement not saved" % panel) from exc
        with app_state._task_state_lock:
            rec = (app_state.state.get("pr_reviews") or {}).get(key) or {}
            if rec.get("local_hold") != hold:
                raise ReviewPersistenceError("PR %s#%s hold changed during acknowledgement" % (repo, number))
            rec.pop("local_hold", None)
            try:
                app_state.save_pr_reviews(app_state.state["pr_reviews"])
            except Exception as e:
                rec["local_hold"] = hold
                raise ReviewPersistenceError("Could not save PR hold acknowledgement") from e
    return True
