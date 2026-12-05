"""pr_review_retry.py — standalone (no app/main import) helper for
pr_review._review_one's head-SHA review cache.

Split out from pr_review.py so it's unit-testable in isolation: pr_review.py
pulls in github_ops -> main -> log_scan, a circular-import chain that only
resolves inside the running app, not a standalone test script (the same
constraint check_unattended_mutation.py / attr_definition_lookup.py were
built standalone to avoid).
"""


# One automatic retry (2 total attempts: the initial pass + 1 retry) with the
# frontier/opus-tier reviewer is the ceiling for a PR whose second panel seat
# never fills. Retrying every poll cycle forever just re-burns an LLM call for
# the same "panel unavailable" outcome — so once this cap is hit, the
# automatic scan stops re-running the panel and waits for a human to either
# Approve (accept the single-reviewer result) or click Reprocess (routes.py
# /api/pr-review/reprocess, which bypasses this cap via force=True).
MAX_AUTO_QUEUE_RETRIES = 2


def is_queued_for_retry_stale(prior_review, head_sha):
    """True when the LAST recorded review for this PR, at the SAME head_sha,
    was a "queue_for_retry" (every skeptical-panel reviewer was transiently
    offline/failed) — meaning it must NOT count as already_current.

    _review_one's head-SHA cache only checks whether a comment exists for the
    current head, never what verdict that comment recorded — so without this,
    a PR that hit queue_for_retry once stayed stuck there FOREVER: every later
    poll saw "a comment exists for this head" and skipped re-running the panel
    entirely, and no new commit was ever going to arrive on its own to bust
    the cache. This costs nothing extra to check: it only re-enables the NEXT
    regularly-scheduled poll (hourly by default, POLL_INTERVAL_SECONDS) to
    actually retry the panel, rather than forcing an immediate retry — so a
    persistently-down panel just gets retried once per poll cycle like any
    other PR, never hammered.

    A different head_sha means the PR moved since the queued review — that's
    already a fresh review via the normal (not-already_current) path, so this
    returns False rather than double-triggering.

    Capped at MAX_AUTO_QUEUE_RETRIES: once queue_retry_count (persisted by
    app_state.record_pr_review) reaches that ceiling for the current head,
    this returns False so _review_one treats the existing "panel unavailable"
    comment as already_current and stops calling the LLM panel every poll —
    a human must Approve or Reprocess to try again."""
    # Treat a missing prior review as an empty record so the .get() calls below are safe.
    prior = prior_review or {}
    if prior.get("head") == head_sha and "awaiting_local" in (
            prior.get("panel_status"), prior.get("panel2_status")):
        return True
    # The PR counts as "queued" only if either panel seat recorded queue_for_retry AND that
    # review was made against the exact commit (head SHA) we are looking at now.
    queued = bool(
        (prior.get("panel_status") == "queue_for_retry" or prior.get("panel2_status") == "queue_for_retry")
        and prior.get("head") == head_sha
    )
    # Not queued (or the PR moved to a new commit): the normal review path handles it.
    if not queued:
        return False
    # Allow another retry only while we are still under the automatic-retry ceiling.
    return int(prior.get("queue_retry_count") or 0) < MAX_AUTO_QUEUE_RETRIES
