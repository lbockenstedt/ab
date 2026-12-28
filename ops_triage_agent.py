"""
ops_triage_agent.py — issue triage hygiene, CI auto-remediation, and worker
pre-flight for the AppBuilder ops loop.

Three jobs, one background agent (gated behind config['ops_triage_enabled'],
default OFF — inert until turned on, same contract as batch.py):

1. ISSUE TRIAGE — auto-close placeholder issues (empty bodies or the ``**``
   marker the bug-report form leaves when a report is submitted blank) and
   sync GitHub-closed issues into ``processed_issues.json`` so the local
   history stops retrying work that is already done upstream.
2. CI AUTO-REMEDIATION — watch ``gh run list --status failure`` for runs on
   the promotion branches (dev/qa), pull the failing log with
   ``gh run view --log-failed``, and dispatch a targeted fix job (bounded
   excerpt of the log + the failing run's repo/branch) to the fix engine.
   One dispatch per run per cycle, bounded per cycle overall.
3. WORKER PRE-FLIGHT — before any dispatch to a REMOTE worker, check the
   worker is reachable and not rate-limited (a lightweight probe, not a full
   benchmark — model_rotation_agent owns that). An unreachable or 429ing
   worker defers the dispatch instead of burning a job on it.

Purity/testability: every GitHub/gh-CLI touch is injectable (``list_issues``,
``close_issue``, ``gh_run_list``, ``gh_log_failed``, ``probe_worker``,
``dispatch_fix``). Defaults lazily shell out to ``gh`` / PyGithub so importing
this module stays cheap and side-effect free; unit tests pass fakes and never
run a real gh.
"""
from __future__ import annotations

import logging
import subprocess
import time

# One named logger so triage messages can be filtered together.
logger = logging.getLogger("ab.ops_triage")

# ---------------------------------------------------------------------------
# Settings (overridable in config.json / the Settings page).
# ---------------------------------------------------------------------------
DEFAULTS = {
    "ops_triage_enabled": False,            # master switch (default OFF)
    "ops_triage_poll_minutes": 10,          # watch cadence
    "ops_triage_max_closes_per_cycle": 10,  # bound issue-closing per cycle
    "ops_triage_max_fixes_per_cycle": 2,    # bound CI fix dispatches per cycle
    "ops_triage_log_excerpt_chars": 4000,   # bounded log excerpt per fix job
    "ops_triage_preflight_enabled": True,   # pre-flight sub-switch
}

#: The bug-report form's placeholder body when submitted blank, and the empty
#: body case. Both mark an issue as noise, never a real report.
PLACEHOLDER_BODIES = ("**", "")

#: Promotion branches whose CI failures the remediation watcher cares about.
PROMOTION_BRANCHES = ("dev", "qa")


def _cfg(config, key):
    """Read one setting, falling back to the built-in default."""
    val = (config or {}).get(key)
    return DEFAULTS[key] if val is None else val


# ---------------------------------------------------------------------------
# 1. Issue triage (pure helpers first).
# ---------------------------------------------------------------------------
def is_placeholder_issue(issue):
    """True when an issue dict carries a placeholder/empty body — the marker
    of a blank bug-report submission, never a real report. Pure.

    ``issue`` is a dict with at least ``body`` (str|None). Titles are ignored:
    a real report can have any title, but its BODY is what makes it actionable.
    """
    body = issue.get("body")
    if body is None:
        return True
    text = str(body).strip()
    return text in PLACEHOLDER_BODIES


def sync_closed_issues(processed, closed_issue_ids, now=None):
    """Fold GitHub-closed issue ids into the processed-issues snapshot.

    ``processed`` is the {issue_id: record} dict (config_store shape);
    ``closed_issue_ids`` is an iterable of ids GitHub reports closed. Records
    already terminal ("closed", "merged", ...) are left untouched; everything
    else waiting gets ``status="closed"`` plus a ``closed_at`` stamp. Returns
    (changed_count, updated_snapshot). Pure — the caller persists."""
    from datetime import datetime
    ts = now or datetime.now().isoformat()
    changed = 0
    terminal = {"closed", "merged", "non-actionable"}
    for issue_id in closed_issue_ids or []:
        rec = processed.get(issue_id)
        if not isinstance(rec, dict):
            continue
        if rec.get("status") in terminal:
            continue
        rec["status"] = "closed"
        rec["closed_at"] = ts
        rec["closed_source"] = "ops_triage_sync"
        changed += 1
    return changed, processed


# ---------------------------------------------------------------------------
# 2. CI auto-remediation helpers.
# ---------------------------------------------------------------------------
def default_gh_run_list(branch, status="failure", limit=20):
    """``gh run list --status failure`` for one branch, as parsed JSON rows.

    Returns [] when gh is missing or errors — the watcher degrades to quiet,
    never to a crash."""
    try:
        proc = subprocess.run(
            ["gh", "run", "list", "--branch", branch, "--status", status,
             "--limit", str(limit), "--json",
             "databaseId,name,headBranch,conclusion,event,url"],
            capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            return []
        import json
        rows = json.loads(proc.stdout or "[]")
        return rows if isinstance(rows, list) else []
    except Exception as e:  # noqa: BLE001
        logger.debug("ops triage: gh run list %s failed: %s", branch, e)
        return []


def default_gh_log_failed(run_id):
    """``gh run view --log-failed`` for one run, as text ("" on any failure)."""
    try:
        proc = subprocess.run(["gh", "run", "view", "--log-failed", str(run_id)],
                              capture_output=True, text=True, timeout=120)
        return proc.stdout or ""
    except Exception as e:  # noqa: BLE001
        logger.debug("ops triage: gh log %s failed: %s", run_id, e)
        return ""


def build_fix_job(run_row, log_text, config=None):
    """Turn one failed run + its log into a bounded fix-job spec dict.

    The excerpt is capped at ``ops_triage_log_excerpt_chars`` (tail-kept: the
    assertion that matters is usually at the END of a pytest log). Pure."""
    cap = max(200, int(_cfg(config, "ops_triage_log_excerpt_chars") or 0))
    log = log_text or ""
    excerpt = log[-cap:] if len(log) > cap else log
    return {
        "kind": "ci_remediation",
        "run_id": run_row.get("databaseId"),
        "workflow": run_row.get("name") or "",
        "branch": run_row.get("headBranch") or "",
        "url": run_row.get("url") or "",
        "log_excerpt": excerpt,
        "truncated": len(log) > cap,
    }


# ---------------------------------------------------------------------------
# 3. Worker pre-flight.
# ---------------------------------------------------------------------------
def default_probe_worker(base_url, timeout=8):
    """Lightweight reachability probe for a remote worker: GET {base_url} and
    report (reachable, rate_limited). A 429 means rate-limited; a connection
    error or timeout means unreachable. Never raises."""
    try:
        import requests
        resp = requests.get(base_url, timeout=timeout)
        return True, resp.status_code == 429
    except Exception:  # noqa: BLE001 — an unreachable worker is data, not a crash
        return False, False


def preflight_ok(worker_url, config=None, probe_worker=None):
    """True when a dispatch to ``worker_url`` may proceed: pre-flight enabled,
    worker reachable, and not rate-limited. Pure orchestration over the
    injectable probe."""
    if not _cfg(config, "ops_triage_preflight_enabled"):
        return True
    if not worker_url:
        return False  # no URL to probe: nothing to pre-flight against
    probe = probe_worker or default_probe_worker
    reachable, rate_limited = probe(worker_url)
    return bool(reachable) and not rate_limited


# ---------------------------------------------------------------------------
# Cycle orchestration (the unit tests exercise run_cycle with fakes).
# ---------------------------------------------------------------------------
def run_cycle(config, list_issues=None, close_issue=None, closed_issue_ids=None,
              gh_run_list=None, gh_log_failed=None, dispatch_fix=None,
              probe_worker=None, processed=None, persist_processed=None):
    """One ops-triage cycle. Returns a summary dict; never raises.

    Injectable hooks:
      list_issues(repo)          -> open issue dicts (number/title/body)
      close_issue(repo, number)  -> close one issue; returns True on success
      closed_issue_ids(repo)     -> ids GitHub reports closed since last sync
      gh_run_list(branch)        -> failed-run rows (default: gh CLI)
      gh_log_failed(run_id)      -> failing log text (default: gh CLI)
      dispatch_fix(job)          -> hand a ci_remediation job to the fix
                                    engine; returns a job id or None
      probe_worker(url)          -> (reachable, rate_limited)
      processed / persist_processed -> the processed-issue store hooks; when
                                    both are given (with closed_issue_ids),
                                    closed ids are synced into the store

    Steps, each individually guarded:
      1. close placeholder issues (bounded per cycle),
      2. sync closed issues into the processed store,
      3. watch promotion-branch CI failures and dispatch bounded fix jobs
         (bounded per cycle; each dispatch pre-flighted when a worker URL is
         configured)."""
    gh_run_list = gh_run_list or default_gh_run_list
    gh_log_failed = gh_log_failed or default_gh_log_failed
    summary = {"closed": [], "synced": 0, "fixes": [], "deferred": []}
    repo = (config or {}).get("self_diagnosis_repo") or ""

    # 1. Placeholder-issue auto-close.
    limit = max(0, int(_cfg(config, "ops_triage_max_closes_per_cycle") or 0))
    try:
        if list_issues is not None and close_issue is not None and limit and repo:
            for issue in list_issues(repo) or []:
                if limit <= 0:
                    break
                if not is_placeholder_issue(issue):
                    continue
                number = issue.get("number")
                try:
                    if close_issue(repo, number):
                        summary["closed"].append(number)
                        limit -= 1
                except Exception as e:  # noqa: BLE001 — one bad close moves on
                    logger.debug("ops triage: close #%s failed: %s", number, e)
    except Exception as e:  # noqa: BLE001
        logger.warning("ops triage: placeholder-close step failed: %s", e)

    # 2. Sync closed issues into the processed store.
    try:
        if processed is not None and persist_processed is not None and repo:
            ids = closed_issue_ids(repo) if closed_issue_ids else []
            if ids:
                changed, _snapshot = sync_closed_issues(dict(processed), ids)
                if changed:
                    persist_processed(ids)
                    summary["synced"] = changed
    except Exception as e:  # noqa: BLE001
        logger.warning("ops triage: processed-sync step failed: %s", e)

    # 3. CI auto-remediation on promotion branches.
    fix_limit = max(0, int(_cfg(config, "ops_triage_max_fixes_per_cycle") or 0))
    try:
        if dispatch_fix is not None and fix_limit:
            for branch in PROMOTION_BRANCHES:
                if fix_limit <= 0:
                    break
                for run_row in gh_run_list(branch) or []:
                    if fix_limit <= 0:
                        break
                    run_id = run_row.get("databaseId")
                    if run_id is None:
                        continue
                    # Pre-flight the target worker before burning a job on it
                    # (only when a remote worker URL is configured at all).
                    worker_url = (config or {}).get("ops_triage_worker_url") or ""
                    if worker_url and not preflight_ok(worker_url, config, probe_worker):
                        summary["deferred"].append(run_id)
                        continue
                    log_text = gh_log_failed(run_id)
                    job = build_fix_job(run_row, log_text, config)
                    got = dispatch_fix(job)
                    if got is not None:
                        summary["fixes"].append({"run": run_id, "job": got})
                        fix_limit -= 1
    except Exception as e:  # noqa: BLE001
        logger.warning("ops triage: CI remediation step failed: %s", e)

    return summary


def _default_dispatch_fix(job):
    """Queue a ci_remediation job by appending it to the JSONL queue under
    CONFIG_DIR (same shape as fix_failures.jsonl: one job per line). Returns a
    deterministic job id ("ci-<run_id>") or None when the queue is unwritable.

    Deliberately file-based: the fix engine's issue-driven entry point
    (process_single_issue) keys on GitHub issues, and a promotion-branch CI
    failure has no issue to key on — a queue file the remediation loop can
    drain is the honest contract until one exists."""
    try:
        import json
        import os
        try:
            from main import CONFIG_DIR
        except Exception:  # noqa: BLE001
            CONFIG_DIR = os.getenv("AB_CONFIG_DIR", "/etc/ab")
        os.makedirs(CONFIG_DIR, exist_ok=True)
        path = os.path.join(CONFIG_DIR, "ci_remediation_queue.jsonl")
        record = dict(job)
        record["queued_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
        return f"ci-{job.get('run_id')}"
    except Exception as e:  # noqa: BLE001
        logger.warning("ops triage: could not queue fix job: %s", e)
        return None


# ---------------------------------------------------------------------------
# Background worker (batch.py's contract: off unless enabled, never dies).
# ---------------------------------------------------------------------------
def ops_triage_worker():
    """Periodic issue triage + CI remediation + pre-flight. Off unless
    ops_triage_enabled. Best-effort; never dies."""
    while True:
        # Reload config each cycle so toggles apply without a restart.
        try:
            from main import load_config
            cfg = load_config()
        except Exception:  # noqa: BLE001 — standalone fallback
            cfg = {}
        if (cfg or {}).get("ops_triage_enabled", False):
            try:
                # Lazy imports: main boots the whole app, so the store hooks
                # are only resolved when the agent is actually enabled.
                from main import load_processed
                from github import Github

                token = (cfg or {}).get("GITHUB_TOKEN") or ""
                repo = (cfg or {}).get("self_diagnosis_repo") or ""
                gh = Github(token) if token else None

                def list_issues(repo_name):
                    """Open issues of one repo as plain dicts."""
                    if gh is None or not repo_name:
                        return []
                    out = []
                    for issue in gh.get_repo(repo_name).get_issues(state="open"):
                        out.append({"number": issue.number,
                                    "title": issue.title or "",
                                    "body": issue.body})
                    return out

                def close_issue(repo_name, number):
                    """Close one issue via PyGithub; True on success."""
                    if gh is None or not repo_name:
                        return False
                    issue = gh.get_repo(repo_name).get_issue(number)
                    issue.edit(state="closed")
                    return True

                def persist_processed(ids):
                    """Write the closed-status sync through app_state's
                    locking updater (the production writer, per its docstring)."""
                    from app_state import update_processed
                    from datetime import datetime

                    def apply(current):
                        """Fold the observed closed ids into the fresh store."""
                        for issue_id in ids:
                            rec = current.get(issue_id)
                            if not isinstance(rec, dict):
                                continue
                            if rec.get("status") in ("closed", "merged", "non-actionable"):
                                continue
                            rec["status"] = "closed"
                            rec["closed_at"] = datetime.now().isoformat()
                            rec["closed_source"] = "ops_triage_sync"
                        return True
                    update_processed(apply)

                def dispatch_fix(job):
                    """Queue the CI-remediation job (file-based contract;
                    see _default_dispatch_fix)."""
                    return _default_dispatch_fix(job)

                # Closed-id observation: records the issue-state sync already
                # saw closed upstream get folded in here.
                processed = load_processed()

                def closed_issue_ids(repo_name):
                    """Ids among the locally-waiting records that GitHub
                    reports closed (bounded to 20 checks per cycle). Ids are
                    "owner/repo:number" — the repo segment is authoritative,
                    so a record for another repo is checked against ITS repo."""
                    if gh is None or not repo_name:
                        return []
                    from github import GithubException
                    out = []
                    for issue_id, rec in processed.items():
                        if len(out) >= 20:
                            break
                        if not isinstance(rec, dict):
                            continue
                        if rec.get("status") in ("closed", "merged"):
                            continue  # already synced
                        rid, _, number = str(issue_id).rpartition(":")
                        if not rid or not number:
                            continue
                        try:
                            gi = gh.get_repo(rid).get_issue(int(number))
                            if str(gi.state).lower() == "closed":
                                out.append(issue_id)
                        except GithubException as e:
                            if e.status == 404:
                                out.append(issue_id)  # deleted/gone counts as closed
                        except Exception:  # noqa: BLE001 — a bad id moves on
                            continue
                    return out

                summary = run_cycle(
                    cfg,
                    list_issues=list_issues, close_issue=close_issue,
                    closed_issue_ids=closed_issue_ids,
                    dispatch_fix=dispatch_fix,
                    processed=processed, persist_processed=persist_processed,
                )
                if summary["closed"] or summary["fixes"] or summary["deferred"]:
                    logger.info("ops triage cycle: %s", summary)
            except Exception as e:  # noqa: BLE001 — a bad cycle must not kill the worker
                logger.error("ops_triage_agent cycle error: %s", e)
        try:
            interval = int(_cfg(cfg, "ops_triage_poll_minutes")) * 60
        except Exception:  # noqa: BLE001
            interval = 600
        time.sleep(max(60, interval))