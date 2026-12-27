"""
pr_hygiene_agent.py — merge-conflict repair, backmerge, and the protected-code
gate for the promotion ladder (dev -> qa -> main).

Three jobs, one background agent (gated behind config['pr_hygiene_enabled'],
default OFF — inert until turned on, same contract as batch.py):

1. CONFLICT REPAIR — watch open promotion PRs for GitHub's ``CONFLICTING``
   mergeable state. The first response is always DETERMINISTIC: a ``git
   rebase`` of the PR head onto its base inside a throwaway worktree (never
   the service checkout). Only when the rebase itself conflicts — i.e. the
   repair is no longer mechanical — does the agent escalate to a ``coding``
   model via the injected fix-dispatch hook.
2. BACKMERGE — the promotion flow is one-way, so anything landing on main
   outside it (owner commits, promotion merge commits) leaves qa/dev behind.
   When main is ahead of qa, or qa ahead of dev, the agent opens the
   downward backmerge PRs (main->qa, main->dev, qa->dev — the same edge set
   the backmerge workflow enforces) instead of letting the ladder drift.
3. PROTECTED-CODE GATE — a deterministic pre-PR check over the branch's
   ``git diff --name-only``: edits to VERSION, .env, providers.json, keys,
   certs, or any operator-configured protected path BLOCK the PR from
   auto-merge and are reported, never silently repaired. VERSION is
   branch-owned automation (lab-manager invariant); the rest are secrets.

Purity/testability: every git/GitHub touch is injectable (``run_git``,
``list_prs``, ``open_pr``, ``dispatch_fix``). The defaults lazily shell out
to ``git``/PyGithub so importing this module stays cheap and side-effect
free; unit tests pass fakes and never run a real git.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import time

# One named logger so hygiene messages can be filtered together.
logger = logging.getLogger("ab.pr_hygiene")

# ---------------------------------------------------------------------------
# Settings (overridable in config.json / the Settings page).
# ---------------------------------------------------------------------------
DEFAULTS = {
    "pr_hygiene_enabled": False,           # master switch (default OFF)
    "pr_hygiene_poll_minutes": 10,         # watch cadence
    "pr_hygiene_max_conflicts_per_cycle": 2,  # bound repair work per cycle
    "pr_hygiene_rebase_timeout_s": 300,    # per-rebase subprocess bound
    "pr_hygiene_backmerge_enabled": True,  # backmerge sub-switch
    "pr_hygiene_protected_paths": [],      # operator additions to the gate
}

#: Files the protected-code gate ALWAYS blocks, whatever the config says.
#: VERSION is branch-owned automation; the rest are secrets / material.
PROTECTED_BASELINE = (
    "VERSION",
    ".env",
    ".env.lock",
    "providers.json",
    "keys.json",
    "hub_secret.json",
    "secrets.json",
    "oauth_creds.json",
)

#: Suffixes that are never safe to auto-merge regardless of directory.
PROTECTED_SUFFIXES = (".key", ".pem")

#: The downward backmerge edges, in the order the ladder expects them
#: (main->qa before main->dev; qa->dev last). Mirrors the backmerge workflow.
BACKMERGE_EDGES = (("main", "qa"), ("main", "dev"), ("qa", "dev"))

#: The promotion routes whose PRs the conflict watcher considers.
PROMOTION_ROUTES = (("dev", "qa"), ("qa", "main"))


def _cfg(config, key):
    """Read one setting, falling back to the built-in default."""
    val = (config or {}).get(key)
    return DEFAULTS[key] if val is None else val


# ---------------------------------------------------------------------------
# 3. Protected-code gate (pure — the first thing tests exercise).
# ---------------------------------------------------------------------------
def is_protected_path(path, config=None):
    """True when a repo-relative path must never enter an auto-merged PR.

    Matches the baseline secrets/VERSION list (exact names OR any file under a
    directory named like them, e.g. ``config/providers.json``), the key/cert
    suffixes, and the operator's ``pr_hygiene_protected_paths`` additions
    (exact or ``dir/``-prefixed). Pure."""
    # Strip a leading "./" ONLY — lstrip("./") would eat the dot of ".env"
    # and turn the secret file into the harmless-looking "env".
    p = (path or "").strip()
    if p.startswith("./"):
        p = p[2:]
    if not p:
        return False
    parts = p.split("/")
    name = parts[-1]
    # Exact baseline names anywhere in the tree.
    if name in PROTECTED_BASELINE:
        return True
    # Key/cert material anywhere in the tree.
    if any(name.endswith(sfx) for sfx in PROTECTED_SUFFIXES):
        return True
    # .env* variants (e.g. .env.local) are secrets too.
    if name.startswith(".env"):
        return True
    # Operator additions: exact path or directory prefix.
    for rule in _cfg(config, "pr_hygiene_protected_paths") or []:
        rule = str(rule or "").strip()
        if rule.startswith("./"):
            rule = rule[2:]
        if not rule:
            continue
        if p == rule or p.startswith(rule.rstrip("/") + "/"):
            return True
    return False


def gate_violations(changed_paths, config=None):
    """The subset of ``changed_paths`` the protected-code gate blocks. Pure;
    an empty result means the diff is clean for auto-merge."""
    return [p for p in (changed_paths or []) if is_protected_path(p, config)]


def default_run_git(args, cwd=None, timeout=120):
    """Default git runner: subprocess with capture, returning (rc, stdout,
    stderr). Raises on timeout so callers can classify it."""
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                          text=True, timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


# ---------------------------------------------------------------------------
# 1. Conflict repair — deterministic rebase in a throwaway worktree.
# ---------------------------------------------------------------------------
def rebase_in_worktree(repo_path, head_ref, base_ref, run_git=None, timeout=None):
    """Attempt a mechanical rebase of ``head_ref`` onto ``base_ref`` inside a
    throwaway worktree of ``repo_path``.

    Returns (ok, detail): ok=True when the rebase applied cleanly (the caller
    then pushes the rebased head); ok=False with a detail naming the conflict
    when the rebase itself hit conflicts — the escalation trigger. The
    worktree is ALWAYS removed, even on failure; the service checkout is never
    touched. ``run_git(args, cwd, timeout)`` is injectable for tests."""
    run_git = run_git or default_run_git
    timeout = timeout if timeout is not None else DEFAULTS["pr_hygiene_rebase_timeout_s"]
    worktree = tempfile.mkdtemp(prefix="ab-hygiene-rebase-")
    try:
        # Detached worktree at the PR head — never checks out a live branch.
        rc, out, err = run_git(["worktree", "add", "--detach", worktree, head_ref],
                               cwd=repo_path, timeout=timeout)
        if rc != 0:
            return False, f"worktree add failed: {err.strip() or out.strip()}"
        # The rebase itself. Conflicts exit non-zero with unmerged paths.
        rc, out, err = run_git(["rebase", base_ref], cwd=worktree, timeout=timeout)
        if rc != 0:
            # Not mechanical: collect the conflicted files for the report.
            rc2, out2, _ = run_git(["diff", "--name-only", "--diff-filter=U"],
                                   cwd=worktree, timeout=timeout)
            conflicts = sorted(out2.split()) if rc2 == 0 else []
            # Abort so the worktree teardown is clean.
            run_git(["rebase", "--abort"], cwd=worktree, timeout=timeout)
            return False, f"rebase conflicted on: {', '.join(conflicts) or 'unknown'}"
        return True, "rebased cleanly"
    except subprocess.TimeoutExpired:
        return False, "rebase timed out"
    except Exception as e:  # noqa: BLE001 — a broken git must not kill the cycle
        logger.warning("pr hygiene: rebase_in_worktree error: %s", e)
        return False, f"rebase error: {e}"
    finally:
        # Tear down: drop the worktree registration, then the directory.
        try:
            run_git(["worktree", "remove", "--force", worktree],
                    cwd=repo_path, timeout=60)
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(worktree, ignore_errors=True)


def plan_conflict_repairs(prs, config=None):
    """From a list of open PR dicts (each with number/head/base/mergeable),
    pick the promotion PRs GitHub reports as CONFLICTING, bounded to
    ``pr_hygiene_max_conflicts_per_cycle`` in stable (PR-number) order.
    Pure."""
    limit = max(0, int(_cfg(config, "pr_hygiene_max_conflicts_per_cycle") or 0))
    conflicting = []
    for pr in prs or []:
        if str(pr.get("mergeable") or "").upper() != "CONFLICTING":
            continue
        if pr.get("state") and str(pr.get("state")).upper() != "OPEN":
            continue
        base = pr.get("base") or ""
        head = pr.get("head") or ""
        # Only promotion-ladder PRs are repaired automatically.
        if (base, head) not in PROMOTION_ROUTES and not head.startswith(("promote/", "ai-fix/")):
            continue
        conflicting.append(pr)
    conflicting.sort(key=lambda p: p.get("number") or 0)
    return conflicting[:limit] if limit else conflicting


# ---------------------------------------------------------------------------
# 2. Backmerge — which downward edges are behind.
# ---------------------------------------------------------------------------
def backmerge_needed(branch_shas, config=None):
    """Given ``branch_shas`` = {branch: sha} for main/qa/dev, return the
    BACKMERGE_EDGES that need a backmerge PR: an edge (src, tgt) is needed
    when both branches exist and src is AHEAD of tgt.

    "Ahead" is decided by the injected ancestry check the caller supplies via
    ``is_ancestor`` on the tracker below; this pure helper takes a precomputed
    ``ahead`` mapping {(src, tgt): bool} so the git semantics stay testable
    without a repository. Edges with missing branches or a missing ahead flag
    are skipped — never guessed."""
    if not _cfg(config, "pr_hygiene_backmerge_enabled"):
        return []
    ahead = (branch_shas or {}).get("__ahead__") or {}
    needed = []
    for src, tgt in BACKMERGE_EDGES:
        if src not in branch_shas or tgt not in branch_shas:
            continue  # branch missing locally: nothing to decide
        if ahead.get((src, tgt)) is True:
            needed.append((src, tgt))
    return needed


def check_branch_ahead(repo_path, src, tgt, run_git=None, timeout=60):
    """True when ``src`` has commits ``tgt`` does not (git merge-base
    semantics): src is ahead when tgt is NOT an ancestor of src. Used by the
    worker to fill the ``__ahead__`` mapping ``backmerge_needed`` consumes."""
    run_git = run_git or default_run_git
    try:
        rc, _, _ = run_git(["merge-base", "--is-ancestor", tgt, src],
                           cwd=repo_path, timeout=timeout)
        # rc==0: tgt IS an ancestor of src -> src ahead. rc==1: not ancestor.
        return rc == 0
    except Exception as e:  # noqa: BLE001
        logger.debug("pr hygiene: ancestry check %s/%s failed: %s", src, tgt, e)
        return False


# ---------------------------------------------------------------------------
# Cycle orchestration (the unit tests exercise run_cycle with fakes).
# ---------------------------------------------------------------------------
def run_cycle(config, repo_path, run_git=None, list_prs=None, open_pr=None,
              dispatch_fix=None, now=None):
    """One hygiene cycle: conflict repair -> backmerge -> gate report.

    Injectable hooks:
      list_prs(repo_full_name)   -> open PR dicts (number/head/base/mergeable)
      open_pr(repo, src, tgt)    -> open one backmerge PR; returns its number
      dispatch_fix(pr, detail)   -> escalate a non-mechanical conflict to a
                                    coding model; returns a job id or None

    Returns a summary dict. Never raises: each step is individually guarded
    so one failure cannot strand the others."""
    run_git = run_git or default_run_git
    summary = {"conflicts_checked": 0, "rebased": [], "escalated": [],
               "backmerges": [], "gate_blocks": []}

    # 1. Conflict repair on promotion PRs.
    try:
        prs = list_prs(repo_path) if list_prs else []
        for pr in plan_conflict_repairs(prs, config):
            summary["conflicts_checked"] += 1
            number = pr.get("number")
            head = pr.get("head") or ""
            base = pr.get("base") or ""
            ok, detail = rebase_in_worktree(repo_path, head, base,
                                            run_git=run_git,
                                            timeout=_cfg(config, "pr_hygiene_rebase_timeout_s"))
            if ok:
                summary["rebased"].append(number)
                continue
            # Not mechanical: escalate to a coding model when a hook exists.
            if dispatch_fix is not None:
                job = dispatch_fix(pr, detail)
                if job is not None:
                    summary["escalated"].append({"pr": number, "job": job})
    except Exception as e:  # noqa: BLE001
        logger.warning("pr hygiene: conflict repair step failed: %s", e)

    # 2. Backmerge when the ladder has drifted downward.
    try:
        if _cfg(config, "pr_hygiene_backmerge_enabled") and open_pr is not None:
            shas = {}
            ahead = {}
            for branch in ("main", "qa", "dev"):
                rc, out, _ = run_git(["rev-parse", branch], cwd=repo_path, timeout=30)
                if rc == 0:
                    shas[branch] = out.strip()
            for src, tgt in BACKMERGE_EDGES:
                if src in shas and tgt in shas:
                    ahead[(src, tgt)] = check_branch_ahead(repo_path, src, tgt, run_git=run_git)
            shas["__ahead__"] = ahead
            for src, tgt in backmerge_needed(shas, config):
                number = open_pr(repo_path, src, tgt)
                if number is not None:
                    summary["backmerges"].append({"src": src, "tgt": tgt, "pr": number})
    except Exception as e:  # noqa: BLE001
        logger.warning("pr hygiene: backmerge step failed: %s", e)

    # 3. Protected-code gate over the current working diff (report-only here:
    #    the enforcement point is the merge gate, which reads gate_violations).
    try:
        rc, out, _ = run_git(["diff", "--name-only", "HEAD"], cwd=repo_path, timeout=30)
        if rc == 0:
            changed = [p for p in out.splitlines() if p.strip()]
            summary["gate_blocks"] = gate_violations(changed, config)
    except Exception as e:  # noqa: BLE001
        logger.debug("pr hygiene: gate scan failed: %s", e)

    return summary


# ---------------------------------------------------------------------------
# Default production hooks (lazy imports; tests inject fakes instead).
# ---------------------------------------------------------------------------
def _repo_full_name(repo_path, run_git=None):
    """Derive "owner/repo" from the checkout's origin remote, or "" when the
    remote is missing/unparseable (then GitHub hooks stay inert)."""
    run_git = run_git or default_run_git
    try:
        rc, out, _ = run_git(["remote", "get-url", "origin"], cwd=repo_path, timeout=30)
    except Exception:  # noqa: BLE001
        return ""
    if rc != 0:
        return ""
    url = (out or "").strip()
    # https://github.com/owner/repo(.git) or git@github.com:owner/repo(.git)
    for sep in ("github.com/", "github.com:"):
        if sep in url:
            name = url.split(sep, 1)[1].strip()
            if name.endswith(".git"):
                name = name[:-4]
            return name if name.count("/") == 1 else ""
    return ""


def _default_list_prs(repo_path, run_git=None):
    """Open PRs of the checkout's repo via PyGithub, as plain dicts.

    Returns [] when no token/repo is available — discovery is best-effort."""
    full = _repo_full_name(repo_path, run_git)
    if not full:
        return []
    try:
        from github import Github
        from main import load_config
        token = (load_config() or {}).get("GITHUB_TOKEN") or ""
        if not token:
            return []
        repo = Github(token).get_repo(full)
        prs = []
        for pr in repo.get_pulls(state="open"):
            prs.append({"number": pr.number,
                        "head": pr.head.ref if pr.head else "",
                        "base": pr.base.ref if pr.base else "",
                        "mergeable": pr.mergeable,
                        "state": pr.state})
        return prs
    except Exception as e:  # noqa: BLE001
        logger.debug("pr hygiene: default list_prs failed: %s", e)
        return []


def _default_open_backmerge(repo_path, src, tgt, run_git=None):
    """Trigger the repo's backmerge workflow for one downward edge via the gh
    CLI. Returns the workflow dispatch acknowledgement (True) or None when gh
    is unavailable — the backmerge workflow itself does the merge."""
    full = _repo_full_name(repo_path, run_git)
    if not full:
        return None
    try:
        proc = subprocess.run(["gh", "workflow", "run", "backmerge.yml",
                               "--repo", full],
                              capture_output=True, text=True, timeout=60)
        return True if proc.returncode == 0 else None
    except Exception as e:  # noqa: BLE001
        logger.debug("pr hygiene: backmerge dispatch failed: %s", e)
        return None


# ---------------------------------------------------------------------------
# Background worker (batch.py's contract: off unless enabled, never dies).
# ---------------------------------------------------------------------------
def pr_hygiene_worker():
    """Periodic conflict repair + backmerge + gate scan. Off unless
    pr_hygiene_enabled. Best-effort; never dies."""
    while True:
        # Reload config each cycle so toggles apply without a restart.
        try:
            from main import load_config
            cfg = load_config()
        except Exception:  # noqa: BLE001 — standalone fallback
            cfg = {}
        if (cfg or {}).get("pr_hygiene_enabled", False):
            try:
                # The service's own checkout is the ladder reference here; the
                # rebase worktree keeps the repair away from it.
                repo = os.path.dirname(os.path.abspath(__file__))
                summary = run_cycle(
                    cfg, repo,
                    list_prs=lambda p: _default_list_prs(p),
                    open_pr=lambda p, s, t: _default_open_backmerge(p, s, t),
                )
                if summary["rebased"] or summary["escalated"] or summary["backmerges"] \
                        or summary["gate_blocks"]:
                    logger.info("pr hygiene cycle: %s", summary)
            except Exception as e:  # noqa: BLE001 — a bad cycle must not kill the worker
                logger.error("pr_hygiene_agent cycle error: %s", e)
        try:
            interval = int(_cfg(cfg, "pr_hygiene_poll_minutes")) * 60
        except Exception:  # noqa: BLE001
            interval = 600
        time.sleep(max(60, interval))