"""
pr_review.py — AppBuilder PR PRE-REVIEW (review-only; a human is the sole gate).

Polls OPEN pull requests on the monitored repos and runs a Tier-1 deterministic
pass (dual-copy-guard parity, secrets scan, undefined-name lint) against each
PR's changed-file set, then posts a COMMENT-type summary (upserted in place,
keyed by head SHA so it never spams) plus a NON-required informational
`ab/review` commit status.

INVARIANTS (see memory pr-gate-ab-prereview):
  * NEVER approves/denies a PR and NEVER pushes to the branch. It posts findings
    as a comment; only a human approves/denies.
    ONE DELIBERATE, NARROWLY-SCOPED EXCEPTION (added for feature auto-drive,
    broadened 2026-08-29): ``_maybe_auto_merge``/``_automerge_decision`` CAN
    approve+merge a PR unattended — but ONLY when its target branch is
    explicitly opted into ``feature_automerge_target_branches`` (defaults to
    empty — opt-in, not opt-out; e.g. ["dev", "qa"]). main/master (and the
    configured ``default_branch``) are refused structurally, so listing one
    there does nothing — merges into the release branch stay owner-only —
    UNLESS ``feature_automerge_allow_release_branch`` is explicitly turned on
    (default off), which lifts that refusal for rapid-development phases. Even
    then the branch must still be listed, so the opt-out and the branch choice
    remain two separate acts.
    Beyond that gate: both review
    panels Approve above a configurable confidence floor, the diff is a
    provably-additive shape (``feature_allowlist``), the diff touches no
    configured boundary, and the repo is explicitly opted into
    ``feature_automerge_repos``. This is no longer gated by PR authorship —
    a human-authored PR targeting an allowlisted branch CAN be auto-merged
    now, same as a bot-authored one. See ``_automerge_decision``'s own
    docstring for the complete, exhaustive gate list.
  * The status check is informational only (always `success`, count in the
    description). It must stay a NON-required check so it can never block a merge.
  * Tier-1 (zero LLM, always on, three checks — see ``_review_one``):
      - ``check_parity`` — dual-copy/cross-platform drift (see module list below).
      - ``check_secrets`` (secrets_scan.py) — regex scan of ADDED diff lines for
        hardcoded credentials. Never echoes the actual secret into the comment.
      - ``check_undefined_names`` (lint_python.py) — ruff F821/F822/F823 against
        the FULL post-patch file (fetched via the contents API, not the diff),
        for changed .py files. Exists specifically because the LLM panel below
        only sees diff hunks and can hallucinate "missing import" when the
        import is just outside the visible hunk — this is deterministic ground
        truth to catch (or debunk) that class of claim.
  * On a head change, also runs (each independently opt-in):
      - the LLM change-summary (always, if an LLM is configured).
      - ``pr_review_llm_enabled`` → the general cross-provider skeptical
        reviewer panel (``fix_engine.review_fix``, ≥0.80 confidence gate) the
        bug/feature fix pipeline uses.
      - ``pr_review_state_logic_enabled`` → a SECOND, narrow-scope panel pass
        (``_state_logic_review``) that ONLY checks two defect shapes: a
        status/enum value conflating distinct states (e.g. "any warning" read
        as "failed"), and new logic placed after an early-return that skips it
        on the path it was meant to cover. Added after both shapes hit the same
        PR (lm#135) in one review cycle.
    All panel verdicts render ADVISORY-only; none ever approve/deny.
    (skill-completeness + QA layers still get added on top later.)

Cross-repo caveat: some mirror pairs span SEPARATE GitHub repos (lm <-> cs). A PR lives in ONE repo, so those can only be
flagged ADVISORY ("ensure the twin PR exists"); within-repo pairs are hard
findings. ``_resolve_cross_repo_twins`` auto-drops the advisory when a matching
open PR in the twin repo already touches the twin path.

TODO: the pair rules below duplicate the dual-copy-guard skill's reference. Once
proven, load them from `.claude/skills/dual-copy-guard/reference.md` (or a shared
machine-readable pairs file) so there is a single source of truth.
"""
# Standard modules for logging, hashing, files, regexes and dates.
import json
import logging
import hashlib
import os
import re
import threading
from datetime import timedelta

# AppBuilder helpers: repos, shared state, guardrails, PR actions and the deterministic checks.
from github_ops import get_monitored_repos
from app_state import (ReviewPersistenceError, update_task_state, set_task_step, record_pr_review,
                       update_pr_review, mark_pr_approved, state)
import feature_boundary
import feature_allowlist
import fix_failures
import fix_update_guard
import pr_panel_receipts
from branch_policy import AUTO_BRANCH_PREFIXES_BY_KIND, DEFAULT_AUTO_PREFIXES, DEFAULT_PROTECTED, is_release_locked, parse_names
from pr_actions import approve_pr, merge_pr
from secrets_scan import check_secrets
from check_tooltips import find_missing_tooltips_in_files
from lint_python import (check_undefined_names, check_undefined_names_verified,
                         format_undefined_name_context)
from check_unattended_mutation import check_unattended_mutation
from check_test_regressions import check_test_regressions
from attr_definition_lookup import (
    extract_getattr_names, find_attr_definitions, format_wiring_context)
from pr_review_retry import is_queued_for_retry_stale, MAX_AUTO_QUEUE_RETRIES
from config_store import load_config

# Module logger.
logger = logging.getLogger(__name__)

# Hidden marker for our summary comment, and the commit-status name.
PR_REVIEW_MARKER = "<!-- ab-pr-review -->"
STATUS_CONTEXT = "ab/review"
# Finding levels in sort order, and the icon for each.
_LEVEL_ORDER = {"error": 0, "warning": 1, "advisory": 2}
_LEVEL_ICON = {"error": "\U0001F534", "warning": "\U0001F7E0", "advisory": "\U0001F535"}


def _basename(path):
    """Return the file name part of a path."""
    return path.rsplit("/", 1)[-1]


def _fleet_findings(repo, files, head_sha, head_ref, config):
    """Fleet code rules on the PR diff, plus the whole-file rules (``node
    --check``, blocking calls in async code) at the head commit. Never raises."""
    # Off switch; promotions carry code already checked on dev.
    if not (config or {}).get("fleet_checks_enabled", True):
        return []
    if (head_ref or "").startswith(("promote/", "backmerge/")):
        return []
    try:
        import fleet_checks
        from lint_python import _fetch_full_content
        out = fleet_checks.check_fleet_rules(files, repo.full_name, head_ref, config)
        out += fleet_checks.check_full_files(
            files, lambda p: _fetch_full_content(repo, p, head_sha))
        return out
    except Exception as e:  # noqa: BLE001
        logger.debug("pr_review: fleet checks skipped: %s", e)
        return []


def check_parity(repo_full_name, changed):
    """Deterministic dual-copy/parity findings for a PR's changed-file set.

    ``changed`` = repo-root-relative paths in the PR. Returns a list of
    {level, title, detail} dicts (level: error | warning | advisory).
    """
    # Work out which repo this PR is in.
    findings = []
    changed = set(changed)
    repo = (repo_full_name or "").lower()
    owner = (repo_full_name or "").split("/")[0] or "lbockenstedt"
    is_cs = repo.endswith("/cs") or repo == "cs"
    is_lm = repo.endswith("/lm") or repo == "lm"
    is_dns = repo.endswith("/dns") or repo == "dns"
    is_dhcp = repo.endswith("/dhcp") or repo == "dhcp"

    # ---- cs (client-sim) WITHIN-REPO pairs -------------------------------
    if is_cs:
        # canonical common.sh -> generated linux copy (byte-identical)
        if "clients/lib/common.sh" in changed and "clients/linux/common.sh" not in changed:
            findings.append({
                "level": "error",
                "title": "common.sh canonical changed but generated copy not updated",
                "detail": "`clients/lib/common.sh` (canonical) is in this PR but its byte-identical copy "
                          "`clients/linux/common.sh` is not. Regenerate it: "
                          "`cp clients/lib/common.sh clients/linux/common.sh` (verify with `cmp`).",
            })
        # The generated copy changed without its source.
        if "clients/linux/common.sh" in changed and "clients/lib/common.sh" not in changed:
            findings.append({
                "level": "error",
                "title": "generated common.sh edited without its canonical source",
                "detail": "`clients/linux/common.sh` is GENERATED from `clients/lib/common.sh`. Edit the "
                          "canonical file and re-`cp` — never edit the generated copy directly.",
            })
        # linux <-> windows client parity (basename .sh <-> .ps1). Some scripts
        # are intentionally single-platform — exclude them so we don't nag.
        _LINUX_ONLY = {"agent", "recovery"}                      # no Windows twin by design
        # Platform-only scripts, then the changed linux and windows script names.
        _WINDOWS_ONLY = {"launch-terminals", "sim_log_monitor", "sys_log_monitor"}
        lin = {_basename(p)[:-3] for p in changed if p.startswith("clients/linux/") and p.endswith(".sh")} - _LINUX_ONLY
        win = {_basename(p)[:-4] for p in changed if p.startswith("clients/windows/") and p.endswith(".ps1")} - _WINDOWS_ONLY
        # A linux script changed without its windows twin, and the other way round.
        for base in sorted(lin - win):
            findings.append({
                "level": "warning",
                "title": "linux `%s.sh` changed without windows `%s.ps1`" % (base, base),
                "detail": "Client parity: `clients/linux/%s.sh` is in this PR but `clients/windows/%s.ps1` "
                          "is not. A sim/behavior must land on BOTH platforms (see the add-simulation / "
                          "dual-copy-guard skills). If this is intentional, note why in the PR." % (base, base),
            })
        for base in sorted(win - lin):
            findings.append({
                "level": "warning",
                "title": "windows `%s.ps1` changed without linux `%s.sh`" % (base, base),
                "detail": "Client parity: `clients/windows/%s.ps1` is in this PR but `clients/linux/%s.sh` "
                          "is not." % (base, base),
            })
        # dns_fail.txt triple copy
        dns_copies = ["configs/dns_fail.txt", "clients/linux/dns_fail.txt", "clients/windows/dns_fail.txt"]
        # Some but not all dns_fail.txt copies changed.
        present = [p for p in dns_copies if p in changed]
        if present and len(present) < len(dns_copies):
            missing = [p for p in dns_copies if p not in changed]
            findings.append({
                "level": "error",
                "title": "dns_fail.txt copies out of sync",
                "detail": "The bogus-domains list has 3 copies that must match. This PR updates "
                          + ", ".join("`%s`" % p for p in present) + " but not "
                          + ", ".join("`%s`" % p for p in missing) + ".",
            })
        # cross-repo advisories (twins live in the lm repo). The `twin` field lets
        # _review_one verify the other repo and DROP the advisory when a matching PR
        # already updates it (only warn when the twin is genuinely NOT updated).
        if "lm-spoke/static/sim-views.js" in changed:
            findings.append({
                "level": "advisory",
                "title": "sim-views.js twin lives in the lm repo",
                "detail": "This PR changes `lm-spoke/static/sim-views.js`; its twin `WebUI/sim-views.js` is in "
                          "the **lm** repo (separate PR). Ensure a matching lm PR keeps the two in lockstep.",
                "twin": {"repo": "%s/lm" % owner, "path": "WebUI/sim-views.js"},
            })
        # sim_quota.py also has a twin in lm.
        if "lm-spoke/src/sim_quota.py" in changed:
            findings.append({
                "level": "advisory",
                "title": "sim_quota.py twin lives in the lm repo",
                "detail": "This PR changes `lm-spoke/src/sim_quota.py`; its hub twin "
                          "`core/src/simulations/sim_quota.py` is in the **lm** repo. Keep SIM_QUOTA_KEYS/logic "
                          "matched via a corresponding lm PR.",
                "twin": {"repo": "%s/lm" % owner, "path": "core/src/simulations/sim_quota.py"},
            })

    # ---- lm cross-repo advisories ----------------------------------------
    if is_lm:
        if "WebUI/sim-views.js" in changed:
            findings.append({
                "level": "advisory",
                "title": "sim-views.js twin lives in the cs repo",
                "detail": "This PR changes `WebUI/sim-views.js`; its twin `lm-spoke/static/sim-views.js` is in "
                          "the **cs** repo. Ensure a matching cs PR.",
                "twin": {"repo": "%s/cs" % owner, "path": "lm-spoke/static/sim-views.js"},
            })
        # sim_quota.py also has a twin in cs.
        if "core/src/simulations/sim_quota.py" in changed:
            findings.append({
                "level": "advisory",
                "title": "sim_quota.py spoke twin lives in the cs repo",
                "detail": "This PR changes the hub `core/src/simulations/sim_quota.py`; its spoke twin "
                          "`lm-spoke/src/sim_quota.py` is in the **cs** repo.",
                "twin": {"repo": "%s/cs" % owner, "path": "lm-spoke/src/sim_quota.py"},
            })

    # ---- more cross-repo twins (table-driven) ------------------------------
    # (this repo, path here, twin repo, twin path): changing one side should
    # come with a matching PR on the other.
    _TWINS = (
        ("lm", "core/src/simulations/aruba.py", "cs", "lm-spoke/src/aruba.py"),
        ("cs", "lm-spoke/src/aruba.py", "lm", "core/src/simulations/aruba.py"),
        ("lm", "core/src/security/probe_signatures.py", "ab", "probe_signatures.py"),
        ("ab", "probe_signatures.py", "lm", "core/src/security/probe_signatures.py"),
    )
    _short = repo.rsplit("/", 1)[-1]
    for here_repo, here, twin_repo, twin in _TWINS:
        if _short == here_repo and here in changed:
            findings.append({
                "level": "advisory",
                "title": "%s twin lives in the %s repo" % (_basename(here), twin_repo),
                "detail": "This PR changes `%s`; its twin `%s` is in the **%s** repo. "
                          "Keep the two in step with a matching PR." % (here, twin, twin_repo),
                "twin": {"repo": "%s/%s" % (owner, twin_repo), "path": twin},
            })

    # ---- dns / dhcp: standalone repos are RETIRED --------------------------
    # The fleet runs only lm/dns and lm/dhcp (their roles ship in the lm repo,
    # repo_url None). The standalone dns / dhcp repos were frozen after their
    # last fixes were ported into lm, so there is no twin to keep in sync: lm
    # PRs get no advisory, and a code change to a retired repo is flagged so it
    # gets re-made against the live copy instead of silently never deploying.
    def _is_module_payload(rel):
        """True for files that would deploy as module code."""
        return rel == "requirements.txt" or rel.startswith("src/")

    # Warn when a retired dns or dhcp repo gets a code change.
    for _retired, _flag in (("dns", is_dns), ("dhcp", is_dhcp)):
        if not _flag:
            continue
        _payload = sorted(p for p in changed if _is_module_payload(p))
        if _payload:
            findings.append({
                "level": "warning",
                "title": "%s repo is retired — change lm/%s instead" % (_retired, _retired),
                "detail": "This PR changes %s in the retired standalone `%s` repo. That code never "
                          "deploys; the fleet runs `lm/%s/` in the **lm** repo. Make the change there."
                          % (", ".join("`%s`" % p for p in _payload[:10]), _retired, _retired),
            })

    return findings


# Summary section header and limits on files, patch size and prompt size.
_SUMMARY_HEADER = "### \U0001F4DD What changed"      # NB: kept in sync with _extract_summary's regex
_SUMMARY_MAX_FILES = 30
_SUMMARY_PATCH_CHARS = 1500
_SUMMARY_PROMPT_CHARS = 14000


def _summarize_changes(pr, files, config, repo=None):
    """Plain-language 'what changed' summary of the PR diff, via the LLM.

    Caller-gated to run only on a head change (not every scan), so the LLM cost is
    per-PR-update, not per-cycle. Best-effort: returns '' if disabled, the LLM is
    unavailable, or it yields nothing — the parity findings still post either way.

    An opt-in repository waits for the hub's bounded CPU inference window
    and never uses AB's provider chain for a failed summary. Otherwise:
    Routed via requirements=LlmRequirements(batch_ok=True) (LLM Selection
    Redesign, Phase 5 site #15): this is the one call site fire-and-forget
    batch processing is safe for (best-effort, discards failures, gated to
    head-SHA changes already) — see _apply_batched_pr_summary below for what
    happens when the batch result actually arrives. A "" return here (batch
    queued, or genuinely no LLM available) just means THIS scan's comment
    posts without a summary section, same as any other best-effort miss.
    """
    # Off in settings: no summary.
    if not config.get("pr_review_summary_enabled", True):
        return ""
    # Build a digest of each file's change (patches trimmed), capped in size.
    parts = []
    for f in list(files)[:_SUMMARY_MAX_FILES]:
        fn = getattr(f, "filename", "?")
        stt = getattr(f, "status", "?")
        add = getattr(f, "additions", 0)
        dele = getattr(f, "deletions", 0)
        patch = getattr(f, "patch", None) or ""
        if len(patch) > _SUMMARY_PATCH_CHARS:
            patch = patch[:_SUMMARY_PATCH_CHARS] + "\n… (patch truncated)"
        parts.append("--- %s (%s, +%s/-%s)\n%s" % (fn, stt, add, dele, patch))
    digest = "\n\n".join(parts)
    n_files = len(list(files))
    if n_files > _SUMMARY_MAX_FILES:
        digest += "\n\n… (+%d more file(s))" % (n_files - _SUMMARY_MAX_FILES)
    digest = digest[:_SUMMARY_PROMPT_CHARS]
    # Nothing to summarise.
    if not digest.strip():
        return ""
    # Prompt: short factual bullets grouped by area.
    system = ("You are a senior engineer writing a concise, factual summary of a pull "
              "request's changes for a human reviewer. Output 2-6 short markdown bullets "
              "grouped by area/feature (e.g. 'DNS server list expanded to add more "
              "options', 'DNS latency updated to support app XYZ', 'New simulation module "
              "<name> added: <features>'). State ONLY what the diff shows; do not "
              "speculate, do not just list file names, no preamble or sign-off.")
    prompt = ("Summarize what this pull request changes, for the reviewer.\n\n"
              "PR title: %s\n\nDiff:\n%s" % (pr.title or "", digest))
    # Explicit per-repository opt-in is not a change to the AB model picker.
    local_repos = config.get("pr_review_lm_summary_repos")
    if isinstance(local_repos, list) and repo is not None and any(
            isinstance(name, str) and repo.full_name.casefold() == name.casefold()
            for name in local_repos):
        from workers import _get_hub_agent_client
        client = _get_hub_agent_client()
        reply = client.request_sync("LLM_PR_SUMMARY", {
            "repository": repo.full_name, "prompt": f"{system}\n\n{prompt}",
            "public": getattr(repo, "visibility", None) == "public"
            and getattr(repo, "private", None) is False,
        }, timeout=945) if client else None
        if isinstance(reply, dict) and reply.get("status") == "SUCCESS":
            text = reply.get("text")
            return text.strip() if isinstance(text, str) else ""
        # A local opt-in never falls through to AB's independent provider chain.
        logger.info("pr_review: LM summary unavailable; leaving summary out")
        return ""
    # The legacy provider helpers are not required to delegate to LM.
    try:
        from llm_client import call_llm
        from model_selection import LlmRequirements
    except ImportError:
        logger.info("pr_review: summary provider helpers are unavailable")
        return ""
    # A cheap, batchable request sized to the prompt.
    reqs = LlmRequirements(complexity="trivial", batch_ok=True,
                           deprioritize_local=True,
                           min_context_tokens=len(prompt) // 4)
    # Batch context so a late batch result can find this PR.
    batch_context = None
    if repo is not None:
        batch_context = {"repo": repo.full_name, "pr": pr.number, "head_sha": pr.head.sha}
    # Call the LLM; any failure just skips the summary.
    try:
        out = call_llm(prompt, system_prompt=system, requirements=reqs,
                       batch_kind="pr_summary", batch_context=batch_context, lm_task="pr_summary")
    except Exception as e:  # noqa: BLE001
        logger.info("pr_review: change-summary skipped (%s)", e)
        return ""
    # Make sure we have a string.
    if not isinstance(out, str):
        out = str(out or "")
    # Return it trimmed.
    return out.strip()


# --- Description-level panel objections -------------------------------------
#
# The skeptical panel is asked to judge the PR's DESCRIPTION against its diff,
# so "the description contradicts the diff" is one of the verdicts it can
# return — and it is a verdict the code-fix loop can never satisfy, because
# that loop only edits files. A whole promotion queue once stalled on exactly
# this: every PR was correct, every description was wrong, and the panel said
# so in as many words ("It needs a PR-body edit, not code").
#
# Matching keys on the specific nouns below and deliberately NOT on the bare
# words "docs"/"documentation" — a critique about documentation FILES in the
# repository is an ordinary code-fix finding and must not be routed here.
_DESC_NOUN_RE = re.compile(
    r"\b(?:descriptions?|PR body|PR-body|pull[- ]request body|summary)\b", re.I)
# Words that, near one of those nouns, mean the text is wrong.
_DESC_COMPLAINT_RE = re.compile(
    r"\b(?:contradict(?:s|ing|ion|ions)?"
    r"|does\s+not\s+(?:state|mention|match|say|reflect)"
    r"|doesn't\s+(?:state|mention|match|say|reflect)"
    r"|out\s+of\s+date|stale|inaccurate|incorrect|wrong|misleading"
    r"|omits|fails\s+to\s+mention|claims|untouched"
    r"|needs\s+a\s+PR-body\s+edit|inconsistent|conflicting)\b", re.I)

# How close the noun and the complaint have to be, in characters, before they
# are read as one objection. The panel joins several reviewers' prose with
# " | ", so an unbounded search would pair one reviewer's noun with another
# reviewer's unrelated complaint.
_DESC_OBJECTION_WINDOW = 200

# Per-head cap on description rewrites. The panel re-reviews after each edit
# (the review cache keys on the description), so without a cap a stubborn
# objection could rewrite the body on every cycle forever.
_MAX_DESC_FIXES = 2


def _panel_objects_to_description(critique):
    """True when the panel's objection is about the PR's OWN description.

    Such a finding is real — the description is a review input — but it is not
    repairable by editing files, so it needs its own path (fix_pr_description).
    """
    # Nothing to check without a critique.
    if not critique:
        return False
    if not isinstance(critique, str):
        critique = str(critique)
    # Need at least one description noun.
    nouns = list(_DESC_NOUN_RE.finditer(critique))
    if not nouns:
        return False
    # True if any noun and complaint are within the window.
    complaints = list(_DESC_COMPLAINT_RE.finditer(critique))
    for n in nouns:
        for c in complaints:
            gap = (c.start() - n.end()) if n.start() < c.start() else (n.start() - c.end())
            if gap <= _DESC_OBJECTION_WINDOW:
                return True
    return False


def _regenerate_pr_description(pr, files, critique, config, repo=None):
    """Ask the LLM for a corrected PR description that matches the diff.

    The panel judges the description against the diff, so a description that
    contradicts its own changes is a genuine defect — and the only one the
    code-fix loop structurally cannot repair. Best-effort: returns "" if
    disabled, unavailable, or the model yields nothing, in which case the
    caller simply leaves the description alone.
    """
    # Off or nothing to fix: do nothing.
    if not critique or not config.get("pr_review_desc_fix_enabled", True):
        return ""
    # The LLM helpers are optional.
    try:
        from llm_client import call_llm
        from model_selection import LlmRequirements
    except Exception:  # noqa: BLE001
        return ""
    # Use the critique as text, capped in length.
    if not isinstance(critique, str):
        critique = str(critique)
    critique = critique[:4000]
    # Build a digest of each file's change (patches trimmed), capped in size.
    parts = []
    for f in list(files)[:_SUMMARY_MAX_FILES]:
        fn = getattr(f, "filename", "?")
        stt = getattr(f, "status", "?")
        add = getattr(f, "additions", 0)
        dele = getattr(f, "deletions", 0)
        patch = getattr(f, "patch", None) or ""
        if len(patch) > _SUMMARY_PATCH_CHARS:
            patch = patch[:_SUMMARY_PATCH_CHARS] + "\n… (patch truncated)"
        parts.append("--- %s (%s, +%s/-%s)\n%s" % (fn, stt, add, dele, patch))
    digest = "\n\n".join(parts)[:_SUMMARY_PROMPT_CHARS]
    if not digest.strip():
        return ""
    # Prompt: fix only what is wrong; the diff is right.
    system = (
        "You are a senior engineer correcting a pull request's DESCRIPTION so that it "
        "accurately describes the diff. A reviewer panel has rejected this PR because "
        "the description and the diff disagree; the diff is correct and the description "
        "is what must change.\n"
        "Rules:\n"
        "- Correct ONLY what is inaccurate or missing. Preserve the existing wording, "
        "structure and every markdown heading wherever it is already accurate.\n"
        "- Keep the '## Intent & Problem Statement' section, and keep it first.\n"
        "- Never invent a change that is not in the diff. If the diff does something "
        "the description omits, describe it plainly and say why it is expected.\n"
        "- Output raw markdown only: no code fence around the whole answer, no "
        "preamble, no sign-off.")
    prompt = ("PR title: %s\n\n"
              "=== CURRENT DESCRIPTION ===\n%s\n\n"
              "=== REVIEWER PANEL'S OBJECTION ===\n%s\n\n"
              "=== DIFF ===\n%s\n" % (pr.title or "", pr.body or "", critique, digest))
    # A medium request sized to the prompt; any failure skips the fix.
    reqs = LlmRequirements(complexity="medium", deprioritize_local=True,
                           min_context_tokens=len(prompt) // 4)
    try:
        out = call_llm(prompt, system_prompt=system, requirements=reqs, lm_task="pr_summary")
    except Exception as e:  # noqa: BLE001
        # A local-pool outcome (deferred, dispatch unknown, unavailable) must reach the
        # caller: swallowing it would hide a possibly running local request and let the
        # caller fall through to a second generation.
        import llm_client  # lazy, like the other LLM imports here
        if isinstance(e, getattr(llm_client, "LmPoolUnavailable", ())):
            raise
        logger.info("pr_review: description fix skipped (%s)", e)
        return ""
    # Make sure we have a trimmed string.
    if not isinstance(out, str):
        out = str(out or "")
    out = out.strip()
    # Strip a fence only if the model wrapped the WHOLE answer in one.
    if out.startswith("```"):
        nl = out.find("\n")
        if nl != -1:
            out = out[nl + 1:]
        if out.rstrip().endswith("```"):
            out = out.rstrip()[:-3]
    return out.strip()


def _apply_batched_pr_summary(context, text):
    """batch.py result handler for kind='pr_summary' (register_handler call
    below) — injects the plain-language change summary into the PR's existing
    marker comment once the batch result arrives, whenever poll_and_dispatch()
    next runs. Runs independently of pr_review's own scan cycle (minutes to
    hours after _summarize_changes queued it), so this re-fetches the PR from
    scratch rather than assuming any in-memory state is still valid.

    Best-effort/discardable exactly like the synchronous path it replaces: any
    failure here just means the PR comment never gets its summary section,
    same as if the LLM call had failed outright.
    """
    try:
        # Need text plus the repo and PR it belongs to.
        text = (text or "").strip()
        if not text or not context:
            return
        repo_full_name = context.get("repo")
        number = context.get("pr")
        head_sha = context.get("head_sha")
        if not repo_full_name or not number:
            return
        # Need a GitHub token.
        config = load_config()
        token = config.get("GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
        if not token:
            return
        # Fetch the PR fresh.
        from github import Github
        gh = Github(token)
        repo = gh.get_repo(repo_full_name)
        pr = repo.get_pull(int(number))
        # Discard if the head changed since this was queued — the comment
        # already reflects the NEW head's own findings, and grafting an old
        # summary onto it would be actively misleading.
        if head_sha and pr.head.sha != head_sha:
            logger.info("pr_review: discarding stale batched summary for %s#%s (head changed)",
                       repo_full_name, number)
            return
        # Need our existing review comment.
        existing = _find_marker_comment(pr)
        if not existing:
            return
        # Stop if it already has a summary.
        body = existing.body or ""
        if _SUMMARY_HEADER in body:
            return  # a synchronous re-scan already posted one — don't duplicate
        # Insert right where _render always places it, so a later synchronous
        # re-scan's _extract_summary() finds it in the same spot.
        anchor = "this bot never approves, denies, or edits the branch._\n\n"
        # Find the anchor; give up if missing.
        idx = body.find(anchor)
        if idx == -1:
            return
        # Insert the summary after the anchor and save the comment.
        insert_at = idx + len(anchor)
        new_body = body[:insert_at] + _SUMMARY_HEADER + "\n\n" + text + "\n\n" + body[insert_at:]
        existing.edit(new_body)
        logger.info("pr_review: applied batched change-summary to %s#%s", repo_full_name, number)
    # Any failure: skip quietly.
    except Exception as e:  # noqa: BLE001
        logger.info("pr_review: batched summary handler skipped (%s)", e)


try:
    # Register the batch handler for summaries, if batch is available.
    from batch import register_handler as _register_batch_handler
    _register_batch_handler("pr_summary", _apply_batched_pr_summary)
except Exception:  # noqa: BLE001 - batch.py is optional/best-effort, per its own docstring
    pass


def _extract_summary(body):
    """Recover a previously-generated 'What changed' summary from an existing
    review comment (so a cached re-scan / post-restart keeps it without a new LLM
    call). Returns '' if absent."""
    # No body: no summary.
    if not body:
        return ""
    # Take the text under the summary header, up to the next heading.
    m = re.search(re.escape(_SUMMARY_HEADER) + r"\s*(.*?)(?:\n#{2,3} |\Z)", body, re.S)
    return m.group(1).strip() if m else ""


_PANEL_HEADER = "### \U0001F9E0 Skeptical review (panel)"   # 🧠 — kept in sync w/ _render
# Max files to include in the panel diff.
_PANEL_MAX_FILES = 40
# Raised from 4000/24000 after cs#65: a single legitimately-large-but-normal
# file diff (a ~34KB dual-copy-guard port, one file) got sliced to ~12% of its
# actual content by the OLD per-file cap alone — well before the total budget
# was even touched — and the panel rejected at 32% confidence reasoning purely
# from what it couldn't see, not from any real defect (verified: every
# specific claim in that review was false when checked against the full file).
# Both values are still well inside what every configured provider's context
# window supports (modest local Ollama models run num_ctx=32768 tokens by
# default, i.e. ~130K+ chars); a wasted reject costs more in human triage time
# and a burned LLM call than the extra review-time tokens do.
_PANEL_PATCH_CHARS = 20000
_PANEL_DIFF_CHARS = 60000


def _pr_diff_text(files):
    """Assemble a unified-diff-ish text from a PR's changed files for the review
    panel — a `--- <filename>` header + patch per file, capped so a huge PR can't
    blow the provider limit (review_fix caps again at 20k internally)."""
    # Add each file's patch (trimmed), then cap the total.
    from fix_engine import _truncate_diff   # lazy: fix_engine imports the app at load time
    parts = []
    for f in list(files)[:_PANEL_MAX_FILES]:
        fn = getattr(f, "filename", "?")
        patch = getattr(f, "patch", None) or ""
        patch = _truncate_diff(patch, _PANEL_PATCH_CHARS)
        parts.append("--- %s\n%s" % (fn, patch))
    return _truncate_diff("\n\n".join(parts), _PANEL_DIFF_CHARS)


def _merge_only_context(pr):
    """Context block for a PR whose commits are ALL merge commits — i.e. the PR
    authors no change of its own; its diff is content that already exists on the
    branch being merged in.

    kvm#33 is why this exists. It was a `backmerge/main-to-qa` PR opened to clear
    a real `promote.yml` conflict that had frozen kvm's qa->main promotion. Both
    reviewers rejected it three times for "intent vs diff mismatch": the title
    says back-merge, but "the diff contains no merge, no conflict resolution",
    only what looked like a coalescing-engine change to promote.sh/promote.yml.

    That critique is unsatisfiable by construction. GitHub renders a merge PR's
    diff as base...head — the content the source branch carries that the base
    lacks. A back-merge of main into qa therefore shows exactly main's unique
    content, and can never show "a merge". The reviewers were reading inherited
    content as authored change and asking for a diff shape no merge commit has,
    so every remediation attempt was spent re-editing files the PR never meant
    to author, deepening the very drift it was opened to close.

    Returns "" for anything that authors real commits — notably promotion PRs
    (promote/dev-to-qa carries the feature commits themselves), which must keep
    the full intent-vs-diff critique.
    """
    # Read the PR's commits (up to 30); on error give no context.
    try:
        commits = list(pr.get_commits()[:30])
    except Exception as e:  # noqa: BLE001 — context only; never block a review over it
        logger.info("pr_review: merge-commit context skipped (%s)", e)
        return ""
    # Any non-merge commit means the PR authors real changes.
    if not commits:
        return ""
    for c in commits:
        if len(getattr(c, "parents", []) or []) < 2:
            return ""
    # All merges: tell the reviewers what the diff really is.
    return (
        "\nMERGE-ONLY PR: every one of this PR's %d commit(s) is a MERGE commit. "
        "This PR authors no change of its own. The diff you are shown is "
        "base...head — by construction it is the content the merged-in branch "
        "ALREADY carries and that the base lacks, not new work written here.\n"
        "Therefore do NOT treat \"the diff contains no merge / no conflict "
        "resolution / it just looks like a feature change\" as a defect, and do "
        "NOT ask for the PR to be re-scoped or renamed on that basis: no merge "
        "commit can produce such a diff, so that critique can never be "
        "satisfied. Judge instead the only question this PR actually poses: is "
        "it safe and correct to bring this content into the base branch?\n\n"
        % len(commits))


# How much of a PR's description, and of its stated intent, the review briefs
# carry. lm's promote-reusable.yml (which every repo's promote.yml calls at lm
# main) quotes the intent of every unit a promotion PR carries, up to 16,000
# characters, so a promotion's briefs carry its whole description: GitHub
# refuses a PR body over 65,536 characters, so nothing is cut. At the ordinary
# 2,000 characters, a four-unit promotion such as ab#586 would show its
# reviewers about one unit's intent.
_BRIEF_BODY_CHARS = 4000
_BRIEF_INTENT_CHARS = 2000
_PROMOTION_BRIEF_CHARS = 65536

# The promotion PRs promote.yml opens: head branch -> (source, target). These
# are the promote/* names branch-flow.yml's check-direction admits into qa and
# main, exact names and never a glob (docs/ab.md), including the dev -> main
# override.
_PROMOTION_ROUTES = {
    "promote/dev-to-qa": ("dev", "qa"),
    "promote/qa-to-main": ("qa", "main"),
    "promote/dev-to-main": ("dev", "main"),
}


def _promotion_route(pr):
    """``(source, target)`` when ``pr`` is a promotion PR as promote.yml opens
    it: a _PROMOTION_ROUTES head branch in the PR's own repo, merging into
    that route's target. None for any other PR.

    Stricter than _PROMOTION_PR_HEAD_RE, which only decides when the fast lane
    reviews a PR: the briefs tell the reviewers where the PR came from, so a
    look-alike (a suffixed branch, a fork, another base) keeps the ordinary
    brief."""
    head = getattr(pr, "head", None)
    base = getattr(pr, "base", None)
    route = _PROMOTION_ROUTES.get(getattr(head, "ref", None))
    # A fork's PR has a head repo of its own, and a deleted fork's has none;
    # only the repo's own promote branch is the one promote.yml builds.
    head_repo = getattr(getattr(head, "repo", None), "full_name", None)
    base_repo = getattr(getattr(base, "repo", None), "full_name", None)
    if (route is None or getattr(base, "ref", None) != route[1]
            or not head_repo or head_repo != base_repo):
        return None
    return route


def _promotion_note(route):
    """The opening of panel 1's brief for a promotion PR, in place of the
    human-authored note. ab#586's reviewer, told a promotion was a
    HUMAN-authored PR, read it as a hand-made PR into qa (fleet rule 2.1)."""
    source, target = route
    # Step 1: what the PR is, and that it carries units from source.
    note = (
        "NOTE: This is a PROMOTION pull request from `%s` into `%s`. Its head "
        "branch is the one the fleet's promote.yml workflow builds, and "
        "promote.yml is the only way changes reach `%s` (fleet rule 2.1). It "
        "carries one or more units of work already on `%s`; where the "
        "description quotes several units' intents, judge each unit's changes "
        "against its own intent, and the diff as the sum of the units. "
        % (source, target, target, source))
    # Step 2: the dev -> main override skips qa, which rule 2.1 alone does not say.
    if route == ("dev", "main"):
        note += ("This is the dev -> main override, which skips qa; "
                 "promote.yml permits it for an urgent fix. ")
    return note


def skeptical_issue_body(pr):
    """The review brief panel 1 (the skeptical panel) judges a PR against: title,
    description, stated intent, merge-only note and the merge-safety checklist.

    Shared with scripts/local_review.py, so a local pre-push review asks exactly
    what AB asks; change the brief here and both change.

    When the PR is a recognised promotion route (see _promotion_route), the body
    cap widens to _PROMOTION_BRIEF_CHARS and the opening switches to the
    promotion note, so the panel sees the full description and the promote.yml
    context instead of the ordinary human-authored framing."""
    # NOTE: the instruction block below contains literal Jinja examples (`{% for %}`,
    # `{{ }}`) whose `%` signs would be mis-parsed as %-format conversions. So only the
    # title/body header is %-formatted; the instructions are plain concatenation.
    #
    # Surface the stated intent as its OWN field rather than leaving the panel to
    # hunt for it. Rule 4 below tells the reviewer to lower confidence when a PR
    # has no clear intent statement, and AGENTS.md ("Pull Request Intent &
    # Specification Rule") requires every fleet PR to carry one -- so whether the
    # section is present is a merge-relevant fact, not a formatting detail. It is
    # stated plainly here so the verdict turns on what the PR actually says.
    #
    # A promotion PR is framed as one and its description is carried whole; see
    # _promotion_route.
    route = _promotion_route(pr)
    body_cap, intent_cap = ((_PROMOTION_BRIEF_CHARS,) * 2 if route
                            else (_BRIEF_BODY_CHARS, _BRIEF_INTENT_CHARS))
    try:
        import pr_template
        _intent = pr_template.stated_intent(pr.body or "")
        _intent_block = (
            "STATED INTENT (from the PR's '%s' section):\n%s\n\n"
            % (pr_template.INTENT, _intent[:intent_cap])
            if _intent else
            "STATED INTENT: none. The PR description does not carry an "
            "'%s' section, which AGENTS.md requires of every fleet PR.\n\n"
            % pr_template.INTENT)
    except Exception as e:  # noqa: BLE001
        logger.info("pr_review: intent extraction skipped (%s)", e)
        _intent_block = ""
    # Review input: title, description, intent, merge note and the merge-safety checklist.
    opening = (_promotion_note(route) if route else
               "NOTE: This is a HUMAN-authored pull request under pre-review — not a "
               "bot fix. ")
    return (
        "PR TITLE: %s\n\nPR DESCRIPTION:\n%s\n\n"
        % (pr.title or "", (pr.body or "").strip()[:body_cap])
    ) + _intent_block + _merge_only_context(pr) + opening + (
        "Judge whether it is SAFE and CORRECT to merge as-is. In addition to "
        "correctness/regressions, weight these merge-safety defects heavily (they "
        "have broken prod before):\n"
        "1) TEMPLATE RENDER CRASHES — Jinja dot-access of a dict method (`x.items`, "
        "`x.keys`, `x.values`) inside `{{ }}` or `{% for %}`: dot-notation returns the "
        "bound METHOD, not the key, so it 500s the whole page; the fix is bracket "
        "access `x['items']`.\n"
        "2) Template/JS SYNTAX errors: unbalanced Jinja blocks, duplicate `const`/`let` "
        "in a <script>, leftover merge-conflict markers.\n"
        "3) Undefined names, obvious logic errors, security issues.\n"
        "4) INTENT vs DIFF FIDELITY — Extract the PR's stated INTENT from the description and compare it against the actual DIFF: Does the diff faithfully and completely implement the stated intent? Does the diff introduce unstated side effects, scope creep, or contradict the stated intent? If the PR description lacks a clear intent statement, or if the code deviates from the stated intent, flag it and lower confidence.\n"
        "5) FLEET CODE RULES — the rules listed in this prompt (vault for every "
        "credential incl. a WebUI vault picker, JSON-only storage, tenant scope, no "
        "UUIDs in the UI, nothing hard-coded, generic, docstrings, few deps, twins "
        "kept in step).\n"
        "Reject (lower confidence) if any such defect is present.")


def _skeptical_review(pr, files, config, repo=None, head_sha=None, gh=None,
                      undefined_verified=None, scope=None):
    """Run the cross-provider skeptical reviewer panel on the PR diff — the SAME
    panel (``fix_engine.review_fix``, ≥0.80 confidence gate) the bug/feature fix
    pipeline uses, now unified so a human PR and a bot fix are judged by one
    mechanism. Returns its ``{confidence, verdict, critique}`` (or a ``status``
    dict when reviewers are offline).

    ADVISORY ONLY: the caller renders this into the review COMMENT; it is never
    turned into a real PR approval/denial or a blocking status — a human remains
    the sole gate (pr-gate INVARIANT). Gated behind ``pr_review_llm_enabled``
    (default False). Best-effort: None when disabled, no diff, or on any error.

    ``gh`` (the PyGithub client), when supplied, is used to resolve
    getattr(x, "name", ...) accesses in the diff against their REAL definition
    elsewhere in the repo (see attr_definition_lookup) — the class of doubt a
    diff-only or even full-file-of-changed-files view can't settle, because the
    defining file (e.g. the class `deploy`/`cp` is an instance of) is often
    NOT one this PR touches at all. cs#74's reviewer flagged exactly this
    shape (`getattr(deploy, "proxmox_states", {})`, `getattr(cp,
    "connected_agents", {})`) as unverifiable and landed on a 58% advisory
    reject over doubts a human later confirmed were both unfounded."""
    # Off by default.
    if not config.get("pr_review_llm_enabled", False):
        return None
    # Need a diff to review.
    diff = _pr_diff_text(files)
    if not diff.strip():
        return None
    # The review panel lives in fix_engine.
    try:
        from fix_engine import review_fix
    except Exception as e:  # noqa: BLE001
        logger.warning("pr_review: panel skipped (fix_engine import failed: %s)", e)
        return None
    issue_body = pr_panel_receipts.identity_line(pr, head_sha) + skeptical_issue_body(pr)
    try:
        attr_names = extract_getattr_names(files)
        wiring_defs = find_attr_definitions(
            gh, repo, attr_names, changed_paths=[f.filename for f in files])
        issue_body += format_wiring_context(wiring_defs)
    except Exception as e:  # noqa: BLE001 — this only ever ADDS context; never block the review over it
        logger.info("pr_review: wiring-context lookup skipped (%s)", e)
    # Same idea as the wiring context above, for the undefined-name class of
    # doubt: state what ruff already proved rather than letting a reviewer
    # spend its tool budget re-asking, then block because it ran out.
    try:
        issue_body += format_undefined_name_context(undefined_verified)
    except Exception as e:  # noqa: BLE001
        logger.info("pr_review: undefined-name context skipped (%s)", e)
    # The specialist agents matching this PR (same files people pick with
    # /agent), so the panel checks the change against that work's checklist.
    try:
        import skills_loader
        issue_body += "\n\n" + skills_loader.agents_context(
            "%s\n%s\n%s" % (pr.title or "", pr.body or "", "\n".join(f.filename for f in files)))
    except Exception as e:  # noqa: BLE001
        logger.info("pr_review: agent context skipped (%s)", e)
    # Run the panel; any error skips the review.
    try:
        # builder_n=0 → no builder to exclude, so EVERY configured provider reviews
        # the human's diff (there is no bot author to leave out). repo+head_sha
        # (when available) let each reviewer fetch_repo_file instead of rejecting
        # on a truncated/incomplete diff view.
        review = review_fix(None, issue_body, {}, builder_n=0, diff_override=diff,
                            repo=repo, head_sha=head_sha, progress=("PRReview", "Panel 1"),
                            task_id=scope)
    except Exception as e:  # noqa: BLE001
        logger.warning("pr_review: panel skipped (review_fix error: %s)", e, exc_info=True)
        return None
    # Only a dict counts as a result.
    return review if isinstance(review, dict) else None


_STATE_PANEL_HEADER = "### \U0001F500 State-logic / control-flow review (panel)"   # 🔀


def state_logic_issue_body(pr):
    """The review brief panel 2 (state-logic review) judges a PR against: the two
    defect shapes, state coverage and reachability.

    Shared with scripts/local_review.py, so a local pre-push review asks exactly
    what AB asks; change the brief here and both change."""
    # Review input: title, description and the two defect shapes to look for.
    # A promotion PR is framed as one and its description is carried whole; see
    # _promotion_route.
    route = _promotion_route(pr)
    body_cap = _PROMOTION_BRIEF_CHARS if route else _BRIEF_BODY_CHARS
    opening = (
        "NOTE: This is a PROMOTION pull request from `%s` into `%s`, on the head "
        "branch the fleet's promote.yml workflow builds; it carries one or more "
        "units of work already on `%s`. " % (route[0], route[1], route[0])
        if route else
        "NOTE: This is a HUMAN-authored pull request under pre-review. ")
    return (
        "PR TITLE: %s\n\nPR DESCRIPTION:\n%s\n\n"
        % (pr.title or "", (pr.body or "").strip()[:body_cap])
    ) + opening + (
        "Ignore style, naming, and general correctness — a SEPARATE broad reviewer "
        "already covers those. Your ONLY job is two specific defect shapes:\n\n"
        "1) STATE/STATUS COVERAGE — for every boolean/enum/status value this diff "
        "computes or changes the computation of: list every distinct state the "
        "underlying data can actually be in (not just the two the author had in "
        "mind), and check whether the new logic conflates states that should stay "
        "distinct (e.g. 'a warning present' vs 'the operation failed' vs 'the "
        "operation never ran' are three different things — treating any two of "
        "them as the same value is a defect even if each individually looks "
        "reasonable).\n\n"
        "2) REACHABILITY — for every new line of logic (a render call, a state "
        "update, a side effect): trace the function's control flow BACKWARD from "
        "that line to its entry. Does an early-return, guard clause, or "
        "short-circuit ABOVE it in the function actually let execution reach that "
        "line on the specific input/condition the author intended it for? A line "
        "that only runs when there's nothing left to act on (e.g. UI added after "
        "an empty-result early-return, when the UI's whole purpose is describing "
        "why the result is empty) is a defect even though the line itself is "
        "syntactically and logically correct in isolation.\n\n"
        "Report ONLY concrete instances of these two shapes, with the exact "
        "variable/line and which states/paths are conflated or unreachable. If you "
        "find neither, say so plainly — do not manufacture a finding to have "
        "something to report.")


def _state_panel_after(review, pr, files, config, repo=None, head_sha=None, runner=None):
    """Panel 2 runs only once panel 1 Approves, to save its tokens: a PR panel 1
    did not approve cannot merge anyway, and its fix moves the head, which
    re-runs both panels. The skipped panel carries a status, so the merge gate
    treats it as not approved and remediation acts on panel 1's verdict. With
    panel 1 switched off (pr_review_llm_enabled) or giving no review, panel 2
    runs on its own as before; with panel 2 switched off it stays off (None),
    never "skipped". pr_review_state_panel_waits (default on) switched off runs
    both panels on every pass, as before. ``runner`` (a zero-argument callable)
    runs the panel under its durable receipt scope; default runs it directly."""
    approved = (isinstance(review, dict) and not review.get("status")
                and str(review.get("verdict") or "").lower() == "approve")
    if (config.get("pr_review_state_panel_waits", True)
            and config.get("pr_review_llm_enabled", False) and config.get("pr_review_state_logic_enabled", False)
            and isinstance(review, dict) and not approved):
        return {"status": "skipped", "reason": "runs once panel 1 Approves"}
    if runner is not None:
        return runner()
    return _state_logic_review(pr, files, config, repo=repo, head_sha=head_sha)


def _state_logic_review(pr, files, config, repo=None, head_sha=None, scope=None):
    """Second, narrower skeptical-panel pass focused specifically on the bug
    SHAPE that hit lm#135 twice in one review cycle: a status/enum value that
    conflates two distinct states (e.g. "any warning" silently treated as
    "failed"), and new logic placed after an early-return/guard that skips it
    on the exact path it was meant to cover. General-purpose review (see
    _skeptical_review) reads each hunk for local correctness; it does not
    reliably ask "trace every value this status variable can take" or "does
    this line actually execute on the failure path" — this pass asks nothing
    ELSE, so it can't get distracted the way a broad-scope reviewer can.

    Independent opt-in: gated behind ``pr_review_state_logic_enabled``
    (default False) — separate from ``pr_review_llm_enabled`` so a user can
    run the general panel without paying for this one, or vice versa. Same
    advisory-only contract as _skeptical_review: never blocks, never
    approves/denies. Best-effort: None when disabled, no diff, or on error."""
    # Off by default.
    if not config.get("pr_review_state_logic_enabled", False):
        return None
    # Need a diff to review.
    diff = _pr_diff_text(files)
    if not diff.strip():
        return None
    # The review panel lives in fix_engine.
    try:
        from fix_engine import review_fix
    except Exception as e:  # noqa: BLE001
        logger.warning("pr_review: state-logic panel skipped (fix_engine import failed: %s)", e)
        return None
    issue_body = pr_panel_receipts.identity_line(pr, head_sha) + state_logic_issue_body(pr)
    # Run the panel; any error skips the review.
    try:
        review = review_fix(None, issue_body, {}, builder_n=0, diff_override=diff,
                            repo=repo, head_sha=head_sha, progress=("PRReview", "Panel 2"),
                            task_id=scope)
    except Exception as e:  # noqa: BLE001
        logger.warning("pr_review: state-logic panel skipped (review_fix error: %s)", e, exc_info=True)
        return None
    # Only a dict counts as a result.
    return review if isinstance(review, dict) else None


#: Matches the "[reviewer-name] " tag fix_engine prefixes onto each critique
#: when it joins them into the legacy single-string `critique` blob.
_REVIEWER_TAG_RE = re.compile(r"^\[([^\]]{1,60})\]\s*")

#: Splits that blob back apart. The lookahead for "[" matters: a critique's own
#: prose can contain " | " (table rows, shell pipes, code snippets), and
#: splitting on the bare separator would slice a single reviewer's text into
#: fragments attributed to nobody.
_REVIEWER_SPLIT_RE = re.compile(r"\s+\|\s+(?=\[[^\]]{1,60}\]\s)")

#: An enumerated point inside a critique: "1.", "2)", "(3)", "-", "*", "•".
#: Reviewers overwhelmingly write their findings as such a list, which the
#: whitespace-collapsed blob renders as one unbroken paragraph.
_ENUM_MARK_RE = re.compile(r"(?:(?<=^)|(?<=\s))(?:\(?\d{1,2}[\).:]|[-*\u2022])\s+")

# Splits text into sentences.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'`])")


def _norm_conf_pct(value):
    """Confidence as a "58%" string, or None when it isn't a usable number."""
    # Missing or non-numeric is None here: fix_engine's normaliser reads it as
    # 0.0, which the comment would show as a confident "0%".
    try:
        c = float(value)
    except (TypeError, ValueError):
        return None
    if c != c or c in (float("inf"), float("-inf")):
        return None
    # Use fix_engine's normaliser, or a local copy if it cannot be imported.
    try:
        from fix_engine import _norm_confidence
    except Exception:  # noqa: BLE001 — never let comment rendering fail on this
        def _norm_confidence(v):
            """Scale a confidence to 0-1 (percent values are divided by 100)."""
            return max(0.0, min(1.0, v / 100.0 if v > 1.0 else v))
    return "%.0f%%" % (_norm_confidence(c) * 100)


def _reviewer_blocks(review):
    """[(name, verdict|None, confidence|None, critique)] for one panel result.

    Prefers the structured ``reviews`` list fix_engine now returns. Falls back
    to parsing the legacy " | "-joined ``critique`` string so PRs reviewed
    before that change — and any other producer of this shape — still render
    per-reviewer rather than as one blob.
    """
    # Use the structured per-reviewer list when present.
    structured = review.get("reviews")
    if isinstance(structured, list) and structured:
        out = []
        for r in structured:
            if isinstance(r, dict):
                out.append((str(r.get("reviewer") or "?"), r.get("verdict"),
                            r.get("confidence"), str(r.get("critique") or "").strip()))
        if out:
            return out

    # Else split the joined critique text by reviewer tag.
    text = str(review.get("critique") or "").strip()
    if not text:
        return []
    blocks = []
    for part in _REVIEWER_SPLIT_RE.split(text):
        part = part.strip()
        if not part:
            continue
        m = _REVIEWER_TAG_RE.match(part)
        if m:
            blocks.append((m.group(1), None, None, part[m.end():].strip()))
        else:
            # Untagged (a single-reviewer panel, or a caller that never tagged).
            blocks.append((None, None, None, part))
    return blocks


def _structure_critique(text):
    """(preamble, [points]) — turn one reviewer's prose into readable parts.

    Reviewers write findings as enumerated lists that arrive whitespace-
    collapsed into a single paragraph. Where that enumeration is present it is
    the reviewer's OWN topic split, so it is used rather than invented. Where
    it isn't, sentences are grouped into short paragraphs instead of guessing
    at topics — a wrong split reads worse than no split.
    """
    # Collapse whitespace; empty text has no parts.
    text = " ".join((text or "").split())
    if not text:
        return "", []

    # Two or more list markers: split on them.
    marks = [m for m in _ENUM_MARK_RE.finditer(text)]
    if len(marks) >= 2:
        preamble = text[:marks[0].start()].strip(" :;,-")
        points = []
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            point = text[m.end():end].strip(" ;,")
            if point:
                points.append(point)
        return preamble, points

    # Else split into sentences; short text stays whole.
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]
    if len(sentences) <= 2:
        return text, []
    # Two sentences per paragraph: enough to break the wall without severing
    # a point from the sentence that qualifies it.
    paras = [" ".join(sentences[i:i + 2]) for i in range(0, len(sentences), 2)]
    return "", paras


def _render_review_body(review, header, blurb):
    """Shared renderer for both advisory panels.

    Leads with the recommendation and the concerns behind it, then the
    per-reviewer detail. Highlighting is driven by each reviewer's actual
    verdict, never by keyword-sniffing their prose, so it cannot invent a
    concern that no reviewer raised or miss one phrased unusually.
    """
    # No review: nothing to show; a status means the panel was offline.
    if not review:
        return []
    if review.get("status") == "skipped":
        return [header, "", "_Not run: this panel runs once panel 1 Approves._", ""]
    if review.get("status"):
        out = [header, "",
               "_Panel unavailable this pass (%s)._" % (review.get("reason") or review.get("status")), ""]
        # A panel that ran but must retry still names its seats, in the
        # **Reviewer (provider/model)** form the local review skill reads.
        if review.get("seats"):
            out += ["_Seated: %s._" % ", ".join("**%s**" % n for n in review["seats"]), ""]
        return out

    # Overall verdict, confidence, and which reviewers objected.
    verdict = str(review.get("verdict") or "—")
    approved = verdict == "Approve"
    conf_str = _norm_conf_pct(review.get("confidence")) or "n/a"
    blocks = _reviewer_blocks(review)
    dissenting = [b for b in blocks if b[1] and b[1] != "Approve"]
    known_verdicts = [b for b in blocks if b[1]]

    # Header, blurb and the recommendation line.
    out = [
        header, "",
        blurb, "",
        "%s **Recommendation: %s** · panel confidence **%s**" % (
            "\U0001F7E2" if approved else "\U0001F534",     # 🟢 / 🔴
            "APPROVE" if approved else "DENY",
            conf_str),
        "",
    ]
    # The review ladder (fix_engine._run_review_ladder) gates on one frontier verdict.
    stage = review.get("ladder_stage")
    if stage == "filter":
        out += ["_Review ladder: the cheap filter model rejected, so the frontier reviewer "
                "was not run._", ""]
    elif stage == "local_fallback":
        out += ["_Review ladder: the frontier reviewer gave no verdict, so the LM filter "
                "panel's Approve stands — a deliberate, logged fallback so a frontier "
                "outage does not stall every fix._", ""]
    elif stage:
        out += ["_Review ladder: only the frontier reviewer's verdict (%s) gates; it must "
                "Approve at %s or more._" % ((review.get("panel_models") or ["?"])[-1],
                                             _norm_conf_pct(review.get("pass_confidence")) or "the policy's pass confidence"), ""]
    # Note when only one reviewer was available.
    elif review.get("panel_size") == 1:
        _models = review.get("panel_models") or []
        out += ["_Single-reviewer panel: only 1 of 2 required frontier models was available (%s)._"
                % (_models[0] if _models and _models[0] else "unknown model"), ""]

    # Seats that gave no usable vote. Each name is already the full
    # "Reviewer (provider/model)" label (fix_engine._reviewer_name), so it
    # renders as **Reviewer (provider/model)** and the comment lists the whole panel.
    if review.get("failed_reviewers"):
        _rule = "skipped as filters" if stage else "the surviving panel must be unanimous"
        out += ["_No reply from %s; counted as failed reviewers (%s)._" % (
            ", ".join("**%s**" % n for n in review["failed_reviewers"]), _rule), ""]

    # ── concerns, up front ────────────────────────────────────────────────
    if dissenting:
        out += ["#### \u26A0\uFE0F Concerns (%d of %d reviewers did not approve)" % (
            len(dissenting), len(known_verdicts)), ""]
        for name, v_verdict, v_conf, crit in dissenting:
            gist = _structure_critique(crit)
            headline = (gist[1][0] if gist[1] else gist[0]) or "(no critique text returned)"
            if len(headline) > 240:
                headline = headline[:237].rstrip() + "…"
            pct = _norm_conf_pct(v_conf)
            out.append("- \U0001F534 **%s**%s — %s" % (
                name or "reviewer", " (%s)" % pct if pct else "", headline))
        out.append("")
    # Everyone approved.
    elif known_verdicts:
        out += ["#### \u2705 No objections", "",
                "All %d reviewer(s) approved. Detail below." % len(known_verdicts), ""]
    elif not approved:
        # Legacy panel results (and any producer that doesn't report per-
        # reviewer verdicts) still recommend DENY, so say what the concern is
        # rather than silently showing none — but don't attribute it to a
        # particular reviewer, which this shape genuinely cannot support.
        out += ["#### \u26A0\uFE0F Concerns", "",
                "The panel did not approve. Per-reviewer verdicts weren't recorded "
                "for this review, so the objections are in the detail below.", ""]

    # ── per-reviewer detail ───────────────────────────────────────────────
    if blocks:
        out += ["#### Reviewer detail", ""]
        for name, v_verdict, v_conf, crit in blocks:
            bits = []
            if v_verdict:
                bits.append("%s %s" % (
                    "\U0001F7E2" if v_verdict == "Approve" else "\U0001F534", v_verdict))
            pct = _norm_conf_pct(v_conf)
            if pct:
                bits.append("confidence %s" % pct)
            suffix = " — %s" % " · ".join(bits) if bits else ""
            out += ["**%s**%s" % (name or "Reviewer", suffix), ""]
            preamble, points = _structure_critique(crit)
            if preamble:
                out += [preamble, ""]
            for p in points:
                out.append("- %s" % p)
            if points:
                out.append("")
            if not preamble and not points:
                out += ["_No critique text returned._", ""]
    return out


def _render_state_panel(review):
    """Render the state-logic panel section (empty list when no review) — same
    shape as _render_panel, distinct header/framing so the two advisory panels
    are never confused for one combined verdict."""
    # Use the shared renderer with the state-logic header.
    return _render_review_body(
        review, _STATE_PANEL_HEADER,
        "_Narrow-scope panel: state/status coverage + control-flow reachability "
        "ONLY (see pr_review.py `_state_logic_review` for what it does/doesn't "
        "check). Advisory — a human still approves/denies._")


def _render_panel(review):
    """Render the advisory skeptical-panel section (empty list when no review)."""
    # Use the shared renderer with the panel header.
    return _render_review_body(
        review, _PANEL_HEADER,
        "_Cross-provider skeptical panel (same engine as the bot-fix reviewer) — "
        "an **advisory** confidence signal. A human still approves/denies; this "
        "bot never does._")


def _render_route(base_ref, head_ref, default_branch=""):
    """The "where is this PR going" line.

    GitHub shows base<-head at the top of the PR page, but this comment is also
    read in email notifications and the WebUI, where that context is absent —
    and in a dev -> qa -> main chain, which branch a PR targets is the single
    most important thing about it. Protected targets are called out explicitly
    so a PR aimed at main is never mistaken for a routine one.
    """
    # No base branch: no line.
    base = str(base_ref or "").strip()
    if not base:
        return []
    # Main, master or the default branch counts as protected.
    head = str(head_ref or "").strip()
    protected = base.lower() in ("main", "master") or (
        default_branch and base == default_branch)
    # Build the line: target, source, and a protected warning.
    line = "\U0001F500 **Merging into `%s`**" % base          # 🔀
    if head:
        line += " \u2190 `%s`" % head                          # ←
    if protected:
        line += "  \u2014 \u26A0\uFE0F **protected branch**"    # — ⚠️
    return [line, ""]


def _desc_digest(pr):
    """Short digest of a PR's title+body. The skeptical panel judges the
    DESCRIPTION against the diff (it will reject a PR whose body contradicts
    its own changes), so the description is a genuine review input and must
    take part in the cache key alongside the head SHA."""
    # Hash title and body and keep the first 12 hex digits.
    raw = (getattr(pr, "title", "") or "") + "\x00" + (getattr(pr, "body", "") or "")
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:12]


def _desc_is_current(body, digest):
    """True when an existing review comment still matches the PR description.

    A comment written before this marker existed carries no `<!-- desc: -->`
    line at all; treat those as current so deploying this change does not
    re-run the LLM panel on every open PR in the fleet at once."""
    # Old comments with no digest count as current.
    body = body or ""
    if "<!-- desc: " not in body:
        return True
    return ("<!-- desc: %s -->" % digest) in body


def _render(findings, head_sha, summary="", review=None, state_review=None,
            base_ref="", head_ref="", default_branch="", desc_digest=""):
    """Build the full review comment: markers, route, summary, findings and panels."""
    # Hidden markers for the head commit and description digest.
    lines = [
        PR_REVIEW_MARKER,
        "<!-- head: %s -->" % head_sha,
    ]
    if desc_digest:
        lines.append("<!-- desc: %s -->" % desc_digest)
    # Title, route and the informational-only note.
    lines += [
        "## \U0001F916 AppBuilder PR pre-review",
        "",
    ]
    lines += _render_route(base_ref, head_ref, default_branch)
    lines += [
        "_Automated pre-review — **informational only**. A human is the sole approver; "
        "this bot never approves, denies, or edits the branch._",
        "",
    ]
    # Change summary, if any.
    if summary:
        lines += [_SUMMARY_HEADER, "", summary, ""]
    # Tier-1 result: a pass line, or each finding sorted by level.
    if not findings:
        lines += [
            "### Tier-1 checks",
            "",
            "✅ **Passed** — no dual-copy/cross-platform drift, no likely hardcoded "
            "credentials, no undefined names detected in the changed files, and no "
            "unattended-mutation-without-tests pattern.",
            "",
        ]
    else:
        lines += ["### Tier-1 findings (parity + secrets + undefined-names + unattended-mutation)", ""]
        for f in sorted(findings, key=lambda x: _LEVEL_ORDER.get(x["level"], 9)):
            icon = _LEVEL_ICON.get(f["level"], "•")
            lines += ["%s **%s — %s**" % (icon, f["level"].upper(), f["title"]), "", f["detail"], ""]
    # The panel sections.
    lines += _render_panel(review)
    lines += _render_state_panel(state_review)
    return "\n".join(lines)


def _find_marker_comment(pr):
    """Return our existing review comment on the PR, or None.

    Only a comment from an author with write access counts: anyone can comment
    on a public repo, and a copied marker plus head line would otherwise make
    AB skip the review as already current, or edit the wrong comment."""
    from pr_review_score import is_trusted_comment
    for c in pr.get_issue_comments():
        if PR_REVIEW_MARKER in (c.body or "") and is_trusted_comment(c):
            return c
    return None


# How many recently closed twin PRs to check.
_TWIN_MERGED_SCAN_LIMIT = 20   # bounded: newest-updated-first, so a real merge is near the front


def _twin_open_pr_touches(gh, twin_repo, twin_path, since=None):
    """Does an OPEN PR in `twin_repo` modify `twin_path` — OR did a RECENTLY
    MERGED one already land it? A merged twin PR means the drift is ALREADY
    resolved on the twin repo's default branch; only checking OPEN PRs meant
    the warning kept firing for hours after the twin PR merged (confirmed:
    cs#64 kept saying "twin NOT updated" for lm's sim-views.js long after
    lm#135 — the actual twin PR — merged and the fix was already on lm's
    main). ``since`` (the reviewed PR's own created_at, with a 1-day grace
    buffer) bounds the merged-PR scan to merges concurrent with or after this
    PR — an OLD merge touching the same path is unrelated history, not proof
    THIS drift was addressed, so it must not silently clear a real warning.

    Returns True/False, or None if the twin repo can't be reached (so the
    caller keeps the advisory rather than falsely clearing OR falsely
    warning)."""
    # Open the twin repo; unreachable means unknown.
    try:
        r = gh.get_repo(twin_repo)
    except Exception as e:  # noqa: BLE001
        logger.debug("pr_review twin-check: repo %s unreachable: %s", twin_repo, e)
        return None
    # True if any open PR there changes the twin file.
    try:
        for tpr in r.get_pulls(state="open"):
            try:
                for f in tpr.get_files():
                    if f.filename == twin_path:
                        return True
            except Exception:
                continue
        # No open PR touches it — check recently MERGED ones too (bounded,
        # newest-updated-first) before concluding the twin is un-updated.
        if since is not None:
            # PyGithub's tz-awareness has varied across versions — normalize
            # both sides to naive UTC before comparing so this never raises
            # "can't compare offset-naive and offset-aware datetimes" and
            # silently kills the whole twin check via the outer except.
            since_naive = since.replace(tzinfo=None) if since.tzinfo else since
            cutoff = since_naive - timedelta(days=1)
            # Check recent merged PRs after the cutoff for the same file.
            checked = 0
            for tpr in r.get_pulls(state="closed", sort="updated", direction="desc"):
                if checked >= _TWIN_MERGED_SCAN_LIMIT:
                    break
                checked += 1
                if not tpr.merged or not tpr.merged_at:
                    continue
                merged_at = tpr.merged_at.replace(tzinfo=None) if tpr.merged_at.tzinfo else tpr.merged_at
                if merged_at < cutoff:
                    continue
                try:
                    for f in tpr.get_files():
                        if f.filename == twin_path:
                            return True
                except Exception:
                    continue
    # Listing failed: unknown.
    except Exception as e:  # noqa: BLE001
        logger.debug("pr_review twin-check: listing PRs for %s failed: %s", twin_repo, e)
        return None
    # Nobody touched it.
    return False


def _twin_path_exists(gh, twin_repo, twin_path):
    """Does ``twin_path`` exist in ``twin_repo``? True / False / None (unknown).

    The dual-copy shapes are not file-for-file identical, so a twin advisory
    can name a path that simply has no counterpart. Escalating those to
    "twin NOT updated" produces a WARNING no PR can ever satisfy."""
    # Nothing to check: unknown.
    if not twin_repo or not twin_path:
        return None
    # Fetch the file; 404 means it does not exist, other errors are unknown.
    try:
        gh.get_repo(twin_repo).get_contents(twin_path)
        return True
    except Exception as e:  # noqa: BLE001
        if getattr(e, "status", None) == 404:
            return False
        logger.debug("pr_review twin-check: contents(%s:%s) failed: %s", twin_repo, twin_path, e)
        return None


def _resolve_cross_repo_twins(gh, findings, since=None):
    """Verify each cross-repo twin advisory against the OTHER repo.

    If a matching PR there already updates the twin file (open, OR merged
    since ``since``) → DROP the advisory (the pair IS in lockstep, no
    reminder needed). If NOT → escalate to a WARNING naming the file to
    update. If the twin repo can't be checked → leave the advisory as-is.
    Findings without a `twin` key pass through untouched; the key is stripped
    so the render/record layers never see it."""
    # Results, plus a cache of twin-file existence checks.
    out = []
    exists_cache = {}
    # Check each finding; those without a twin pass through.
    for f in (findings or []):
        twin = (f or {}).get("twin")
        if not twin:
            out.append(f)
            continue
        # Copy the finding and drop the twin key.
        f = dict(f)
        f.pop("twin", None)
        # A path with no counterpart cannot be "not updated in lockstep", and
        # scanning the twin repo's PRs for it would always come back False.
        # Say what is actually true instead, and keep it an advisory: for a
        # NEW shared file this is a genuine prompt to port it, and for a
        # standalone-only file it is a harmless note -- neither is a WARNING.
        key = (twin.get("repo", ""), twin.get("path", ""))
        if key not in exists_cache:
            exists_cache[key] = _twin_path_exists(gh, key[0], key[1])
        if exists_cache[key] is False:
            f["detail"] = ("`%s` does not exist in `%s`. Either this file is specific to "
                           "this shape of the module (the two copies are not file-for-file "
                           "identical), or it is new and still needs porting.\n\n"
                           % (key[1], key[0])) + f.get("detail", "")
            out.append(f)
            continue
        # Look for a matching PR in the twin repo.
        verdict = _twin_open_pr_touches(gh, twin.get("repo", ""), twin.get("path", ""), since=since)
        if verdict is True:
            # Twin is being updated in a matching PR — no warning needed.
            continue
        # No matching PR: raise it to a warning.
        if verdict is False:
            f["level"] = "warning"
            f["title"] = "twin NOT updated — " + f.get("title", "")
            f["detail"] = ("No open PR in `%s` touches `%s`. Update the twin in lockstep "
                           "(dual-copy INVARIANT), or open the matching PR.\n\n"
                           % (twin.get("repo", "?"), twin.get("path", "?"))) + f.get("detail", "")
            # EXTERNAL: the obligation lives in ANOTHER repo, so no edit to this
            # PR can discharge it. The remediation engine only rewrites files in
            # the PR's own checkout, so without this flag it spends every attempt
            # failing at something structurally impossible and then stamps
            # "manual intervention required" -- pointing the operator at this PR
            # when the action is actually to open one in `twin.repo`. The finding
            # still BLOCKS the merge (it is real); it just must not be treated as
            # in-repo remediable work. See should_remediate.
            f["external"] = True
        # verdict is None → unreachable: keep the original advisory unchanged.
        # Keep the finding.
        out.append(f)
    return out


# Marker that links a PR to the feature-drive issue it builds.
_FEATURE_DRIVE_MARKER_RE = re.compile(r"<!--\s*ab-feature-drive:\s*([^\s>]+)#(\d+)\s*-->")


def _automerge_decision(rec, changed_paths, config, pr_meta, state_flags=None, changed_files=None):
    """Pure function — the SINGLE choke point for whether the skeptical-review
    pipeline auto-approves + auto-merges a PR instead of waiting for a human.
    Returns (should_merge: bool, reason: str).

    THE INVARIANT THIS FUNCTION DELIBERATELY BREAKS: this module's own
    docstring (top of file) and routes.py's approve/merge routes say
    "AppBuilder never auto-approves"/"never auto-merges". This function is the
    deliberate exception.

    UPDATED 2026-08-29: containment used to be *who authored the PR* —
    pr_meta["is_feature_drive"] (the feature-drive marker) was what kept a
    human-authored PR structurally ineligible no matter how high its
    confidence. Now that more than one person works on this system, that's
    no longer sufficient on its own: pr_meta["base_ref"] must ALSO be in
    feature_automerge_target_branches (opt-in, defaults to empty — e.g.
    ["dev"]). A PR targeting main, or any branch not on that list, is
    blocked here regardless of author or confidence — combined with the
    feature_allowlist gate below (only small, additive diff shapes qualify
    unattended), this is what stands between "unattended merge" and "human
    required" for a human-authored PR now. is_feature_drive is still
    populated in pr_meta for logging/audit (which PRs were bot-authored vs
    human); it no longer gates this decision on its own.

    ALL conditions below are required; on ANY missing/ambiguous/unexpected
    input this returns (False, reason) — it must never accidentally return
    True. Every condition is independently gate-able (kill switches:
    feature_drive_enabled and feature_automerge_enabled; plus paused/
    blackout; plus a per-repo allowlist, a per-target-branch allowlist, and
    the feature_allowlist diff-shape gate).

    THE ONE RELAXATION (feature_automerge_docs_bypass_panel, default on): a
    diff PROVEN documentation-only skips the two panels' verdict/confidence
    gates. Docs are still reviewed and the review is still posted; they are
    just not held on a subjective accuracy judgement, since a .md edit cannot
    change runtime behaviour. Every containment gate — release branch (unless
    feature_automerge_allow_release_branch is on), release
    lock, opt-in lists, mergeable/draft/state, Tier-1 clean (secrets), boundary
    deny-list, allowlist — is unchanged and still applies to docs PRs.

    rec: state["pr_reviews"]["repo#num"] — panel_*/panel2_*/errors/warnings/
         merged/auto_merged.
    changed_paths: the PR's REAL changed-file list (pr.get_files() filenames)
                   — the boundary check is against the actual diff, never a
                   pre-build prediction.
    changed_files: normalised per-file records (see
                   feature_allowlist.files_from_pr_files) for the diff-shape
                   allowlist gate below; absent fails that gate closed.
    config: live config (feature_drive_enabled, feature_automerge_*,
            feature_boundaries).
    pr_meta: {"repo": str, "base_ref": str, "is_feature_drive": bool,
              "draft": bool, "state": "open"|"closed", "mergeable": bool|None,
              "head_sha": str|None — the PR's current head; when given, must
              match rec["head"] or this refuses (proves rec was written for
              THIS commit, not a stale/empty record — see PR #261 review)}.
    state_flags: {"paused": bool, "blackout": bool}.
    """
    # Default the optional inputs.
    state_flags = state_flags or {}
    pr_meta = pr_meta or {}

    # Already merged, by AB or by someone else: terminal state, nothing held.
    if rec.get("merged") or rec.get("auto_merged") or pr_meta.get("merged"):
        # Keep the literal (must equal _IDEMPOTENT_MERGED_REASON): the test execs this standalone.
        return False, "already merged (idempotent no-op)"
    if rec.get("human_override"):
        return False, "a human review override awaits a separate merge"
    # A durable hold or an in-flight local fix means the outcome is not settled.
    if rec.get("local_hold") or rec.get("local_in_flight"):
        return False, "local remediation has not completed"
    # An undispatched local wait (awaiting_local) only holds the head it was started
    # on: when its origin (auto_remediate_local_head) and the PR's current head are
    # both known and differ, it cannot block this newer head. Unknown dispatch and
    # local_unavailable hold across head changes, as before.
    _status = rec.get("auto_remediate_status")
    # Only the explicit origin counts: rec.head may be a later head than the one the
    # wait began on, so an absent origin is unknown and fails closed (refuse).
    _wait_origin = rec.get("auto_remediate_local_head")
    _stale_wait = bool(_status == "awaiting_local" and _wait_origin and pr_meta.get("head_sha")
                       and _wait_origin != pr_meta.get("head_sha"))
    if _status in ("dispatch_outcome_unknown", "local_unavailable") or (
            _status == "awaiting_local" and not _stale_wait):
        return False, "local remediation has not completed"
    if any(s in ("dispatch_outcome_unknown", "local_unavailable")
           for s in (rec.get("panel_status"), rec.get("panel2_status"))):
        return False, "local review requires human attention"

    # Both kill switches must be on, and the repo must be opted in.
    if not config.get("feature_drive_enabled", False):
        return False, "feature_drive_enabled is off"
    if not config.get("feature_automerge_enabled", False):
        return False, "feature_automerge_enabled is off"
    if pr_meta.get("repo") not in (config.get("feature_automerge_repos") or []):
        return False, "repo is not in feature_automerge_repos (opt-in, defaults to none)"
    # Structural refusal of the release branch, checked BEFORE the operator's
    # allowlist so a free-text field cannot override it. The allowlist is a
    # free-text box in Settings; both it and this function's docstring say
    # "NEVER main", but saying it is not enforcing it — typing "main" into that
    # box was enough to make an unattended merge onto the release branch
    # eligible.
    #
    # feature_automerge_allow_release_branch (default OFF) is the deliberate
    # opt-out, for a rapid-development phase where dev→qa→main should flow
    # without waiting on an owner click. It is a SEPARATE, explicit key on
    # purpose: re-using the free-text branch list would recreate exactly the
    # accident this guard was added to stop. Turning it on is not sufficient by
    # itself — the release branch must ALSO be listed in
    # feature_automerge_target_branches below, so unlocking the invariant and
    # choosing the branch remain two distinct, conscious acts.
    _base_ref = pr_meta.get("base_ref")
    _release_branches = {"main", "master", (config.get("default_branch") or "main")}
    _allow_release = bool(config.get("feature_automerge_allow_release_branch", False))
    if _base_ref in _release_branches and not _allow_release:
        return False, (f"target branch {_base_ref!r} is a release branch — never eligible for "
                       "auto-merge at any confidence, even if listed in "
                       "feature_automerge_target_branches (merges into it are owner-only). "
                       "Set feature_automerge_allow_release_branch=true to opt out.")

    # Manual release lock (Settings → "Release lock"). While a branch is locked,
    # AppBuilder keeps REVIEWING PRs but must not auto-merge into it: changes
    # stack up as open PRs so a human can finish testing/validation, and they
    # are processed on the next scan once the lock is released. Checked before
    # the target-branch allowlist so a locked branch holds even when it is
    # otherwise an eligible auto-merge target. Only auto-merge is held; humans
    # can still merge manually.
    if is_release_locked(_base_ref, config):
        return False, (f"target branch {_base_ref!r} is under a release lock — holding "
                       "(reviewed but not merged) until the lock is released")

    if _base_ref not in (config.get("feature_automerge_target_branches") or []):
        return False, ("target branch %r is not in feature_automerge_target_branches "
                        "(opt-in, defaults to none) — main (or any unlisted branch) is "
                        "never eligible, regardless of author or confidence" % _base_ref)

    # The PR must be ready, open and mergeable, and AppBuilder running normally.
    if pr_meta.get("draft"):
        return False, "PR is a draft"
    if (pr_meta.get("state") or "open") != "open":
        return False, "PR is not open"
    if pr_meta.get("mergeable") is not True:
        return False, "PR is not cleanly mergeable (conflicts / required checks / unknown)"
    if state_flags.get("paused"):
        return False, "AppBuilder is paused"
    if state_flags.get("blackout"):
        return False, "AppBuilder is in a blackout window"

    # PR #261 review finding (state-logic panel): the docs bypass below infers
    # "Tier-1 ran and found nothing" from rec.get("errors")/("warnings") being
    # 0 — which is indistinguishable from "Tier-1 never ran / rec is empty or
    # stale" (rec defaults to {} at the call site). Require POSITIVE proof the
    # record was actually written for the CURRENT head before any bypass logic
    # runs, rather than trusting the caller's "always fresh" convention alone.
    _head_sha = pr_meta.get("head_sha")
    if _head_sha and rec.get("head") != _head_sha:
        return False, ("no pre-review record for the current head yet — Tier-1/panel "
                        "results are stale or missing, not eligible for auto-merge")

    # Documentation-only diffs are REVIEWED but not ACCURACY-GATED (operator
    # policy). A docs edit cannot change runtime behaviour, so holding it
    # because a skeptical panel doubts a sentence's accuracy buys no safety and
    # costs a human round-trip. In practice this is also what held docs PRs
    # indefinitely: the panel penalised "intent fidelity" on promote PRs whose
    # generated body says "carries code only" while the diff is a README
    # rewrite — a critique the PR can never satisfy.
    #
    # This relaxes ONLY the two panels' subjective verdict/confidence. Every
    # containment gate still applies, above and below: release-branch refusal,
    # release locks, repo/target-branch opt-in, draft/open/mergeable, paused/
    # blackout, the Tier-1 clean gate (which is what catches a secret committed
    # into a .md), the boundary deny-list, and the allowlist itself. classify()
    # fails closed, so anything that cannot be PROVEN docs-only from the real
    # changed-file list keeps the full panel gate.
    docs_bypass = False
    if config.get("feature_automerge_docs_bypass_panel", True):
        _docs_verdict = feature_allowlist.classify(
            changed_files or [], config.get("feature_automerge_allowlist"))
        docs_bypass = (_docs_verdict.get("category") == feature_allowlist.DOCS_ONLY
                       and _docs_verdict.get("auto_approvable") is True)

    # THE SECOND RELAXATION (feature_automerge_promotion_confidence_bypass,
    # default on): a promotion/back-merge PR that BOTH panels Approve, with no
    # dissent and no finding of any kind, skips the confidence threshold — and
    # only that.
    #
    # This closes a genuine DEADLOCK, not a safety gate. The promotion guard in
    # pr_remediate (_promotion_evidence_is_actionable) deliberately refuses to
    # edit a promotion branch that carries no stated defect — that guard is what
    # stopped the 206-push-a-day livelock where AppBuilder invented edits purely
    # to chase a score. But refusing to edit and refusing to merge are the same
    # refusal applied twice: lm#1070 sat with panel 1 at 0.92, panel 2 at 0.8833,
    # zero findings, zero dissents, composite Approve, and a remediation path
    # that (correctly) declined to touch it. Nothing in the system could ever
    # move it, and it polled silently forever.
    #
    # A confidence number below the bar describes the REVIEWERS' certainty. On a
    # promotion PR there is nothing to act on: the diff is code the source branch
    # already reviewed and merged, the panels both Approve it, and AppBuilder is
    # structurally forbidden from changing it. Holding buys no safety — it only
    # withholds code that is already on dev from reaching qa.
    #
    # This does NOT lower feature_automerge_min_confidence for anything else. A
    # feature/bug PR, or a promotion PR carrying any finding, error or warning,
    # keeps the full threshold. Both panels must still have RUN and
    # returned Approve (the verdict block below is untouched), and every
    # containment gate above and below still applies: release-branch refusal,
    # release locks, repo/target-branch opt-in, draft/open/mergeable, paused/
    # blackout, Tier-1 clean, the boundary deny-list and the allowlist.
    #
    # A dissent is deliberately NOT disqualifying, and that is the whole point:
    # this predicate must be the exact COMPLEMENT of
    # _promotion_evidence_is_actionable, which decides whether remediation is
    # allowed to edit the branch. That guard looks only at verdicts and filed
    # findings — it ignores dissents entirely. The first cut of this bypass also
    # required zero dissents, which opened a second deadlock in the narrow gap
    # between the two: lm#1070 came back Approve/Approve, zero findings, one
    # dissent per panel, 0.8633 confidence. Remediation refused to touch it (no
    # stated defect) and the merge gate refused to clear it (a dissent), so it
    # was stuck exactly as before. A dissent with an Approve verdict and no filed
    # finding is an unrecorded minority opinion: it names nothing for an edit to
    # address, so holding on it can only ever produce a stall. Any condition
    # added here that the guardrail does not also treat as actionable re-opens
    # this same deadlock — test_promotion_confidence_bypass.py pins the pair.
    #
    # Inlined deliberately: test_feature_automerge_gate execs this function
    # standalone via ast, so it cannot reference module constants (that is why
    # the branch prefixes are literals here and not pr_remediate._PROMOTION_HEAD_RE).
    # test_promotion_confidence_bypass.py pins the two in agreement.
    promotion_bypass = False
    if config.get("feature_automerge_promotion_confidence_bypass", True) and not docs_bypass:
        try:
            _promo_head = str(rec.get("head_ref") or "")
            promotion_bypass = (
                (_promo_head.startswith("promote/") or _promo_head.startswith("backmerge/"))
                and not rec.get("panel_status") and not rec.get("panel2_status")
                and rec.get("panel_verdict") == "Approve"
                and rec.get("panel2_verdict") == "Approve"
                and int(rec.get("findings") or 0) == 0
                and int(rec.get("errors") or 0) == 0
                and int(rec.get("warnings") or 0) == 0)
        except Exception:  # noqa: BLE001 — must fail CLOSED, like every gate here
            promotion_bypass = False

    # Unless docs-only, both panels must have run and approved.
    if not docs_bypass:
        if rec.get("panel_status"):
            return False, "panel 1 (skeptical review) could not run"
        if rec.get("panel_verdict") != "Approve":
            return False, "panel 1 (skeptical review) did not Approve"
        if rec.get("panel2_status"):
            return False, "panel 2 (state-logic review) could not run"
        if rec.get("panel2_verdict") != "Approve":
            return False, "panel 2 (state-logic review) did not Approve"

    # Confidence threshold from config, default 1.0, kept within 0-1.
    threshold = config.get("feature_automerge_min_confidence")
    try:
        threshold = float(threshold) if threshold is not None else 1.0
    except (TypeError, ValueError):
        threshold = 1.0
    threshold = max(0.0, min(1.0, threshold))

    # Both panel confidences must meet it unless a bypass applies.
    conf1 = rec.get("panel_confidence")
    conf2 = rec.get("panel2_confidence")
    if not docs_bypass and not promotion_bypass:
        if conf1 is None or conf1 < threshold:
            return False, f"panel 1 confidence {conf1} is below the threshold {threshold:.2f}"
        if conf2 is None or conf2 < threshold:
            return False, f"panel 2 confidence {conf2} is below the threshold {threshold:.2f}"

    # Tier-1 errors or warnings block the merge.
    if config.get("feature_automerge_require_clean", True):
        if (rec.get("errors") or 0) > 0 or (rec.get("warnings") or 0) > 0:
            return False, "Tier-1 findings present (errors or warnings) — advisories alone are fine"

    # The diff must not touch a protected boundary path.
    hits = feature_boundary.boundary_hits(changed_paths or [], config.get("feature_boundaries") or [])
    if hits:
        ids = ", ".join(h.get("id", "?") for h in hits)
        return False, f"diff touches configured boundary path(s): {ids}"

    # DEFAULT-DENY allowlist (feature_allowlist) — the positive counterpart to
    # the boundary deny-list above. Even a fully-reviewed, boundary-clean, high-
    # confidence PR only auto-merges if its diff is one of the small, provably-
    # additive shapes the operator is willing to merge unattended (docs-only /
    # log-only / tooltip-only). Everything behaviour-changing routes to a human.
    # `changed_files` carries the per-file patch text this needs; when absent
    # (a caller that only has path strings) classify() fails closed. This gate
    # can only ever make auto-merge MORE restrictive.
    if config.get("feature_automerge_require_allowlist", True):
        verdict = feature_allowlist.classify(changed_files or [],
                                             config.get("feature_automerge_allowlist"))
        if not verdict.get("auto_approvable"):
            return False, "not on additive auto-approve allowlist: " + verdict.get("reason", "")

    # Docs-only: cleared, noting whether the panels ran.
    if docs_bypass:
        # PR #261 review finding (broad panel): don't claim "reviewed" when the
        # panel(s) could not actually run for this diff — surfaced in the merge
        # reason (persisted + shown on the PR) so a failed-panel docs auto-merge
        # is visibly distinguishable from a normal one, instead of both saying
        # "reviewed but not accuracy-gated".
        # A skipped panel 2 is waiting on panel 1, not a panel that failed to
        # run, but it did not review this diff either: say which panel did.
        if rec.get("panel_status") or rec.get("panel2_status") not in (None, "", "skipped"):
            _panel_note = ("panel could not run for this diff — Tier-1/boundary/allowlist "
                           "gates still applied")
        elif rec.get("panel2_status") == "skipped":
            _panel_note = ("reviewed by the skeptical panel only (the state-logic panel runs once "
                           "it Approves) and not accuracy-gated")
        else:
            _panel_note = "reviewed but not accuracy-gated"
        return True, ("cleared: documentation-only diff — %s "
                      "(panel verdict/confidence not required for docs), no boundary touched"
                      % _panel_note)

    # Promotion bypass: cleared, explaining any confidence shortfall.
    if promotion_bypass:
        # Deliberately NOT `min(conf1, conf2)` unguarded: the bypass does not
        # require a confidence to be present, and min(None, 0.88) is a TypeError
        # that would raise straight out of this "must never raise" gate.
        _c = [c for c in (conf1, conf2) if isinstance(c, (int, float))]
        # The reason string is persisted and posted on the PR, so it must not
        # assert a confidence deficit that does not exist: the bypass clears
        # promotion PRs regardless of score, and most of them actually meet the
        # threshold (live log showed "0.92 is below the 0.90 threshold").
        if not _c:
            return True, ("cleared: promotion PR — both panels Approve with no filed "
                          "finding; no panel confidence was reported")
        # Lowest reported confidence.
        _min = min(_c)
        if _min < threshold:
            # %.2f can round a genuinely-below score up to the threshold's own
            # rendering ("0.8967 is below the 0.90 threshold" printed as
            # "0.90 is below the 0.90 threshold" -- observed on ab#379).
            # Widen both to the first precision that actually distinguishes
            # them, so the sentence can never contradict itself.
            _dp = 2
            while _dp < 12 and ("%.*f" % (_dp, _min)) == ("%.*f" % (_dp, threshold)):
                _dp += 1
            if ("%.*f" % (_dp, _min)) == ("%.*f" % (_dp, threshold)):
                # Closer than any sane rendering can show. Say so in words
                # rather than print "X is below the X threshold".
                _gap = "fractionally below the %.2f threshold" % threshold
            else:
                _gap = "%.*f is below the %.*f threshold" % (_dp, _min, _dp, threshold)
            return True, ("cleared: promotion PR — both panels Approve with no filed "
                          "finding; min confidence %s, but the diff "
                          "is code the source branch already merged and remediation is barred "
                          "from editing it, so the deficit is unresolvable by any action "
                          "AppBuilder can take" % _gap)
        return True, ("cleared: promotion PR — both panels Approve with no filed "
                      "finding; min confidence %.2f >= threshold %.2f" % (_min, threshold))

    # Normal case: cleared at or above the threshold.
    score = min(conf1, conf2)
    return True, f"cleared: both panels Approve, min confidence {score:.2f} >= threshold {threshold:.2f}, no boundary touched"


# Hidden marker for the auto-merge line, and the "already merged" reason text.
_AUTOMERGE_NOTE_MARKER = "<!-- ab-automerge -->"
_IDEMPOTENT_MERGED_REASON = "already merged (idempotent no-op)"


def _automerge_note(reason, cleared):
    """The single markdown line telling a reader of the PR comment what the
    auto-merge gate decided, prefixed by a hidden marker so a later decision can
    find and replace it in place."""
    # Make the reason one line, then add the marker and icon.
    reason = " ".join(str(reason or "").split())   # one line: the replace is line-based
    head = "✅ **Auto-merge:**" if cleared else "\U0001F512 **Auto-merge held:**"   # ✅ / 🔒
    return "%s %s %s" % (_AUTOMERGE_NOTE_MARKER, head, reason)


def _update_automerge_comment(pr, key, note):
    """Best-effort: put `note` in AppBuilder's pre-review comment — replacing the
    existing auto-merge line, else appended at the END so the head marker and every
    other line (which the already-current check and _extract_summary read) stay
    byte-identical. No-op when there is no comment or it already says this."""
    try:
        # Need our review comment.
        comment = _find_marker_comment(pr)
        if comment is None:
            return
        # Already says this: nothing to do.
        body = comment.body or ""
        if note in body.splitlines():
            return
        # Replace the old auto-merge line, or append a new one, and save.
        if _AUTOMERGE_NOTE_MARKER in body:
            new_body = re.sub(r"^" + re.escape(_AUTOMERGE_NOTE_MARKER) + r".*$",
                              lambda _m: note, body, count=1, flags=re.M)
        else:
            new_body = body + "\n\n" + note
        comment.edit(new_body)
    except Exception as e:  # noqa: BLE001 - best-effort, like the rest of _maybe_auto_merge
        logger.warning("pr_review: could not update auto-merge note on %s: %s", key, e)


def _maybe_auto_merge(gh, repo, pr, config):
    """Called immediately after record_pr_review inside _review_one, so it
    always sees a fresh record. Evaluates _automerge_decision and, if it
    clears, performs the SAME approve+merge actions a human clicking the
    buttons would — via pr_actions.approve_pr/merge_pr, the shared
    implementation, so the merge_pr's own "must be approved" guard is
    satisfied honestly rather than bypassed. Best-effort: any error here is
    logged and swallowed — a failed auto-merge attempt leaves the PR exactly
    where a normal reviewed-but-not-yet-approved PR would be, safe for a
    human to pick up."""
    claimed, lock_id = False, None
    try:
        # Load the saved review record and the PR's changed files.
        key = "%s#%s" % (repo.full_name, pr.number)
        rec = (state.get("pr_reviews") or {}).get(key) or {}
        pr_files = list(pr.get_files())
        changed_paths = [f.filename for f in pr_files]
        changed_files = feature_allowlist.files_from_pr_files(pr_files)
        # Is this a feature-drive PR?
        marker_match = _FEATURE_DRIVE_MARKER_RE.search(pr.body or "")
        # GitHub computes mergeability ASYNCHRONOUSLY. Right after a PR opens (or
        # after any push — including one of our own remediation commits) the first
        # read is None, and _automerge_decision fails closed on "not True",
        # latching a misleading "not cleanly mergeable" hold on a PR that is in
        # fact clean. Resolve the ambiguity before deciding rather than after.
        mergeable = getattr(pr, "mergeable", None)
        if mergeable is None:
            try:
                from pr_actions import _wait_mergeable
                mergeable = _wait_mergeable(pr, timeout=10.0)
            except Exception:  # noqa: BLE001 — best effort; stay fail-closed
                mergeable = getattr(pr, "mergeable", None)
        # Facts about the PR for the decision.
        pr_meta = {
            "repo": repo.full_name,
            "base_ref": getattr(getattr(pr, "base", None), "ref", None),
            "is_feature_drive": bool(marker_match),
            "draft": bool(getattr(pr, "draft", False)),
            "state": (pr.state or "open"),
            "merged": bool(getattr(pr, "merged", False)),
            "mergeable": mergeable,
            # Proves `rec` was actually written for THIS commit (see the
            # head-freshness check in _automerge_decision) — PR #261 review finding.
            "head_sha": getattr(getattr(pr, "head", None), "sha", None),
        }
        # Paused/blackout flags, then the gate's decision.
        state_flags = {"paused": bool(state.get("paused")), "blackout": bool(state.get("blackout"))}
        should_merge, reason = _automerge_decision(rec, changed_paths, config, pr_meta, state_flags, changed_files)
        # "As close to 100% as possible BEFORE merging": _automerge_decision only
        # asks whether the PR is good ENOUGH (>= feature_automerge_min_confidence).
        # If AppBuilder still intends to raise the score further, merging now
        # throws that improvement away. Bounded by the remediation attempt
        # ceiling, so this can only defer a merge, never block it forever.
        if should_merge:
            # Ground truth beats opinion. The panels review the DIFF; they never
            # see whether the suite still passes. verify_fix runs the smoke test
            # before a push only when qa_enabled is on, and CI is the backstop
            # either way, so refuse to merge a head whose checks actually failed.
            #
            # Blocks on "failure" ONLY. "pending" and "unknown" are explicitly
            # allowed through: holding on them would gate every merge on checks
            # that may never post (a parked or check-less repo), which is the
            # deadlock class this file has already been bitten by twice. A real
            # failure is NOT auto-remediated from here (remediation is
            # panel-driven and refuses promotion heads); instead the hold is
            # escalated VISIBLY: the reason names the head and asks for a human,
            # and is posted to the PR comment once per head. The UI Fix button
            # (fix_one_pr) reads the same verdict and feeds it to the model.
            try:
                from pr_actions import head_ci_conclusion
                _ci_state, _ci_details = head_ci_conclusion(
                    repo.full_name, pr_meta.get("head_sha"),
                    config.get("GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN", ""))
            except Exception as e:  # noqa: BLE001 — never let this break a merge
                logger.warning("pr_review: CI check skipped for %s: %s", key, e)
                _ci_state, _ci_details = "unknown", ""
            # Checks never started (GitHub Actions outage): hold quietly and
            # re-run them once Actions is back, instead of asking a human.
            if _ci_state == "infra":
                import gh_actions_health
                should_merge = False
                down, why = gh_actions_health.outage(config)
                if not down:
                    n = gh_actions_health.rerun_infra_failed(
                        repo.full_name, pr_meta.get("head_sha"),
                        config.get("GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN", ""))
                    why = "GitHub Actions never started the checks; re-ran %d run(s)" % n
                reason = "waiting on GitHub Actions — %s" % why
            # Failing CI: hold the merge and ask for a human.
            if _ci_state == "failure":
                should_merge = False
                reason = ("CI is failing on head %s (%s) — needs human review: fix the "
                          "build (or click Fix); the merge resumes once checks pass"
                          % ((pr_meta.get("head_sha") or "?")[:8],
                             _ci_details or "see checks"))
        # Hold while AppBuilder is still improving the PR.
        if should_merge:
            try:
                import pr_remediate
                pending, why = pr_remediate.remediation_pending(rec, config, pr_files)
            except Exception as e:  # noqa: BLE001 — never let this break a merge
                logger.warning("pr_review: remediation_pending check skipped for %s: %s", key, e)
                pending, why = False, ""
            if pending:
                should_merge = False
                reason = ("holding the merge while AppBuilder improves this PR toward the "
                          "approval target — %s" % why)
        if not should_merge:
            # The scan runs every poll: record + log + edit the comment only when the
            # refusal reason CHANGED, so an operator can see why a high-confidence PR
            # wasn't merged without a write / log line / API call per poll.
            if reason != _IDEMPOTENT_MERGED_REASON and reason != rec.get("auto_merge_blocked_reason"):
                update_pr_review(repo.full_name, pr.number, auto_merge_blocked_reason=reason)
                logger.info("pr_review: auto-merge held for %s: %s", key, reason)
                _update_automerge_comment(pr, key, _automerge_note(reason, False))
            return
        # Admission: the decision above read a record and did network work, so a local
        # PR-fix marker may have appeared since. Take the shared nonblocking claim
        # (also held by fix_one_pr, whose _review_one therefore defers here; the next
        # scan retries) and keep it until approval and merge finish (see finally).
        from fix_engine import _claim_issue
        lock_id = "pr-fix:%s" % key
        if not _claim_issue(lock_id):
            logger.info("pr_review: auto-merge deferred for %s — a PR fix holds the claim", key)
            return
        claimed = True
        # Re-read the live record and re-run the whole gate (marker/hold, reviewed head,
        # eligibility). A missing record fails closed.
        rec = (state.get("pr_reviews") or {}).get(key)
        if not rec:
            logger.info("pr_review: auto-merge deferred for %s — no review record", key)
            return
        should_merge, reason = _automerge_decision(rec, changed_paths, config, pr_meta, state_flags, changed_files)
        if not should_merge:
            logger.info("pr_review: auto-merge no longer cleared for %s at admission: %s", key, reason)
            return
        try:
            pending, why = pr_remediate.remediation_pending(rec, config, pr_files)
        except Exception as e:  # noqa: BLE001 - preserve the existing best-effort policy
            logger.warning("pr_review: remediation_pending recheck skipped for %s: %s", key, e)
            pending = False
        if pending:
            logger.info("pr_review: auto-merge deferred for %s — %s", key, why)
            return
        # Read BEFORE the update below, which clears auto_merge_blocked_reason:
        # this must survive across polls to suppress a repeated refusal, and it
        # is deliberately a separate field for that reason.
        prior_refusal = rec.get("auto_merge_refusal")
        # Cleared: approve the PR, record it, and note it on the comment.
        logger.info("pr_review: auto-merging %s — %s", key, reason)
        approve_pr(gh, repo.full_name, pr.number, actor="ab-auto")
        try:
            approved = mark_pr_approved(repo.full_name, pr.number, True,
                                        expected_head=pr_meta.get("head_sha"))
        except ReviewPersistenceError:
            logger.warning("pr_review: auto-merge deferred for %s — review storage unavailable", key)
            return
        if not approved:
            logger.info("pr_review: auto-merge deferred for %s — review head changed", key)
            return
        update_pr_review(repo.full_name, pr.number, auto_merge_score=min(
            rec.get("panel_confidence") or 0.0, rec.get("panel2_confidence") or 0.0),
            auto_merge_reason=reason, auto_merge_blocked_reason=None)
        _update_automerge_comment(pr, key, _automerge_note(reason, True))
        # Merge, then record the result.
        status_code, result = merge_pr(gh, repo.full_name, pr.number,
                                       expected_head=pr_meta.get("head_sha"), fix_claimed=True)
        if status_code == 200 and result.get("status") == "success":
            update_pr_review(repo.full_name, pr.number, auto_merged=True,
                             auto_merge_refusal=None)
            logger.info("pr_review: auto-merge succeeded for %s", key)
        elif result.get("head_moved") or result.get("released_checks") or result.get("infra") or result.get("deferred"):
            # Not a refusal to record: the PR was blocked on a check that had
            # never reported because its workflow run was parked, and merge_pr
            # just released it. Stay quiet and let the next poll merge it --
            # recording this as auto_merge_refusal would suppress that retry.
            # "infra" and "deferred" likewise retry, while "head_moved" waits
            # for the scanner to review the new commit instead.
            logger.info("pr_review: auto-merge deferred for %s — %s",
                        key, result.get("message"))
        elif result.get("retryable") is False:
            # A policy refusal (branch protection, a ruleset, a token missing the
            # `workflow` scope). The PR has not changed, so re-attempting it on
            # every poll only reprints the same line -- which is how ab#192
            # recorded the SAME refusal five times inside forty seconds. Record
            # it once, using the same changed-reason guard the held path above
            # uses, and stay quiet until the reason actually changes.
            why = result.get("message") or str(result)
            update_pr_review(repo.full_name, pr.number, auto_merge_refusal=why)
            if why != prior_refusal:
                logger.warning("pr_review: auto-merge refused for %s — %s", key, why)
        # Any other failure is only logged.
        else:
            logger.warning("pr_review: auto-merge's own merge_pr call did not succeed for %s: %s",
                           key, result)
    # Unexpected error: log it; the PR stays for a human.
    except Exception as e:
        logger.exception("pr_review: auto-merge attempt failed for %s#%s: %s", repo.full_name, pr.number, e)
    finally:
        # Release only a claim this call took.
        if claimed:
            from fix_engine import _release_issue
            _release_issue(lock_id)


def _maybe_auto_remediate(gh, repo, pr, config):
    """Best-effort; returns True only when a remediation commit was actually
    pushed (which moves the head and invalidates everything computed above)."""
    try:
        # Hand off to pr_remediate.
        import pr_remediate
        pushed, _reason = pr_remediate.maybe_auto_remediate(gh, repo, pr, config)
        return bool(pushed)
    # Errors mean nothing was pushed.
    except Exception as e:
        logger.exception("pr_review: auto-remediate failed for %s#%s: %s", repo.full_name, pr.number, e)
        return False


def _maybe_auto_merge_ai_fix(gh, repo, pr, config):
    """Best-effort auto-merge for AI Fix PRs that passed CI.

    Guards gates (return False early):
      - feature_automerge_enabled must be True
      - state must not have 'paused' or 'blackout'
      - PR must not be draft/merged and must be 'open'
      - repo.full_name must be in feature_automerge_repos
      - base ref must be in feature_automerge_target_branches
      - Never merge into protected default/release branches unless allowed

    CI Check:
      - If mergeable is None, wait for mergeable via _wait_mergeable
      - Check CI via head_ci_conclusion
      - infra failure: handle gh_actions_health outage/rerun if not down
      - failure: if pr_auto_remediate_enabled, call _maybe_auto_remediate
      - pending: log and return False
      - success/none/unknown: may proceed

    Claim via fix_engine._claim_issue, call approve_pr and merge_pr.
    Returns True if merged cleanly, else False."""
    try:
        # Guard: feature_automerge_enabled must be True
        if not config.get("feature_automerge_enabled", False):
            logger.debug("pr_review: auto-merge disabled by config")
            return False

        # Guard: check module-level state (or explicit test override) for paused/blackout
        _cur_state = config.get("_state") if isinstance(config.get("_state"), dict) else state
        if _cur_state.get("paused") or _cur_state.get("blackout"):
            logger.debug("pr_review: auto-merge blocked by paused/blackout state")
            return False

        # Guard: PR must be open, not draft, not already merged
        if getattr(pr, "draft", False):
            logger.debug("pr_review: auto-merge blocked: PR is draft")
            return False
        if getattr(pr, "merged", False):
            logger.debug("pr_review: auto-merge blocked: PR already merged")
            return False
        if (pr.state or "open") != "open":
            logger.debug("pr_review: auto-merge blocked: PR not open")
            return False

        # Guard: repo must be in automerge whitelist
        allowed_repos = config.get("feature_automerge_repos") or []
        if repo.full_name not in allowed_repos:
            logger.debug("pr_review: auto-merge blocked: repo not in whitelist")
            return False

        # Guard: base ref must be in target branches
        base_ref = getattr(getattr(pr, "base", None), "ref", "")
        allowed_branches = config.get("feature_automerge_target_branches") or []
        if base_ref not in allowed_branches:
            logger.debug("pr_review: auto-merge blocked: base ref not in target branches")
            return False

        # Guard: protected branch check
        _allow_release = bool(config.get("feature_automerge_allow_release_branch", False))
        if base_ref in ("main", "master", "qa"):
            if not _allow_release:
                logger.debug("pr_review: auto-merge blocked: protected branch not allowed")
                return False
        if base_ref == repo.default_branch and not _allow_release:
            logger.debug("pr_review: auto-merge blocked: default branch not allowed")
            return False

        # Check mergeability - if None, wait for it
        if getattr(pr, "mergeable", None) is None:
            try:
                from pr_actions import _wait_mergeable
                mergeable = _wait_mergeable(pr, timeout=10.0)
            except Exception as e:
                logger.warning("pr_review: mergeable wait failed for %s#%s: %s", repo.full_name, pr.number, e)
                return False
        else:
            mergeable = pr.mergeable

        if mergeable is not True:
            logger.debug("pr_review: auto-merge blocked: PR not mergeable")
            return False

        # Check CI via head_ci_conclusion
        token = config.get("GITHUB_TOKEN") or config.get("github_token") or os.environ.get("GITHUB_TOKEN", "")
        try:
            from pr_actions import head_ci_conclusion
            _ci_state, _ci_details = head_ci_conclusion(repo.full_name, pr.head.sha, token)
        except Exception as e:
            logger.warning("pr_review: CI check failed for %s#%s: %s", repo.full_name, pr.number, e)
            return False

        if _ci_state == "infra":
            # Handle gh_actions_health outage/rerun if not down, holding until checks pass
            try:
                import gh_actions_health
                down, why = gh_actions_health.outage(config)
                if not down:
                    gh_actions_health.rerun_infra_failed(repo.full_name, pr.head.sha, token)
                logger.debug("pr_review: auto-merge held on GitHub Actions infra state: %s", why)
            except Exception as e:
                logger.warning("pr_review: infra handling failed for %s#%s: %s", repo.full_name, pr.number, e)
            return False

        if _ci_state == "failure":
            if config.get("pr_auto_remediate_enabled", False):
                logger.info("pr_review: CI failed for %s#%s, attempting remediation", repo.full_name, pr.number)
                _maybe_auto_remediate(gh, repo, pr, config)
            logger.debug("pr_review: auto-merge blocked: CI failure")
            return False

        if _ci_state == "pending":
            logger.debug("pr_review: auto-merge blocked: CI pending")
            return False

        # CI is clean (success/none/unknown) - proceed to merge
        # Claim pr-fix lock
        from fix_engine import _claim_issue, _release_issue
        lock_id = "pr-fix:%s#%s" % (repo.full_name, pr.number)
        if not _claim_issue(lock_id):
            logger.debug("pr_review: auto-merge blocked: could not claim lock")
            return False

        try:
            # Approve and merge the PR via shared pr_actions helpers
            approve_pr(gh, repo.full_name, pr.number, actor="ab-auto")
            status_code, result = merge_pr(
                gh, repo.full_name, pr.number, expected_head=pr.head.sha, fix_claimed=True
            )
            if status_code == 200 and isinstance(result, dict) and result.get("status") == "success":
                logger.info("pr_review: auto-merged AI Fix PR %s#%s", repo.full_name, pr.number)
                return True
            logger.warning("pr_review: auto-merge failed for %s#%s: %s", repo.full_name, pr.number, result)
            return False
        except Exception as e:
            logger.warning("pr_review: auto-merge exception for %s#%s: %s", repo.full_name, pr.number, e)
            return False
        finally:
            _release_issue(lock_id)
    except Exception as e:
        logger.exception("pr_review: auto-merge AI Fix failed for %s#%s: %s", repo.full_name, pr.number, e)
        return False


_LOCAL_REVIEW_RE = re.compile(r"<!--\s*ab-local-review:\s*(\{.*?\})\s*-->", re.DOTALL)
# PR authors with these permissions can push to dev directly (dev is not a
# protected branch), so an attestation they write grants nothing they lack.
_LOCAL_REVIEW_WRITERS = ("admin", "maintain", "write")


def local_review_desc(title, body):
    """Digest of the title and body a local review judged (scripts/local_review.py
    writes it into the marker; _local_review recomputes it from the PR).

    Every attestation marker is removed and line endings are normalised first,
    so the digest covers the whole body except the marker itself, and a
    GitHub web edit's CRLF does not change it."""
    def norm(text):
        """``text`` with markers removed, LF line endings and outer whitespace stripped."""
        text = _LOCAL_REVIEW_RE.sub("", text or "")
        return text.replace("\r\n", "\n").replace("\r", "\n").strip()
    raw = norm(title) + "\x00" + norm(body)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:12]


def _reject_local_review(pr, why):
    """Log why a local review attestation on ``pr`` is not used; the panels run as usual."""
    logger.info(f"pr_review: local review attestation on #{getattr(pr, 'number', '?')} not used: {why}")


def _local_review_author_ok(pr, repo):
    """Why ``pr``'s author may not attest, or "" when they may.

    The marker is not signed. It is trusted only as far as its writer could
    already skip review: the PR author must have write access to the repo
    (so could push straight to the unprotected dev branch), the PR must not
    come from a fork, and AB's own bug/feature branches never qualify, since
    their bodies hold LLM text a prompt-injected issue could steer into a
    forged marker. AB's own description rewrite strips markers
    (fix_pr_description)."""
    head = getattr(pr, "head", None)
    head_ref = str(getattr(head, "ref", "") or "")
    if head_ref.startswith(DEFAULT_AUTO_PREFIXES):
        return f"{head_ref!r} is an AppBuilder branch"
    head_repo = getattr(getattr(head, "repo", None), "full_name", None)
    if head_repo != getattr(repo, "full_name", None):
        return "the PR comes from another repository"
    login = getattr(getattr(pr, "user", None), "login", None)
    if not login:
        return "the PR author is unknown"
    try:
        perm = repo.get_collaborator_permission(login)
    except Exception as e:  # noqa: BLE001 -- any API failure means "not proven", so the panels run
        return f"could not read {login}'s permission: {e}"
    if perm not in _LOCAL_REVIEW_WRITERS:
        return f"{login} has {perm!r} access, not write"
    return ""


def _local_review_base_open(repo, base):
    """"" when GitHub shows ``base`` unprotected, else why the marker is refused.

    The unsigned marker is trusted only because a writer could push to an
    unprotected base directly anyway; once the branch gains protection (or a
    ruleset) that no longer holds, so the panels run again. An API error fails
    closed."""
    try:
        protected = repo.get_branch(base).protected
    except Exception as e:  # noqa: BLE001 -- any API failure means "not proven", so the panels run
        return f"could not read protection of {base!r}: {e}"
    return f"base {base!r} is protected on GitHub" if protected is not False else ""


def _local_review_merge_base_ok(repo, base, head_sha, merge_base):
    """"" when GitHub's merge base of ``base`` and the head is the attested
    one (the diff the panels saw), else why the marker is refused. An API
    error fails closed."""
    try:
        actual = repo.compare(base, head_sha).merge_base_commit.sha
    except Exception as e:  # noqa: BLE001 -- any API failure means "not proven", so the panels run
        return f"could not read the merge base with {base!r}: {e}"
    return "" if merge_base and actual == merge_base else f"merge base {actual[:8]} is not the attested one"


def _attested_panel(panel):
    """A panel's attested (confidence, seats) when it is a valid Approve, else None."""
    if not isinstance(panel, dict) or panel.get("verdict") != "Approve":
        return None
    conf, seats = panel.get("confidence"), panel.get("seats")
    if isinstance(conf, bool) or not isinstance(conf, (int, float)) or not 0 <= conf <= 1:
        return None
    if not isinstance(seats, list) or not all(isinstance(s, str) for s in seats):
        return None
    return conf, seats


def _local_review(pr, head_sha, config, repo, force=False):
    """(review, state_review) from a local review attested in the PR body, or None.

    scripts/local_review.py --gate writes ``<!-- ab-local-review: {...} -->`` when
    both of AB's panels Approve a clean committed head. Used only when the head
    it names is exactly ``head_sha`` (a rebase or new push voids it), its
    ``desc`` matches local_review_desc of the PR's current title and body, the
    author passes _local_review_author_ok, GitHub shows the base unprotected
    (_local_review_base_open), the attested base branch and merge base are
    the PR's current ones (_local_review_merge_base_ok), and the PR targets an allowed
    non-release branch (default dev, never the repo's default branch), and
    the review is not a forced Reprocess; AB then skips its paid re-review. Only the last marker in the body counts. Result dicts use the
    keys of _skeptical_review / _state_logic_review (verdict, confidence, critique).
    """
    markers = _LOCAL_REVIEW_RE.findall(getattr(pr, "body", "") or "")
    if not markers:
        return None
    if force:
        # Reprocess promises fresh panels, so an attestation never stands in for them.
        _reject_local_review(pr, "Reprocess asked for the panels to run")
        return None
    if not config.get("pr_review_trust_local_review", True):
        _reject_local_review(pr, "pr_review_trust_local_review is off")
        return None
    try:
        att = json.loads(markers[-1])
    except ValueError:
        _reject_local_review(pr, "marker is not valid JSON")
        return None
    if not isinstance(att, dict):
        _reject_local_review(pr, "marker is not an object")
        return None
    # Release branches (main, master, qa, staging, release, next, the default branch) never take it.
    base = str(getattr(getattr(pr, "base", None), "ref", "") or "").strip().lower()
    dev = str(config.get("dev_branch") or "dev").lower()
    # Only the literal built-in "dev" is dropped. The configured default and dev
    # branches, the repo's default branch and every operator-protected branch
    # stay excluded, so a dev_branch named like a release branch keeps it out.
    release = {n for n in DEFAULT_PROTECTED if n != "dev"}
    release |= {n.lower() for n in parse_names(config.get("protected_branches"))}
    for name in (getattr(repo, "default_branch", None), config.get("default_branch")):
        release.add(str(name or "").strip().lower())
    if dev in DEFAULT_PROTECTED and dev != "dev":
        release.add(dev)
    allowed = {n.lower() for n in (parse_names(config.get("pr_review_local_review_branches")) or ["dev"])}
    if base in release or base not in allowed:
        _reject_local_review(pr, f"base {base!r} is not an allowed review branch")
        return None
    # The panels judged the diff against this base; a retargeted PR is a different diff.
    if str(att.get("base") or "").lower() != base:
        _reject_local_review(pr, f"attested base {att.get('base')!r} is not the PR's base {base!r}")
        return None
    if att.get("head") != head_sha:
        _reject_local_review(pr, f"attested head {str(att.get('head'))[:8]} is not the current head {head_sha[:8]}")
        return None
    # The panels judge the description too, so it must be the one reviewed.
    if att.get("desc") != local_review_desc(getattr(pr, "title", ""), getattr(pr, "body", "")):
        _reject_local_review(pr, "the PR title or body differs from the one reviewed")
        return None
    why = (_local_review_author_ok(pr, repo) or _local_review_base_open(repo, base)
           or _local_review_merge_base_ok(repo, base, head_sha, att.get("merge_base")))
    if why:
        _reject_local_review(pr, why)
        return None
    p1, p2 = _attested_panel(att.get("panel1")), _attested_panel(att.get("panel2"))
    if not (p1 and p2):
        _reject_local_review(pr, "a panel is not an Approve with a confidence in 0..1")
        return None
    logger.info("pr_review: using local review attestation for #%s at %s (panels not re-run)",
                pr.number, head_sha[:8])

    def as_review(panel):
        """A panel's attested result in the shape of _skeptical_review's dict."""
        conf, seats = panel
        return {"verdict": "Approve", "confidence": conf, "attested": True,
                "critique": f"Reviewed locally by {', '.join(seats)} (attested, not re-run)"}
    return as_review(p1), as_review(p2)


def _attestation_still_holds(prior, pr, head_sha, config, repo):
    """False when the cached panel results came from a local review attestation
    (the persisted ``panel_attested`` flag, never the critique text) that no
    longer holds (PR retargeted, branch protected, author's access or the trust
    knob changed), so the cached head must not skip the panels."""
    if prior.get("panel_attested") is not True:
        return True
    return _local_review(pr, head_sha, config, repo) is not None


def _review_one(gh, repo, pr, config, force=False):
    """force=True (the "Reprocess" button) bypasses the already-current cache
    check below and regenerates the comment + panel(s) even when the head SHA
    hasn't changed since the last scan — for when the underlying code (a repo
    twin, a route the panel couldn't see) changed without this PR's own head
    moving, or the operator just doesn't want to wait for the next poll cycle."""
    # Skip drafts.
    if getattr(pr, "draft", False):
        return  # skip WIP drafts
    # Skip AppBuilder's OWN AI-fix PRs — they were already vetted by the fix panel
    # when it opened them; pre-reviewing them is redundant and clutters the bot's
    # own fix backlog. Signals: title "AI Fix #N" and head branch "bug/..."
    # (fix_engine.create_pull, via branch_policy.auto_branch_name("bug", ...)).
    # AppBuilder commits under the operator's token, so author can't distinguish
    # it — use the title/branch signal.
    # DELIBERATELY does not match feature_build.py's PRs ("AI Feature #N" /
    # "ai-feature/...") — those have NOT been vetted by any panel yet (the
    # build agent has no reviewer), so they MUST fall through to a real
    # review here. Do not widen this prefix (e.g. to match both kinds) without
    # checking test_pr_review_own_pr_skip.py — a match here silently disables
    # review for the entire feature auto-drive pipeline, with no error anywhere.
    _title = pr.title or ""
    _head_ref = getattr(getattr(pr, "head", None), "ref", "") or ""
    if _title.startswith("AI Fix #") or _head_ref.startswith(AUTO_BRANCH_PREFIXES_BY_KIND["bug"]):
        # Try to auto-merge AI Fix PRs that passed CI
        try:
            _maybe_auto_merge_ai_fix(gh, repo, pr, config)
        except Exception as e:
            # Wrap in try/except so _review_one never crashes
            logger.warning("pr_review: auto-merge AI Fix failed for %s#%s: %s", repo.full_name, pr.number, e)
        logger.info("pr_review: skipping AppBuilder's own fix PR %s #%s", repo.full_name, pr.number)
        return
    # The commit under review.
    head_sha = pr.head.sha
    # Each stage announces itself so the Active Tasks card shows real progress
    # instead of one opaque "scanning open PRs" line for the whole cycle. The
    # task_id is constant ("PRReview"); set_task_step is a no-op when the review
    # is invoked outside the scan loop (Reprocess/Fix buttons).
    def _step(what, stage=None):
        """Show the current review stage (and its pipeline step) on the Working on now card."""
        set_task_step("PRReview", "%s #%s — %s" % (repo.full_name, pr.number, what), stage=stage)
    # Compute findings every scan (cheap, deterministic, no LLM) so the UI
    # 'PRs Reviewed' list stays populated even after a restart. The COMMENT +
    # status are only (re)posted when the head SHA changed — dedup keeps us from
    # spamming, but we still RECORD the review below regardless.
    _step("fetching changed files", stage="triage")
    # Run the deterministic Tier-1 checks on the changed files.
    files = list(pr.get_files())
    changed = [f.filename for f in files]
    _step("checking twin/repo parity across %d file(s)" % len(changed))
    findings = check_parity(repo.full_name, changed)
    findings = _resolve_cross_repo_twins(gh, findings, since=getattr(pr, "created_at", None))
    _step("scanning for committed secrets")
    findings += check_secrets(files)
    _step("checking for missing tooltips")
    findings += find_missing_tooltips_in_files(files)
    _step("checking for undefined names")
    _undef_findings, _undef_verified = check_undefined_names_verified(repo, files, head_sha)
    findings += _undef_findings
    _step("checking for unattended mutation")
    findings += check_unattended_mutation(files)
    _step("checking fleet code rules (vault, storage, deps, docstrings, JS syntax)")
    findings += _fleet_findings(repo, files, head_sha, _head_ref, config)
    # The whole review transaction (preflight, panels, comment, final strict record) runs under
    # the per-PR review claim, so another scan or Reprocess cannot change this PR's checkpoint,
    # head or receipts meanwhile. The claim is released before remediation and merge, which
    # take their own claims.
    with pr_panel_receipts.review_claim(repo.full_name, pr.number):
        # Reconcile BOTH ordinary panel scopes by status, on every scan (force, head or
        # body changes included). A running, unreachable or unknown panel blocks dispatch.
        if pr_panel_receipts.preflight(repo.full_name, pr.number, head_sha):
            logger.warning("pr_review: %s PR #%s held: a panel receipt is unresolved (no dispatch)",
                           repo.full_name, pr.number)
            return
        # Identity of every input this review judges (head, title, body, base sha/ref). A stored
        # result is reused only if it was produced from these same inputs (see already_current).
        _review_identity = pr_panel_receipts.identity(pr, head_sha)
        # Find our comment and decide whether it is already up to date.
        existing = _find_marker_comment(pr)
        _desc = _desc_digest(pr)
        _prior_review = (state.get("pr_reviews") or {}).get("%s#%s" % (repo.full_name, pr.number)) or {}
        _prior_queued = is_queued_for_retry_stale(_prior_review, head_sha)
        # Journal rows of both panels: none means nothing is staged; all done means a reconciled result.
        _receipt_rows = pr_panel_receipts.pending_rows(repo.full_name, pr.number)
        # True when this head's automatic panel retries are used up (MAX_AUTO_QUEUE_RETRIES).
        # Only then may the cache reuse staged results, so an exhausted head stops re-running.
        _retry_exhausted = (bool(_prior_review.get("head") == head_sha
                                 and "queue_for_retry" in (_prior_review.get("panel_status"),
                                                           _prior_review.get("panel2_status"))
                                 and int(_prior_review.get("queue_retry_count") or 0)
                                 >= MAX_AUTO_QUEUE_RETRIES))
        if (not force and _prior_review.get("head") == head_sha
                and any(s in ("dispatch_outcome_unknown", "local_unavailable")
                        for s in (_prior_review.get("panel_status"), _prior_review.get("panel2_status")))
                # A tracked request that status reconciled to done is not "needs human attention".
                and not (_receipt_rows and all("result" in row for row in _receipt_rows))):
            logger.warning("pr_review: %s PR #%s held: local review requires human attention",
                           repo.full_name, pr.number)
            return
        already_current = ((not force) and not _prior_queued and bool(existing)
                           and ("<!-- head: %s -->" % head_sha) in (existing.body or "")
                           and _desc_is_current(existing.body if existing else "", _desc)
                           # An attested result is reused only while its attestation still holds.
                           and _attestation_still_holds(_prior_review, pr, head_sha, config, repo)
                           # A comment alone never authorises reuse: the durable record must match this
                           # head, with no staged aggregate and no pending journal rows. Exhausted
                           # retries are the one exception, and only for identical input (below).
                           and _prior_review.get("head") == head_sha
                           # Always: the stored verdict must have judged these same inputs (title, body and
                           # base changes included). A legacy record with no identity is re-reviewed once.
                           and _prior_review.get("review_identity") == _review_identity
                           # Staged aggregates (not journal rows) may be cached only when every
                           # entry was staged for this exact input.
                           and (not _prior_review.get("panel_receipts")
                                or (_retry_exhausted
                                    and all(entry.get("identity") == _review_identity
                                            for entry in _prior_review["panel_receipts"].values())))
                           # Pending journal rows may be cached only when all are terminal.
                           and (_receipt_rows == []
                                or (_retry_exhausted
                                    and _receipt_rows is not None
                                    and all("result" in row for row in _receipt_rows))))
        if (not force) and existing and not _prior_queued and not already_current \
                and ("<!-- head: %s -->" % head_sha) in (existing.body or ""):
            logger.info("pr_review: %s PR #%s re-reviewing — head unchanged but the PR "
                        "description was edited (the panel judges description vs diff)",
                        repo.full_name, pr.number)
        # Log why we are retrying, or that retries are used up.
        if _prior_queued and not force:
            logger.info("pr_review: %s PR #%s retrying — prior scan queued for retry (panel unavailable)",
                        repo.full_name, pr.number)
        elif not force and not _prior_queued and (
            _prior_review.get("head") == head_sha
            and (_prior_review.get("panel_status") == "queue_for_retry"
                 or _prior_review.get("panel2_status") == "queue_for_retry")
        ):
            # Automatic retry budget (MAX_AUTO_QUEUE_RETRIES) is exhausted for this
            # head — stop re-running the LLM panel every poll cycle. Waits for a
            # human to Approve (accept the single-reviewer result) or click
            # Reprocess (bypasses this via force=True) before trying again.
            logger.info(
                "pr_review: %s PR #%s — automatic retries exhausted after 'panel "
                "unavailable' (%s/%s); awaiting human Approve or Reprocess.",
                repo.full_name, pr.number,
                _prior_review.get("queue_retry_count") or 0, MAX_AUTO_QUEUE_RETRIES)
        # Up to date: reuse the summary and panel results from last time.
        if already_current:
            # Recover the previously-generated summary from the comment — no LLM call
            # on a cached re-scan / post-restart.
            # Triage, review and the comment were done on an earlier scan of this head.
            _step("unchanged since last review — reusing cached panel results", stage="review")
            _step("unchanged since last review — reusing cached result", stage="pr")
            summary = _extract_summary(existing.body if existing else "")
            # Mark it as a cache hit.
            action = "cached"
            # Recover the last persisted panel result(s) rather than leaving `review`/
            # `state_review` unset. NOTE: `review` used to be referenced UNCONDITIONALLY
            # below (in the record_pr_review call) but was only ever assigned in the
            # `else` branch — every cached re-scan (i.e. most polls, since a PR's head
            # rarely changes between cycles) raised NameError here, silently swallowed
            # by scan_open_prs' broad except. That meant record_pr_review never
            # actually ran on a cache hit despite the comment below claiming it always
            # persists — this recovery is the fix, not just a null-init, so a cache hit
            # re-persists the SAME panel verdict instead of erasing it to blank.
            _prior = (state.get("pr_reviews") or {}).get("%s#%s" % (repo.full_name, pr.number)) or {}
            review = ({"status": _prior["panel_status"]} if _prior.get("panel_status") else
                      {"verdict": _prior.get("panel_verdict"), "confidence": _prior.get("panel_confidence"),
                       "critique": _prior.get("panel_critique"),
                       "attested": _prior.get("panel_attested") is True}) if _prior.get("panel_verdict") or _prior.get("panel_status") else None
            # Same recovery for the second (state-logic) panel — without this, a
            # cached re-scan would call record_pr_review with review2=None and
            # silently wipe the panel2_* fields a real scan had just persisted.
            state_review = ({"status": _prior["panel2_status"]} if _prior.get("panel2_status") else
                            {"verdict": _prior.get("panel2_verdict"), "confidence": _prior.get("panel2_confidence"),
                             "critique": _prior.get("panel2_critique")}) if _prior.get("panel2_verdict") or _prior.get("panel2_status") else None
        else:
            # New/changed head: generate the plain-language change summary (LLM,
            # best-effort) and run the skeptical reviewer panel(s) (the unified
            # bug/feature confidence engine, advisory-only) — then (re)post the
            # comment + status. All per-head, not per-cycle, to bound LLM cost.
            #
            # Test-regression check goes here too (not in the unconditional block
            # above with the cheap static checks) — it actually clones + runs the
            # test suite, so it must only fire on a genuine head change, never on
            # every poll of an unchanged PR. OFF by default
            # (pr_test_regression_enabled); see check_test_regressions.py.
            token = config.get("GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
            # The Tests step only when the (default-off) regression check really runs.
            _step("running test-regression check",
                  stage="tests" if config.get("pr_test_regression_enabled", False) else None)
            findings += check_test_regressions(repo, pr, config, token)
            # LLM change summary and both review panels.
            _step("summarising the change (LLM)", stage="review")
            summary = _summarize_changes(pr, files, config, repo=repo)
            _step("running the skeptical reviewer panel (LLM)")
            attested = _local_review(pr, head_sha, config, repo, force=force)
            if attested:
                review, state_review = attested
            else:
                # Each terminal panel result is durably checkpointed before its receipts are
                # consumed; a staged checkpoint is reused even on force. The claim is already held.
                ident = _review_identity
                review = pr_panel_receipts.run_panel(
                    repo.full_name, pr.number, 1, ident,
                    lambda scope: _skeptical_review(pr, files, config, repo=repo, head_sha=head_sha, gh=gh,
                                                    undefined_verified=_undef_verified, scope=scope),
                    force=force)
                _step("running the state-logic reviewer panel (LLM) if panel 1 approved")
                state_review = _state_panel_after(
                    review, pr, files, config, repo=repo, head_sha=head_sha,
                    runner=lambda: pr_panel_receipts.run_panel(
                        repo.full_name, pr.number, 2, ident,
                        lambda scope: _state_logic_review(pr, files, config, repo=repo, head_sha=head_sha,
                                                          scope=scope),
                        force=force))
            # Build the comment text.
            _step("rendering and posting the review comment", stage="pr")
            body = _render(findings, head_sha, summary, review=review, state_review=state_review,
                           base_ref=getattr(getattr(pr, "base", None), "ref", "") or "",
                           head_ref=_head_ref,
                           default_branch=getattr(repo, "default_branch", "") or "",
                           desc_digest=_desc)
            # Update our comment, or post a new one.
            if existing:
                try:
                    existing.edit(body)
                    action = "updated"
                except Exception as e:  # noqa: BLE001
                    # The comment was deleted between _find_marker_comment() and
                    # here (a human tidying the PR, or an operator busting the
                    # review cache). A 404 from edit() used to propagate and abort
                    # this PR's whole review — including record_pr_review — so the
                    # PR fell out of the queue entirely and looked "stuck" with no
                    # comment and no state. Re-post instead.
                    if "404" not in str(e):
                        raise
                    logger.info("pr_review: %s PR #%s — review comment vanished; re-posting",
                                repo.full_name, pr.number)
                    pr.create_issue_comment(body)
                    action = "re-created"
            else:
                pr.create_issue_comment(body)
                action = "created"
            # Informational, NON-blocking status. Always 'success' so it can never block
            # a merge (the human is the gate); the count rides the description.
            # Best-effort: needs statuses:write — if absent, the comment still posts.
            try:
                n = len(findings)
                desc = "no parity issues" if n == 0 else "%d parity finding(s) — see review comment" % n
                repo.get_commit(head_sha).create_status(
                    state="success", context=STATUS_CONTEXT, description=desc[:140])
            except Exception as e:  # noqa: BLE001
                logger.info("pr_review: status check skipped (%s) — token likely lacks statuses:write", e)
        # Always persist for the UI 'PRs Reviewed' filter (survives restarts). The
        # panel result rides along so the advisory verdict/confidence shows in
        # AppBuilder's own PR list, not only in the GitHub comment. state_review (the
        # state-logic panel) is ALSO persisted now (panel2_* fields, app_state.py) —
        # feature auto-drive's auto-merge gate requires BOTH panels to clear, and
        # this fixes the pre-existing gap where that panel's verdict was invisible
        # in AppBuilder's own UI for every PR, not just feature-built ones.
        record_pr_review(repo.full_name, pr.number, pr.title, pr.html_url, findings, head_sha,
                         summary=summary, review=review, review2=state_review,
                         base_ref=getattr(getattr(pr, "base", None), "ref", "") or "",
                         head_ref=_head_ref, config=config, strict=True,
                         review_identity=_review_identity)
        # Log the outcome unless it was a cache hit.
        if action != "cached":
            logger.info("pr_review: %s PR #%s reviewed (%d findings, comment %s)",
                        repo.full_name, pr.number, len(findings), action)
    # The review claim is released here: remediation and merge take their own claims.
    # Runs on EVERY scan (not just non-cached ones) — a PR whose panels only
    # just cleared the confidence bar via the LAST scan's record shouldn't
    # have to wait for its head to move again before being picked up. Inert
    # unless feature_automerge_enabled AND the repo is in
    # feature_automerge_repos AND the PR's target branch is in
    # feature_automerge_target_branches (see _automerge_decision's own
    # docstring for the full gate list) — a no-op read+return for every PR
    # targeting main or any other non-allowlisted branch.
    # ORDER MATTERS: remediate FIRST, then consider merging.
    #
    # These two used to run the other way round, which quietly defeated the
    # whole point of remediation: the merge gate's threshold
    # (feature_automerge_min_confidence, e.g. 0.90) is LOWER than the
    # remediation target (pr_remediate_target_score, 0.95), so any PR good
    # enough to merge was merged on the spot and the remediation pass that
    # would have carried it closer to 100% never got to run. AppBuilder's job
    # is to raise a PR's approval score as far as it can BEFORE merging it, not
    # to merge it the moment it becomes merely acceptable.
    #
    # When remediation actually pushes a commit, the head has moved: every
    # finding, panel verdict and mergeability answer computed above now
    # describes the PREVIOUS commit. Merging on that stale record would merge
    # code no panel has seen. Skip the merge this cycle — the push re-triggers
    # a full review, and the merge is reconsidered against the new head.
    _step("checking whether the findings need an automatic fix")
    if _maybe_auto_remediate(gh, repo, pr, config):
        logger.info("pr_review: %s #%s — remediation pushed a fix; deferring the auto-merge "
                    "decision to the re-review of the new head", repo.full_name, pr.number)
        return
    # Nothing pushed: consider merging.
    # No Merge stage here: _maybe_auto_merge is often a no-op (allowlist, holds).
    _step("checking CI and whether it can auto-merge")
    _maybe_auto_merge(gh, repo, pr, config)


def reprocess_one_pr(repo_full_name, number, config=None):
    """Entry point for the UI's per-PR "Reprocess" button (routes.py
    /api/pr-review/reprocess) — immediately re-runs the full pre-review for
    ONE PR, bypassing the head-SHA cache (see _review_one's force= param), so
    the operator doesn't have to wait for the next poll cycle. Raises on a
    genuine failure (bad token/repo/PR number) so the caller can surface it;
    a per-check internal error still degrades gracefully same as scan_open_prs
    (best-effort findings/panels), because it shares _review_one's own
    exception handling for those.

    Deliberately does NOT check pr_review_enabled — a manual reprocess is an
    explicit operator action, not the background poll, so it should work even
    if the operator hasn't (or doesn't want to) turn on the automatic scan.
    """
    # Need a GitHub token.
    config = config or load_config()
    token = config.get("GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise RuntimeError("No GitHub token configured")
    # Fetch the PR and review it now, ignoring the cache.
    from github import Github
    gh = Github(token)
    repo = gh.get_repo(repo_full_name)
    pr = repo.get_pull(int(number))
    _review_one(gh, repo, pr, config, force=True)


_LOCAL_OUTCOME_STATUSES = ("awaiting_local", "dispatch_outcome_unknown", "local_unavailable")


def _pool_status(exc):
    """Map a LmPoolUnavailable exception to its durable status string."""
    import llm_client  # lazy, like the other LLM imports here
    if isinstance(exc, llm_client.LmPoolDeferred):
        return "awaiting_local"
    if isinstance(exc, llm_client.LmPoolDispatchUnknown):
        return "dispatch_outcome_unknown"
    return "local_unavailable"


class _FixMarker:
    """The durable in-flight marker of one PR fix (see pr_local_hold).

    The caller must hold the shared ``pr-fix:<repo>#<n>`` claim. ``begin`` saves the
    marker BEFORE any fix LLM call and raises when a hold or marker already exists,
    the record is missing, or the save fails, so the caller never dispatches then.
    ``finish`` ends it: no status clears it (a known outcome); a status records a
    local outcome. An exception of unknown outcome must skip ``finish`` so the marker
    stays and the PR fails closed.
    """

    def __init__(self, repo, number, used_model_out):
        """Remember the PR and the dict that reports the outcome to the caller."""
        self.repo, self.number, self.out, self.id = repo, number, used_model_out, None
        # Set when an exception of unknown outcome escapes: the marker must then stay.
        self.failed = False

    def begin(self, head):
        """Persist the marker for the freshly fetched ``head``; raise on refusal."""
        import pr_local_hold
        self.id = pr_local_hold.begin_pr_fix(self.repo, self.number, head)
        # fix_one_pr's caller records the head the fix really ran against.
        self.out["local_dispatch_head"] = head

    def finish(self, status=None):
        """End the marker with ``status`` (None clears it); a no-op when not begun."""
        if self.id is None:
            return
        import pr_local_hold
        try:
            pr_local_hold.finish_pr_fix(self.repo, self.number, self.id, status)
        except Exception:
            # The begin marker is already durable, so after a failed save a hold is still
            # represented (an in-flight marker reads as unknown). A deferred wait is not,
            # so awaiting_local is not marked managed and the caller's legacy write runs.
            if status in ("dispatch_outcome_unknown", "local_unavailable"):
                self.out["local_hold_managed"] = True
            raise
        self.id = None
        if status in _LOCAL_OUTCOME_STATUSES:
            # The outcome (hold or deferred wait) was saved durably: the caller must not
            # also write a legacy status, which an acknowledgement could not clear or
            # which could resurrect a stale wait.
            self.out["local_hold_managed"] = True

    def finish_from_out(self):
        """Finish with the local outcome the fix reported in ``used_model_out``, if any."""
        status = self.out.get("local_dispatch_status")
        self.finish(status if status in _LOCAL_OUTCOME_STATUSES else None)


def fix_pr_description(repo_full_name, number, config=None, used_model_out=None):
    """Repair a PR's description, serialised on the shared ``pr-fix`` claim.

    See _fix_pr_description_locked for the contract. ``used_model_out`` (optional)
    receives ``local_dispatch_status`` / ``local_dispatch_head`` for a local outcome.
    """
    from fix_engine import _claim_issue, _release_issue
    # The same claim fix_one_pr takes, so a description fix and a code fix never overlap.
    lock_id = "pr-fix:%s#%s" % (repo_full_name, number)
    if not _claim_issue(lock_id):
        return False, "A fix is already in progress for this PR."
    try:
        return _fix_pr_description_locked(repo_full_name, number, config, used_model_out)
    # Always release the claim.
    finally:
        _release_issue(lock_id)


fix_pr_description = fix_update_guard.track(fix_pr_description)


def _fix_pr_description_locked(repo_full_name, number, config=None, used_model_out=None):
    """Repair a PR's DESCRIPTION when that is what the panel is objecting to.

    The skeptical panel is asked to judge the description against the diff, so
    "the description contradicts the diff" is a verdict it can return — and it
    is the one verdict fix_one_pr can never satisfy, because that path clones
    the branch and edits FILES. A whole promotion queue once stalled here:
    every diff was correct, every description was wrong, and the panel said so
    outright ("It needs a PR-body edit, not code"). Each PR then burned its
    entire code-fix budget producing edits that could not address the finding.

    This is the missing repair path. It edits the description and nothing
    else: it never touches code, never pushes, and never merges. Returns
    (True, message) on an edit, (False, reason) on any refusal — an ordinary
    refusal is a return value, not an exception. Raises only on setup failure
    (bad token/repo/PR number), matching reprocess_one_pr's contract.
    """
    # Imported here to avoid import cycles.
    from github import Github

    # The caller holds the pr-fix claim. A caller-less dict still carries the outcome.
    if used_model_out is None:
        used_model_out = {}

    # Need a GitHub token.
    config = config or load_config()
    token = config.get("GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise RuntimeError("No GitHub token configured")

    # Fetch the PR; it must be open.
    gh = Github(token)
    repo = gh.get_repo(repo_full_name)
    pr = repo.get_pull(int(number))
    if pr.merged or pr.state != "open":
        return False, "PR #%s is not open." % number

    # The saved panel critique must be about the description.
    key = "%s#%s" % (repo_full_name, number)
    rec = (state.get("pr_reviews") or {}).get(key) or {}
    critique = rec.get("panel_critique") or ""
    if not _panel_objects_to_description(critique):
        return False, "The panel's objection is not about the PR description."

    # Stop once this head has used its rewrite budget.
    head_sha = pr.head.sha
    budget = dict(rec.get("desc_fixes") or {})
    done = int(budget.get(head_sha, 0) or 0)
    if done >= _MAX_DESC_FIXES:
        return False, ("Description already rewritten %d time(s) for this head — "
                       "the objection is not being resolved by rewording." % done)

    # Save the in-flight marker, with the head just fetched, before the LLM call. A
    # refusal (existing hold, no record, failed save) means nothing is dispatched.
    used_model_out.pop("local_dispatch_status", None)
    files = list(pr.get_files())
    marker = _FixMarker(repo_full_name, number, used_model_out)
    try:
        marker.begin(head_sha)
    except Exception as e:  # noqa: BLE001
        # Admission was refused, not attempted: the caller must not charge an attempt.
        used_model_out["local_admission_blocked"] = True
        return False, "A local fix hold or marker prevents a description fix: %s" % e
    try:
        # Ask the LLM for a corrected description.
        try:
            new_body = _regenerate_pr_description(pr, files, critique, config, repo=repo)
        except Exception as e:  # noqa: BLE001
            import llm_client
            if not isinstance(e, llm_client.LmPoolUnavailable):
                # Outcome unknown: re-raised, and the BaseException handler below keeps the marker.
                raise
            # A local outcome: record it and stop. Never fall through to code generation.
            used_model_out["local_dispatch_status"] = _pool_status(e)
            return False, str(e)
        # The marker stays through validation. A refusal is a known outcome that the finally
        # below clears; a confirmed edit clears it explicitly, after the edit lands.

        # Reject an empty, too-short or unchanged result.
        if not new_body or len(new_body.strip()) < 200:
            return False, "The regenerated description was empty or implausibly short."
        if new_body.strip() == (pr.body or "").strip():
            return False, "The regenerated description was identical to the current one."
        # The fleet requires this section on every PR; an LLM rewrite must not
        # be the thing that silently drops it.
        if ("## Intent & Problem Statement" in (pr.body or "")
                and "## Intent & Problem Statement" not in new_body):
            return False, ("The regenerated description dropped the required "
                           "Intent & Problem Statement section.")

        # Save the new description and count it against this head's budget.
        # Any local review marker is dropped: LLM text must never carry one (_local_review).
        new_body = _LOCAL_REVIEW_RE.sub("", new_body)
        # An interrupt or error from the edit leaves the marker set: the outer handler marks it
        # uncertain, because the edit may have landed and must not be replayed.
        pr.edit(body=new_body)
        # The edit is confirmed: count it against this head's budget before clearing the marker.
        budget[head_sha] = done + 1
        try:
            update_pr_review(repo_full_name, number, desc_fixes=budget)
        except Exception as e:  # noqa: BLE001
            logger.warning("pr_review: could not persist the description-fix budget "
                           "for %s#%s (%s)", repo_full_name, number, e)
        # Clear the marker only now, so a failed clear is never reported as "not applied".
        try:
            marker.finish()
        except Exception as e:  # noqa: BLE001
            # The description is already applied; the marker stays, so the PR stays held
            # and no re-review starts.
            marker.failed = True
            return False, ("Description updated to match the diff, but the local fix marker could "
                           "not be cleared, so the PR stays held and was not re-reviewed "
                           "(applied, not rejected): %s" % e)
        logger.info("pr_review: %s #%s description rewritten to match the diff "
                    "(%d/%d for this head)", repo_full_name, number,
                    done + 1, _MAX_DESC_FIXES)
        return True, "Description updated to match the diff."
    # Any interrupt or error after the marker began is an outcome of unknown status: keep the marker.
    except BaseException:
        marker.failed = True
        raise
    # A refusal or a local outcome ends the marker with its status (finish_from_out).
    finally:
        if not marker.failed:
            try:
                marker.finish_from_out()
            except Exception as e:  # noqa: BLE001
                logger.error("pr_review: could not end the fix marker for %s#%s (%s); "
                             "the PR stays held", repo_full_name, number, e)


def _rework_brief(rounds):
    """The fix-prompt section for a consolidated rework (pr_remediate, once
    review thrash is detected): what to do differently, the score trend, then
    every round's panel critiques, oldest first (review_progress.rework_rounds).
    Point fixes to the latest critique stopped converging, so the model gets
    every round's findings and one pass to resolve them together. With it, fix_one_pr
    (rework=True) replaces the last pass's critiques with this brief and
    skips its description shortcut: the rework is of the code."""
    # The instructions, then the trend, then each round's critiques.
    out = ["\nCONSOLIDATED REWORK: point fixes stopped converging. The panel scores below went "
           "up and down without progress, so do not patch only the latest critique. Instead:",
           "1. Re-read the whole change end to end.",
           "2. Group every finding below, from all rounds, by root cause.",
           "3. Choose one coherent design that resolves every root cause at once. You may "
           "restructure, narrow or simplify the change, but do not widen it, and keep the "
           "PR's stated intent.",
           "4. Make all the edits in this single pass.",
           "5. An objection resolved in an earlier round must stay resolved.",
           "\nScore per round as [panels approved, lowest panel confidence], oldest first: "
           + " -> ".join(str(r.get("score")) for r in rounds)]
    for i, r in enumerate(rounds, 1):
        out.append("\n--- Round %d of %d: head %s, score %s ---" % (
            i, len(rounds), r.get("head") or "?", r.get("score")))
        out.append("Skeptical reviewer critique:\n" + (r.get("panel_critique") or "(none)"))
        out.append("State-logic / control-flow reviewer critique:\n" + (r.get("panel2_critique") or "(none)"))
    return "\n".join(out)


def fix_one_pr(repo_full_name, number, config=None, requirements=None, used_model_out=None, rework=False,
               automatic=False):
    """Run a PR fix from the UI's Fix button or automatic remediation:

      0. If the persisted panel critique objects to the PR's DESCRIPTION
         rather than its code, repairs the description instead (see
         fix_pr_description) and returns — steps 1-5 edit files and can never
         satisfy that finding.
      1. Recomputes this PR's Tier-1 findings (parity/secrets/lint) fresh, and
         folds in the persisted skeptical-panel critique, into a fix prompt.
      2. Clones the PR's OWN head branch (not a new branch) into a sandboxed
         temp checkout, mirroring process_single_issue's clone/token handling.
      3. Generates a fix via apply_ai_fix (targeted at exactly the PR's changed
         files — files_override, since a PR review has no "issue text" for the
         usual identifier-grep to anchor on) and parse_and_apply.
      4. Gates it through the SAME skeptical reviewer panel (review_fix) the
         bug/issue fix pipeline uses (builder_n=0: no builder to exclude, every
         configured provider reviews) — reject means no push, full stop.
      5. On approval (+ QA verify, if enabled), commits and pushes as a NEW
         commit onto the PR's EXISTING branch — never a new branch/PR — then
         triggers an immediate reprocess so the review comment/panel reflect
         the fix right away.

    ``rework``: one consolidated rework of the code (see _rework_brief).
    ``automatic``: refuse a human override after acquiring the shared fix claim.

    Returns (True, message) on a pushed fix, (False, message) on any refusal/
    rejection (surfaced to the UI, not an error). Raises only on setup failure
    (bad token/repo/PR number), same contract as reprocess_one_pr.
    """
    # Imported here because they are only needed for a fix (and to avoid cycles).
    import git
    import tempfile
    import pr_remediate   # lazy: circular import via pr_remediate -> pr_review
    from github import Github
    from fix_engine import (
        _claim_issue, _release_issue, _authenticated_remote, push_or_raise,
        apply_ai_fix, parse_and_apply, review_fix, verify_fix, prepare_environment,
        _worktree_state, discard_verification_artifacts,
        is_verification_infra_failure,
    )

    # Need a GitHub token.
    config = config or load_config()
    token = config.get("GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise RuntimeError("No GitHub token configured")

    # Only one fix per PR at a time. The claim is taken first and shared with the
    # description fix, so neither can overlap the other, manual or automatic.
    import local_requests
    lock_id = local_requests.ReceiptScope("pr-fix:%s#%s" % (repo_full_name, number))
    if not _claim_issue(lock_id):
        return False, fix_failures.CONTENDED_LOCK
    # The marker for the code fix, set before its first LLM call; the finally block ends it.
    if used_model_out is None:
        used_model_out = {}
    used_model_out.pop("local_dispatch_status", None)
    used_model_out.pop("local_dispatch_head", None)
    used_model_out.pop("local_admission_blocked", None)
    used_model_out.pop("override_admission_blocked", None)
    marker = _FixMarker(repo_full_name, number, used_model_out)
    try:
        # A description-level objection cannot be answered by editing files, so
        # repair the description FIRST and let the re-review settle. Without this
        # the loop below spends its whole budget producing code edits that cannot
        # possibly address the finding, and the PR stalls with attempts exhausted.
        _rec = (state.get("pr_reviews") or {}).get("%s#%s" % (repo_full_name, number)) or {}
        if automatic and _rec.get("human_override"):
            used_model_out["override_admission_blocked"] = True
            return False, "human review override awaits a separate merge"
        if not rework and _panel_objects_to_description(_rec.get("panel_critique") or ""):
            try:
                # The claim is already held: use the locked variant, never fix_pr_description.
                _ok, _msg = _fix_pr_description_locked(repo_full_name, number, config=config,
                                                       used_model_out=used_model_out)
            except Exception as e:  # noqa: BLE001
                _ok, _msg = False, "description fix failed: %s" % e
                if used_model_out.get("local_dispatch_head"):
                    # Marker begun and outcome unknown: do not run a second generation.
                    return False, _msg
            # Rewritten: re-review the PR now and stop here.
            if _ok:
                try:
                    _gh = Github(token)
                    _repo = _gh.get_repo(repo_full_name)
                    _review_one(_gh, _repo, _repo.get_pull(int(number)), config, force=True)
                except Exception as e:  # noqa: BLE001
                    logger.warning("fix_one_pr: post-description-fix reprocess failed "
                                   "for %s#%s: %s", repo_full_name, number, e)
                return True, _msg
            # Admission refused (hold, marker, no record, failed save): no code fallback.
            if used_model_out.get("local_admission_blocked"):
                return False, _msg
            # A local outcome stops here: falling through would start a second generation.
            if used_model_out.get("local_dispatch_status") in _LOCAL_OUTCOME_STATUSES:
                return False, _msg
            logger.info("fix_one_pr: %s#%s — panel objects to the description but it was "
                        "not rewritten (%s); continuing with the code fix",
                        repo_full_name, number, _msg)

        # Fetch the PR; it must still be open.
        gh = Github(token)
        repo = gh.get_repo(repo_full_name)
        pr = repo.get_pull(int(number))
        if pr.merged:
            return False, "PR #%s is already merged — nothing to fix." % number
        if (pr.state or "").lower() == "closed":
            return False, "PR #%s is closed — nothing to fix." % number

        # The commit and branch to fix.
        head_sha = pr.head.sha
        branch = pr.head.ref

        # A promotion/backmerge branch must carry EXACTLY what its source
        # branch has. pr_remediate.auto_remediate_pr already refuses these
        # (_PROMOTION_HEAD_RE) for that reason — but this path, the UI "Fix"
        # button, had no such guard, so the automated engine's own invariant
        # was one click away from being broken by hand.
        #
        # That click is also the one an operator is most likely to make: when
        # promotions stack up, the stuck PRs ARE the promotion PRs. Each fix
        # commits code onto e.g. promote/qa-to-main, which merges into main and
        # nowhere else. qa never receives it, so qa and main drift in exactly
        # the files AppBuilder keeps repairing (promote.yml, promote.sh), and
        # the NEXT promotion dies on a content conflict there. Observed live in
        # tsa: e8cc55a "AppBuilder: fix PR #15 review findings" landed on main
        # via promote/qa-to-main, and every qa->main promotion afterwards
        # failed with "CONFLICT (content): Merge conflict in promote.yml".
        # Intervening made the jam worse, which is why it never stayed fixed.
        #
        # Fix forward instead: land the change on dev and let it promote.
        #
        # With the flag OFF — the supported unattended-chain configuration — the
        # guard narrows rather than disappearing: a promotion PR is still
        # repairable, but only when the panel actually named a defect. See
        # pr_remediate._promotion_evidence_is_actionable.
        if (pr_remediate._PROMOTION_HEAD_RE.match(branch or "")
                and (config.get("pr_auto_remediate_skip_promotion", True)
                     or not pr_remediate._promotion_evidence_is_actionable(_rec))):
            return False, (
                "PR #%s is a promotion/back-merge PR (head '%s'). It must carry exactly "
                "what its source branch has, so AppBuilder will not commit a fix onto it "
                "— that would put code on the target branch that was never on the source, "
                "and the resulting drift breaks the next promotion. Fix the problem on "
                "'dev' and let it promote forward." % (number, branch))

        # Recompute the Tier-1 findings for the PR's files.
        files = list(pr.get_files())
        changed = [f.filename for f in files]

        findings = check_parity(repo_full_name, changed)
        findings = _resolve_cross_repo_twins(gh, findings, since=getattr(pr, "created_at", None))
        findings += check_secrets(files)
        findings += find_missing_tooltips_in_files(files)
        findings += check_undefined_names(repo, files, head_sha)
        findings += _fleet_findings(repo, files, head_sha, branch, config)

        # The saved critiques from both panels.
        rec = (state.get("pr_reviews") or {}).get("%s#%s" % (repo_full_name, number)) or {}
        panel_critique = (rec.get("panel_critique") or "").strip()
        # The SECOND (state-logic / control-flow) panel's critique used to be
        # persisted for the UI and then dropped on the floor here — only panel 1
        # was ever folded into the fix prompt. On a PR both panels denied, that
        # discarded the more concrete half of the objections (lm#1019: panel 2
        # named the exact conflated states and the exact over-broad branch),
        # so the fixer was asked to satisfy a review it had only half of.
        panel2_critique = (rec.get("panel2_critique") or "").strip()
        # A consolidated rework gets every round, not just the last pass,
        # including this head's live critiques in full (see rework_rounds).
        import review_progress
        rounds = review_progress.rework_rounds(rec, head_sha) if rework else []

        # Self-improvement: also read the pre-review AB actually POSTED on this PR
        # and fold every below-target panel's dissent into the fix prompt. This
        # survives a restart (where in-memory `state` lost panel_critique) and
        # targets exactly the panels that lowered the score. See pr_review_score.
        score_feedback = ""
        try:
            import pr_review_score
            _report, _body = pr_review_score.read_pr_review(pr)
            score_feedback = pr_review_score.dissent_feedback(_report, _body).strip()
        except Exception as e:  # noqa: BLE001
            logger.debug("fix_one_pr: pre-review score read skipped: %s", e)

        # Read CI BEFORE the clean-review bail-out: an Approve/Approve PR with a
        # red build has no panel findings, and CI is then the only defect.
        _ci_state, _ci_details = "unknown", ""
        try:
            from pr_actions import head_ci_conclusion
            _ci_state, _ci_details = head_ci_conclusion(repo_full_name, head_sha, token)
        except Exception as e:  # noqa: BLE001 — diagnostics must never break the fix
            logger.debug("fix_one_pr: CI lookup skipped for %s#%s: %s",
                         repo_full_name, number, e)

        # Nothing to fix: stop.
        if (not findings and not panel_critique and not panel2_critique and not score_feedback
                and not rounds and _ci_state != "failure"):
            return False, "No findings to fix — this PR has a clean pre-review."

        # Build the fix prompt: PR text, objective, findings, critiques and score feedback.
        lines = ["PR #%s: %s" % (pr.number, pr.title or "")]
        if pr.body:
            lines.append((pr.body or "").strip()[:2000])
        # State the OBJECTIVE to the model explicitly. Without it the prompt is
        # just a pile of complaints, and the model optimises for "respond to the
        # comments" rather than "make both panels approve" — which is the only
        # outcome that actually unblocks the PR.
        lines.append(
            "\nYOUR OBJECTIVE: make the reviewer panels APPROVE this PR. Every critique below "
            "is a reason it is currently not approved. Resolve each one in the code — do not "
            "argue with it, do not merely add a comment acknowledging it, and do not widen the "
            "change beyond what the critiques require. If two critiques conflict, satisfy the "
            "one that concerns correctness or security.")
        # A rework's rounds include this head's critiques, so they replace the two below.
        if rounds:
            lines.append(_rework_brief(rounds))
        if findings:
            lines.append("\nAppBuilder pre-review findings to fix:")
            for f in findings:
                lines.append("- [%s] %s: %s" % (
                    (f.get("level") or "advisory").upper(), f.get("title") or "", f.get("detail") or ""))
        if panel_critique and not rounds:
            lines.append("\nSkeptical reviewer critique (from the last panel pass):\n" + panel_critique)
        if panel2_critique and not rounds:
            lines.append("\nState-logic / control-flow reviewer critique (from the last panel pass):\n"
                         + panel2_critique)
        if score_feedback:
            lines.append("\n" + score_feedback)
        fix_body = "\n".join(lines)

        # Clone the PR branch into a temp folder (token only used for the clone).
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = os.path.join(tmp_dir, "repo")
            url = repo.clone_url.replace("https://", "https://%s@" % token)
            repo_git = git.Repo.clone_from(url, path)
            repo_git.remotes.origin.set_url(repo.clone_url)
            try:
                repo_git.git.checkout(branch)
            except Exception as e:
                return False, "Could not check out PR branch %s: %s" % (branch, e)

            if repo_git.head.commit.hexsha != head_sha:
                used_model_out["local_admission_blocked"] = True
                return False, "PR head changed before checkout; retry with a fresh review."

            # Save the in-flight marker, with the head just fetched, before any fix LLM
            # call. Refusal (hold, marker, no record, failed save) dispatches nothing.
            try:
                marker.begin(head_sha)
            except Exception as e:  # noqa: BLE001
                # Admission was refused, not attempted: the caller must not charge an attempt.
                used_model_out["local_admission_blocked"] = True
                return False, "A local fix hold or marker prevents this fix: %s" % e

            # Closed-loop fix generation. This was previously a SINGLE blind
            # attempt: a parse failure, a panel rejection or a verification
            # failure each returned immediately, and the reason — which the fix
            # engine already computes precisely — was flattened into a UI
            # message and then discarded. fix_engine's ISSUE loop has always fed
            # that reason back to the model via apply_ai_fix(error_context=...);
            # the PR path never did, so every "Fix" click regenerated the same
            # rejected fix from identical inputs and the skeptical panel
            # rejected it again for the same reason. Mirror the issue loop:
            # bounded attempts, each told exactly what went wrong last time.
            try:
                max_attempts = int(config.get("pr_fix_max_attempts", 3) or 1)
            except (TypeError, ValueError):
                max_attempts = 3
            # Allow 1 to 5 attempts.
            max_attempts = max(1, min(max_attempts, 5))

            # A retry that produced NO PARSEABLE OUTPUT tested no hypothesis. An
            # empty completion or a reply with no JSON object in it tells us
            # nothing about whether the fix approach was wrong — the model simply
            # failed to answer. Spending the attempt ceiling on those is what
            # stranded cs#143 and lm#1047 at exhausted_human_review without a
            # single fix ever having been evaluated ("retry 3/3 — The model
            # returned an empty response"). Barren attempts get their own small,
            # separate allowance so a flaky generation cannot consume the budget,
            # while a hard cap still prevents an endless retry loop against a
            # provider that is down.
            try:
                max_barren = int(config.get("pr_fix_max_barren_retries", 2) or 0)
            except (TypeError, ValueError):
                max_barren = 2
            # Allow 0 to 3 empty-output retries.
            max_barren = max(0, min(max_barren, 3))

            # Feedback for the next attempt.
            error_context = None
            # Seed the FIRST attempt with the CI verdict for this head.
            #
            # The panel critique is the only feedback the fixer has ever had,
            # and it is an opinion about the DIFF — it cannot mention a failing
            # test because the panel never runs one, and with qa_enabled off
            # verify_fix does not run them either (every fix below is pushed
            # unverified). So a
            # fix that broke the suite produced no signal anywhere: the next
            # scan re-reviewed the same diff, the panel named the same logic,
            # and the budget drained re-fixing that while the actual breakage
            # went unmentioned. Handing the fixer the failing check names makes
            # the one piece of ground truth we do have reach the model that can
            # act on it.
            try:
                if _ci_state == "failure":
                    error_context = (
                        "CI is currently FAILING on this branch (%s). Your fix must also "
                        "repair this — a change that leaves the build red cannot be merged. "
                        "If a test contradicts the change, decide which is correct and fix "
                        "that one; do not delete or weaken a test to make it pass."
                        % _ci_details)
                    logger.info("fix_one_pr: %s#%s — seeding fix with failing CI: %s",
                                repo_full_name, number, _ci_details)
            except Exception as e:  # noqa: BLE001 — diagnostics must never break the fix
                logger.debug("fix_one_pr: CI lookup skipped for %s#%s: %s",
                             repo_full_name, number, e)
            # Per-attempt results.
            last_failure = "Fix generation failed."
            fixes, confidence, review_conf = None, 0.0, 0.0
            attempt_succeeded = False
            barren = 0

            # True when this attempt is a retry fed by the reviewer panel's critique.
            # Every other failure replaces error_context with its own output, so the
            # next attempt is no longer a feedback retry and the flag resets.
            from_feedback = False
            import ai_spend, fix_outcomes  # lazy, like this function's other imports

            def _outcome(result, reasons=(), note=""):
                """Record this attempt in the per-model fix ledger (fix_outcomes)."""
                fix_outcomes.record(repo_full_name, number, attempt, used_model_out.get("model"),
                                    result, reasons, ai_spend.tally(), from_feedback, note)

            # Try free/local rounds while making progress; strict max_attempts (default 3)
            # ceiling applies to paid cloud turns only.
            attempt = 0
            cloud_attempts = 0
            unscored_errors = 0
            last_stage = None  # ladder stage that rejected the last fix (fix_engine._ladder_result)
            from fix_progress import FixProgress, is_free_provider
            progress = FixProgress([repo_full_name, number, head_sha, fix_body])

            def _record_and_is_last(kind, detail):
                """Record failure, charge cloud_attempts only for paid calls, bound unscored separately."""
                nonlocal cloud_attempts, unscored_errors
                prov = used_model_out.get("provider")
                mod = used_model_out.get("model")
                tier = used_model_out.get("cost_tier")
                is_free = is_free_provider(prov, mod, tier)
                recorded = progress.record(
                    {"kind": kind, "detail": detail}, prov or "cloud", model=mod, cost_tier=tier,
                )
                if not recorded:
                    unscored_errors += 1
                elif not is_free:
                    cloud_attempts += 1
                if unscored_errors >= max_attempts:
                    return True
                return not progress.can_continue(config, cloud_attempts, max_attempts)

            while True:
                if unscored_errors >= max_attempts:
                    break
                if not progress.can_continue(config, cloud_attempts, max_attempts):
                    break
                attempt += 1
                is_last = cloud_attempts + 1 >= max_attempts
                if attempt > 1:
                    # Discard the rejected attempt's edits — every retry must
                    # start from the PR head, never from a half-applied fix.
                    try:
                        repo_git.git.reset("--hard")
                        repo_git.git.clean("-fd")
                    except Exception as e:  # noqa: BLE001
                        logger.warning("fix_one_pr: could not reset worktree for retry: %s", e)
                        last_failure = "Could not reset worktree for retry: %s" % e
                        break
                    logger.info("fix_one_pr: %s#%s retry %s/%s — feedback: %s",
                                repo_full_name, number, attempt, max_attempts,
                                (error_context or "")[:200])

                # Ask the model for a fix. Count this attempt's paid cost, and do not
                # credit a failed generation to the previous attempt's model.
                ai_spend.start_tally()
                used_model_out.pop("model", None)
                # Frontier findings go to the local coder first; consume the stage so a
                # later failure of another kind does not repeat it.
                # (Same rule as fix_engine._frontier_rework_local, inlined: the helper is
                # not in the module stubs the retry tests install.)
                _local_first = (last_stage == "frontier"
                                and not is_free_provider(used_model_out.get("provider"),
                                                         used_model_out.get("model"),
                                                         used_model_out.get("cost_tier")))
                last_stage = None
                try:
                    fix_code = apply_ai_fix(path, fix_body, error_context, files_override=changed,
                                            task_id=lock_id, requirements=requirements,
                                            used_model_out=used_model_out,
                                            local_first=_local_first,
                                            cloud_ok=progress.cloud_allowed(config))
                except Exception as e:
                    # No model may run it: the caller forbade the picker's safety
                    # floor (must_escalate_to_human) and the picker found none, so
                    # a retry would find none either. Nothing was generated; the
                    # caller decides (pr_remediate gives a rework back for it).
                    import llm_client   # lazy, like this function's other imports
                    from config_store import ProcessedStoreError
                    from local_repo_agent import LocalAgentResponseError
                    from repo_tools import LocalFixRollbackError
                    if isinstance(e, (ProcessedStoreError, LocalFixRollbackError)):
                        raise
                    if isinstance(e, LocalAgentResponseError):
                        progress.record({"kind": "invalid_json", "detail": str(e)}, "lm")
                    if isinstance(e, llm_client.LmPoolUnavailable):
                        used_model_out["local_dispatch_status"] = (
                            "awaiting_local" if isinstance(e, llm_client.LmPoolDeferred)
                            else "dispatch_outcome_unknown" if isinstance(e, llm_client.LmPoolDispatchUnknown)
                            else "local_unavailable")
                        return False, str(e)
                    if isinstance(e, llm_client.LlmHumanEscalationNeeded):
                        return False, "%s %s" % (fix_failures.NO_MODEL, e)
                    last_failure = "Fix generation failed: %s" % e
                    error_context = last_failure
                    # Generation raised before producing anything — barren.
                    if barren < max_barren:
                        barren += 1
                        attempt -= 1
                        # The barren message replaced the critique, so the next try is not a feedback retry.
                        from_feedback = False
                        logger.warning(
                            "fix_one_pr: %s#%s barren attempt (%s/%s) not charged to the fix "
                            "budget: %s", repo_full_name, number, barren, max_barren, last_failure)
                        continue
                    # Out of attempts: give up.
                    _stop_now = _record_and_is_last("invalid_json", last_failure)
                    _outcome("fail", ["crash"], last_failure)
                    from_feedback = False
                    if _stop_now:
                        return False, last_failure
                    continue

                # Apply the edits to the checkout.
                parse_feedback = {}
                success_applied, fixes, confidence = parse_and_apply(
                    fix_code, path, feedback_out=parse_feedback,
                    function_edits=bool(config.get("fix_function_edits", True)),
                    shown_text=used_model_out.get("shown_text", {}))
                if success_applied and parse_feedback.get("last_failures"):
                    success_applied = False
                    parse_feedback["last_reason"] = "partial_edit_rejected"
                # The durable in-flight marker holds any interruption after parsing.
                local_requests.retire_completed(lock_id)
                if not success_applied:
                    # Classify WHY, exactly as the issue loop does. Telling a
                    # model to "fix its JSON" when the JSON was valid but the
                    # search anchors missed is what stops retries converging.
                    _reason = parse_feedback.get("last_reason") or "invalid_json"
                    _kind = ("empty_response" if _reason == "empty" else
                             "partial_edit_rejected" if _reason == "partial_edit_rejected" else _reason)
                    _misses = parse_feedback.get("last_failures") or []
                    if _reason == "partial_edit_rejected":
                        last_failure = (
                            "Only part of the proposed fix applied; the partial changes will be discarded. "
                            "Read the current files and return the complete fix. Rejected edits: "
                            + "; ".join(_misses)[:800])
                    elif _reason == "edit_anchor_miss":
                        last_failure = (
                            "The JSON was valid, but the edits' \"search\" text was not found in the "
                            "file. Copy the EXACT current file text (byte-for-byte, correct "
                            "indentation) into each \"search\", or use a larger unique anchor. "
                            "Anchors that did not match: " + "; ".join(_misses)[:800])
                    elif _reason == "no_edits":
                        last_failure = ("The response contained no edits. Return at least one edit "
                                        "object with \"file\", \"search\" and \"replace\", or the full "
                                        "content of each NEW file under the optional \"fixes\" map.")
                    elif _reason == "empty":
                        last_failure = fix_failures.BARREN_EMPTY
                    elif _reason == "no_json":
                        last_failure = fix_failures.BARREN_NO_JSON
                    else:
                        last_failure = fix_failures.BARREN_INVALID_JSON
                    error_context = last_failure
                    # "empty", "no_json" and "invalid_json" all mean the model
                    # returned nothing we could evaluate. Unlike an anchor miss
                    # or a no_edits reply — where the model did produce a
                    # structured fix that simply did not apply — these carry no
                    # signal about the fix itself, so they get the barren
                    # allowance rather than the fix budget.
                    if _reason in ("empty", "no_json", "invalid_json") and barren < max_barren:
                        barren += 1
                        attempt -= 1
                        # The barren message replaced the critique, so the next try is not a feedback retry.
                        from_feedback = False
                        logger.warning(
                            "fix_one_pr: %s#%s barren attempt (%s/%s) not charged to the fix "
                            "budget: %s | model said: %r", repo_full_name, number, barren,
                            max_barren, last_failure,
                            parse_feedback.get("last_raw_prefix") or "<nothing>")
                        continue
                    _stop_now = _record_and_is_last(_kind, last_failure)
                    _outcome("fail", [{"edit_anchor_miss": "tool_misuse", "partial_edit_rejected": "tool_misuse",
                                       "no_edits": "incomplete"}.get(_reason, "crash")],
                             last_failure)
                    from_feedback = False
                    if _stop_now:
                        return False, last_failure
                    continue

                # Fleet code rules on AB's own edit (diff vs the PR head).
                from fix_engine import fleet_gate, FLEET_FEEDBACK
                _fleet = fleet_gate(path, repo_full_name, config)
                if _fleet:
                    _stop_now = _record_and_is_last("fleet_rules", _fleet)
                    logger.warning("fix_one_pr: fleet rules failed for %s#%s (attempt %s/%s): %s",
                                   repo_full_name, number, attempt, max_attempts, _fleet[:400])
                    last_failure = "Generated fix broke fleet code rules: %s" % _fleet
                    error_context = FLEET_FEEDBACK % _fleet
                    _outcome("fail", ["off_spec"], last_failure)
                    from_feedback = False
                    if _stop_now:
                        return False, last_failure
                    continue
                # Have the review panel judge the fix; an offline panel stops here.
                # Name the model that wrote this fix so it never reviews its own work.
                review = review_fix(path, fix_body, fixes, task_id=lock_id, builder_n=0, repo=repo, head_sha=head_sha,
                                    builder_key=used_model_out.get("key"))
                if isinstance(review, dict) and review.get("status") in ("awaiting_local", "dispatch_outcome_unknown", "local_unavailable"):
                    used_model_out["local_dispatch_status"] = review["status"]
                    return False, review.get("reason") or review["status"]
                if isinstance(review, dict) and review.get("status") == "queue_for_retry":
                    _q_reason = review.get("reason") or "reviewers unavailable"
                    # The panel being DOWN is not the fix's fault — regenerating
                    # would burn tokens against the same outage. The attempt's
                    # cost is still recorded, as unscored.
                    _outcome("unscored", ["other"], f"review not run: {_q_reason}")
                    return False, f"Reviewer panel could not run ({_q_reason}) — click Fix again shortly."
                if isinstance(review, dict) and review.get("status") == "spend_gate_hold":
                    # The AI spend gate is shut — the panel could not run through no
                    # fault of the fix, and it stays shut for hours. Record the
                    # attempt as unscored and stop; the gate reopens at local
                    # midnight (or on Continue) and the next pass reviews again.
                    _outcome("unscored", ["other"], "review not run: ai_spend_gate_closed")
                    return False, ("Reviewer panel held: AI spend gate closed "
                                   "(resumes at local midnight or on Continue).")
                # Read the panel's confidence, verdict and critique.
                review_conf = review.get("confidence", 0.0) if isinstance(review, dict) else 0.0
                review_verdict = review.get("verdict", "Reject") if isinstance(review, dict) else "Reject"
                critique = review.get("critique", "") if isinstance(review, dict) else ""
                local_requests.retire_completed(lock_id)
                # Rejected: feed the critique back; on the last attempt comment on the PR and stop.
                if review_verdict != "Approve":
                    _stop_now = _record_and_is_last("review_rejected", critique)
                    logger.warning("fix_one_pr: panel REJECTED fix for %s#%s (attempt %s/%s): %s",
                                   repo_full_name, number, attempt, max_attempts, critique)
                    last_stage = review.get("ladder_stage") if isinstance(review, dict) else None
                    last_failure = "Reviewer panel rejected the generated fix: %s" % critique
                    _outcome("fail", ["wrong_answer"], critique)
                    error_context = ("The skeptical reviewer panel rejected your previous fix. "
                                     "Address this critique specifically and do not repeat the same "
                                     "approach:\n%s" % (critique or "no critique given"))
                    from_feedback = True
                    if _stop_now:
                        try:
                            pr.create_issue_comment(
                                "\U0001F916 **AppBuilder — Fix attempt rejected**\n\nGenerated a fix for the "
                                "findings above, but the skeptical reviewer panel rejected it after %s "
                                "attempt(s) (not pushed):\n\n%s" % (attempt, critique or "no critique given"))
                        except Exception:  # noqa: BLE001
                            pass
                        return False, last_failure
                    continue

                # If QA is on, run the tests on the fix.
                if config.get("qa_enabled", True):
                    before_verify = _worktree_state(path)
                    try:
                        infra_msg = prepare_environment(path)
                        if infra_msg:
                            verified, failure_msg = False, infra_msg
                        else:
                            verified, failure_msg = verify_fix(path, repo_full_name, config)
                    except Exception as e:  # noqa: BLE001
                        verified, failure_msg = False, str(e)
                    finally:
                        # Tests write into their own tree; the commit below uses
                        # `git add -A`, so those artifacts must not survive.
                        discard_verification_artifacts(path, before_verify)
                    if not verified and is_verification_infra_failure(failure_msg):
                        # The sandbox is broken, not the fix. Retrying cannot
                        # help and the message must never reach the model as an
                        # error context, or it spends the remediation budget
                        # chasing a defect that does not exist in the code.
                        logger.error("fix_one_pr: %s#%s — cannot verify: %s",
                                     repo_full_name, pr.number, failure_msg)
                        _outcome("unscored", ["other"], f"not verified: {failure_msg}")
                        return False, "Fix not pushed: %s" % failure_msg
                    # Tests failed: feed that back; on the last attempt comment on the PR and stop.
                    if not verified:
                        _stop_now = _record_and_is_last("qa_failed", failure_msg)
                        last_failure = "Fix failed verification: %s" % failure_msg
                        error_context = ("Your previous fix was approved by review but FAILED "
                                         "verification:\n%s" % (failure_msg or "unknown failure"))
                        _outcome("fail", ["corrupt_code"], last_failure)
                        from_feedback = False
                        if _stop_now:
                            try:
                                pr.create_issue_comment(
                                    "\U0001F916 **AppBuilder — Fix attempt failed verification**\n\nA fix was "
                                    "generated and approved by the reviewer panel, but failed verification "
                                    "(not pushed):\n\n%s" % (failure_msg or "unknown failure"))
                            except Exception:  # noqa: BLE001
                                pass
                            return False, last_failure
                        continue

                # This attempt passed.
                attempt_succeeded = True
                _outcome("pass", (), "approved %s" % review_conf)
                break

            # Every attempt failed.
            if not attempt_succeeded:
                return False, last_failure

            # Commit the fix and push it to the PR branch. The marker stays through this
            # external mutation: an exception here has an unknown outcome, so it is kept.
            final_confidence = (confidence + review_conf) / 2
            files_list = ", ".join(fixes.keys())
            commit_msg = "AppBuilder: fix PR #%s review findings" % pr.number
            repo_git.git.add(A=True)
            repo_git.index.commit(commit_msg)
            with _authenticated_remote(repo_git.remotes.origin, repo.clone_url, token):
                push_or_raise(repo_git.remotes.origin, "HEAD:%s" % branch)

            # The push is confirmed: clear the marker before the re-review, so the re-review
            # (and any auto-merge) is not blocked by our own in-flight marker. A failed clear
            # is reported as applied-but-held, and no re-review starts.
            try:
                marker.finish()
            except Exception as e:  # noqa: BLE001
                marker.failed = True
                return False, ("Fix pushed to %s, but the local fix marker could not be cleared, "
                               "so the PR stays held and was not re-reviewed (applied, not "
                               "rejected): %s" % (branch, e))

            # Tell the PR about the fix (best-effort).
            try:
                pr.create_issue_comment(
                    "\U0001F916 **AppBuilder — Fix applied**\n\nPushed a fix commit for the findings "
                    "above onto this PR's branch (avg confidence %.0f%%).\n\n**Files:** `%s`"
                    % (final_confidence * 100, files_list))
            except Exception:  # noqa: BLE001
                pass

            # Re-review the PR straight away.
            try:
                _review_one(gh, repo, repo.get_pull(int(number)), config, force=True)
            except Exception as e:  # noqa: BLE001
                logger.warning("fix_one_pr: post-fix reprocess failed for %s#%s: %s", repo_full_name, number, e)

            return True, "Fix pushed to %s (%s)" % (branch, files_list)
    # An exception of unknown outcome leaves the marker intact (fail closed); a return
    # ends it with the reported local outcome. Then always release the claim.
    except BaseException:
        marker.failed = True
        raise
    finally:
        try:
            if not marker.failed:
                local_requests.retire_completed(lock_id)
                marker.finish_from_out()
        except Exception as e:  # noqa: BLE001
            logger.error("fix_one_pr: could not end the fix marker for %s#%s (%s); "
                         "the PR stays held", repo_full_name, number, e)
        finally:
            _release_issue(lock_id)


# Track the entire fix, including its marker and publication cleanup.
fix_one_pr = fix_update_guard.track(fix_one_pr)

# Held while a scan reviews PRs, so the hourly scan_open_prs and the promotion
# fast lane (scan_promotion_prs) never review the same PR at the same time.
_scan_lock = threading.Lock()

# Head branches the lm-fleet promote.yml workflow opens promotion PRs from.
# Anchored at both ends so e.g. "promote/dev-to-qamalicious" does not match.
_PROMOTION_PR_HEAD_RE = re.compile(r"^promote/(dev-to-qa|qa-to-main)(-[A-Za-z0-9._-]+)?$")


def scan_open_prs(gh, config):
    """Poll open PRs on monitored repos and post a parity pre-review on each.

    Gated behind ``pr_review_enabled`` (default False) so it is inert until turned
    on. Never raises out — one bad repo/PR must not break the scan cycle.
    """
    # Off by default.
    if not config.get("pr_review_enabled", False):
        return
    # The repos to scan; none means nothing to do.
    try:
        repos = get_monitored_repos(config)
    except Exception as e:  # noqa: BLE001
        logger.warning("pr_review: could not resolve monitored repos: %s", e)
        return
    if not repos:
        return
    # One scan at a time: the promotion fast lane takes the same lock.
    with _scan_lock:
        _scan_repos(gh, config, repos)


def _scan_repos(gh, config, repos):
    """Review every open PR in ``repos``, then run the housekeeping passes.

    Called by scan_open_prs while it holds _scan_lock."""
    # Surface PR-review as a distinct 'pr'-kind task so the UI badges it apart
    # from bug scans/fixes (see templates/index.html Active Tasks).
    update_task_state("PRReview", "PR pre-review — scanning %d repo(s)" % len(repos),
                      "start", kind="pr")
    # Open PRs seen this scan, and how many were reviewed.
    seen_open = set()
    reviewed = 0
    # Review every open PR in every repo; one failure must not stop the rest.
    try:
        for i, repo_name in enumerate(repos, 1):
            try:
                repo = gh.get_repo(repo_name)
                # "repo 3/4" only means something when the scan covers several repos.
                set_task_step("PRReview", "repo %d/%d — %s: listing open PRs" % (i, len(repos), repo_name),
                              scope=("repo %d/%d" % (i, len(repos))) if len(repos) > 1 else "")
                # Materialised so the UI can show "PR 2 of 7" rather than an
                # opaque, unbounded stream of pages.
                prs = list(repo.get_pulls(state="open"))
                for j, pr in enumerate(prs, 1):
                    try:
                        # Re-start the SAME task_id to re-label the phase with the
                        # PR actually in flight. start_time is carried forward by
                        # update_task_state, so the elapsed clock keeps running.
                        update_task_state("PRReview",
                                          "Reviewing %s PR #%s (%d/%d)" % (repo.full_name, pr.number, j, len(prs)),
                                          "start", kind="pr")
                        set_task_step("PRReview", "%s #%s — %s" % (
                            repo.full_name, pr.number, (pr.title or "")[:80]),
                            subject="%s#%s" % (repo.full_name, pr.number), stage="triage")
                        _review_one(gh, repo, pr, config)
                        seen_open.add("%s#%s" % (repo.full_name, pr.number))
                        reviewed += 1
                    except Exception as e:  # noqa: BLE001
                        logger.warning("pr_review: PR #%s in %s failed: %s",
                                       getattr(pr, "number", "?"), repo_name, e)
            except Exception as e:  # noqa: BLE001
                logger.warning("pr_review: repo %s failed: %s", repo_name, e)
        # Backfill the target-branch badge on older records (see below), then
        # self-heal listed PRs that are no longer open (merged elsewhere or closed).
        update_task_state("PRReview", "PR pre-review — housekeeping", "start", kind="pr")
        set_task_step("PRReview", subject="", scope="")
        set_task_step("PRReview", "backfilling target-branch badges on older records")
        _backfill_pr_review_refs(gh)
        set_task_step("PRReview", "reconciling PRs that are no longer open")
        _reconcile_closed_prs(gh, seen_open)
        set_task_step("PRReview", "done — reviewed %d open PR(s)" % reviewed)
    # Always close the task.
    finally:
        update_task_state("PRReview", action="end")


def _is_promotion_pr(pr):
    """True when ``pr`` is a dev->qa or qa->main promotion PR (by head branch)."""
    head_ref = getattr(getattr(pr, "head", None), "ref", "") or ""
    return bool(_PROMOTION_PR_HEAD_RE.match(head_ref))


def _head_already_reviewed(repo_name, pr):
    """True when the PR's current head AND current description already have a
    finished review, the same currency rule _review_one applies.

    Not reviewed: no record, a record for another head, a review queued for
    retry (panel unavailable), no review comment, or a comment whose head or
    description digest no longer matches (the panel judges the description
    against the diff, so an edited description needs a new review)."""
    record = (state.get("pr_reviews") or {}).get("%s#%s" % (repo_name, pr.number)) or {}
    head_sha = pr.head.sha
    if record.get("head") != head_sha or is_queued_for_retry_stale(record, head_sha):
        return False
    existing = _find_marker_comment(pr)
    body = existing.body if existing else ""
    return (("<!-- head: %s -->" % head_sha) in (body or "")
            and _desc_is_current(body, _desc_digest(pr)))


def scan_promotion_prs(gh, config):
    """Fast lane: review open promotion PRs whose current head is not reviewed yet.

    Runs every ``pr_review_fast_interval_s`` seconds (0 disables it) so a
    promotion PR is reviewed, and auto-merged if it qualifies, within minutes
    instead of waiting for the hourly scan_open_prs. Each PR goes through the
    same _review_one as the hourly scan, so the review and the auto-merge
    decision are identical. Skips while the hourly scan holds _scan_lock, and
    honours the same gates: pr_review_enabled, paused/blackout and a GitHub
    Actions outage. Returns the number of PRs reviewed. Never raises.
    """
    import gh_actions_health
    # Same gates as the hourly scan, plus the interval switch.
    if not config.get("pr_review_enabled", False):
        return 0
    if int(config.get("pr_review_fast_interval_s", 300) or 0) <= 0:
        return 0
    if state.get("paused") or state.get("blackout"):
        return 0
    if gh_actions_health.outage(config)[0]:
        return 0
    # The hourly scan is running and will cover these PRs itself.
    if not _scan_lock.acquire(blocking=False):
        return 0
    reviewed = 0
    try:
        for repo_name in get_monitored_repos(config):
            try:
                repo = gh.get_repo(repo_name)
                for pr in repo.get_pulls(state="open"):
                    if (getattr(pr, "draft", False) or not _is_promotion_pr(pr)
                            or _head_already_reviewed(repo.full_name, pr)):
                        continue
                    try:
                        logger.info("pr_review: fast lane reviewing promotion PR %s #%s",
                                    repo.full_name, pr.number)
                        _review_one(gh, repo, pr, config)
                        reviewed += 1
                    except Exception as e:  # noqa: BLE001
                        logger.warning("pr_review: fast lane PR #%s in %s failed: %s",
                                       pr.number, repo_name, e)
            except Exception as e:  # noqa: BLE001
                logger.warning("pr_review: fast lane repo %s failed: %s", repo_name, e)
    except Exception as e:  # noqa: BLE001
        logger.warning("pr_review: fast lane could not resolve monitored repos: %s", e)
    finally:
        _scan_lock.release()
    return reviewed


# Records written before base_ref/head_ref existed have neither, so the PR list
# renders no target-branch badge for them — in a dev -> qa -> main workflow that
# is the single most useful fact about a PR, and it was missing from the large
# majority of rows (67 of 72 on the production host). New reviews store the refs;
# this fills in the history so the column is uniformly populated.
#
# Deliberately bounded per scan cycle: a full backfill is one GET per affected
# record, and the scan cycle also has real review work to do. The work is
# idempotent and self-terminating — each cycle re-computes what is still missing
# and stops costing anything once nothing is (an in-memory dict scan).
_REFS_BACKFILL_PER_CYCLE = 25


def _backfill_pr_review_refs(gh, limit=_REFS_BACKFILL_PER_CYCLE):
    """Fill in base_ref/head_ref on reviewed-PR records that predate those
    fields. Never raises out — a backfill is cosmetic and must not break a scan.

    Returns the number of records updated (for tests/logging)."""
    # Copy the records; on error do nothing.
    try:
        reviews = dict(state.get("pr_reviews") or {})
    except Exception:  # noqa: BLE001
        return 0
    # Records still missing their branch names.
    pending = [(k, r) for k, r in reviews.items()
               if r and not r.get("base_ref") and r.get("repo") and r.get("number")]
    if not pending:
        return 0
    # Fetch each PR (up to the limit) and save its branch names.
    filled = 0
    for _key, rec in pending[:max(0, int(limit or 0))]:
        repo_name, number = rec.get("repo"), rec.get("number")
        try:
            pr = gh.get_repo(repo_name).get_pull(int(number))
            base_ref = getattr(getattr(pr, "base", None), "ref", "") or ""
            head_ref = getattr(getattr(pr, "head", None), "ref", "") or ""
        except Exception as e:  # noqa: BLE001
            logger.debug("pr_review backfill: %s#%s fetch failed: %s", repo_name, number, e)
            continue
        if not base_ref:
            continue
        if update_pr_review(repo_name, number,
                            base_ref=str(base_ref)[:120], head_ref=str(head_ref)[:120]):
            filled += 1
    # Log what was filled in.
    if filled:
        logger.info("pr_review: backfilled target branch on %d record(s); %d still missing",
                    filled, max(0, len(pending) - filled))
    return filled


def _reconcile_closed_prs(gh, seen_open):
    """Refresh the PRs-Reviewed list against GitHub so it never shows stale
    Approve/Merge buttons on a PR that is no longer open.

    Only non-terminal records that were NOT seen open in this scan are checked
    (so it costs one extra GET per genuinely-closed listed PR, not per open PR).
    A PR merged since we last saw it → MERGED; closed without a merge (e.g. we
    superseded it with another PR) → CLOSED. Reopened PRs get picked up as open
    again on the normal review pass, which rebuilds a fresh (non-terminal) record."""
    try:
        # Copy the records; on error do nothing.
        reviews = dict(state.get("pr_reviews") or {})
    except Exception:
        return
    # Check each listed PR not seen open this scan.
    for key, rec in reviews.items():
        if not rec or key in seen_open:
            continue
        if rec.get("merged") or rec.get("denied") or rec.get("closed"):
            continue  # already terminal in the UI
        repo_name, number = rec.get("repo"), rec.get("number")
        if not repo_name or not number:
            continue
        # Fetch the PR from GitHub.
        try:
            pr = gh.get_repo(repo_name).get_pull(int(number))
        except Exception as e:  # noqa: BLE001
            logger.debug("pr_review reconcile: %s#%s fetch failed: %s", repo_name, number, e)
            continue
        # Mark it merged or closed as GitHub says.
        try:
            if pr.merged:
                update_pr_review(repo_name, number, merged=True)
                logger.info("pr_review reconcile: %s #%s is merged → MERGED", repo_name, number)
            elif (pr.state or "").lower() == "closed":
                update_pr_review(repo_name, number, closed=True)
                logger.info("pr_review reconcile: %s #%s is closed (unmerged) → CLOSED", repo_name, number)
        except Exception as e:  # noqa: BLE001
            logger.debug("pr_review reconcile: %s#%s update failed: %s", repo_name, number, e)