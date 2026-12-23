"""Persist the local-hold and in-flight markers of a PR fix.

A PR fix dispatched to a local model leaves markers on the PR's ``pr_reviews``
record:

* ``local_in_flight`` is set while the fix runs.
* ``local_hold`` is set when the outcome is unknown or the local model was
  unavailable. It blocks new fixes until a person acknowledges it.
* ``auto_remediate_status`` and ``auto_remediate_local_head`` record a deferred
  fix that waits for the local model, and the head it was made for.

Each change is written to disk before the caller acts on it. A failed write
raises ``app_state.ReviewPersistenceError``. Bad input raises ``ValueError``.
This module never dispatches work and never logs marker contents.
"""
import uuid
from datetime import datetime

# Outcomes that hold the PR until a person acknowledges them.
_HOLD_STATUSES = ("dispatch_outcome_unknown", "local_unavailable")
# A deferred fix waiting for the local model.
_DEFERRED_STATUS = "awaiting_local"
_VALID_STATUSES = _HOLD_STATUSES + (_DEFERRED_STATUS,)


def _key(repo, number):
    """Return the pr_reviews key for a PR."""
    return "%s#%s" % (repo, number)


def _record(app_state, repo, number):
    """Return the PR's review record, or None if missing. Call under the task-state lock."""
    return (app_state.state.get("pr_reviews") or {}).get(_key(repo, number))


def begin_pr_fix(repo, number, head):
    """Mark a PR fix as in flight, persist the marker, and return its id.

    ``head`` is the freshly fetched PR head, passed in by the caller. The saved
    review record may lag the real PR, so it is not used. The marker stores
    ``head or ''``.

    Refuses with ReviewPersistenceError when the record is missing or already
    has a hold or an in-flight fix. The id is returned only after the save
    succeeds. If the save fails, the marker stays in memory so no second fix
    can start, but no id is returned.
    """
    import app_state  # lazy: app_state pulls in the web app, so avoid an import cycle

    app_state.require_pr_state_owner()
    with app_state._task_state_lock:
        rec = _record(app_state, repo, number)
        if not rec:
            raise app_state.ReviewPersistenceError("PR %s has no review record" % _key(repo, number))
        if rec.get("local_hold") or rec.get("local_in_flight"):
            raise app_state.ReviewPersistenceError("PR %s already has a local fix marker" % _key(repo, number))
        # Record the head the fix was started for, so a deferred retry can tell whether it is stale.
        marker = {"id": str(uuid.uuid4()), "head": head or "", "at": datetime.now().isoformat()}
        rec["local_in_flight"] = marker
        if rec.get("auto_remediate_status") == _DEFERRED_STATUS:
            rec["auto_remediate_status"] = None
            rec["auto_remediate_local_head"] = None
        try:
            app_state.save_pr_reviews(app_state.state["pr_reviews"])
        except Exception as e:
            # Keep the marker in memory so no second fix can start; never return an id.
            raise app_state.ReviewPersistenceError("Could not save start of PR fix") from e
        return marker["id"]


def finish_pr_fix(repo, number, marker_id, status=None):
    """End the in-flight fix that ``marker_id`` started, and record its outcome.

    ``status`` is None for a known success, which just clears the marker. A hold
    status (``dispatch_outcome_unknown`` or ``local_unavailable``) sets
    ``local_hold`` from the marker. ``awaiting_local`` sets the deferred
    auto-remediate fields to the head the marker recorded. Any other status is
    a ValueError. A wrong or missing marker id raises ReviewPersistenceError.

    If the save fails, the in-flight marker is restored in memory. Any outcome
    already set (the hold, or the deferred fields) stays in memory, so an
    unknown dispatch is never forgotten.
    """
    import app_state  # lazy: avoid the app_state import cycle

    app_state.require_pr_state_owner()
    if status is not None and status not in _VALID_STATUSES:
        raise ValueError("Unknown local fix status: %r" % (status,))
    with app_state._task_state_lock:
        rec = _record(app_state, repo, number)
        marker = rec.get("local_in_flight") if rec else None
        if not marker or marker.get("id") != marker_id:
            raise app_state.ReviewPersistenceError("No matching in-flight fix for PR %s" % _key(repo, number))
        if status in _HOLD_STATUSES:
            rec["local_hold"] = {"id": marker_id, "head": marker.get("head", ""),
                                 "at": marker.get("at", ""), "status": status}
        elif status == _DEFERRED_STATUS:
            rec["auto_remediate_status"] = status
            rec["auto_remediate_local_head"] = marker.get("head", "")
        # The marker is cleared after the outcome is set, so a failed save restores only the marker.
        rec.pop("local_in_flight", None)
        try:
            app_state.save_pr_reviews(app_state.state["pr_reviews"])
        except Exception as e:
            rec["local_in_flight"] = marker
            raise app_state.ReviewPersistenceError("Could not save end of PR fix") from e


def snapshot_pr_hold(repo, number):
    """Return a copy of the PR's local hold, or of its in-flight marker as unknown.

    The hold is returned if set. Otherwise an in-flight marker is returned with
    status ``dispatch_outcome_unknown``, because the fix may still be running. If
    neither exists, or the record is missing, this returns None. The returned
    dict is a copy, so callers cannot change stored state.
    """
    import app_state  # lazy: avoid the app_state import cycle

    app_state.require_pr_state_owner()
    with app_state._task_state_lock:
        rec = _record(app_state, repo, number)
        if not rec:
            return None
        if rec.get("local_hold"):
            return dict(rec["local_hold"])
        if rec.get("local_in_flight"):
            return dict(rec["local_in_flight"], status="dispatch_outcome_unknown")
        return None


def acknowledge_pr_hold(repo, number, marker_id):
    """Clear the local hold and in-flight marker whose id is ``marker_id``.

    Acknowledgement is an explicit human assertion that the outcome has been
    checked. This helper does not dispatch work. The caller MUST already hold
    the shared pr-fix claim, which serialises fixes for the PR. This function
    does not take that claim itself.

    A missing record, or an id that matches neither the hold nor the in-flight
    marker, raises ReviewPersistenceError and changes nothing. If the save
    fails, both fields are restored and ReviewPersistenceError is raised.
    """
    import app_state  # lazy: avoid the app_state import cycle

    app_state.require_pr_state_owner()
    with app_state._task_state_lock:
        rec = _record(app_state, repo, number)
        if not rec:
            raise app_state.ReviewPersistenceError("PR %s has no review record" % _key(repo, number))
        hold = rec.get("local_hold")
        marker = rec.get("local_in_flight")
        markers = [m for m in (hold, marker) if m]
        if not marker_id or not markers or any(m.get("id") != marker_id for m in markers):
            raise app_state.ReviewPersistenceError("No matching local fix marker for PR %s" % _key(repo, number))
        rec.pop("local_hold", None)
        rec.pop("local_in_flight", None)
        try:
            app_state.save_pr_reviews(app_state.state["pr_reviews"])
        except Exception as e:
            # Put both markers back exactly as they were, so the hold is never silently dropped.
            # An absent field is removed, not set to None, so the record keeps its original shape.
            for field, value in (("local_hold", hold), ("local_in_flight", marker)):
                if value is None:
                    rec.pop(field, None)
                else:
                    rec[field] = value
            raise app_state.ReviewPersistenceError("Could not save PR hold acknowledgement") from e
