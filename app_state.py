"""Shared mutable application state for AppBuilder.

Extracted verbatim from main.py so the modules split out of main (llm_client,
workers, ollama_setup, ...) can share the single module-level ``state`` dict and
its locks without a circular import back through main. main.py re-exports these
names via ``from app_state import *`` (placed after config_store + llm_client are
re-exported), so the existing ``from main import state`` / ``update_task_state``
surface used by routes.py and the sibling modules is preserved unchanged.

Everything app_state needs to build ``state`` (load_config, load_processed,
get_version, _llm_cb_snapshot, _provider_credit_cb_snapshot, logger) is imported
from main. main re-exports config_store and llm_client names into its namespace
*before* it imports app_state, so these ``from main import`` lookups resolve.
"""
# os reports the CPU core count; threading provides the locks guarding shared state;
# datetime timestamps task starts and PR reviews.
import os
import threading
import copy
import hashlib
import json
from datetime import datetime
from config_store import (_processed_lock, _update_processed, _read_processed_authority,
                          shared_store_transaction)
from config_store import read_autonomous_paused_at_startup

# Persistence helpers, version lookup and circuit-breaker snapshots, all re-exported by
# main (see the module docstring for why importing from main is safe here).
from main import (
    logger,
    load_config,
    load_processed,
    load_pr_reviews,
    load_llm_tps,
    save_pr_reviews,
    load_pr_merge_ledger,
    save_pr_merge_ledger,
    get_version,
    _llm_cb_snapshot,
    _provider_credit_cb_snapshot,
)

# Lock protecting active_tasks / pr_reviews updates made from many worker threads.
_task_state_lock = threading.Lock()
# Re-entrant lock for chat state, so a chat helper holding it can call another that does too.
_chat_lock = threading.RLock()


def update_task_state(task_id, task_name="Unknown Task", action="start", kind="scan", stage=None):
    """Manages active tasks and their start times. action can be 'start' or 'end'.
    kind tags the work type for the UI ('scan'/'fix' vs 'pr' for PR pre-review).
    stage, when given, is the pipeline step this phase is (see set_task_step)."""
    # state is the module-level dict defined further down; we mutate it in place.
    global state
    # Without an id there is nothing to track, so log quietly and do nothing.
    if not task_id:
        logger.debug("update_task_state called with no task_id; ignoring.")
        return
    # Never let bookkeeping errors break the caller; failures are logged below.
    try:
        # Starting (or re-starting) a task: create or refresh its entry under the lock.
        if action == "start":
            with _task_state_lock:
                # Reuse the previous entry's text stream and add a heading for the new sub-step.
                # Same task_id restarting for a new sub-step (e.g. the next CPU-ensemble
                # model) — carry the previous reasoning forward instead of blanking the
                # "AI Thought Process" panel to empty between the many short model calls.
                prev = state["active_tasks"].get(task_id) or {}
                carried = prev.get("stream") or ""
                if carried:
                    carried = carried.rstrip() + f"\n\n── {task_name} ──\n"
                # Total elapsed must span the WHOLE job, not the current sub-step:
                # the same task_id is re-started for each phase (Triaging → Fix
                # Attempt → Reviewing → Verifying), and resetting start_time here
                # is why the UI's timer read ~"0h 0m 0s" forever.
                started = prev.get("start_time") or datetime.now()
                # The step describes work INSIDE a phase, so it only survives a
                # re-start of the same phase; a new phase name starts blank
                # rather than showing the previous phase's last step.
                carried_step = prev.get("step") or "" if prev.get("name") == task_name else ""
                # Store the task entry the UI reads for the Active Tasks card.
                state["active_tasks"][task_id] = {
                    "name": task_name,
                    "start_time": started,
                    # When the CURRENT phase began, so the UI can show both.
                    "phase_start": datetime.now(),
                    "stream": carried,
                    "kind": kind,
                    "step": carried_step,
                    # Pipeline progress for the Working on now stepper (set_task_step).
                    "stage": prev.get("stage") or "",
                    "stages": list(prev.get("stages") or []),
                    "models": list(prev.get("models") or []),
                    "subject": prev.get("subject") or "",
                    "scope": prev.get("scope") or "",
                }
            if stage:
                set_task_step(task_id, stage=stage)
            logger.info(f"Task started: {task_id} - {task_name}")
        # Finishing a task: remove it from the active list if it is still there.
        elif action == "end":
            with _task_state_lock:
                if task_id in state["active_tasks"]:
                    del state["active_tasks"][task_id]
            logger.info(f"Task completed: {task_id}")
    # Any unexpected failure is logged rather than raised to the worker.
    except Exception as e:
        logger.error(f"update_task_state failed for task_id={task_id!r} action={action!r}: {e}")


# Maximum number of PR review records kept; older ones are dropped to bound file size.
_PR_REVIEWS_MAX = 100


def set_task_step(task_id, step=None, *, stage=None, subject=None, scope=None, model=None):
    """Record what an active task is doing right now, for the UI's Working on now card.

    update_task_state's name covers the PHASE; ``step`` is the human-readable
    line inside it ("running the skeptical reviewer panel"). Without it the card
    falls back to the tail of the streamed LLM reasoning, which leaves every
    non-LLM stage (static checks, GitHub calls, test runs) blank.

    The keyword fields feed the stepper: ``stage`` is the pipeline step reached
    (mission_control.STEPS; every stage entered is remembered in ``stages``),
    ``subject`` is the item being worked ("owner/repo#12"; a new subject starts
    a fresh stage and model history), ``scope`` is where a multi-item scan is
    ("repo 3/4") and ``model`` is a model that has worked on it. A field left
    as None is unchanged. No-op for an unknown or finished task; never raises.
    """
    # No task id means no task to update.
    if not task_id:
        return
    # Update under the lock; the task may already have finished, in which case do nothing.
    try:
        with _task_state_lock:
            task = state["active_tasks"].get(task_id)
            if task is None:
                return
            if subject is not None and str(subject)[:120] != task.get("subject"):
                task.update(subject=str(subject)[:120], stage="", stages=[], models=[])
            if step is not None:
                # Keep the step short (200 chars) so the UI card stays one line.
                task["step"] = str(step)[:200]
            if stage:
                task["stage"] = stage
                stages = task.setdefault("stages", [])
                # Re-entering a stage (a retry) drops the later ones: they did not pass.
                if stage in stages:
                    del stages[stages.index(stage) + 1:]
                else:
                    stages.append(stage)
            if scope is not None:
                task["scope"] = str(scope)[:80]
            if model:
                models = task.setdefault("models", [])
                if str(model)[:60] not in models:
                    models.append(str(model)[:60])
                    del models[:-4]
    # Status lines are cosmetic, so a failure is only logged at debug level.
    except Exception as e:  # noqa: BLE001
        logger.debug(f"set_task_step failed for task_id={task_id!r}: {e}")


def _panel_dissent_stats(review):
    """Per-reviewer outcomes inside ONE panel: (dissents, rated, min_conf, unrated).

    A panel reports a single aggregate verdict, so a panel can come back
    "Approve" while an individual reviewer still dissented or rated the change
    low. Only the aggregate was ever persisted, which made those residual
    concerns invisible to everything downstream — AppBuilder would merge a PR
    that a reviewer had actually objected to, because the panel as a whole said
    yes. These counts are what let it keep improving a PR that technically
    passed but still carries unresolved reviewer concerns.

    A seat we could not score is counted as `unrated` rather than being dropped
    on the floor. Previously a reviewer item with no usable verdict — one that
    errored, timed out, or returned nothing parseable — incremented neither
    `dissents` nor `rated`, so a two-seat panel where one seat failed and one
    approved was byte-identical to unanimous approval. "We never heard from
    this reviewer" must not look like "this reviewer approved".

    "Nothing parseable" includes a whitespace-only verdict. `""` was already
    counted as unrated, but `"   "` is truthy and so used to be counted as a
    rated DISSENT — the same non-answer landing in two different buckets
    depending on whether the provider happened to emit a space. Both now mean
    the same thing: we did not hear from this seat. Explicitly marked fallback
    filters are recorded for visibility but do not count as panel seats.
    """
    # No review, or a panel that could not run (status set): nothing to count.
    if not review or review.get("status"):
        return (0, 0, None, 0)

    # The individual reviewer entries must be a non-empty list to be counted.
    reviews = review.get("reviews")
    if not isinstance(reviews, list) or not reviews:
        return (0, 0, None, 0)

    # Running totals: objecting reviewers, reviewers with a verdict, lowest confidence seen,
    # and reviewers we could not score.
    dissents = 0
    rated = 0
    min_conf = None
    unrated = 0

    # Walk every reviewer seat in the panel.
    for item in reviews:
        if not isinstance(item, dict):
            # A seat we cannot read at all is still a seat we did not hear from.
            unrated += 1
            continue
        if item.get("filter") is True:
            continue

        # A non-blank verdict counts as rated; anything other than "approve" is a dissent.
        verdict = item.get("verdict")
        if verdict is not None and str(verdict).strip():
            rated += 1
            if str(verdict).strip().lower() != "approve":
                dissents += 1
        # Missing or blank verdict: we did not hear from this seat.
        else:
            unrated += 1

        # Confidence is read even for an unrated seat: a reviewer that reported
        # a number but no parseable verdict still told us how sure it was, and
        # dropping that would hide a low rating behind an unusable verdict.
        confidence = item.get("confidence")
        # Convert the confidence to a float; skip values that are not numbers.
        if confidence is not None:
            try:
                conf_float = float(confidence)
            except (TypeError, ValueError):
                continue
            # Accept both 0-1 and 0-100 scales, then clamp into 0.0-1.0.
            if conf_float > 1.0:
                conf_float /= 100.0
            conf_float = max(0.0, min(1.0, conf_float))
            # Keep the lowest confidence any reviewer reported.
            if min_conf is None or conf_float < min_conf:
                min_conf = conf_float

    # Return the four counters as a tuple.
    return (dissents, rated, min_conf, unrated)


_EVICTION_PROTECTED_FIELDS = ("auto_remediate_status", "panel_status", "panel2_status")
_EVICTION_PROTECTED_STATUSES = ("awaiting_local", "dispatch_outcome_unknown", "local_unavailable")
# Spent remediation budget and loop latches: evicting a record would reset them to zero.
_EVICTION_PROTECTED_SPENT_FIELDS = (
    "remediation_attempts", "local_remediation_attempts", "premium_attempts", "remediation_reworks",
    "remediation_barren", "remediation_fail_streak", "remediation_stalls", "remediation_best",
    "desc_fixes", "excluded_models",
)


_TERMINAL_REVIEW_FLAGS = ("merged", "auto_merged", "closed", "denied")


def _eviction_protected(rec):
    """Return True when a PR record must survive the bounded pr_reviews trim.

    Every nonterminal record is protected, including a new unspent open PR, so
    it is not dropped before its first spend or marker. Terminal means a
    merged, auto_merged, closed or denied flag; age is never used. Also protected:
    a pending local hold or in-flight fix marker, an unresolved status in
    _EVICTION_PROTECTED_STATUSES, any truthy spent-budget field in
    _EVICTION_PROTECTED_SPENT_FIELDS, or the exhausted_human_review latch.
    Even auto-merged records retain those protections.
    """
    if not any(rec.get(f) for f in _TERMINAL_REVIEW_FLAGS):
        return True
    if rec.get("local_hold") or rec.get("local_in_flight"):
        return True
    # A staged panel aggregate holds raw results whose journal IDs may be consumed already.
    if rec.get("panel_receipts"):
        return True
    if any(rec.get(f) for f in _EVICTION_PROTECTED_SPENT_FIELDS):
        return True
    if rec.get("auto_remediate_status") == "exhausted_human_review":
        return True
    return any(rec.get(f) in _EVICTION_PROTECTED_STATUSES for f in _EVICTION_PROTECTED_FIELDS)


# Panel statuses that mean "not finished yet": their checkpoints must survive.
_TRANSIENT_PANEL_STATUSES = ("awaiting_local", "dispatch_outcome_unknown", "local_unavailable", "queue_for_retry")


def _panel_final(review):
    """True when a panel result is terminal (a verdict, a skip or no panel at all)."""
    return not (isinstance(review, dict) and review.get("status") in _TRANSIENT_PANEL_STATUSES)


def record_pr_review(repo, number, title, url, findings, head_sha, summary="", review=None, review2=None,
                     base_ref="", head_ref="", config=None, strict=False, *, review_identity=None,
                     reuse_dissent_stats=False, test_regression_findings=None):
    """Persist a PR pre-review result so the UI can list/filter 'PRs Reviewed'.
    Trims eligible terminal records toward _PR_REVIEWS_MAX; protected records may exceed it.
    findings = list of {level,...} dicts.

    ``review`` is the skeptical panel's ``{confidence, verdict, critique}`` (or a
    ``{status, reason}`` when the panel was unavailable). It used to be rendered
    into the GitHub PR comment and then thrown away, so the advisory verdict was
    visible on github.com but nowhere in AppBuilder's own UI. Stored flat as
    panel_verdict / panel_confidence / panel_status so the PR list can show it
    without re-reading the comment.

    ``config`` supplies the pr_remediate_min_gain progress margin (default when
    None); see review_progress.

    ``strict`` (default False, the legacy best-effort contract): when True, a failed
    save restores the previous records in memory and raises ReviewPersistenceError,
    so no unsaved verdict can be published or acted on.

    ``review_identity`` (keyword-only, default None): the pr_panel_receipts identity
    of the inputs this review ran on (head, title, body, base sha/ref). Persisted on
    the record. When given, a per-panel retry count only carries over if the stored
    identity matches, so a changed input starts a fresh retry budget. None (legacy
    callers) keeps the head-only carry.

    ``reuse_dissent_stats`` (keyword-only, default False): set only by a cached re-scan,
    whose ``review`` dicts carry no per-reviewer list. The stored per-panel dissent/rated/
    unrated/min-confidence values are then kept, provided the stored head and non-empty
    review identity match; otherwise they are computed from ``review``/``review2``.

    ``test_regression_findings`` (keyword-only, default None): the findings the opt-in
    test-regression check actually returned for THIS head and review identity (this record's),
    stored so a cached re-scan can re-attach them. None means no result is held (check
    disabled or not run); it is still stored as null, so a newly saved record is told apart
    from a legacy one that has no key. An empty list is a held result with no findings. [] is not proof the suite ran: the check also returns [] when inconclusive."""
    require_pr_state_owner()
    # The shared progress rule; imported here so this function stays loadable on its own.
    import review_progress
    # state is the module-level dict; we mutate it in place.
    global state
    # Count findings per severity level for the UI badges.
    levels = {"error": 0, "warning": 0, "advisory": 0}
    # Tier-1 findings whose fix lives in ANOTHER repo (cross-repo twins). Counted
    # separately so should_remediate can tell "blocked by work this PR can do"
    # from "blocked by work no edit to this PR could ever do". Recomputed from
    # `findings` on every scan exactly like the level counts, so -- unlike the
    # per-PR attempt counters below -- it must NOT be carried over from `prev`.
    tier1_external = 0
    # Short, trimmed copies of each finding for display.
    items = []
    # Walk every finding, tolerating None entries.
    for f in (findings or []):
        f = f or {}
        lvl = f.get("level")
        # Bump the matching severity counter.
        if lvl in levels:
            levels[lvl] += 1
        # Blocking findings that must be fixed in another repo are counted separately.
        if lvl in ("error", "warning") and f.get("external"):
            tier1_external += 1
        # Keep a trimmed display copy (title 140 chars, detail 300 chars).
        items.append({"level": lvl or "advisory",
                      "title": (f.get("title") or "")[:140],
                      "detail": (f.get("detail") or "")[:300]})

    # Panel result → flat fields for the UI. Confidence is clamped to 0.0-1.0 here
    # too: review_fix already normalizes each vote, but this value is persisted and
    # then rendered, and a 0-100 answer leaking through would show as "9500%".
    _r = review or {}
    panel_status = _r.get("status") or ""          # set only when the panel could not run
    panel_verdict = "" if panel_status else str(_r.get("verdict") or "")
    # The panel's REASONING, not just its verdict. The GitHub comment renders this
    # (pr_review._render_panel appends `critique`), but it was never stored -- so
    # the UI could say "ADVISORY APPROVE · 95%" and nothing about WHY, forcing a
    # click through to GitHub for the substance of a review the bot had already
    # done. Bounded because it is persisted to pr_reviews.json and rendered in a
    # table row.
    panel_critique = ("" if panel_status else str(_r.get("critique") or "").strip())[:4000]
    # Parse and normalise the first panel's confidence; bad values become None.
    panel_confidence = None
    if not panel_status and _r.get("confidence") is not None:
        try:
            _c = float(_r["confidence"])
            panel_confidence = max(0.0, min(1.0, _c / 100.0 if _c > 1.0 else _c))
        except (TypeError, ValueError):
            panel_confidence = None

    # Second panel (pr_review._state_logic_review) — same flattening, own flat
    # fields. Previously computed every scan and rendered into the GitHub
    # comment but never persisted here, so its verdict was invisible in
    # AppBuilder's own UI even for ordinary human PRs. Added when feature
    # auto-drive's auto-merge gate needed to require BOTH panels to clear
    # (see pr_review._automerge_decision) — fixes that pre-existing gap for
    # every PR, not just feature-built ones.
    _r2 = review2 or {}
    panel2_status = _r2.get("status") or ""
    panel2_verdict = "" if panel2_status else str(_r2.get("verdict") or "")
    panel2_critique = ("" if panel2_status else str(_r2.get("critique") or "").strip())[:4000]
    # Parse and normalise the second panel's confidence the same way.
    panel2_confidence = None
    if not panel2_status and _r2.get("confidence") is not None:
        try:
            _c2 = float(_r2["confidence"])
            panel2_confidence = max(0.0, min(1.0, _c2 / 100.0 if _c2 > 1.0 else _c2))
        except (TypeError, ValueError):
            panel2_confidence = None

    # Per-reviewer dissent inside each panel — see _panel_dissent_stats. An
    # aggregate "Approve" can still hide a reviewer who objected.
    panel_dissents, panel_rated, panel_min_conf, panel_unrated = _panel_dissent_stats(_r)
    panel2_dissents, panel2_rated, panel2_min_conf, panel2_unrated = _panel_dissent_stats(_r2)

    # Average the confidences of whichever panels produced one.
    # Composite consensus & average confidence computation
    valid_confs = [c for c in (panel_confidence, panel2_confidence) if c is not None]
    panel_avg_confidence = (sum(valid_confs) / len(valid_confs)) if valid_confs else None

    # A panel "counts" only if it produced a verdict and was not marked unavailable.
    p1_active = bool(panel_verdict and not panel_status)
    p2_active = bool(panel2_verdict and not panel2_status)
    # Pass score for the remediation soft stop (pr_remediate.remediation_stalled):
    # [panels that approved, lowest panel confidence], for a pass where no panel
    # failed (a skipped panel 2 is waiting, not failed). None = not scorable,
    # including a verdict with no confidence: unknown is not 0%.
    pass_score = None
    if (p1_active or p2_active) and not panel_status and panel2_status in (None, "", "skipped"):
        _active = [(v, c) for ok, v, c in ((p1_active, panel_verdict, panel_confidence),
                                           (p2_active, panel2_verdict, panel2_confidence)) if ok]
        if all(c is not None for _, c in _active):
            pass_score = [sum(1 for v, _ in _active if v.strip().lower() == "approve"),
                          round(min(c for _, c in _active), 4)]
    # Both panels voted: Approve if both approve, Split if only one does, else Deny.
    if p1_active and p2_active:
        v1_app = panel_verdict.strip().lower() == "approve"
        v2_app = panel2_verdict.strip().lower() == "approve"
        if v1_app and v2_app:
            composite_verdict = "Approve"
        elif v1_app or v2_app:
            composite_verdict = "Split"
        else:
            composite_verdict = "Deny"
    # Only one panel voted: its verdict is the composite verdict.
    elif p1_active:
        composite_verdict = panel_verdict
    elif p2_active:
        composite_verdict = panel2_verdict
    # Neither panel produced a verdict.
    else:
        composite_verdict = ""

    # Records are keyed "owner/repo#number".
    key = "%s#%s" % (repo, number)
    # Update under the lock; any failure is logged instead of raised (strict: raised).
    before = None
    try:
        with _task_state_lock:
            # Snapshot the mapping first, so a strict save failure can restore memory exactly.
            before = dict(state["pr_reviews"])
            # The previous record (if any) supplies fields that must survive a re-scan.
            prev = state["pr_reviews"].get(key) or {}
            # A cached re-scan rebuilds `review` without its per-reviewer list, so the stats
            # computed above are zeros. Keep the stored ones, but only for the very review they
            # describe (same head AND same non-empty identity); anything else computes its own.
            if (reuse_dissent_stats and review_identity and prev.get("head") == head_sha
                    and prev.get("review_identity") == review_identity):
                panel_dissents = prev.get("panel_dissents", panel_dissents)
                panel_rated = prev.get("panel_rated", panel_rated)
                panel_unrated = prev.get("panel_unrated", panel_unrated)
                panel_min_conf = prev.get("panel_min_reviewer_confidence", panel_min_conf)
                panel2_dissents = prev.get("panel2_dissents", panel2_dissents)
                panel2_rated = prev.get("panel2_rated", panel2_rated)
                panel2_unrated = prev.get("panel2_unrated", panel2_unrated)
                panel2_min_conf = prev.get("panel2_min_reviewer_confidence", panel2_min_conf)
            # Per-panel "panel unavailable" retries at this head; any pass where
            # neither panel queued resets both. An identity-aware caller also resets
            # them when the stored review identity differs (title/body/base changed,
            # or a legacy record with no identity), so each new input gets its own budget.
            retry_counts = [0, 0]
            if panel_status == "queue_for_retry" or panel2_status == "queue_for_retry":
                same_input = (review_identity is None
                              or prev.get("review_identity") == review_identity)
                if prev.get("head") == head_sha and same_input:
                    retry_counts = [int(c or 0) for c in (prev.get("queue_retry_counts") or [0, 0])]
                retry_counts = [retry_counts[0] + (panel_status == "queue_for_retry"),
                                retry_counts[1] + (panel2_status == "queue_for_retry")]
            # Score each head once by the shared progress rule: progress makes this
            # head the best and resets the stall count; anything else is a stall.
            # Panel 2 waiting (skipped) is not a finished review, so a head first
            # scored that way is scored once more when panel 2 runs at it, from the
            # state before that partial score.
            best = prev.get("remediation_best")
            stalls = int(prev.get("remediation_stalls") or 0)
            scored_head = prev.get("remediation_scored_head")
            score_base = prev.get("remediation_score_base")
            score_partial = bool(prev.get("remediation_score_partial"))
            partial = panel2_status == "skipped"
            rescore = (scored_head == head_sha and score_partial and not partial
                       and isinstance(score_base, list) and len(score_base) == 2)
            if pass_score is not None and (scored_head != head_sha or rescore):
                if rescore:
                    best, stalls = score_base[0], int(score_base[1] or 0)
                score_base = [best, stalls]
                if review_progress.made_progress(pass_score, best, review_progress.min_gain(config)):
                    best, stalls = pass_score, 0
                else:
                    stalls += 1
                scored_head, score_partial = head_sha, partial
            # Keep each scored head's critiques for a consolidated rework, which
            # needs every round, not just the last; a re-scan updates its entry,
            # except that a partial pass never replaces a finished one.
            history = prev.get("review_history") or []
            if pass_score is not None and not (scored_head == head_sha and partial and not score_partial):
                cap = review_progress.CRITIQUE_CAP
                history = review_progress.upsert(history, "head", {
                    "head": (head_sha or "")[:12], "score": pass_score,
                    "panel_critique": panel_critique[:cap], "panel2_critique": panel2_critique[:cap],
                    "at": datetime.now().isoformat(timespec="seconds")}, review_progress.HISTORY_KEEP)
            # When a consolidated rework at this head was first deferred for want
            # of a model (pr_remediate._rework_wait_over). Kept across a re-review,
            # which would otherwise restart the wait so it never ends; dropped at
            # a new head, which starts it afresh.
            rework_deferred = prev.get("remediation_rework_deferred")
            if not (isinstance(rework_deferred, dict) and rework_deferred.get("head") == head_sha):
                rework_deferred = None
            # Rebuild the record from this scan plus the carried-over sticky fields.
            new_rec = {
                "repo": repo,
                "number": number,
                "title": (title or "")[:120],
                "url": url,
                "head": head_sha,
                # pr_panel_receipts identity of the inputs reviewed (see the
                # docstring); "" for legacy callers and records written before it existed.
                "review_identity": review_identity or "",
                # Which branch this PR would land on (and from where). In a
                # dev -> qa -> main chain the target is the most important fact
                # about a PR, and the list previously showed only "repo #N" —
                # indistinguishable between a routine dev PR and one aimed at
                # main. Falls back to "" for records written before this field
                # existed, which the template treats as "unknown" rather than
                # rendering an empty badge.
                "base_ref": str(base_ref or "")[:120] or prev.get("base_ref", ""),
                "head_ref": str(head_ref or "")[:120] or prev.get("head_ref", ""),
                "summary": (summary or "")[:600],
                "findings": len(findings or []),
                "errors": levels["error"],
                "warnings": levels["warning"],
                "advisories": levels["advisory"],
                "tier1_external": tier1_external,
                "items": items[:20],
                # Advisory skeptical-panel result (see the docstring). Rebuilt on
                # every re-scan alongside findings, so it always describes the head
                # this record was reviewed at.
                "panel_verdict": panel_verdict,
                "panel_confidence": panel_confidence,
                "panel_status": panel_status,
                "panel_critique": panel_critique,
                # True only when the panels' results came from a local review
                # attestation (pr_review._local_review), so a cached re-scan
                # re-checks that attestation before reusing them.
                "panel_attested": _r.get("attested") is True and not panel_status,
                "panel2_verdict": panel2_verdict,
                "panel2_confidence": panel2_confidence,
                "panel2_status": panel2_status,
                "panel2_critique": panel2_critique,
                "panel_dissents": panel_dissents,
                "panel_rated": panel_rated,
                "panel_unrated": panel_unrated,
                "panel_min_reviewer_confidence": panel_min_conf,
                "panel2_dissents": panel2_dissents,
                "panel2_rated": panel2_rated,
                "panel2_unrated": panel2_unrated,
                "panel2_min_reviewer_confidence": panel2_min_conf,
                "panel_avg_confidence": panel_avg_confidence,
                # Always present on a newly saved record: a list (even []) is a result obtained for
                # this head and identity, None means the check did not run. A record with NO such
                # key predates this field (see pr_review._review_one's legacy hold).
                "test_regression_findings": (
                    [{"level": f.get("level"), "title": str(f.get("title") or "")[:300],
                      "detail": str(f.get("detail") or "")[:4000]}
                     for f in test_regression_findings[:20] if isinstance(f, dict)]
                    if isinstance(test_regression_findings, list) else None),
                "composite_verdict": composite_verdict,
                # Cap on automatic "panel unavailable" retries (pr_review_retry.
                # is_queued_for_retry_stale reads this). Increments only while the
                # panel keeps returning queue_for_retry AT THE SAME head; resets to
                # 0 the moment a real verdict is reached or the head moves, so a
                # fresh commit or a human Reprocess always gets its own full budget.
                # Counted per panel (queue_retry_counts), and the cap reads the larger
                # count among the panels queued now (a panel that has since given a
                # verdict no longer spends the retry):
                # panel 2 may first run (and queue) only after panel 1's retry
                # Approves, and that is its first retry, not panel 1's second. The
                # counts survive the panels taking turns to queue at one head, so
                # alternating outages still reach the cap.
                "queue_retry_counts": retry_counts,
                "queue_retry_count": max([n for n, queued in zip(retry_counts, (
                    panel_status == "queue_for_retry", panel2_status == "queue_for_retry")) if queued] or [0]),
                # Preserve a human's Approve across re-scans; reset if the head moved.
                "approved": bool(prev.get("approved")) and prev.get("head") == head_sha,
                # Merged is terminal — keep it so the PR stays listed with its badge.
                "merged": bool(prev.get("merged")),
                # Auto-merged (feature auto-drive only — see pr_review._automerge_decision)
                # follows the MERGED sticky-preservation pattern, not the approved one:
                # once true, it must survive every later re-scan (a later scan recomputing
                # panel_confidence must never make the badge disappear from an already-
                # auto-merged PR — that's the exact bug class this comment exists to avoid).
                "auto_merged": bool(prev.get("auto_merged")),
                "auto_merge_score": prev.get("auto_merge_score"),
                "auto_merge_reason": prev.get("auto_merge_reason"),
                # Why auto-merge was REFUSED (last decision) — survives re-scans so the
                # poll-to-poll "did the reason change?" check has something to compare to.
                # Reset when the head moved: the pre-review comment is re-rendered then
                # (dropping the note), so the next decision must write it again.
                "auto_merge_blocked_reason": (
                    prev.get("auto_merge_blocked_reason") if prev.get("head") == head_sha else None),
                # Remediation bookkeeping. pr_remediate writes these through
                # update_pr_review, but this function REBUILDS the record on every
                # scan -- so leaving them out silently reset the attempt counter,
                # the terminal "exhausted_human_review" state and the failed-model
                # exclusion list once per poll. remediation_pending then never saw
                # the ceiling bind, held the auto-merge forever, and re-remediated
                # the same PR with the same model on every cycle.
                #
                # Deliberately preserved ACROSS a head change, unlike `approved`
                # above: a remediation attempt PUSHES A COMMIT, so the head always
                # moves between attempts. Resetting on head movement would make the
                # budget un-spendable and reinstate the loop. The budget is per-PR,
                # which is what makes remediation_pending's "can never deadlock a
                # PR" guarantee true. Head-scoped guardrail blocks (`auto_remediate_blocked`)
                # carry their latching SHA in `auto_remediate_blocked_head`, which
                # `pr_remediate.maybe_auto_remediate` compares against the new head to
                # re-evaluate guardrails when a commit changes.
                "remediation_attempts": int(prev.get("remediation_attempts") or 0),
                # Free/local remediation rounds are tracked separately so they never
                # consume or reset the 3-turn paid cloud cap (remediation_attempts).
                "local_remediation_attempts": int(prev.get("local_remediation_attempts") or 0),
                # Carried for the same reason and with the same urgency: this
                # function REBUILDS the record on every scan, so a premium
                # attempt counter left out here would reset on every poll and
                # the one-attempt cap on the most expensive models on the
                # roster would silently become unbounded.
                "premium_attempts": int(prev.get("premium_attempts") or 0),
                # Clear a capacity wait only when its explicit origin and the
                # new head differ; a rebuilt record's head is not proof of origin.
                "auto_remediate_status": (
                    None if (prev.get("auto_remediate_status") == "awaiting_local"
                             and prev.get("auto_remediate_local_head")
                             and head_sha
                             and prev.get("auto_remediate_local_head") != head_sha)
                    else prev.get("auto_remediate_status")),
                "auto_remediate_local_head": prev.get("auto_remediate_local_head"),
                "local_hold": prev.get("local_hold"),
                "local_in_flight": prev.get("local_in_flight"),
                "auto_remediate_failure": prev.get("auto_remediate_failure"),
                "auto_remediate_blocked": prev.get("auto_remediate_blocked"),
                "auto_remediate_blocked_head": prev.get("auto_remediate_blocked_head"),
                "auto_remediate_reason": prev.get("auto_remediate_reason"),
                "last_remediation_complexity": prev.get("last_remediation_complexity"),
                "last_remediation_model": prev.get("last_remediation_model"),
                "excluded_models": list(prev.get("excluded_models") or []),
                # Barren-reply allowance (pr_remediate.auto_remediate_pr). Same
                # rebuild hazard as the counters above -- and the same one that
                # already cost us the desc_fixes livelock -- so it must be carried
                # forward explicitly or the allowance resets every poll and the
                # ceiling never binds.
                #
                # Head-SCOPED, unlike remediation_attempts: a barren reply is the
                # model failing to SPEAK, so it pushes no commit and the head does
                # not move between barren attempts. The allowance therefore binds
                # within a head, while genuinely new code earns a fresh one.
                # Soft stop (pr_remediate.remediation_stalled). Carried across heads
                # like remediation_attempts, since each remediation moves the head.
                "remediation_best": best,
                "remediation_stalls": stalls,
                "remediation_scored_head": scored_head,
                # The best/stalls before scored_head was scored, and whether panel 2
                # was still waiting then, for the one re-score above.
                "remediation_score_base": score_base,
                "remediation_score_partial": score_partial,
                "remediation_barren": (
                    int(prev.get("remediation_barren") or 0)
                    if prev.get("head") == head_sha else 0),
                # Consolidated reworks run and the head the latest one ran at, so a
                # restart or re-scan never repeats one (pr_remediate.rework_available).
                "remediation_reworks": int(prev.get("remediation_reworks") or 0),
                "remediation_rework_head": prev.get("remediation_rework_head"),
                # Consecutive failed fix rounds (pr_remediate loop guard). Carried
                # across same-head rescans or the limit never binds; reset when the
                # head moves, since a failed fix pushes nothing, so a new head is
                # new code (a CLI session's fix) that earns a fresh allowance.
                # This is for a PR NOT yet parked: "exhausted_human_review" stays
                # latched like the attempt limit (a CLI session owns a parked PR
                # and clears or merges it), so a new head never re-arms AB on it.
                "remediation_fail_streak": (
                    int(prev.get("remediation_fail_streak") or 0)
                    if prev.get("head") == head_sha else 0),
                "remediation_rework_deferred": rework_deferred,
                # The last notice pr_remediate posted, stamped "marker@head" by
                # _post_once. Dropping it let a rework given back (it did no
                # work, so nothing latched) be announced again on the same head
                # after every re-scan. Safe across heads: the head is in the stamp.
                "auto_remediate_notice": prev.get("auto_remediate_notice"),
                "review_history": history,
                # Description-rewrite budget (pr_review.fix_pr_description), keyed
                # by head SHA. Same rebuild hazard as the remediation bookkeeping
                # above: dropping it reset the count to 0 on every re-review, so
                # _MAX_DESC_FIXES never bound and AppBuilder rewrote the same PR
                # body on every poll forever. Keyed by SHA rather than reset on
                # head movement, so a genuinely new commit still gets a fresh
                # budget while retries at one head stay capped. Pruned to the
                # current head so the persisted map cannot grow one entry per
                # commit for the life of a long-running PR; a description fix
                # never pushes a commit, so any head movement here is real new
                # code and the older counts are dead weight.
                "desc_fixes": {head_sha: int((prev.get("desc_fixes") or {}).get(head_sha) or 0)}
                              if (prev.get("desc_fixes") or {}).get(head_sha) else {},
                # Denied does NOT persist here: record_pr_review only runs for OPEN
                # PRs, and Deny CLOSES the PR — so a still-denied PR is never re-scanned
                # (its badge persists via the stored record). Reaching this line means
                # the PR is OPEN again (reopened), which CLEARS the deny so it's
                # reviewable/approvable again — "reopen clears the deny".
                "denied": False,
                "reviewed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            # Panel checkpoints (pr_panel_receipts) survive while either panel is unfinished; once
            # both panels are terminal, the durable record holds the outcome and they are dropped.
            receipts = prev.get("panel_receipts") or {}
            if receipts and not (_panel_final(review) and _panel_final(review2)):
                new_rec["panel_receipts"] = receipts
            override = prev.get("human_override")
            if override:
                if override.get("fingerprint") == _override_snapshot(new_rec)[1]:
                    new_rec["human_override"] = override
                else:
                    new_rec["approved"] = False
            _stamp_pr_state(new_rec, prev)
            try:
                state["pr_reviews"][key] = new_rec
                # Never evict unresolved dispatches: their markers prevent replay, and
                # their statuses carry the retry or the unknown-outcome state.
                extra = len(state["pr_reviews"]) - _PR_REVIEWS_MAX
                if extra > 0:
                    removable = [k for k, rec in state["pr_reviews"].items()
                                 if not _eviction_protected(rec)]
                    for k in removable[:extra]:
                        state["pr_reviews"].pop(k, None)
                    # Fail safe: if protected records alone exceed the cap, keep them
                    # all rather than drop unresolved state. The list stays over cap.
                    if len(state["pr_reviews"]) > _PR_REVIEWS_MAX:
                        logger.warning(f"pr_reviews holds {len(state['pr_reviews'])} protected "
                                       f"records, above the cap of {_PR_REVIEWS_MAX}; protected records retained")
                if strict:
                    save_pr_reviews(state["pr_reviews"], durable=True)
                else:
                    save_pr_reviews(state["pr_reviews"])
            except Exception:
                # Strict: roll back INSIDE this same critical section, so no unsaved approval is
                # ever visible to another thread and no other PR's durable write is erased.
                if strict:
                    state["pr_reviews"].clear()
                    state["pr_reviews"].update(before)
                raise
    # Persisting a review is best-effort for legacy callers; log and carry on.
    except Exception as e:
        if not strict:
            logger.error(f"record_pr_review failed for {repo}#{number}: {e}")
            return
        raise ReviewPersistenceError("Could not save PR review for %s#%s" % (repo, number)) from e


def _stamp_pr_state(rec, prev):
    """Keep rec["state_since"]: when the PR entered its current dashboard state."""
    try:
        import mission_control
        mission_control.stamp_state_since(rec, prev)
    except Exception as e:  # noqa: BLE001 - the timestamp is display-only
        logger.debug(f"state_since stamp failed: {e}")


_UNSPECIFIED_HEAD = object()


def submission_pr_snapshot(repo, number):
    """Return only the last observed merge outcome and hold reason for a submission."""
    with _task_state_lock:
        reviews = state.get("pr_reviews") or {}
        key = ("%s#%s" % (repo, number)).lower()
        rec = next((value for name, value in reviews.items() if name.lower() == key), None)
        if not rec:
            return {"merge_status": "unknown"}
        if rec.get("merged") or rec.get("auto_merged"):
            return {"merge_status": "merged"}
        if rec.get("denied"):
            return {"merge_status": "denied"}
        if rec.get("closed"):
            return {"merge_status": "closed"}
        reason = rec.get("auto_merge_blocked_reason")
        if isinstance(reason, str) and reason:
            return {"merge_status": "held", "merge_message": reason[:1000]}
        return {"merge_status": "reviewing"}


class ReviewPersistenceError(RuntimeError):
    """A reviewed-head approval could not be persisted."""


def require_pr_state_owner():
    """Refuse actions against a PR snapshot this process does not own."""
    import pr_state_owner
    try:
        pr_state_owner.require_owner()
    except pr_state_owner.ReviewStateUnavailable as exc:
        raise ReviewPersistenceError(str(exc)) from exc


def pr_approval_snapshot(repo, number):
    """Read the reviewed head and approval together under the review lock."""
    require_pr_state_owner()
    with _task_state_lock:
        rec = (state.get("pr_reviews") or {}).get("%s#%s" % (repo, number)) or {}
        override = rec.get("human_override") or {}
        return {"head": rec.get("head"), "approved": bool(rec.get("approved")),
                "override_present": bool(override),
                "override_identity": (override.get("review") or {}).get("review_identity"),
                "override_fingerprint": override.get("fingerprint")}


def _override_snapshot(rec):
    """Capture the review a human is asked to override."""
    keys = ("head", "review_identity", "items", "findings",
            "panel_verdict", "panel_confidence", "panel_status", "panel_critique",
            "panel2_verdict", "panel2_confidence", "panel2_status", "panel2_critique")
    snapshot = {key: copy.deepcopy(rec.get(key)) for key in keys}
    receipts = rec.get("panel_receipts") or {}
    snapshot["staged_panels"] = {
        panel: {key: result.get(key) for key in ("verdict", "confidence", "critique", "status")}
        for panel, entry in receipts.items()
        if isinstance(entry, dict) and isinstance((result := entry.get("result")), dict)
    }
    receipt_json = json.dumps(receipts, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    snapshot["staged_fingerprint"] = hashlib.sha256(receipt_json.encode()).hexdigest()
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return snapshot, hashlib.sha256(encoded.encode()).hexdigest()


def pr_override_snapshot(repo, number):
    """Return a review and its fingerprint under the state lock."""
    require_pr_state_owner()
    with _task_state_lock:
        rec = (state.get("pr_reviews") or {}).get("%s#%s" % (repo, number))
        if (not rec or not rec.get("head") or rec.get("approved") or rec.get("merged")
                or rec.get("closed") or rec.get("denied")):
            return None
        snapshot, fingerprint = _override_snapshot(rec)
        return {"review": snapshot, "fingerprint": fingerprint}


def approve_pr_override(repo, number, *, head, fingerprint, actor, reason):
    """Persist a human override only for the unchanged review and head."""
    require_pr_state_owner()
    with _task_state_lock:
        # Compare the complete reviewed snapshot while the record is locked.
        rec = (state.get("pr_reviews") or {}).get("%s#%s" % (repo, number))
        if (not rec or not head or rec.get("head") != head or rec.get("approved") or rec.get("merged")
                or rec.get("closed") or rec.get("denied")
                or _override_snapshot(rec)[1] != fingerprint):
            return False
        before = copy.deepcopy(rec)
        # Store the decision and review together, rolling back a failed grant.
        rec["approved"] = True
        review, _ = _override_snapshot(rec)
        rec["human_override"] = {
            "head": head, "fingerprint": fingerprint, "actor": actor,
            "reason": reason, "review": review, "at": datetime.utcnow().isoformat() + "Z",
        }
        _stamp_pr_state(rec, before)
        try:
            save_pr_reviews(state["pr_reviews"])
        except Exception as exc:
            rec.clear()
            rec.update(before)
            raise ReviewPersistenceError("Could not save human override") from exc
        return True


def mark_pr_approved(repo, number, approved=True, *, expected_head=_UNSPECIFIED_HEAD,
                     expected_override=_UNSPECIFIED_HEAD):
    """Compare-and-set approval for a reviewed head; unconditional revoke remains supported."""
    require_pr_state_owner()
    try:
        with _task_state_lock:
            rec = (state.get("pr_reviews") or {}).get("%s#%s" % (repo, number))
            if not rec:
                return False
            # Approval must identify an actual reviewed commit. Conditional revokes
            # also compare None, so an old missing-head snapshot cannot clear a new review.
            if approved and (expected_head is _UNSPECIFIED_HEAD or not expected_head):
                return False
            if expected_head is not _UNSPECIFIED_HEAD and rec.get("head") != expected_head:
                return False
            if approved and rec.get("human_override"):
                return False
            if (expected_override is not _UNSPECIFIED_HEAD
                    and (rec.get("human_override") or {}).get("fingerprint") != expected_override):
                return False
            before = dict(rec)
            try:
                rec["approved"] = bool(approved)
                rec.pop("human_override", None)
                _stamp_pr_state(rec, before)
                try:
                    save_pr_reviews(state["pr_reviews"])
                except Exception as e:
                    if approved:
                        raise ReviewPersistenceError("Could not save PR approval") from e
                    raise
            except Exception:
                # A failed grant cannot authorize a merge. A failed revoke must
                # remain revoked in memory even though its on-disk copy is stale.
                if approved:
                    rec.clear()
                    rec.update(before)
                raise
            return True
    except ReviewPersistenceError as e:
        logger.error(f"mark_pr_approved failed for {repo}#{number}: {e}")
        raise
    except Exception as e:
        logger.error(f"mark_pr_approved failed for {repo}#{number}: {e}")
        return False


def _record_merge_milestone(key, fields):
    """Add ``key`` to the lifetime merge ledger when ``fields`` turns a merge
    flag on. Called from update_pr_review, which is the only place either flag
    is ever set (pr_actions.merge_pr, pr_review's auto-merge and its
    already-merged-on-GitHub reconciler all route through it).

    The displayed totals used to be tallied by scanning state["pr_reviews"],
    which is capped at _PR_REVIEWS_MAX and trimmed oldest-first — so once the
    buffer saturated, every newly reviewed PR evicted an older record and the
    "PRs Merged" number DROPPED if that record happened to be a merged one.
    The ledger is never trimmed, so the count is monotonic.
    """
    # Only merge flags matter here; other field updates are ignored.
    if not any(fields.get(f) for f in ("merged", "auto_merged")):
        return
    # The ledger maps "merged"/"auto_merged" to sets of PR keys.
    ledger = state.setdefault("pr_merge_ledger", {})
    dirty = False
    # Add the PR key to each merge flag that was turned on.
    for flag in ("merged", "auto_merged"):
        if not fields.get(flag):
            continue
        bucket = ledger.setdefault(flag, set())
        if key not in bucket:
            bucket.add(key)
            dirty = True
    # Only write to disk and refresh the badge totals if something new was added.
    if dirty:
        save_pr_merge_ledger(ledger)
        state["pr_merge_totals"] = pr_merge_totals()


def update_pr_review(repo, number, **fields):
    """Merge fields (e.g. merged=True, denied=True) into a reviewed-PR record,
    KEEPING it in the list (so merged/denied PRs stay visible with a badge instead
    of vanishing). Returns True if the record existed."""
    require_pr_state_owner()
    # state is the module-level dict; we mutate it in place.
    global state
    # Records are keyed "owner/repo#number".
    key = "%s#%s" % (repo, number)
    # Update under the lock; failures are logged and reported as False.
    try:
        with _task_state_lock:
            rec = state["pr_reviews"].get(key)
            if not rec:
                # Even if the review record was evicted or absent, a merge milestone
                # is lifetime and must still be tallied in the ledger.
                _record_merge_milestone(key, fields)
                return False
            # Apply the new fields and save the review list. The first merge, deny or
            # close also stamps outcome_at (reviewed_at is when it was last reviewed).
            if not rec.get("outcome_at") and any(fields.get(k) for k in ("merged", "auto_merged", "denied", "closed")):
                fields = {**fields, "outcome_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
            before = dict(rec)
            rec.update(fields)
            _stamp_pr_state(rec, before)
            try:
                save_pr_reviews(state["pr_reviews"])
            finally:
                # Preserve the lifetime milestone even if the review-file
                # write failed; the earlier best-effort writer did so too.
                _record_merge_milestone(key, fields)
            return True
    # Persistence problems are logged and reported as "not updated".
    except Exception as e:
        logger.error(f"update_pr_review failed for {repo}#{number}: {e}")
        return False


def pr_merge_totals():
    """Lifetime ``{"merged": int, "auto_merged": int}`` for the UI badges.

    A PR that auto-merged carries both flags, and the template renders it in
    the auto_merged bucket only, so "merged" here excludes those to keep the
    two badges disjoint and their sum equal to the number of PRs merged.
    """
    # Read the ledger sets; PRs in the auto-merged set are excluded from the plain merged count.
    ledger = state.get("pr_merge_ledger") or {}
    auto = ledger.get("auto_merged") or set()
    merged = (ledger.get("merged") or set()) - auto
    # Return the two badge counts.
    return {"merged": len(merged), "auto_merged": len(auto)}


def _seed_merge_ledger(ledger, pr_reviews):
    """Back-fill the ledger from whatever merged records are still in the ring
    buffer, so upgrading does not reset the badges to zero.

    Only the surviving (at most _PR_REVIEWS_MAX) records are visible here, so
    merges that already aged out before this shipped are gone for good — the
    ledger starts from what can still be observed and is exact from then on.
    Runs on every boot, not just the first: it is a union into a set, so
    re-seeding is harmless, and it re-captures anything written while an older
    build without the ledger was running.
    """
    # Work on a copy so the caller's ledger is not modified.
    ledger = dict(ledger or {})
    # Add every merged / auto-merged record still in the review buffer to the ledger.
    try:
        for key, rec in (pr_reviews or {}).items():
            if not isinstance(rec, dict):
                continue
            for flag in ("merged", "auto_merged"):
                if rec.get(flag):
                    ledger.setdefault(flag, set()).add(key)
    # A malformed reviews file must not stop startup; log and return what we have.
    except Exception as e:  # noqa: BLE001
        logger.error(f"_seed_merge_ledger failed: {e}")
    return ledger


# Settings and the processed-issue store as they were at startup; used to seed state.
config_on_start = load_config()
# Stop/Resume state as saved on disk. Read strictly here, before main.py starts the workers.
paused_on_start = read_autonomous_paused_at_startup()
processed_init = load_processed()

# Statuses that count as "resolved". "resolved" = a human clicked Resolved
# (human-confirmed sign-off); the others are fix-verified/awaiting states.
_RESOLVED_STATUSES = ("fixed", "verified", "awaiting_prod_verification", "resolved")


# Statuses that need no further action; only these age out of the Activity Feed.
_FEED_AGED_STATUSES = ("closed", "resolved", "fixed", "verified")
FEED_WINDOW_DAYS = 7


def activity_feed_items(processed, now=None, days=FEED_WINDOW_DAYS):
    """Issues the dashboard Activity Feed lists. Finished issues show for `days`
    days; anything still needing action (pending verification, failed,
    non-actionable, feature_*) always shows."""
    now = now or datetime.now()
    items = {}
    for issue_id, info in (processed or {}).items():
        if info.get("status") not in _FEED_AGED_STATUSES:
            items[issue_id] = info
            continue
        try:
            age_days = (now - datetime.fromisoformat(info.get("timestamp", "{}"))).days
        except (TypeError, ValueError):
            items[issue_id] = info
            continue
        if age_days < days:
            items[issue_id] = info
    return items


# All activity filter chip -> statuses it matches (filterActivity in index.html).
# Keep the two in step: each chip's count is exactly the rows its click shows.
FEED_BUCKETS = {
    "resolved": _RESOLVED_STATUSES,
    "fixed": ("fixed",),
    "failed": ("failed",),
    "closed": ("closed",),
    "pending_verification": ("pending_verification",),
    "non-actionable": ("non-actionable",),
    "feature_flagged": ("feature_flagged", "feature_classify_retry"),
    "feature_needs_info": ("feature_needs_info",),
    "feature_built": ("feature_built",),
}


def feed_counts(rows):
    """All activity filter chip counts over `rows`, the very issues the page
    renders (the dashboard passes its activity_feed_items() result), so each
    count is exactly what its filter shows: no second 7-day window or clock.
    "all" is the Active chip: every row except closed and resolved ones."""
    vals = list((rows or {}).values())
    counts = {bucket: sum(1 for i in vals if i.get("status") in statuses)
              for bucket, statuses in FEED_BUCKETS.items()}
    counts["all"] = sum(1 for i in vals if i.get("status") not in ("closed", "resolved"))
    return counts


# Counters are DERIVED from the processed store (the single source of truth) so a
# reopen → re-close cycle can never double-count (the old running-increment model
# drifted: an issue closed, reopened, then re-closed was tallied twice). Reopened
# issues fold back into the base buckets — recurrence is now tracked through the
# pending-verification workflow, not separate ReOpened counters.
success_count = sum(1 for i in processed_init.values() if i.get("status") in _RESOLVED_STATUSES)
failure_count = sum(1 for i in processed_init.values() if i.get("status") == "failed")
# Issues closed on GitHub and recorded locally as `closed` (terminal resolved state).
closed_count = sum(1 for i in processed_init.values() if i.get("status") == "closed")
# Auto-committed + GitHub-closed, but awaiting a HUMAN to verify the issue is gone
# (then they click Resolved → resolved, or Re-open → reprocess).
pending_verification_count = sum(1 for i in processed_init.values() if i.get("status") == "pending_verification")
# Issues the triage step judged not actionable (not a real bug / can't fix from logs).
non_actionable_count = sum(1 for i in processed_init.values() if i.get("status") == "non-actionable")
# Feature auto-drive (feature_drive.py) — three statuses, none of them "resolved":
# a flagged request needs a human decision; a needs-info request needs a reply;
# a built one has an open PR still needing review/merge.
feature_flagged_count = sum(1 for i in processed_init.values() if i.get("status") in ("feature_flagged", "feature_classify_retry"))
feature_needs_info_count = sum(1 for i in processed_init.values() if i.get("status") == "feature_needs_info")
feature_built_count = sum(1 for i in processed_init.values() if i.get("status") == "feature_built")

# The single shared state dict that the web UI, routes and workers all read and update.
state = {
    # Overall service status and which LLM is currently active.
    "status": "Idle", "active_llm": "Unknown",
    # Online flags for the four legacy provider slots.
    "provider_1_online": False, "provider_2_online": False, "provider_3_online": False, "provider_4_online": False,
    # Entry-aware endpoint reachability (the routable llm_entries set) + an
    # any-online rollup. Header pills prefer this over the legacy per-slot flags.
    "llm_endpoints_online": [], "any_llm_online": False,
    # Whether each of the four provider slots has been configured.
    "provider_1_configured": False, "provider_2_configured": False, "provider_3_configured": False, "provider_4_configured": False,
    # Per-slot last failover outcome (status sentinel + reason + iso8601), surfaced in the
    # Diagnostics panel so silent skips (e.g. "not_configured") are visible without CLI logs.
    "provider_last_result": {1: None, 2: None, 3: None, 4: None},
    # Bounded recent log of self-update / restart events for the Diagnostics panel.
    "restart_log": [],
    # Simple local/cloud reachability flags plus last-run and API status text for the header.
    "local_online": False, "cloud_online": False,
    "last_run": "Never", "api_status": "Not Triggered",
    # All processed issues, the app version, and the live LLM output stream.
    "processed": processed_init,
    "version": get_version(), "llm_stream": "",
    # Rolling generation throughput, "when busy": each entry is one completed
    # Ollama generation's own tok/s, computed from the eval_count / eval_duration
    # it already returns. Because those cover GENERATION time only, idle periods
    # are excluded by construction -- no need to track busy/idle separately.
    # Bounded deque: this is a live gauge, not history, and an unbounded list on
    # a long-running service is a slow leak. Keyed by model, since a 31b and a 7b
    # differ by an order of magnitude and one average over both is meaningless.
    # Warm-loaded from disk so the Model Performance panel is populated
    # immediately after a restart instead of blank until every model
    # happens to run again.
    "llm_tps": load_llm_tps(),
    # Running tasks, saved PR reviews, loaded skills, and whether QA is enabled.
    "active_tasks": {}, "pr_reviews": load_pr_reviews(), "skills": [], "qa_enabled": config_on_start.get("qa_enabled", True),
    # Lifetime merge tally, kept outside the capped pr_reviews ring buffer so
    # the UI badges can only ever go up (see _record_merge_milestone).
    "pr_merge_ledger": _seed_merge_ledger(load_pr_merge_ledger(), load_pr_reviews()),
    # Feature auto-drive counters for the sidebar.
    "feature_flagged_count": feature_flagged_count,
    "feature_needs_info_count": feature_needs_info_count,
    "feature_built_count": feature_built_count,
    # Background-dismiss job status, keyed by issue_id, polled by the WebUI so the
    # Dismiss button can return instantly and toast once the GitHub retry loop
    # (delete_issue in routes.py) actually finishes. {"status": "pending"|"done"|
    # "error", "message": str}. Entries are transient — overwritten per dismiss,
    # never persisted to disk.
    "dismiss_jobs": {},
    # Issue outcome counters, derived from the processed store above.
    "success_count": success_count, "failure_count": failure_count, "closed_count": closed_count,
    "pending_verification_count": pending_verification_count,
    "non_actionable_count": non_actionable_count,
    # Current circuit-breaker state for LLMs and for provider credit errors.
    "llm_circuit_breaker": _llm_cb_snapshot(),
    "provider_credit_cb": _provider_credit_cb_snapshot(),
    # Pause / blackout switches that stop scheduled work.
    "paused": paused_on_start,
    "blackout": False,
    # Per-chat streaming output and pending fix proposals.
    "chat_streams": {}, "chat_fix_proposals": {},
    # Daily fix budget tracking: fixes done today and which day that count belongs to.
    "daily_fixes_count": 0,
    "daily_budget_date": "",
    # Which scheduler mode is active ("full" runs every job).
    "scheduler_mode": "full",
    "claude_auth_proc": None,    # background subprocess running `claude auth login`
    "claude_auth_url": "",       # OAuth URL captured from that process
    "claude_auth_done": False,   # True once the process exits 0
    "restart_pending": False,    # True when an update was pulled; restart deferred until cycle end
    # How often (in seconds) the UI polls the status and log endpoints.
    "refresh_status_seconds": config_on_start.get("refresh_status_seconds", 30),
    "refresh_logs_seconds": config_on_start.get("refresh_logs_seconds", 10),
    "cpu_count": os.cpu_count() or 4,  # detected core count, surfaced in the Local LLM setup UI
    "local_llm_setup": {},             # last-run summary for the one-click Local LLM setup
    # Hub agent (WebSocket) status — AppBuilder authenticates to the LM Hub as an
    # agent like any other system, instead of the removed static admin token.
    "hub_agent_status": "not_registered",  # not_registered | pending | approved | error
    "hub_agent_message": "",
    "hub_agent_last_seen": "",
    "hub_agent_connected": False,          # LIVE socket state (≠ approval status)
    "hub_agent_last_disconnect": "",
}

# Seed the rendered totals once at boot so the badges are correct before the
# first merge of this process (which is what would otherwise populate them).
state["pr_merge_totals"] = pr_merge_totals()


def reload_pr_state_under_ownership():
    """Replace the import-time snapshot only after acquiring the worker lock."""
    import pr_state_owner
    pr_state_owner.require_loading()
    reviews = load_pr_reviews(strict=True)
    ledger = _seed_merge_ledger(load_pr_merge_ledger(), reviews)
    with _task_state_lock:
        state["pr_reviews"] = reviews
        state["pr_merge_ledger"] = ledger
        state["pr_merge_totals"] = pr_merge_totals()
        pr_state_owner.activate()


def update_processed(mutator):
    """Commit history and publish its detached feed/counters in transaction order.

    Lock order: shared-store transaction (cross-process) -> processed RLock."""
    with shared_store_transaction(), _processed_lock:
        committed, result = _update_processed(mutator)
        recompute_issue_counters(committed)
        return result


def recompute_issue_counters(processed=None):
    """Re-derive the issue counters from the processed store and write them into
    `state`. Call after ANY change to a processed entry's status/reopened flag
    (close, reopen, dismiss, delete) so the dashboard totals always match reality
    instead of drifting from running +=/-= increments. Reopened issues fold into the
    base buckets — recurrence is tracked via the pending-verification workflow."""
    if processed is None:
        # An authoritative re-read takes the shared lock first, then the process lock.
        with shared_store_transaction(), _processed_lock:
            processed, _ = _read_processed_authority()
            return _publish_issue_counters(copy.deepcopy(processed))
    with _processed_lock:
        return _publish_issue_counters(copy.deepcopy(processed))


def _publish_issue_counters(processed):
    """Publish an already detached, committed view while holding the store lock."""
    # The Activity Feed renders state["processed"]; refresh it from the same
    # snapshot so the sidebar counts and the feed rows can never disagree
    # (background writers like feature_drive only call this, not the routes'
    # explicit state["processed"] = ... assignment).
    state["processed"] = processed
    # Recount every status bucket from the snapshot.
    vals = list(processed.values())
    state["success_count"] = sum(1 for i in vals if i.get("status") in _RESOLVED_STATUSES)
    state["closed_count"] = sum(1 for i in vals if i.get("status") == "closed")
    state["pending_verification_count"] = sum(1 for i in vals if i.get("status") == "pending_verification")
    state["non_actionable_count"] = sum(1 for i in vals if i.get("status") == "non-actionable")
    state["failure_count"] = sum(1 for i in vals if i.get("status") == "failed")
    state["feature_flagged_count"] = sum(1 for i in vals if i.get("status") in ("feature_flagged", "feature_classify_retry"))
    state["feature_needs_info_count"] = sum(1 for i in vals if i.get("status") == "feature_needs_info")
    state["feature_built_count"] = sum(1 for i in vals if i.get("status") == "feature_built")
    # Return state so callers can chain or inspect the new totals.
    return state

# Explicit __all__ so ``from app_state import *`` in main re-exports the
# underscore-prefixed locks too (routes.py/chat.py import `_task_state_lock` and
# `_chat_lock` from main); a bare `import *` would otherwise skip them.
__all__ = [
    "state",
    "config_on_start",
    "processed_init",
    "success_count",
    "failure_count",
    "closed_count",
    "pending_verification_count",
    "non_actionable_count",
    "feature_flagged_count",
    "feature_needs_info_count",
    "feature_built_count",
    "recompute_issue_counters",
    "update_processed",
    "activity_feed_items",
    "feed_counts",
    "update_task_state",
    "_task_state_lock",
    "_chat_lock",
]
