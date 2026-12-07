"""Serialize PR merges and human override decisions with review and fix work."""

from contextlib import contextmanager


class OverrideBusy(Exception):
    """The review or fix is still in progress."""


@contextmanager
def claim(repo, number, *, fix_claimed=False):
    """Claim PR work scopes, or defer without waiting."""
    from fix_engine import _claim_issues, _release_issues
    keys = ["pr-review:%s#%s" % (repo, number)]
    if not fix_claimed:
        keys.append("pr-fix:%s#%s" % (repo, number))
    acquired, _ = _claim_issues(keys)
    if not acquired:
        raise OverrideBusy("A PR review or fix is in progress")
    try:
        yield
    finally:
        _release_issues(keys)


def settled(repo, number):
    """Refuse unresolved work and checkpoints for different review inputs."""
    import app_state
    import pr_panel_receipts

    rows = pr_panel_receipts.pending_rows(repo, number)
    if rows is None or rows:
        return False
    with app_state._task_state_lock:
        rec = (app_state.state.get("pr_reviews") or {}).get("%s#%s" % (repo, number))
        if (not rec or rec.get("local_hold") or rec.get("local_in_flight")
                or rec.get("auto_remediate_status") in ("dispatch_outcome_unknown", "local_unavailable")
                or "dispatch_outcome_unknown" in (rec.get("panel_status"), rec.get("panel2_status"))):
            return False
        receipts = rec.get("panel_receipts") or {}
        if not isinstance(receipts, dict):
            return False
        for panel, entry in receipts.items():
            if (panel not in ("1", "2") or not isinstance(entry, dict)
                    or entry.get("identity") != rec.get("review_identity")
                    or not isinstance(entry.get("result"), dict)):
                return False
        return True


def matches_grant(repo, number, fingerprint):
    """Verify that the current displayed review is still the granted one."""
    import app_state

    with app_state._task_state_lock:
        rec = (app_state.state.get("pr_reviews") or {}).get("%s#%s" % (repo, number)) or {}
        return bool(rec.get("approved") and fingerprint
                    and (rec.get("human_override") or {}).get("fingerprint") == fingerprint
                    and app_state._override_snapshot(rec)[1] == fingerprint)
