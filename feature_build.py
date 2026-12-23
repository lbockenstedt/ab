"""
feature_build.py — Phase 2 of feature auto-drive: the mutating build stage.

Picks up a "build" verdict from feature_drive.classify() and turns it into a
PR: a throwaway temp checkout, AppBuilder's NEW mutating claude_cli profile
(claude_cli_native_tools.BUILD_* — see that module's docstring; Edit/Write/
Skill-enabled, still denies commit/push/reset/checkout/clean/rm/sudo/curl) or,
when no claude_cli model is approved, a tool-calling API model (Copilot)
driving repo_tools.run_mutating_agent; a deterministic docs-completeness
gate; the same pre-PR guardrails a fix passes (syntax, reviewer panel,
repository tests, with correction rounds); then commit+push+PR. ALWAYS a PR,
never direct-to-main — a feature adds new surface area, not a fix for known-
broken behavior, so it always gets a human (or, in a later phase, the
existing PR-pre-review panel) in the loop before it ships.

Ground truth for "what changed" is always the actual git diff
(`git diff --cached --name-only` after `git add -A`), never the agent's own
self-reported file list — the self-report is narrative context for the PR
body, not something anything here trusts for a decision.
"""
# Standard library: paths, temp checkouts, the build lock, and timestamps.
import os
import json
import tempfile
import threading
import uuid
from datetime import datetime

# GitPython drives the checkout; GithubException reports GitHub API errors.
import git
from github import GithubException
import fix_update_guard
from feature_drive import issue_admits_work, check_publication_evidence, _is_classifier_error_record

# Shared logger, the processed-issue store and counters, and the LLM entry point from main.
from main import (
    logger,
    update_processed,
    load_processed,
    ProcessedStoreError,
    call_llm,
)
from config_store import (
    load_feature_publications,
    record_feature_publication,
    clear_feature_publication,
)
# Fix-pipeline helpers reused for pushing, PR lookup, review, tests and cleanup.
from fix_engine import (_authenticated_remote, push_or_raise, _loads_llm_json_object,
                        process_single_issue, review_fix, prepare_environment, verify_fix,
                        is_verification_infra_failure, _worktree_state, discard_verification_artifacts,
                        PublicationBlocked, guard_publication_evidence, PublicationUncertain,
                        IssueStopped, PUBLICATION_EVIDENCE, _record_push_intent,
                        _advance_publication_phase)
# Agent tooling, LLM client and model selection, skills, boundaries, branches and labels.
import repo_tools
import llm_client
from model_selection import LlmRequirements, select_model
import skills_loader
import fleet_checks
import feature_boundary
from branch_policy import auto_branch_name, integration_branch, may_force_push
from github_ops import (_ensure_label, find_existing_pull_request, find_exact_open_pull_request,
                        verify_publication_pull_request, PublicationLookupError)

# Exactly one build at a time, globally — a mutating agentic build is
# expensive (minutes, real tokens) and there is no reason to run two
# concurrently; the intake worker's own feature_drive_max_per_cycle cap
# (default 1) means this is mostly redundant defense-in-depth, not the
# primary throttle.
_BUILD_LOCK = threading.Lock()

# Hidden marker added to the PR body linking it back to the feature request issue.
_FEATURE_DRIVE_MARKER = "<!-- ab-feature-drive: {repo}#{number} -->"

# JSON shape the build agent must return: touch-points done/skipped and a PR description.
_BUILD_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "touchpoints_done": {"type": "array", "items": {"type": "string"}},
        "touchpoints_skipped": {"type": "array", "items": {"type": "string"}},
        "pr_body": {"type": "string", "description": "A few sentences describing what was built and why."},
    },
    "required": ["pr_body"],
}

# System prompt for the claude_cli mutating agent (native Edit/Write tools).
_BUILD_SYSTEM = (
    "You are AppBuilder's feature-build agent. You have Read/Grep/Glob/Edit/Write/"
    "Bash(narrow, read-only)/Skill access scoped to a throwaway git checkout on "
    "a dedicated branch. Build EXACTLY the feature request below by following "
    "the named skill's recipe, in order, completely — a silent skip reads as "
    "\"done\" when it isn't, so if you intentionally skip a touch-point, say so "
    "in touchpoints_skipped rather than leaving it out silently.\n\n"
    "Do NOT run git commit, git push, git reset, git checkout, git clean, sudo, "
    "curl, or pip install — these are blocked, and AppBuilder commits + pushes "
    "your working-tree changes itself once you're done. Do not touch anything "
    "outside the checkout you were given.\n\n"
    "When finished, return the required JSON summary."
)

# The same build, driven by a function-calling API model (Copilot) through
# repo_tools.BUILD_TOOLS when no claude_cli mutating agent is approved for the
# deployment. repo_tools appends the tool-usage rules to this prompt.
_BUILD_SYSTEM_TOOLS = (
    "You are AppBuilder's feature-build agent, working in a throwaway git checkout "
    "on a dedicated branch. Build EXACTLY the feature request below by following "
    "the named skill's recipe, in order, completely — a silent skip reads as "
    "\"done\" when it isn't, so if you intentionally skip a touch-point, say so "
    "in touchpoints_skipped rather than leaving it out silently.\n\n"
    "Match the existing code's conventions and helpers exactly (find a similar "
    "existing feature with grep and mirror it). AppBuilder commits and pushes your "
    "working-tree changes itself, then runs a skeptical reviewer panel and the "
    "repository's tests before any PR is opened.\n\n"
    "When finished, reply with ONLY this JSON object: "
    '{"touchpoints_done": [..], "touchpoints_skipped": [..], "pr_body": "..."}'
)

# Prompt sent back to the agent when a pre-PR check fails, asking it to fix in place.
_GUARDRAIL_FEEDBACK_TMPL = (
    "## AppBuilder guardrail feedback — correction round {round} of {rounds}\n"
    "Your previous changes are still in the checkout, but they failed the "
    "{gate} gate:\n\n{detail}\n\n"
    "Fix exactly these problems in place (read the current file content first, "
    "keep the parts that are already correct), then reply with the JSON summary."
)

# Human-readable names for each failed check, used in the feedback prompt.
_GATE_LABELS = {
    "syntax": "syntax check",
    "fleet_rules": "fleet code rules",
    "review_rejected": "skeptical reviewer panel",
    "tests_failed": "repository test suite",
}

# Prompt asking the agent to add documentation when it changed code but no docs page.
_DOCS_NUDGE_TMPL = (
    "You touched these file(s) but no docs/*.md file changed: {files}. "
    "Please also update the relevant documentation page under docs/ to "
    "describe the new feature, then return the JSON summary again."
)


def _build_prompt(issue_title, issue_body, skill_name, skill_text, boundaries_block):
    """Build the agent's user prompt: the issue title and body, the skill recipe, and the
    boundaries it must not touch.
    """
    # One markdown section per piece of context.
    return (
        f"## Feature request (issue title)\n{issue_title}\n\n"
        f"## Feature request (issue body)\n{issue_body}\n\n"
        f"## Recipe to follow — skill \"{skill_name}\"\n{skill_text}\n\n"
        f"## Boundaries — do NOT touch any of these even incidentally\n{boundaries_block or '(none configured)'}\n"
        + ("\n" + fleet_checks.rules_text() + "\n" if fleet_checks.rules_text() else "")
        + _agents_block(issue_title, issue_body)
    )


def _agents_block(issue_title, issue_body):
    """The checklists of the specialist agents matching this request, as a
    prompt section ("" when none match or agents aren't loaded)."""
    try:
        text = skills_loader.agents_context("%s\n%s" % (issue_title, issue_body))
    except AttributeError:  # an older skills_loader without agent support
        return ""
    return "\n" + text + "\n" if text else ""


def _materialize_skill(skills_root, skill_name):
    """Writes the skill's SKILL.md/reference.md under skills_root/skill_name/
    so the agent can Read the full reference.md on demand via --add-dir
    instead of it all burning prompt budget up front (it's also injected
    in-prompt via _build_prompt, so this is a convenience, not the only
    delivery path). Returns the directory path, or None if the skill has no
    files loaded (skills_loader cache miss / not yet fetched)."""
    # Files of the skill; nothing to write if the skill is not loaded.
    files = skills_loader.skill_files(skill_name)
    if not files:
        return None
    # Create the skill's directory and write each file into it.
    skill_dir = os.path.join(skills_root, skill_name)
    os.makedirs(skill_dir, exist_ok=True)
    for fname, content in files.items():
        with open(os.path.join(skill_dir, fname), "w", encoding="utf-8") as f:
            f.write(content)
    return skill_dir


def _changed_files(repo_git):
    """The REAL changed-file list — staged vs HEAD — after `git add -A`.
    This, never the agent's self-report, is what every downstream decision
    (docs gate, PR body, "did anything even change") is based on."""
    # Names of staged files that differ from HEAD, without blank lines.
    out = repo_git.git.diff("--cached", "--name-only")
    return [line for line in out.splitlines() if line.strip()]


def _docs_touched(changed_files):
    """True if any changed file is a markdown page under docs/."""
    # Docs pages are docs/*.md.
    return any(p.startswith("docs/") and p.endswith(".md") for p in changed_files)


def _non_doc_files(changed_files):
    """Return the changed files that are not docs/*.md pages."""
    # Everything except docs pages.
    return [p for p in changed_files if not (p.startswith("docs/") and p.endswith(".md"))]


def _build_mode(config):
    """Which build agent this deployment can run:
    "mutating_agent" — a claude_cli model (needs_mutating_agent, native Edit/Write);
    "tool_agent"     — a function-calling API model (e.g. Copilot) driving
                       repo_tools.BUILD_TOOLS;
    None             — neither is configured."""
    mapping = config.get("lm_llm_tasks", {"fix": "coding"})
    if (config.get("LM_REPO_TOOLS", True)
            and callable(getattr(llm_client, "lm_complete", None))
            and isinstance(mapping, dict) and isinstance(mapping.get("fix"), str) and mapping["fix"]):
        return "local_agent"
    # Available models and their measured performance.
    candidates = llm_client._enumerate_candidates(config)
    perf = llm_client.get_llm_perf_snapshot()
    # Prefer a claude_cli mutating agent if one qualifies.
    if select_model(LlmRequirements(complexity="large", needs_mutating_agent=True), candidates, perf):
        return "mutating_agent"
    # Otherwise use a tool-calling API model, unless the operator turned that off.
    if (config.get("feature_build_tool_agent", True)
            and select_model(LlmRequirements(complexity="large", needs_tools=True), candidates, perf)):
        return "tool_agent"
    # No suitable model.
    return None


def _run_build_agent(prompt, config, checkout_path, extra_add_dirs, timeout_s,
                     mode="mutating_agent", used_model_out=None, checkpoint=None, resume_state=None):
    """One call_llm invocation on the build profile.

    mode="mutating_agent": needs_mutating_agent=True is a HARD capability
    filter satisfied only by claude_cli registry rules (see model_registry.py).
    mode="tool_agent": needs_tools=True picks the most capable function-calling
    model; llm_client runs repo_tools.run_mutating_agent for profile="build"."""
    # Copy the config so the longer build timeout does not leak to other callers.
    build_config = dict(config)
    build_config["LLM_TIMEOUT"] = timeout_s
    if mode == "local_agent":
        if isinstance(used_model_out, dict):
            target = config.get("lm_llm_tasks", {"fix": "coding"})["fix"]
            used_model_out.update(provider="lm", model="lm:" + target,
                                  key=llm_client._model_key("lm_pool", "", target))
        raw = llm_client.lm_complete(
            "fix", prompt, _BUILD_SYSTEM_TOOLS, {**build_config, "lm_pool_only": True},
            defer_local=True, repo_checkout_path=checkout_path, profile="build",
            checkpoint=checkpoint, resume_state=resume_state,
            request_scope=config.get("_feature_issue_id"))
        if raw is None:
            raise llm_client.LmPoolUnavailable("Local feature-build task is not configured")
        return raw
    # Choose model requirements and system prompt for the selected build mode.
    if mode == "tool_agent":
        reqs = LlmRequirements(complexity="large", needs_tools=True, needs_structured_output=True,
                               prefer_capable=True, min_context_tokens=len(prompt) // 4)
        system_prompt = _BUILD_SYSTEM_TOOLS
    else:
        reqs = LlmRequirements(complexity="large", needs_mutating_agent=True,
                               needs_structured_output=True, min_context_tokens=len(prompt) // 4)
        system_prompt = _BUILD_SYSTEM
    # Run the agent in the checkout with native tools and the JSON schema; return its reply.
    raw = call_llm(
        prompt, system_prompt=system_prompt, requirements=reqs,
        enable_native_tools=True, profile="build",
        repo_checkout_path=checkout_path, extra_add_dirs=extra_add_dirs,
        json_schema=_BUILD_JSON_SCHEMA, config=build_config, used_model_out=used_model_out,
    )
    return raw


def _syntax_errors(checkout_path, changed):
    """Syntax-check each changed file that still exists and return a list of error strings."""
    errors = []
    # Check every changed file; deleted files are skipped.
    for rel in changed:
        full = os.path.join(checkout_path, rel)
        if os.path.isfile(full):
            res = repo_tools.check_file_syntax(full)
            if not res.get("ok"):
                # Record which checker failed and its output.
                errors.append(f"{rel} ({res.get('checker')}): {res.get('output')}")
    return errors


def _run_guardrails(checkout_path, repo_git, repo_name, issue, issue_id, config, builder_key):
    """The checks a normal fix passes before AppBuilder opens a PR, applied to
    the staged feature build: syntax of every changed file, the skeptical
    reviewer panel (fix_engine.review_fix, builder excluded), then the
    repository's own tests (prepare_environment + verify_fix).

    Returns (ok, kind, detail, review_confidence). kind is "passed",
    "syntax", "review_rejected", "tests_failed" (correctable by the agent),
    or "review_unavailable" / "sandbox_unavailable" (not the code's fault)."""
    # Stage everything, list the real changed files, and syntax-check them.
    repo_git.git.add(A=True)
    changed = _changed_files(repo_git)
    errors = _syntax_errors(checkout_path, changed)
    if errors:
        return False, "syntax", "\n".join(errors), None
    # Fleet code rules (vault, storage, deps, docstrings, ...).
    fleet = fleet_checks.gate(checkout_path, repo_name, config)
    if fleet:
        return False, "fleet_rules", fleet, None

    # Run the reviewer panel unless reviews are turned off in config.
    review_conf = None
    if not config.get("skip_review", False):
        issue_text = f"{issue.title or ''}\n\n{issue.body or ''}"
        review = review_fix(checkout_path, issue_text, {}, task_id=issue_id, builder_key=builder_key) or {}
        # Reviewers could not run: not the code's fault, retry later.
        if review.get("status") in ("awaiting_local", "dispatch_outcome_unknown"):
            return False, review["status"], str(review.get("reason") or "local review pending"), None
        if review.get("status") in ("queue_for_retry", "local_unavailable", "spend_gate_hold"):
            return False, "review_unavailable", str(review.get("reason") or "reviewers unavailable"), None
        # Anything other than an approval is a rejection the agent can try to fix.
        review_conf = review.get("confidence")
        if review.get("verdict", "Reject") != "Approve":
            return False, "review_rejected", str(review.get("critique") or "(no critique given)"), review_conf

    # Run the repository's own tests in the checkout, unless QA is turned off.
    if config.get("qa_enabled", True):
        # Snapshot the worktree so test artifacts can be removed afterwards.
        before = _worktree_state(checkout_path)
        try:
            # Set up the environment, then run the tests if setup succeeded.
            failure = prepare_environment(checkout_path)
            if failure:
                verified = False
            else:
                verified, failure = verify_fix(checkout_path, repo_name, config)
        # Always remove files the tests created, so they are not committed.
        finally:
            discard_verification_artifacts(checkout_path, before)
        # Failed tests: blame the sandbox if it was an infrastructure problem, else the code.
        if not verified:
            if is_verification_infra_failure(failure):
                return False, "sandbox_unavailable", str(failure or ""), review_conf
            return False, "tests_failed", str(failure or "tests failed"), review_conf
    # Every check passed.
    return True, "passed", "", review_conf


def _identity(prior) -> dict:
    """Carry a record's title/link across a status change."""
    return {k: v for k, v in (prior or {}).items() if k in ("title", "issue_url") and v}


def _mark_failed(issue_id, reason, extra=None):
    """Record failed completion while retaining any confirmed publication artifacts."""
    # Overwrite the issue's record with the failure status and save.
    record = {**(extra or {}), "status": "feature_failed", "reason": reason,
              "timestamp": datetime.now().isoformat()}

    def replace(processed):
        """Carry identity from the current record, deliberately replace other fields."""
        guard_publication_evidence(processed, [issue_id])
        prior = processed.get(issue_id) or {}
        processed[issue_id] = {**_identity(prior),
                               **({"feature_checkpoint": prior["feature_checkpoint"], "pipeline": "feature_build"}
                                  if prior.get("feature_checkpoint") else {}), **record}

    update_processed(replace)


def _mark_built(issue_id, pr_url, extra=None):
    """Record the issue as a built feature with its PR URL (plus any extra fields) and
    refresh the counters.
    """
    # Overwrite the issue's record with the built status and save.
    record = {**(extra or {}), "status": "feature_built", "pr_url": pr_url,
              "timestamp": datetime.now().isoformat()}

    def replace(processed):
        """Replace the outcome but take retained identity from fresh authority."""
        guard_publication_evidence(processed, [issue_id])
        processed[issue_id] = {**_identity(processed.get(issue_id)), **record}

    update_processed(replace)


# The status this build's own checkpoint writes. A run owns its record for publication only while
# the status is this or the status it started from; anything else is a newer hold or result.
_FEATURE_OWNED = ("feature_building",)


def _finalize_feature_built(issue_id, run_id, op, pr_url, extra, owned_statuses):
    """Atomically write the built result and remove only this run's pr_opened marker.

    Returns False, changing nothing, when the marker is not this run's, the phase is not
    pr_opened, or the record is no longer feature_building (a newer hold or result wins).
    """
    record = {**extra, "status": "feature_built", "pr_url": pr_url, "timestamp": datetime.now().isoformat()}
    done = {}

    def finalize(processed):
        """Compare fresh authority and replace the record in the same transaction."""
        rec = dict(processed.get(issue_id) or {})
        marker = rec.get(PUBLICATION_EVIDENCE) or {}
        owned = ((marker.get("run"), marker.get("op"), marker.get("phase")) == (run_id, op, "pr_opened")
                 and rec.get("status") in owned_statuses)
        done["ok"] = owned
        if owned:
            processed[issue_id] = {**_identity(rec), **record}

    update_processed(finalize)
    return done["ok"]


def _park_feature_publication(issue_id, run_id, reason, owned_statuses):
    """Move this run's still-owned record to awaiting_human; the marker and checkpoint stay."""
    def park(processed):
        """Change only a record this run owns; anything newer is left untouched."""
        rec = dict(processed.get(issue_id) or {})
        if (rec.get(PUBLICATION_EVIDENCE) or {}).get("run") == run_id and rec.get("status") in owned_statuses:
            rec.update(status="awaiting_human", reason=reason, timestamp=datetime.now().isoformat())
            processed[issue_id] = rec

    update_processed(park)


def _flag_incomplete(gh_repo, issue, reason, flag_kind="build_incomplete", extra=None):
    """A build that ran but never produced a docs update after the one
    corrective turn — not a boundary crossing, but the same "no code
    shipped, queued for a human" outcome as feature_drive._flag_issue, with
    its own reason text. Kept local rather than imported from feature_drive
    to avoid a circular import (feature_drive will import feature_build to
    dispatch "build" verdicts once this module lands)."""
    # Fresh evidence check before any label or comment; the write below re-checks in its transaction.
    # Not atomic with GitHub: a marker written after this check can still meet the label or comment.
    check_publication_evidence(f"{gh_repo.full_name}:{issue.number}")
    # Make sure the needs-human label exists, then add it to the issue.
    _ensure_label(gh_repo, "ab-needs-human")
    try:
        issue.add_to_labels("ab-needs-human")
    except Exception as e:
        logger.warning(f"feature_build: could not label {issue.number} needs-human: {e}")
    # Explain on the issue why no PR was opened.
    try:
        issue.create_comment(
            "🤖 **AppBuilder — Feature Auto-Drive**\n\n"
            "An automatic build was attempted but could not be completed cleanly, so "
            "**no PR was opened**. It stays open here for a human.\n\n"
            f"**Reason:** {reason}\n\n"
            "<!-- ab-boundary-flag: v1 -->"
        )
    except Exception as e:
        logger.warning(f"feature_build: could not comment on {issue.number}: {e}")
    # Record the issue as flagged for a human and refresh the counters.
    issue_id = f"{gh_repo.full_name}:{issue.number}"
    record = {"title": (issue.title or "")[:200], "issue_url": getattr(issue, "html_url", "") or "",
              **(extra or {}), "status": "feature_flagged", "flag_kind": flag_kind,
              "reason": reason, "timestamp": datetime.now().isoformat()}

    def replace(processed):
        """Intentionally replace the flagged outcome, not the global store."""
        guard_publication_evidence(processed, [issue_id])
        prior = processed.get(issue_id) or {}
        retained = {"feature_checkpoint": prior["feature_checkpoint"],
                    "pipeline": "feature_build"} if prior.get("feature_checkpoint") else {}
        processed[issue_id] = {**_identity(prior), **retained, **record}

    update_processed(replace)


class _HandoffRefused(RuntimeError):
    """The record's current authority is not one the feature pipeline may hand off from."""


# Statuses the feature pipeline itself owns; any other status is a newer hold or result.
_HANDOFF_FROM = {"feature_building", "awaiting_local", "feature_needs_info", "processing"}


def _handoff_to_fix_pipeline(repo_obj, issue, classify_result, why):
    """Run a classified-buildable request through the SAME pipeline a normal
    GitHub issue takes (fix_engine.process_single_issue: triage, fix
    generation, cross-provider reviewer panel, syntax/boundary/secrets gates,
    PR to the integration branch). Used when no mutating-agent model exists,
    instead of parking a request the classifier already cleared. The
    classifier's verdict is stamped on the record first so the Status table
    shows why it went this way; process_single_issue keeps those fields
    until it writes its own terminal status."""
    # Stamp the classifier's verdict on the issue's record so the Status page shows it.
    issue_id = f"{repo_obj.full_name}:{issue.number}"
    fields = {
        "status": "processing",
        "pipeline": "fix_engine",
        "handoff_reason": why,
        "feature_skill": classify_result.get("skill"),
        "classifier_reason": classify_result.get("reason", ""),
        "timestamp": datetime.now().isoformat(),
    }
    def handoff(processed):
        """Compare fresh authority, then patch only handoff markers onto the current record.

        A newer hold, terminal result or marker (any status outside the feature-owned set)
        refuses the handoff. The checkpoint and every other field are kept (merge, not replace);
        receipts live in the journal and are not touched.
        """
        guard_publication_evidence(processed, [issue_id])
        current = processed.get(issue_id) or {}
        if (current.get("status") is not None and current.get("status") not in _HANDOFF_FROM
                and not _is_classifier_error_record(current)):
            raise _HandoffRefused(f"record is now {current.get('status')!r}")
        processed[issue_id] = {**current, **fields}

    try:
        update_processed(handoff)
    except _HandoffRefused as refused:
        logger.warning(f"feature_build: {issue_id} handoff refused: {refused}; newer state kept")
        return False, f"Handoff refused: {refused}"
    logger.info(f"feature_build: {issue_id} — {why}; handing off to the standard fix pipeline")
    # Run the normal fix pipeline; any error marks the issue failed instead of raising.
    try:
        # The feature scan's claim stays held through the whole fix run: no release/reacquire gap.
        return process_single_issue(repo_obj.full_name, issue.number, claim_held=True)
    except ProcessedStoreError as e:
        logger.error(f"feature_build: hand-off history unavailable for {issue_id}: {e}")
        return False, f"History persistence failed: {e}"
    except Exception as e:
        logger.exception(f"feature_build: fix-pipeline hand-off raised for {issue_id}: {e}")
        _mark_failed(issue_id, f"Fix-pipeline hand-off failed: {e}")
        return False, f"fix pipeline hand-off failed: {e}"


def reconcile_published_feature(repo_obj, issue, config, processed=None):
    """Reconcile deterministic remote branch and PR identity before classifier/build dispatch.

    If an earlier cycle published a branch or PR but failed to persist the terminal
    history record (e.g. transient ProcessedStoreError), recover the published outcome,
    commit the record to processed history, and return (True, record) so the issue
    is not re-classified, re-generated, or force-pushed over.

    Returns:
        (True, record) if a published outcome was recovered or already exists.
        (False, None) if no published outcome exists remotely (safe to classify/build).
    """
    repo_name = getattr(repo_obj, "full_name", "") or getattr(repo_obj, "name", "owner/repo")
    issue_number = getattr(issue, "number", 0)
    issue_id = f"{repo_name}:{issue_number}"
    # Before any GitHub lookup or journal write. A block propagates: it is neither a recovery nor "absent".
    check_publication_evidence(issue_id)
    target_branch = auto_branch_name("feature", issue=issue)
    base_branch, _ = integration_branch(config, repo_obj)

    journal = load_feature_publications().get(issue_id) or {}

    # 1. Check for existing open PR
    existing_pr = find_existing_pull_request(repo_obj, target_branch, base_branch)
    if existing_pr:
        pr_url = getattr(existing_pr, "html_url", "") or f"https://github.com/{repo_name}/pull/{getattr(existing_pr, 'number', '')}"
        head = getattr(existing_pr, "head", None)
        head_sha = getattr(head, "sha", None) or journal.get("commit") or ""
        extra = {
            "branch": target_branch,
            "commit": head_sha,
            "commit_type": "Pull Request",
            **{k: v for k, v in journal.items() if k in (
                "build_mode", "build_model", "guardrail_rounds", "review_confidence", "feature_skill"
            )},
            "recovered": True,
        }
        try:
            _mark_built(issue_id, pr_url, extra=extra)
            clear_feature_publication(issue_id)
        except PublicationBlocked:
            raise
        except ProcessedStoreError as e:
            logger.warning(f"reconcile_published_feature: recovered open PR {pr_url} for {issue_id}, "
                           f"but persistence failed: {e}")
        except Exception as e:
            logger.warning(f"reconcile_published_feature: recording built PR failed: {e}")
        return True, {"status": "feature_built", "pr_url": pr_url, **extra}

    # 2. Check for closed/merged PR
    try:
        owner = getattr(getattr(repo_obj, "owner", None), "login", "") or repo_name.split("/")[0]
        head_param = f"{owner}:{target_branch}"
        closed_prs = repo_obj.get_pulls(state='closed', head=head_param, base=base_branch)
        for pr in closed_prs:
            pr_url = getattr(pr, "html_url", "") or f"https://github.com/{repo_name}/pull/{getattr(pr, 'number', '')}"
            head = getattr(pr, "head", None)
            head_sha = getattr(head, "sha", None) or journal.get("commit") or ""
            if getattr(pr, "merged", False):
                extra = {
                    "branch": target_branch,
                    "commit": head_sha,
                    "commit_type": "Pull Request",
                    "merged": True,
                    "recovered": True,
                }
                try:
                    _mark_built(issue_id, pr_url, extra=extra)
                    clear_feature_publication(issue_id)
                except PublicationBlocked:
                    raise
                except ProcessedStoreError:
                    pass
                except Exception:
                    pass
                return True, {"status": "feature_built", "pr_url": pr_url, **extra}
            else:
                extra = {
                    "branch": target_branch,
                    "commit": head_sha,
                    "commit_type": "Pull Request",
                    "closed": True,
                    "recovered": True,
                }
                try:
                    _mark_failed(issue_id, f"PR {pr_url} was closed", extra=extra)
                    clear_feature_publication(issue_id)
                except PublicationBlocked:
                    raise
                except ProcessedStoreError:
                    pass
                except Exception:
                    pass
                return True, {"status": "feature_failed", "pr_url": pr_url, **extra}
    except PublicationBlocked:
        raise
    except Exception as e:
        logger.warning(f"reconcile_published_feature: closed PR check failed for {target_branch}: {e}")

    # 3. Check for branch-only publication
    branch_obj = None
    try:
        branch_obj = repo_obj.get_branch(target_branch)
    except Exception:
        pass

    if branch_obj:
        commit_obj = getattr(branch_obj, "commit", None)
        remote_sha = getattr(commit_obj, "sha", None) or (commit_obj if isinstance(commit_obj, str) else None) or journal.get("commit")
        if remote_sha:
            extra = {
                "branch": target_branch,
                "commit": remote_sha,
                "commit_type": "branch",
                **{k: v for k, v in journal.items() if k in (
                    "build_mode", "build_model", "guardrail_rounds", "review_confidence", "feature_skill"
                )},
                "recovered": True,
            }
            reason = f"Published feature branch {target_branch} at {remote_sha}; completion failed"
            try:
                _mark_failed(issue_id, reason, extra=extra)
                clear_feature_publication(issue_id)
            except PublicationBlocked:
                raise
            except ProcessedStoreError as e:
                logger.warning(f"reconcile_published_feature: recovered branch-only publication for {issue_id}, "
                               f"but persistence failed: {e}")
            except Exception as e:
                logger.warning(f"reconcile_published_feature: recording failed branch failed: {e}")
            return True, {"status": "feature_failed", "reason": reason, **extra}

    return False, None


def _blocked_message(blocked):
    """The explicit refusal for a record that holds unreconciled publication evidence."""
    return (f"Stopped: {blocked}. No further work, record change or receipt retirement was made after the "
            "block, and the publication evidence is preserved. Earlier external or local actions in this run "
            "may already have happened, so check GitHub and the record before any manual reconciliation.")


def build_feature(gh, repo_obj, issue, classify_result, config):
    """Keep persistence failures on every build exit within the tuple-return contract."""
    try:
        return _build_feature(gh, repo_obj, issue, classify_result, config)
    except PublicationBlocked as blocked:
        # Explicit stop: nothing was marked failed, cleared, retired or acknowledged by this path.
        logger.warning(f"feature_build: stopped: {blocked}")
        return False, _blocked_message(blocked)
    except ProcessedStoreError as e:
        logger.error(f"feature_build: history persistence failed: {e}")
        return False, f"History persistence failed (external build actions may have completed): {e}"


# Builds may hand off to an issue fix; the guard supports nested owners.
build_feature = fix_update_guard.track(build_feature)


def _build_feature(gh, repo_obj, issue, classify_result, config):
    """Run Phase 2; let the public wrapper translate typed storage failures.

    Ordinary build errors are recorded below. A storage error must not be
    rewritten as a build failure or cause another attempt after external success.
    """
    # Issue identifiers and the skill chosen by the classifier.
    repo_name = repo_obj.full_name
    import local_requests
    issue_id = local_requests.ReceiptScope(f"{repo_name}:{issue.number}")
    config = {**config, "_feature_issue_id": issue_id}
    from local_repo_agent import LocalAgentResponseError

    # Set when the GitHub check closes or cannot verify the issue; the finally below then
    # leaves completed receipts alone (a stop never retires anything).
    halted = []
    # Statuses this run may publish from: its own checkpoint status, or the one it started with
    # (None when no record exists yet). A different status later is a newer hold or result.
    owned_statuses = (*_FEATURE_OWNED, (load_processed().get(issue_id) or {}).get("status"))
    # Set only after THIS invocation's own terminal write (_mark_failed, _mark_built or
    # _flag_incomplete) returned. A stale status from an earlier attempt never sets it, and
    # neither does an exception, so a failed write leaves this run's completed receipts intact.
    terminal = False

    def _stopped():
        """Fresh GitHub check before NEW work; (False, why) when closed or unverifiable, else None.

        Nothing is cleared or overwritten on a stop: receipts, checkpoints and patches stay as saved.
        Storage errors from the closed-marker write propagate to build_feature. Not atomic with GitHub.
        """
        try:
            admitted, why = issue_admits_work(repo_name, issue.number, issue_id, config)
        except Exception as e:
            # E.g. the closed marker could not be saved: still a stop, never a retirement,
            # and the original error is re-raised unchanged (never swallowed).
            halted.append(type(e).__name__)
            raise
        if not admitted:
            halted.append(why)
            return False, why
        return None

    def _flag_unless_stopped(result, reason, **kw):
        """Flag for a human (GitHub label + comment) only if the issue is still verified open."""
        nonlocal terminal
        stopped = _stopped()
        if stopped:
            return stopped
        _flag_incomplete(repo_obj, issue, reason, **kw)
        terminal = True
        return False, result

    # Guard before any receipt reconciliation, fresh start or no-model handoff/flag.
    stopped = _stopped()
    if stopped:
        return stopped
    if local_requests.pending(issue_id):
        outcome = local_requests.status(issue_id)
        if outcome in ("running", "unavailable"):
            return False, "Waiting for tracked local build inference (" + outcome + ")"
        if outcome != "done":
            return _flag_unless_stopped(
                "dispatch_outcome_unknown", "Tracked local build dispatch outcome remains unknown",
                flag_kind="dispatch_outcome_unknown",
                extra={"feature_checkpoint": load_processed().get(issue_id, {}).get("feature_checkpoint")})
    skill_name = classify_result.get("skill")
    if not skill_name:
        # A "build" verdict with no resolvable skill is exactly the
        # half-shipped outcome skills exist to prevent — refuse and flag
        # rather than let a recipe-less agent improvise.
        return _flag_unless_stopped("no skill resolved", "Classified as buildable, but no matching "
                                    "skill/recipe was available to build it safely.")

    # Fast-fail before the (expensive) clone+lock below if no model has the
    # mutating-agent capability configured at all -- same early-exit UX
    # _find_claude_cli_slot used to give, now derived from the picker's own
    # capability filter instead of a hardcoded provider name.
    mode = _build_mode(config)
    if mode is None:
        stopped = _stopped()
        if stopped:
            return stopped
        if config.get("feature_build_fix_pipeline_fallback", True):
            return _handoff_to_fix_pipeline(
                repo_obj, issue, classify_result,
                "no build-capable model (claude_cli agent or tool-calling model) is configured")
        return _flag_unless_stopped("no build-capable model configured",
                                    "Feature building requires a claude_cli agent or a "
                                    "tool-calling model in the LLM Vault, and none is set up.")
    logger.info(f"feature_build: {issue_id} — build agent mode {mode}")

    # Only one build at a time; defer if another is running.
    if not _BUILD_LOCK.acquire(blocking=False):
        logger.info(f"feature_build: another build is already in progress — deferring {issue_id}")
        return False, "build lock busy"

    publication = {}
    build_state = None
    run_id = uuid.uuid4().hex  # only this run may retire the marker it writes
    try:
        # Everything below runs while holding the build lock (released in finally).
        token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN", "")
        if not token:
            return _flag_unless_stopped("no GitHub token", "No GitHub token configured.")

        # Boundary rules for the prompt; a rendering error just means none are shown.
        boundaries_block = ""
        try:
            boundaries_block = feature_boundary.render_boundaries_for_prompt(config.get("feature_boundaries") or [])
        except Exception:
            pass

        # The skill's recipe text is required.
        skill_text = skills_loader.skill_instructions(skill_name)
        if not skill_text:
            return _flag_unless_stopped("skill text unavailable", f"Skill \"{skill_name}\" was chosen "
                                        f"but its recipe could not be loaded.")

        # Build timeout, and a fresh branch name for this feature.
        timeout_s = int(config.get("feature_build_timeout_s", 1800) or 1800)
        branch_name = auto_branch_name("feature", issue=issue)
        # dev, never main -- features promote dev -> qa -> main like everything else.
        base_branch, base_why = integration_branch(config, repo_obj)
        logger.info(f"feature_build: targeting {base_branch} -- {base_why}")

        # Fresh start: recheck right before the clone/branch work begins.
        stopped = _stopped()
        if stopped:
            return stopped

        # Work in a temp directory removed automatically when done.
        with tempfile.TemporaryDirectory() as tmp_dir:
            # Clone into tmp/repo using a token-bearing URL; skills go in tmp/skills.
            checkout_path = os.path.join(tmp_dir, "repo")
            skills_root = os.path.join(tmp_dir, "skills")
            clone_url = repo_obj.clone_url.replace("https://", f"https://{token}@")
            logger.info(f"feature_build: cloning {repo_name} for {issue_id}...")
            # Clone the integration branch: the default branch is main, and a
            # feature forked from main carries main's VERSION into its dev PR.
            repo_git = git.Repo.clone_from(clone_url, checkout_path, branch=base_branch)
            # Strip the token back out immediately — never let it sit in
            # .git/config for the duration of an agentic build with shell
            # access to this same directory. Re-applied only transiently via
            # _authenticated_remote() right before the push below.
            repo_git.remotes.origin.set_url(repo_obj.clone_url)

            # Create and switch to the feature branch.
            try:
                repo_git.create_head(branch_name, force=True).checkout()
            except Exception as e:
                logger.error(f"feature_build: could not create branch {branch_name} for {issue_id}: {e}")
                _mark_failed(issue_id, f"Could not create build branch: {e}")
                terminal = True
                return False, f"branch creation failed: {e}"

            if mode == "local_agent" or load_processed().get(issue_id, {}).get("feature_checkpoint"):
                from feature_checkpoint import FeatureCheckpoint
                build_state = FeatureCheckpoint(
                    issue_id, repo_git,
                    {"repo": repo_name, "title": issue.title, "body": issue.body,
                     "skill": skill_text, "boundaries": config.get("feature_boundaries"),
                     "base_branch": base_branch},
                    classify_result, load_processed, update_processed)
                mode = build_state.data.get("mode", mode)

            # Write the skill files where the agent can read them.
            skill_dir = _materialize_skill(skills_root, skill_name)
            extra_add_dirs = [skill_dir] if skill_dir else None

            # Build the prompt and run the agent; used_model records which model ran.
            prompt = _build_prompt(issue.title or "", issue.body or "", skill_name, skill_text, boundaries_block)
            used_model = {}
            if build_state:
                used_model.update(build_state.data.get("used_model", {}))
            agent_kwargs = ({"checkpoint": build_state.save_turn,
                             "resume_state": build_state.data.get("agent_state")} if build_state else {})
            try:
                if build_state and build_state.data["stage"] != "build":
                    raw = json.dumps(build_state.data["summary"])
                else:
                    stopped = _stopped()
                    if stopped:
                        return stopped
                    if build_state:
                        build_state.save(mode=mode)
                    raw = _run_build_agent(prompt, config, checkout_path, extra_add_dirs, timeout_s,
                                           mode=mode, used_model_out=used_model, **agent_kwargs)
                    if build_state:
                        repo_git.git.add(A=True)
                        if mode == "local_agent" and not _changed_files(repo_git):
                            raise LocalAgentResponseError("Local build made no file changes")
                        build_state.save("docs", summary=_loads_llm_json_object(raw) or {},
                                         used_model=used_model, agent_state=None)
            except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown,
                    LocalAgentResponseError, ProcessedStoreError):
                raise
            except Exception as e:
                logger.error(f"feature_build: build agent call failed for {issue_id}: {e}")
                _mark_failed(issue_id, f"Build agent call failed: {e}")
                terminal = True
                return False, f"build agent failed: {e}"

            # Parse the agent's JSON summary; anything unparseable becomes an empty summary.
            try:
                agent_summary = _loads_llm_json_object(raw) or {}
                if not isinstance(agent_summary, dict):
                    agent_summary = {}
            except Exception:
                agent_summary = {}

            # Stage everything and check the real diff; no changes means the build failed.
            repo_git.git.add(A=True)
            changed = _changed_files(repo_git)
            if not changed:
                if mode == "local_agent":
                    raise LocalAgentResponseError("Local build made no file changes")
                logger.info(f"feature_build: agent made no changes for {issue_id}")
                _mark_failed(issue_id, "The build agent ran but made no file changes.")
                terminal = True
                return False, "no changes made"

            # Deterministic docs-completeness gate — one corrective turn,
            # then give up and flag rather than ship an undocumented feature
            # silently. The syntax/review/test guardrails follow below.
            if ((config.get("feature_require_docs", True) and not _docs_touched(changed))
                    or (build_state and build_state.data["stage"] == "docs"
                        and build_state.data.get("agent_state"))):
                # Ask the agent once more to add docs, keeping its new summary if it returns one.
                nudge = _DOCS_NUDGE_TMPL.format(files=", ".join(_non_doc_files(changed)))
                # Checked outside the try below so a storage failure is never swallowed there.
                stopped = _stopped()
                if stopped:
                    return stopped
                try:
                    if build_state:
                        build_state.save("docs")
                    raw2 = _run_build_agent(prompt + "\n\n" + nudge, config, checkout_path,
                                            extra_add_dirs, timeout_s, mode=mode,
                                            used_model_out=used_model,
                                            **({"checkpoint": build_state.save_turn,
                                                "resume_state": build_state.data.get("agent_state")} if build_state else {}))
                    agent_summary2 = _loads_llm_json_object(raw2) or {}
                    if isinstance(agent_summary2, dict):
                        agent_summary = agent_summary2
                    if build_state:
                        build_state.save("guard", summary=agent_summary, agent_state=None)
                except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown,
                        LocalAgentResponseError, ProcessedStoreError):
                    raise
                except Exception as e:
                    logger.warning(f"feature_build: docs corrective turn failed for {issue_id}: {e}")
                # Re-check the real diff; still no docs means flag for a human.
                repo_git.git.add(A=True)
                changed = _changed_files(repo_git)
                if not _docs_touched(changed):
                    return _flag_unless_stopped(
                        "docs gate failed",
                        "The build touched " + ", ".join(_non_doc_files(changed)) +
                        " but never updated any docs/*.md page, even after one corrective attempt.")

            # Same guardrails a normal fix passes before its PR: syntax,
            # skeptical reviewer panel, repository tests. A correctable
            # failure goes back to the agent in this same checkout (its work
            # so far is kept) for up to feature_build_correction_rounds turns.
            rounds = max(0, int(config.get("feature_build_correction_rounds", 3) or 0))
            guard_history = list(build_state.data.get("guard_history", [])) if build_state else []
            review_conf = None
            if build_state and build_state.data.get("round", 0) > rounds:
                raise ValueError("Saved build correction budget exceeds the current setting")
            # Each round runs the checks; on failure, record it and either give up or ask for a fix.
            for rnd in range(build_state.data.get("round", 0) if build_state else 0, rounds + 1):
                if build_state and build_state.data["stage"] == "correct":
                    stopped = _stopped()
                    if stopped:
                        return stopped
                    raw_fix = _run_build_agent(
                        prompt + "\n\n" + build_state.data["feedback"], config, checkout_path,
                        extra_add_dirs, timeout_s, mode=mode, used_model_out=used_model,
                        checkpoint=build_state.save_turn, resume_state=build_state.data.get("agent_state"))
                    agent_summary = _loads_llm_json_object(raw_fix) or agent_summary
                    build_state.save("guard", summary=agent_summary, agent_state=None)
                if build_state:
                    build_state.save("guard", round=rnd, summary=agent_summary,
                                     used_model=used_model, guard_history=guard_history, agent_state=None)
                stopped = _stopped()
                if stopped:
                    return stopped
                ok, kind, detail, review_conf = _run_guardrails(
                    checkout_path, repo_git, repo_name, issue, issue_id, config, used_model.get("key"))
                if kind not in ("awaiting_local", "dispatch_outcome_unknown"):
                    guard_history.append({"round": rnd, "gate": kind, "model": used_model.get("model"),
                                          "detail": detail[:1500]})
                logger.info(f"feature_build: {issue_id} guardrails round {rnd}: {kind}"
                            + (f" — {detail[:300]}" if detail else ""))
                # All checks passed: stop looping.
                if ok:
                    if build_state:
                        build_state.save(guard_history=guard_history, review_confidence=review_conf)
                    break
                if kind in ("awaiting_local", "dispatch_outcome_unknown"):
                    if build_state is None:
                        from feature_checkpoint import FeatureCheckpoint
                        build_state = FeatureCheckpoint(
                            issue_id, repo_git,
                            {"repo": repo_name, "title": issue.title, "body": issue.body,
                             "skill": skill_text, "boundaries": config.get("feature_boundaries"),
                             "base_branch": base_branch},
                            classify_result, load_processed, update_processed)
                    build_state.save("guard", round=rnd, summary=agent_summary, used_model=used_model,
                                     mode=mode, guard_history=guard_history, agent_state=None,
                                     consume_receipts=False)
                    build_state.pause(detail, uncertain=kind == "dispatch_outcome_unknown"
                                      and not local_requests.pending(issue_id))
                    return False, kind
                # Details saved on the issue record if this build is flagged.
                record = {"build_mode": mode, "build_model": used_model.get("model"),
                          "guardrail_rounds": guard_history, "failure_gate": kind,
                          "feature_skill": skill_name}
                # Checks could not run at all: flag for a human rather than retry.
                if kind in ("review_unavailable", "sandbox_unavailable"):
                    flagged = _flag_unless_stopped(
                        kind, f"The build could not be checked before opening a PR "
                              f"({kind.replace('_', ' ')}): {detail[:800]}",
                        flag_kind=kind, extra=record)
                    return flagged
                # Out of correction rounds: flag for a human.
                if rnd >= rounds:
                    return _flag_unless_stopped(
                        f"guardrails failed: {kind}",
                        f"The build still failed the {_GATE_LABELS.get(kind, kind)} "
                        f"after {rounds} correction round(s): {detail[:1500]}",
                        flag_kind="guardrails_failed", extra=record)
                # Send the failure back to the agent and let it fix things in place.
                if build_state:
                    from fix_progress import FixProgress
                    progress = FixProgress(build_state.data["identity"], build_state.data.get("progress"))
                    progress.record({"kind": kind, "detail": detail,
                                     "receipt_ids": local_requests.evidence(issue_id)},
                                    "lm" if mode == "local_agent" else "cloud")
                    if mode == "local_agent" and progress.cloud_allowed(config):
                        alternate = _build_mode({**config, "LM_REPO_TOOLS": False})
                        if alternate:
                            mode = alternate
                feedback = _GUARDRAIL_FEEDBACK_TMPL.format(
                    round=rnd + 1, rounds=rounds, gate=_GATE_LABELS.get(kind, kind),
                    detail=detail[:6000])
                if build_state:
                    build_state.save("correct", round=rnd + 1, feedback=feedback, agent_state=None,
                                     summary=agent_summary, used_model=used_model,
                                     guard_history=guard_history, progress=progress.data, mode=mode)
                    continue
                # Checked outside the try below so a storage failure is never swallowed there.
                stopped = _stopped()
                if stopped:
                    return stopped
                try:
                    raw_fix = _run_build_agent(prompt + "\n\n" + feedback, config, checkout_path,
                                               extra_add_dirs, timeout_s, mode=mode,
                                               used_model_out=used_model)
                    summary_fix = _loads_llm_json_object(raw_fix) or {}
                    if isinstance(summary_fix, dict) and summary_fix.get("pr_body"):
                        agent_summary = summary_fix
                except Exception as e:
                    logger.warning(f"feature_build: correction round {rnd + 1} failed for {issue_id}: {e}")
            # Stage and list the final changes after the last round.
            repo_git.git.add(A=True)
            changed = _changed_files(repo_git)

            # Commit the build to the feature branch.
            commit_msg = f"AI Feature #{issue.number}: {(issue.title or '')[:50]}"
            commit_hash = repo_git.index.commit(commit_msg).hexsha

            # Last check before anything leaves this machine. Closed or unknown: nothing is pushed.
            stopped = _stopped()
            if stopped:
                return stopped

            try:
                # branch_name comes from auto_branch_name("feature", ...), so
                # this normally force-pushes AppBuilder's own branch. The
                # guard keeps that true if the naming ever changes --
                # force-pushing a shared branch discards other people's
                # commits.
                _force_ok, _force_why = may_force_push(
                    branch_name, config,
                    repo_default_branch=getattr(repo_obj, "default_branch", None))
                if not _force_ok:
                    logger.info(f"feature_build: pushing {branch_name} without --force — {_force_why}")
                # Write-ahead: the intent is durable BEFORE the one push. If it cannot be
                # recorded (a hold or marker owns the record) nothing is pushed.
                try:
                    op = _record_push_intent(
                        issue_id, run_id, branch=branch_name, commit=commit_hash, refspec=branch_name,
                        force=_force_ok, commit_type="Published feature branch",
                        owned=owned_statuses, create_status="feature_building")
                except IssueStopped as stop:
                    halted.append("push intent not recorded")
                    logger.warning(f"feature_build: {issue_id}: {stop}")
                    return False, str(stop)
                # Push using a temporary token-bearing remote URL, once; never retried.
                try:
                    with _authenticated_remote(repo_git.remotes.origin, repo_obj.clone_url, token):
                        push_or_raise(repo_git.remotes.origin, branch_name, force=_force_ok)
                except Exception as e:  # noqa: BLE001 - the remote may have accepted it
                    raise PublicationUncertain(
                        f"Push of {branch_name} at {commit_hash} raised {type(e).__name__}; the remote may "
                        "have accepted it. The push marker (phase push_intent) is kept; nothing was retried "
                        "or opened. Human reconciliation needed: check GitHub, then reconcile this record "
                        "manually.", park=True) from None
                _advance_publication_phase(
                    issue_id, run_id, op, "push_intent", "pushed", {},
                    f"Push of {branch_name} at {commit_hash} was acknowledged", owned=owned_statuses)
                publication = {"branch": branch_name, "commit": commit_hash, "op": op,
                               "commit_type": "Published feature branch"}
                record_feature_publication(issue_id, {k: v for k, v in publication.items() if k != "op"})
            except PublicationUncertain:
                raise
            # Any other failure before the push marker existed is a clean failure: nothing left the machine.
            except Exception as e:
                if publication:
                    raise
                logger.error(f"feature_build: pre-push step failed for {issue_id}: {e}")
                _mark_failed(issue_id, f"Push failed: {e}")
                terminal = True
                return False, f"push failed: {e}"

            # PR title and the hidden marker linking the PR to the issue.
            pr_title = f"AI Feature #{issue.number}: {(issue.title or '')[:60]}"
            marker = _FEATURE_DRIVE_MARKER.format(repo=repo_name, number=issue.number)
            # Shaped to the fleet PR template. AGENTS.md requires every PR to
            # carry an explicit Intent & Problem Statement, and the skeptical
            # panel is told to lower confidence when one is missing -- so a body
            # that opens with "Automated feature build for #N" was asking to be
            # rejected on a rule this repo wrote itself. The issue is the
            # authoritative statement of intent; quote it.
            try:
                import pr_template
                _touch_done = ', '.join(agent_summary.get('touchpoints_done') or []) or '(not reported)'
                _touch_skip = ', '.join(agent_summary.get('touchpoints_skipped') or []) or '(none reported)'
                pr_body = pr_template.render(
                    intent=pr_template.from_issue(
                        issue.number, issue.title or "", issue.body or "",
                        getattr(issue, "html_url", None)),
                    solution=(
                        f"Built by AppBuilder's feature drive.\n\n"
                        f"- **Skill used:** {skill_name}\n"
                        f"- **Classifier reason:** {classify_result.get('reason', '')}\n"
                        f"- **Files changed:** {', '.join(changed)}\n\n"
                        f"**Agent's own account:**\n"
                        f"{agent_summary.get('pr_body', '(none provided)')}"),
                    guardrails=(
                        f"- Touch-points done: {_touch_done}\n"
                        f"- Touch-points skipped: {_touch_skip}\n"
                        f"- Build agent: {mode} ({used_model.get('model') or 'unknown model'})"),
                    verification=(
                        f"Before this PR was opened: syntax check passed, skeptical reviewer panel "
                        f"approved"
                        + (f" (confidence {review_conf:.0%})" if isinstance(review_conf, (int, float)) else "")
                        + f", repository tests passed — after {len(guard_history) - 1} correction "
                        f"round(s). Repository CI runs on this PR."),
                ) + f"\n{marker}"
            except Exception:  # noqa: BLE001 — never block a build on body rendering
                # Plain fallback PR body if the template could not be rendered.
                pr_body = (
                    f"Automated feature build for #{issue.number}.\n\n"
                    f"**Classifier reason:** {classify_result.get('reason', '')}\n\n"
                    f"**Skill used:** {skill_name}\n\n"
                    f"**Files changed:** {', '.join(changed)}\n\n"
                    f"**Agent's own account:**\n{agent_summary.get('pr_body', '(none provided)')}\n\n"
                    f"Touch-points done: {', '.join(agent_summary.get('touchpoints_done') or []) or '(not reported)'}\n"
                    f"Touch-points skipped: {', '.join(agent_summary.get('touchpoints_skipped') or []) or '(none reported)'}\n\n"
                    f"{marker}"
                )

            # Closed (or unverifiable) after the push: keep the published branch and its journal
            # entry exactly as recorded, but open no PR and add no labels.
            stopped = _stopped()
            if stopped:
                return False, (f"{stopped[1]}; feature branch {branch_name} at {commit_hash} "
                               f"stays published, no PR opened")

            # Reuse the exact open PR for this branch and commit, or create one. Every
            # uncertainty keeps the marker and creates nothing more.
            _ensure_label(repo_obj, "ab-feature-drive")
            try:
                pr = find_exact_open_pull_request(
                    repo_obj, head_repo=repo_name, head_ref=branch_name, base_repo=repo_name,
                    base_ref=base_branch, commit_sha=commit_hash)
            except PublicationLookupError as e:
                raise PublicationUncertain(
                    f"Pushed {branch_name} at {commit_hash}, but the open PR lookup could not be proven "
                    f"({e}); the marker (phase pushed) is kept; no PR was created. Human reconciliation "
                    "needed: check GitHub, then reconcile this record manually.", park=True) from e
            if pr is not None:
                _advance_publication_phase(
                    issue_id, run_id, op, "pushed", "pr_opened",
                    {"pr_url": pr.html_url, "commit_type": "Pull Request"},
                    f"Pushed {branch_name} at {commit_hash}; an existing PR {pr.html_url} was found",
                    owned=owned_statuses)
            else:
                # Intent first: any create error (422 or timeout included) leaves it, with no
                # lookup afterwards and no second create, because the PR may already exist.
                _advance_publication_phase(
                    issue_id, run_id, op, "pushed", "pr_intent",
                    {"head": branch_name, "base": base_branch},
                    f"Pushed {branch_name} at {commit_hash}; about to create a PR", owned=owned_statuses)
                try:
                    pr = repo_obj.create_pull(title=pr_title, body=pr_body, head=branch_name, base=base_branch)
                except Exception as ce:  # noqa: BLE001 - the PR may or may not exist now
                    raise PublicationUncertain(
                        f"Pushed {branch_name} at {commit_hash}, but PR creation raised {type(ce).__name__}; "
                        "a PR may or may not exist. The marker (phase pr_intent) is kept; no lookup, second "
                        "create or retry was made. Human reconciliation needed: check GitHub, then reconcile "
                        "this record manually.", park=True) from None
                try:
                    pr = verify_publication_pull_request(
                        pr, head_repo=repo_name, head_ref=branch_name, base_repo=repo_name,
                        base_ref=base_branch, commit_sha=commit_hash)
                    created_url = pr.html_url
                except Exception as ve:  # noqa: BLE001 - it exists, but its identity is unproven
                    detail = ve if isinstance(ve, PublicationLookupError) else type(ve).__name__
                    raise PublicationUncertain(
                        f"Pushed {branch_name} at {commit_hash}, but the created PR could not be verified "
                        f"({detail}); the marker (phase pr_intent) is kept; no second create or lookup was "
                        "made. Human reconciliation needed: check GitHub, then reconcile this record "
                        "manually.", park=True) from ve
                _advance_publication_phase(
                    issue_id, run_id, op, "pr_intent", "pr_opened",
                    {"pr_url": created_url, "commit_type": "Pull Request"},
                    f"Pushed {branch_name} at {commit_hash}; PR created at {created_url}", owned=owned_statuses)
            # Label the PR as a feature-drive build; a labelling error is only logged.
            try:
                pr.add_to_labels("ab-feature-drive")
            except Exception as e:
                logger.warning(f"feature_build: could not label PR #{pr.number}: {e}")

            # Record success with build details and return the PR URL.
            pr_url = pr.html_url
            publication.update(pr_url=pr_url, commit_type="Pull Request")
            extra_details = {
                **{k: v for k, v in publication.items() if k != "op"},
                "build_mode": mode, "build_model": used_model.get("model"),
                "guardrail_rounds": guard_history, "review_confidence": review_conf,
                "feature_skill": skill_name}
            record_feature_publication(issue_id, extra_details)
            try:
                # One transaction: confirmed result written and only this run's marker removed.
                if not _finalize_feature_built(issue_id, run_id, op, pr_url, extra_details, owned_statuses):
                    halted.append("a newer record owns this issue")
                    return False, (f"Built feature PR {pr_url} ({branch_name} at {commit_hash}), but the "
                                   "record changed concurrently; its newer state and the publication marker "
                                   "are kept for reconciliation")
                terminal = True
                clear_feature_publication(issue_id)
            except ProcessedStoreError as e:
                message = (f"Built feature PR {pr_url} ({branch_name} at {commit_hash}); "
                           f"History persistence failed: {e}")
                logger.error(f"feature_build: {issue_id}: {message}")
                return False, message
            logger.info(f"feature_build: {issue_id} built -> {pr_url}")
            return True, pr_url
    # Any unexpected error is logged and recorded instead of raised.
    except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown) as e:
        if build_state is None:
            raise
        build_state.pause(str(e), uncertain=isinstance(e, llm_client.LmPoolDispatchUnknown)
                          and not local_requests.pending(issue_id))
        return False, str(e)
    except LocalAgentResponseError as e:
        if build_state is None:
            raise
        from fix_progress import FixProgress
        progress = FixProgress(build_state.data["identity"], build_state.data.get("progress"))
        recorded = progress.record({"kind": "invalid_json", "detail": str(e),
                                    "receipt_ids": local_requests.evidence(issue_id)}, "lm")
        count = build_state.data.get("generation_failures", 0) + int(recorded)
        build_state.data.update(progress=progress.data, generation_failures=count)
        build_state.data["consumed_requests"] = sorted(
            set(build_state.data.get("consumed_requests", [])) | set(local_requests.evidence(issue_id)))
        if progress.cloud_allowed(config):
            alternate = _build_mode({**config, "LM_REPO_TOOLS": False})
            if alternate:
                build_state.data.update(mode=alternate, agent_state=None)
        # Retain the pre-inference snapshot: the failed executor may have rolled back live edits.
        if count >= max(2, int(config.get("feature_build_correction_rounds", 3)) + 1):
            build_state.pause("Local build repeatedly returned unusable output", uncertain=True)
        else:
            build_state.pause(str(e))
        local_requests.consume(issue_id, build_state.data["consumed_requests"])
        return False, str(e)
    except PublicationUncertain as uncertain:
        # Never success, failure or retryable: keep the marker and receipts, park once if owned.
        halted.append("publication uncertain")
        logger.error(f"feature_build: {issue_id}: {uncertain}")
        if uncertain.park:
            try:
                _park_feature_publication(issue_id, run_id, str(uncertain), owned_statuses)
            except Exception as park_error:  # noqa: BLE001 - the marker alone still blocks everything
                logger.error(f"feature_build: {issue_id}: could not park after uncertain publication: {park_error}")
        return False, str(uncertain)
    except PublicationBlocked as blocked:
        # Evidence appeared: stop without mark_failed, journal clearing, retirement or acknowledgement.
        halted.append("publication evidence")
        logger.warning(f"feature_build: {issue_id} stopped: {blocked}")
        return False, _blocked_message(blocked)
    except ProcessedStoreError:
        raise
    except Exception as e:
        message = f"unexpected error: {e}"
        if publication:
            outcome = f"feature branch {publication['branch']} at {publication['commit']}"
            if publication.get("pr_url"):
                outcome += f" ({publication['pr_url']})"
            message = f"Published {outcome}; completion failed: {e}"
            record_feature_publication(issue_id, {**publication, "status": "feature_failed", "reason": message})
        logger.exception(f"feature_build: {issue_id}: {message}")
        try:
            _mark_failed(issue_id, message, extra=publication)
            terminal = True
            clear_feature_publication(issue_id)
        except PublicationBlocked as blocked:
            halted.append("publication evidence")
            logger.warning(f"feature_build: {issue_id} failure not recorded: {blocked}")
            return False, f"{message}; {_blocked_message(blocked)}"
        except ProcessedStoreError as store_error:
            logger.error(f"feature_build: could not persist build failure for {issue_id}: {store_error}")
            return False, f"{message}; History persistence failed: {store_error}"
        except Exception as store_error:
            logger.error(f"feature_build: could not record build failure for {issue_id}: {store_error}")
            return False, f"{message}; History persistence failed: {store_error}"
        return False, message
    # Always release the build lock.
    finally:
        try:
            # Consume receipts only after this run's own terminal write, never after a stop, and
            # never while any publication marker key exists (fresh read; an unreadable history
            # also skips consumption). A stale status from an earlier attempt is not enough.
            if terminal and not halted and load_processed().get(issue_id, {}).get("status") in (
                    "feature_built", "feature_failed", "feature_flagged"):
                try:
                    check_publication_evidence(issue_id)
                except (PublicationBlocked, ProcessedStoreError):
                    pass
                else:
                    # Only receipts delivered to this run's ReceiptScope are removed.
                    local_requests.consume(issue_id)
        finally:
            _BUILD_LOCK.release()
