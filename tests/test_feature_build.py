#!/usr/bin/env python3
"""Self-test for feature_build.py — Phase 2's mutating build->PR orchestrator.

Run:  python3 ab/test_feature_build.py

feature_build.py imports `main`/`fix_engine`/`llm_client`/`github_ops` (real
app-context modules whose import fully boots the live app as a side effect in
this checkout — see test_skills_loader.py's docstring), so this extracts its
functions by source via ast and execs them with a fully stubbed git/GitHub/
LLM layer — no real clone, push, or LLM call ever happens.

Regression guards this pins:
  - a "build" verdict with no resolvable skill or no claude_cli slot refuses
    and flags rather than attempting an unscoped/recipe-less build
  - an agent run that makes no file changes fails cleanly (feature_failed),
    never reaches the push/PR step
  - the docs-completeness gate: no docs/*.md touched -> ONE corrective turn
    -> still none -> flags (not built), NO PR opened
  - when docs ARE present, the full commit->push->PR path runs, and the PR
    is named/branched EXACTLY "AI Feature #N" / "ai-feature/N-<slug>" (the
    load-bearing detail that makes pr_review._review_one's "skip AppBuilder's
    own AI Fix PR" check NOT match — see test_pr_review_own_pr_skip.py)
  - ground truth for "what changed" is the REAL git diff, never the agent's
    self-reported (and possibly malformed) JSON summary
"""
import ast
import contextlib
import sys

import pytest
from types import SimpleNamespace

from github import GithubException

import branch_policy as real_branch_policy
import feature_boundary as real_feature_boundary
from _history import bind_history


def _load_ns():
    src = open("feature_build.py").read()
    tree = ast.parse(src)

    segs = []
    want_funcs = {
        "_finalize_feature_built", "_park_feature_publication", "_blocked_message",
        "_build_prompt", "_materialize_skill", "_changed_files", "_docs_touched",
        "_non_doc_files", "_run_build_agent", "_mark_failed", "_mark_built",
        "_identity", "_flag_incomplete", "build_feature", "_build_feature", "_handoff_to_fix_pipeline",
        "_build_mode", "_syntax_errors", "_run_guardrails", "_agents_block",
        "reconcile_published_feature",
    }
    want_classes = {"_HandoffRefused"}
    want_assigns = {"_FEATURE_DRIVE_MARKER", "_BUILD_JSON_SCHEMA", "_BUILD_SYSTEM", "_DOCS_NUDGE_TMPL",
                    "_BUILD_SYSTEM_TOOLS", "_GUARDRAIL_FEEDBACK_TMPL", "_GATE_LABELS",
                    "_FEATURE_OWNED", "_HANDOFF_FROM"}
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name in want_classes:
            segs.append(ast.get_source_segment(src, node))
        if isinstance(node, ast.FunctionDef) and node.name in want_funcs:
            segs.append(ast.get_source_segment(src, node))
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if getattr(t, "id", "") in want_assigns:
                    segs.append(ast.get_source_segment(src, node))

    class _NoLog:
        def __getattr__(self, _):
            return lambda *a, **k: None

    _handoffs = []

    def _ensure_label(gh_repo, name):
        gh_repo.ensured_labels.append(name)
        return True

    _candidates_holder = {"candidates": [{
        "key": ("claude_cli", "", "claude"), "provider": "claude_cli", "model": "claude",
        "base_url": "", "api_key": "", "rpm": 0, "available": True, "unavailable_reason": None,
        "caps": {"supports_mutating_agent": True, "native_agentic_tools": True,
                "supports_structured_output": True, "cost_tier": "cheap", "max_complexity": "large",
                "context_window": 200000},
    }]}

    class _FakeLlmClient:
        class LmPoolDeferred(RuntimeError):
            pass

        class LmPoolDispatchUnknown(RuntimeError):
            pass

        def _enumerate_candidates(self, config):
            return list(_candidates_holder["candidates"])
        def get_llm_perf_snapshot(self):
            return {}

    import model_selection as real_model_selection

    _pr_holder = {"existing": None}

    def find_existing_pull_request(repo_obj, target_branch, base_branch):
        return _pr_holder["existing"]

    @contextlib.contextmanager
    def _authenticated_remote(remote, plain_url, token):
        remote.set_url(f"https://TOKEN@{plain_url.split('://', 1)[1]}")
        try:
            yield remote
        finally:
            remote.set_url(plain_url)

    class _FakeSkillsLoader:
        def __init__(self):
            self._files = {}
            self._instructions = {}
        def skill_files(self, name):
            return dict(self._files.get(name, {}))
        def skill_instructions(self, name):
            return self._instructions.get(name, "")
        def agents_context(self, text):
            return ""

    _llm_holder = {"responses": []}  # list of return values, consumed in order; last repeats

    def call_llm(*a, **k):
        _llm_holder.setdefault("calls", []).append({"args": a, "kwargs": k})
        resp = _llm_holder["responses"]
        if not resp:
            return "{}"
        return resp.pop(0) if len(resp) > 1 else resp[0]

    import git as real_git

    # Pre-PR guardrail stubs. Each holder is a list consumed in order (last
    # value repeats); the defaults pass every gate.
    _guard = {"review": [{"verdict": "Approve", "confidence": 0.9, "critique": ""}],
              "verify": [(True, None)], "prepare": [None], "syntax": [{"ok": True}],
              "review_calls": [], "verify_calls": []}

    def _next(key):
        vals = _guard[key]
        return vals.pop(0) if len(vals) > 1 else vals[0]

    def review_fix(repo_path, issue_body, proposed_fixes, **kw):
        _guard["review_calls"].append({"issue_body": issue_body, **kw})
        return _next("review")

    def verify_fix(repo_path, repo_name, config):
        _guard["verify_calls"].append(repo_name)
        return _next("verify")

    class _FakeRepoTools:
        @staticmethod
        def check_file_syntax(path):
            return _next("syntax")

    ns = {
        "logger": _NoLog(),
        "_ensure_label": _ensure_label,
        "llm_client": _FakeLlmClient(),
        "LlmRequirements": real_model_selection.LlmRequirements,
        "select_model": real_model_selection.select_model,
        "find_existing_pull_request": find_existing_pull_request,
        "_authenticated_remote": _authenticated_remote,
        "skills_loader": _FakeSkillsLoader(),
        "fleet_checks": __import__("fleet_checks"),
        "feature_boundary": real_feature_boundary,  # pure/standalone — used for real
        # branch_policy's helpers are pure functions of their arguments, so the
        # real ones are used rather than stubs — same rationale as
        # feature_boundary above. Their ABSENCE was silently defeating this
        # file: build_feature calls auto_branch_name() before the build agent
        # runs, so every case that got that far died with
        # NameError: name 'auto_branch_name' is not defined, which
        # build_feature's broad `except Exception` recorded as a generic
        # "Unexpected error" -> feature_failed. The docs-gate cases below then
        # asserted against a run that never reached the docs gate at all.
        "auto_branch_name": real_branch_policy.auto_branch_name,
        "integration_branch": real_branch_policy.integration_branch,
        "may_force_push": real_branch_policy.may_force_push,
        "call_llm": call_llm,
        "issue_admits_work": lambda repo_name, number, issue_id, cfg: (True, ""),  # open by default
        "process_single_issue": lambda repo, num, claim_held=False: (
            _handoffs.append((repo, num)) or (True, "fix pipeline ran")),
        "uuid": __import__("uuid"),
        "_is_classifier_error_record": lambda rec: False,
        "find_exact_open_pull_request": lambda repo_obj, **kw: _pr_holder["existing"],
        "GithubException": GithubException,
        "git": real_git,  # patched per-test-case via _patch_clone(); real module otherwise
        "os": __import__("os"), "tempfile": __import__("tempfile"),
        "datetime": __import__("datetime").datetime,
        "_BUILD_LOCK": __import__("threading").Lock(),
        "review_fix": review_fix, "verify_fix": verify_fix,
        "prepare_environment": lambda path: _next("prepare"),
        "is_verification_infra_failure": lambda m: bool(m) and str(m).startswith("[infra]"),
        "_worktree_state": lambda path: {},
        "discard_verification_artifacts": lambda path, before: None,
        "repo_tools": _FakeRepoTools(),
        "push_or_raise": lambda remote, refspec, force=False: remote.push(refspec, force=force),
        "_journal": {},
        "load_feature_publications": lambda: ns["_journal"],
        "record_feature_publication": lambda issue_id, details: ns["_journal"].update({issue_id: {**ns["_journal"].get(issue_id, {}), **details}}),
        "clear_feature_publication": lambda issue_id: ns["_journal"].pop(issue_id, None),
    }

    # _robust_json_loads: the real one (fix_engine.py) needs `json` + a regex
    # constant in scope — reuse the exact extraction test_feature_drive_
    # classify.py already does, rather than reimplementing it a third time.
    fe_src = open("fix_engine.py").read()
    fe_tree = ast.parse(fe_src)
    for node in fe_tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in ("_robust_json_loads", "_loads_llm_json_object"):
            segs.insert(0, ast.get_source_segment(fe_src, node))
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if getattr(t, "id", "") in ("_JSON_BAD_ESCAPE_RE", "_JSON_FENCE_RE"):
                    segs.insert(0, ast.get_source_segment(fe_src, node))
    ns["json"] = __import__("json")
    ns["re"] = __import__("re")

    import main  # noqa: F401 -- production import order (circular with llm_client)
    import fix_engine
    import github_ops
    ns.update(PublicationBlocked=fix_engine.PublicationBlocked,
              guard_publication_evidence=fix_engine.guard_publication_evidence,
              PublicationUncertain=fix_engine.PublicationUncertain, IssueStopped=fix_engine.IssueStopped,
              PUBLICATION_EVIDENCE=fix_engine.PUBLICATION_EVIDENCE,
              _PhaseConflict=fix_engine._PhaseConflict,
              PublicationLookupError=github_ops.PublicationLookupError,
              verify_publication_pull_request=github_ops.verify_publication_pull_request)
    # The real write-ahead helpers, bound to this namespace's own history store.
    for node in fe_tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in ("_record_push_intent", "_advance_publication_phase"):
            segs.append(ast.get_source_segment(fe_src, node))
    exec("\n\n".join(segs), ns)
    bind_history(ns)
    # The real evidence check, run against this namespace's own (real-format) history store.
    ns["check_publication_evidence"] = lambda issue_id: ns["update_processed"](
        lambda current: fix_engine.guard_publication_evidence(current, [issue_id]))
    ns["_handoffs"] = _handoffs
    ns["_candidates_holder"] = _candidates_holder
    ns["_pr_holder"] = _pr_holder
    ns["_llm_holder"] = _llm_holder
    ns["_guard"] = _guard
    return ns


# ── fake git.Repo layer ──────────────────────────────────────────────────

class _FakeGitCmd:
    def __init__(self, repo):
        self._repo = repo
    def add(self, A=True):
        pass  # staging is implicit in this fake — _changed_files reads _repo._changed
    def diff(self, *args):
        if "--cached" in args and "--name-only" in args:
            return "\n".join(self._repo._changed)
        return ""
    def checkout(self, branch):
        raise Exception("no such branch")  # forces callers onto create_head, matching real usage


class _FakeIndex:
    def __init__(self, repo):
        self._repo = repo
    def commit(self, msg):
        self._repo.commits.append(msg)
        return SimpleNamespace(hexsha="0123456789abcdef0123456789abcdef01234567")


class _FakeRemote:
    def __init__(self, repo):
        self._repo = repo
        self.pushed = []
        self.urls = []
    def set_url(self, url):
        self.urls.append(url)
    def push(self, branch, force=False):
        self.pushed.append((branch, force))


class _FakeRemotes:
    def __init__(self, repo):
        self.origin = _FakeRemote(repo)


class _FakeHead:
    def __init__(self, repo, name):
        self._repo = repo
        self.name = name
    def checkout(self):
        self._repo.current_branch = self.name


class _FakeRepoGit:
    def __init__(self, changed=None):
        self.remotes = _FakeRemotes(self)
        self.git = _FakeGitCmd(self)
        self.index = _FakeIndex(self)
        self._changed = changed if changed is not None else ["some/file.py"]
        self.commits = []
        self.current_branch = None
        self.created_heads = []
    def create_head(self, name, force=False):
        self.created_heads.append((name, force))
        return _FakeHead(self, name)


class _FakeGhIssue:
    def __init__(self, number=42, title="Add a clear-dongles button", body="Adds a button."):
        self.number = number
        self.title = title
        self.body = body
        self.added_labels = []
        self.comments_posted = []
    def add_to_labels(self, name):
        self.added_labels.append(name)
    def create_comment(self, body):
        self.comments_posted.append(body)


class _FakePR:
    def __init__(self, number=99):
        self.number = number
        self.html_url = f"https://github.com/owner/repo/pull/{number}"
        self.added_labels = []
    def add_to_labels(self, name):
        self.added_labels.append(name)


class _FakeGhRepo:
    def __init__(self):
        self.full_name = "owner/repo"
        self.clone_url = "https://github.com/owner/repo.git"
        self.ensured_labels = []
        self.created_prs = []
    def get_branch(self, name):
        return name
    def create_pull(self, title, body, head, base):
        pr = _FakePR()
        sha = getattr(self, "head_sha", "0123456789abcdef0123456789abcdef01234567")
        side = SimpleNamespace(repo=SimpleNamespace(full_name=self.full_name), ref=head, sha=sha)
        pr.head = side
        pr.base = SimpleNamespace(repo=SimpleNamespace(full_name=self.full_name), ref=base)
        pr.state = "open"
        self.created_prs.append({"title": title, "body": body, "head": head, "base": base})
        return pr


def _check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    return cond


def main():
    ok = True
    ns = _load_ns()

    def _patch_clone(monkey_repo_git):
        import git as real_git
        def _clone(url, path, branch=None):
            monkey_repo_git.cloned_branch = branch
            # Materialize the "changed" files so the syntax gate has real paths to check.
            import os as _os
            for rel in monkey_repo_git._changed:
                full = _os.path.join(path, rel)
                _os.makedirs(_os.path.dirname(full), exist_ok=True)
                open(full, "w").close()
            return monkey_repo_git
        real_git.Repo.clone_from = staticmethod(_clone)

    config = {"GITHUB_TOKEN": "tok", "feature_require_docs": True, "default_branch": "main"}
    classify_build = {"verdict": "build", "skill": "add-webui-control", "reason": "safe bolt-on", "confidence": 0.9}

    # ── no skill resolved -> refuses, flags, never clones ───────────────────
    ns["_store"].clear()
    issue = _FakeGhIssue()
    repo = _FakeGhRepo()
    ok_result, msg = ns["build_feature"](None, repo, issue, {**classify_build, "skill": None}, config)
    ok &= _check("no skill resolved -> refuses to build", ok_result is False)
    ok &= _check("no skill resolved -> flags (needs-human label applied)",
                "ab-needs-human" in issue.added_labels)
    ok &= _check("no skill resolved -> status recorded as feature_flagged",
                ns["_store"]["owner/repo:42"]["status"] == "feature_flagged")

    # ── no claude_cli slot -> hands off to the standard fix pipeline ───────
    ns["_store"].clear()
    issue = _FakeGhIssue()
    repo = _FakeGhRepo()
    ns["_candidates_holder"]["candidates"] = []
    ok_result, msg = ns["build_feature"](None, repo, issue, classify_build, config)
    ok &= _check("no claude_cli slot -> hands off to process_single_issue",
                ns["_handoffs"] == [("owner/repo", 42)] and ok_result is True)
    rec = ns["_store"]["owner/repo:42"]
    ok &= _check("hand-off record names the pipeline and why",
                rec.get("pipeline") == "fix_engine" and "claude_cli" in rec.get("handoff_reason", ""))
    ok &= _check("hand-off does not flag for a human", "ab-needs-human" not in issue.added_labels)

    # ── ...unless the fallback is turned off -> refuses, flags ─────────────
    ns["_store"].clear()
    issue = _FakeGhIssue()
    ok_result, msg = ns["build_feature"](None, repo, issue, classify_build,
                                         {**config, "feature_build_fix_pipeline_fallback": False})
    ok &= _check("fallback off + no claude_cli slot -> refuses to build", ok_result is False)
    ok &= _check("fallback off + no claude_cli slot -> flags",
                ns["_store"]["owner/repo:42"]["status"] == "feature_flagged")
    ns["_candidates_holder"]["candidates"] = [{
        "key": ("claude_cli", "", "claude"), "provider": "claude_cli", "model": "claude",
        "base_url": "", "api_key": "", "rpm": 0, "available": True, "unavailable_reason": None,
        "caps": {"supports_mutating_agent": True, "native_agentic_tools": True,
                "supports_structured_output": True, "cost_tier": "cheap", "max_complexity": "large",
                "context_window": 200000},
    }]

    # ── skill has a name but no loaded instructions -> refuses, flags ───────
    ns["_store"].clear()
    issue = _FakeGhIssue()
    repo = _FakeGhRepo()
    ok_result, msg = ns["build_feature"](None, repo, issue, classify_build, config)
    ok &= _check("skill instructions unavailable -> refuses to build", ok_result is False)
    ok &= _check("skill instructions unavailable -> flags",
                ns["_store"]["owner/repo:42"]["status"] == "feature_flagged")

    # From here on, give the skill real instructions so build actually proceeds.
    ns["skills_loader"]._instructions["add-webui-control"] = "# Add a webui control\n1. Do the thing."

    # ── agent makes no changes -> feature_failed, no PR ─────────────────────
    ns["_store"].clear()
    issue = _FakeGhIssue()
    repo = _FakeGhRepo()
    fake_repo_git = _FakeRepoGit(changed=[])
    _patch_clone(fake_repo_git)
    ns["_llm_holder"]["responses"] = ['{"pr_body": "did nothing"}']
    ok_result, msg = ns["build_feature"](None, repo, issue, classify_build, config)
    ok &= _check("agent makes no changes -> build fails cleanly", ok_result is False)
    ok &= _check("agent makes no changes -> status is feature_failed",
                ns["_store"]["owner/repo:42"]["status"] == "feature_failed")
    ok &= _check("agent makes no changes -> no PR created", repo.created_prs == [])
    ok &= _check("agent makes no changes -> no commit made", fake_repo_git.commits == [])

    # ── docs gate: no docs touched even after one corrective turn -> flags ──
    ns["_store"].clear()
    issue = _FakeGhIssue()
    repo = _FakeGhRepo()
    fake_repo_git = _FakeRepoGit(changed=["templates/index.html", "routes.py"])  # no docs/*.md
    _patch_clone(fake_repo_git)
    ns["_llm_holder"]["calls"] = []
    ns["_llm_holder"]["responses"] = ['{"pr_body": "built it"}']  # same response both turns
    ok_result, msg = ns["build_feature"](None, repo, issue, classify_build, config)
    ok &= _check("no docs touched (even after corrective turn) -> build refuses", ok_result is False)
    ok &= _check("no docs touched -> flags, does NOT report feature_failed",
                ns["_store"]["owner/repo:42"]["status"] == "feature_flagged")
    ok &= _check("no docs touched -> NO PR was opened", repo.created_prs == [])
    ok &= _check("no docs touched -> the agent WAS given a second (corrective) turn",
                len(ns["_llm_holder"]["calls"]) == 2)
    ok &= _check("the corrective turn's prompt names the missing docs gap",
                "docs/*.md" in ns["_llm_holder"]["calls"][1]["args"][0])

    # ── docs touched from the start -> full commit/push/PR path ─────────────
    ns["_store"].clear()
    issue = _FakeGhIssue(number=7, title="Add a clear-dongles button")
    repo = _FakeGhRepo()
    fake_repo_git = _FakeRepoGit(changed=["templates/index.html", "docs/pxmx.md"])
    _patch_clone(fake_repo_git)
    ns["_llm_holder"]["responses"] = ['{"pr_body": "Added the button and docs.", '
                                      '"touchpoints_done": ["route", "button"], "touchpoints_skipped": []}']
    ns["_llm_holder"]["calls"] = []
    ns["_pr_holder"]["existing"] = None
    ok_result, pr_url = ns["build_feature"](None, repo, issue, classify_build, config)
    ok &= _check("docs present from the start -> build succeeds", ok_result is True)
    ok &= _check("build succeeds -> exactly one commit made", len(fake_repo_git.commits) == 1)
    _first_call_kwargs = ns["_llm_holder"]["calls"][0]["kwargs"]
    ok &= _check("build agent call uses requirements= (not force_provider=)",
                "requirements" in _first_call_kwargs and "force_provider" not in _first_call_kwargs)
    _build_reqs = _first_call_kwargs.get("requirements")
    ok &= _check("build agent requirements: complexity='large', needs_mutating_agent=True",
                _build_reqs is not None and _build_reqs.complexity == "large"
                and _build_reqs.needs_mutating_agent is True)
    ok &= _check("commit message references the right issue number",
                "AI Feature #7" in fake_repo_git.commits[0])
    ok &= _check("branch created is ai-feature/<N>-<slug> (load-bearing for pr_review's own-PR skip)",
                fake_repo_git.current_branch == "ai-feature/7-add-a-clear-dongles-button"
                and fake_repo_git.created_heads == [("ai-feature/7-add-a-clear-dongles-button", True)])
    ok &= _check("push happened on that branch", fake_repo_git.remotes.origin.pushed == [("ai-feature/7-add-a-clear-dongles-button", True)])
    ok &= _check("token was stripped back out after push (last set_url is the plain clone_url)",
                fake_repo_git.remotes.origin.urls[-1] == repo.clone_url)
    ok &= _check("exactly one PR was created", len(repo.created_prs) == 1)
    ok &= _check("the feature branch forks from the PR's base, not the clone's default (main)",
                getattr(fake_repo_git, "cloned_branch", None) == repo.created_prs[0]["base"] != "main")
    ok &= _check("PR title is 'AI Feature #N: ...' (NOT 'AI Fix #N' — pr_review's own-PR skip must not match)",
                repo.created_prs[0]["title"].startswith("AI Feature #7"))
    ok &= _check("PR body carries the feature-drive marker",
                "<!-- ab-feature-drive: owner/repo#7 -->" in repo.created_prs[0]["body"])
    ok &= _check("PR body's file list comes from the REAL git diff, not agent self-report",
                "docs/pxmx.md" in repo.created_prs[0]["body"] and "templates/index.html" in repo.created_prs[0]["body"])
    ok &= _check("PR gets the feature-drive label", "ab-feature-drive" in repo.ensured_labels)
    ok &= _check("processed status is feature_built with the PR url",
                ns["_store"]["owner/repo:7"]["status"] == "feature_built"
                and ns["_store"]["owner/repo:7"]["pr_url"] == pr_url)

    # ── an existing open PR is reused, not duplicated ───────────────────────
    ns["_store"].clear()
    issue = _FakeGhIssue(number=8)
    repo = _FakeGhRepo()
    fake_repo_git = _FakeRepoGit(changed=["docs/x.md", "y.py"])
    _patch_clone(fake_repo_git)
    ns["_llm_holder"]["responses"] = ['{"pr_body": "x"}']
    existing = _FakePR(number=55)
    ns["_pr_holder"]["existing"] = existing
    ok_result, pr_url = ns["build_feature"](None, repo, issue, classify_build, config)
    ok &= _check("an existing open PR is reused rather than creating a duplicate",
                repo.created_prs == [] and pr_url == existing.html_url)
    ns["_pr_holder"]["existing"] = None

    # ── malformed agent JSON never crashes the build (ground-truth diff still used) ─
    ns["_store"].clear()
    issue = _FakeGhIssue(number=9)
    repo = _FakeGhRepo()
    fake_repo_git = _FakeRepoGit(changed=["docs/x.md", "y.py"])
    _patch_clone(fake_repo_git)
    ns["_llm_holder"]["responses"] = ["not valid json at all, just prose"]
    ok_result, pr_url = ns["build_feature"](None, repo, issue, classify_build, config)
    ok &= _check("malformed agent JSON doesn't crash the build", ok_result is True)
    ok &= _check("malformed agent JSON still produces a PR using the real diff",
                len(repo.created_prs) == 1 and "docs/x.md" in repo.created_prs[0]["body"])

    # ── Copilot-only deployment (no claude_cli): tool-calling build agent ───
    _copilot = {
        "key": ("copilot", "https://api.githubcopilot.com", "gpt-6-astra"), "provider": "copilot",
        "model": "gpt-6-astra", "base_url": "https://api.githubcopilot.com", "api_key": "k", "rpm": 0,
        "available": True, "unavailable_reason": None,
        "caps": {"supports_tools": True, "supports_structured_output": False, "cost_tier": "cheap",
                 "max_complexity": "large", "context_window": 64000, "capability_rank": 98},
    }
    saved_candidates = ns["_candidates_holder"]["candidates"]
    ns["_candidates_holder"]["candidates"] = [_copilot]
    g = ns["_guard"]

    def _reset_guard(review=None, verify=None, prepare=None, syntax=None):
        g["review"] = review or [{"verdict": "Approve", "confidence": 0.9, "critique": ""}]
        g["verify"] = verify or [(True, None)]
        g["prepare"] = prepare or [None]
        g["syntax"] = syntax or [{"ok": True}]
        g["review_calls"].clear()
        g["verify_calls"].clear()

    def _run(number, changed=("webui/sim-views.js", "docs/cs.md"), cfg=None):
        ns["_store"].clear()
        ns["_handoffs"].clear()
        issue = _FakeGhIssue(number=number)
        repo = _FakeGhRepo()
        frg = _FakeRepoGit(changed=list(changed))
        _patch_clone(frg)
        ns["_llm_holder"]["calls"] = []
        ns["_llm_holder"]["responses"] = ['{"pr_body": "built"}']
        res = ns["build_feature"](None, repo, issue, classify_build, cfg or config)
        return res, issue, repo, frg, ns["_store"].get(f"owner/repo:{number}") or {}

    _reset_guard()
    (ok_result, pr_url), issue, repo, frg, rec = _run(20)
    ok &= _check("copilot-only: builds instead of handing off to the fix pipeline",
                ok_result is True and ns["_handoffs"] == [] and len(repo.created_prs) == 1)
    kw = ns["_llm_holder"]["calls"][0]["kwargs"]
    reqs = kw.get("requirements")
    ok &= _check("copilot-only: requirements need tools, NOT a mutating (claude_cli) agent",
                reqs.needs_tools is True and reqs.needs_mutating_agent is False)
    ok &= _check("copilot-only: profile='build' on the checkout (llm_client runs the mutating tool loop)",
                kw.get("profile") == "build" and kw.get("enable_native_tools") is True
                and bool(kw.get("repo_checkout_path")))
    ok &= _check("copilot-only: tool-agent system prompt is used",
                kw.get("system_prompt") == ns["_BUILD_SYSTEM_TOOLS"])
    ok &= _check("guardrails ran before the PR: reviewer panel + repository tests",
                len(g["review_calls"]) == 1 and g["verify_calls"] == ["owner/repo"])
    ok &= _check("record carries build mode and guardrail trail",
                rec.get("status") == "feature_built" and rec.get("build_mode") == "tool_agent"
                and [r["gate"] for r in rec.get("guardrail_rounds")] == ["passed"])
    ok &= _check("PR body states the pre-PR checks that passed",
                "skeptical reviewer panel approved" in repo.created_prs[0]["body"])

    # reviewer rejects once -> critique fed back to the agent -> approved -> PR
    _reset_guard(review=[{"verdict": "Reject", "confidence": 0.3, "critique": "select pasted into csUOField"},
                         {"verdict": "Approve", "confidence": 0.85, "critique": ""}])
    (ok_result, _), issue, repo, frg, rec = _run(21)
    calls = ns["_llm_holder"]["calls"]
    ok &= _check("review reject -> agent gets a correction turn with the critique",
                len(calls) == 2 and "select pasted into csUOField" in calls[1]["args"][0]
                and "skeptical reviewer panel" in calls[1]["args"][0])
    ok &= _check("review reject then approve -> PR opened, two guardrail rounds recorded",
                ok_result is True and len(repo.created_prs) == 1
                and [r["gate"] for r in rec["guardrail_rounds"]] == ["review_rejected", "passed"])

    # reviewer keeps rejecting -> flagged guardrails_failed, NO PR
    _reset_guard(review=[{"verdict": "Reject", "confidence": 0.2, "critique": "still wrong"}])
    (ok_result, _), issue, repo, frg, rec = _run(22, cfg={**config, "feature_build_correction_rounds": 2})
    ok &= _check("persistent rejection -> no PR, flagged guardrails_failed",
                ok_result is False and repo.created_prs == [] and rec.get("status") == "feature_flagged"
                and rec.get("flag_kind") == "guardrails_failed" and rec.get("failure_gate") == "review_rejected")
    ok &= _check("persistent rejection -> exactly N correction turns (1 build + 2 corrections)",
                len(ns["_llm_holder"]["calls"]) == 3 and len(rec.get("guardrail_rounds")) == 3)
    ok &= _check("persistent rejection -> reason quotes the last critique",
                "still wrong" in rec.get("reason", ""))
    ok &= _check("persistent rejection -> nothing committed or pushed",
                frg.commits == [] and frg.remotes.origin.pushed == [])

    # tests fail -> test output fed back
    _reset_guard(verify=[(False, "FAILED tests/test_x.py::test_y - AssertionError"), (True, None)])
    (ok_result, _), issue, repo, frg, rec = _run(23)
    ok &= _check("test failure -> agent gets the failing test output",
                ok_result is True and "FAILED tests/test_x.py::test_y" in ns["_llm_holder"]["calls"][1]["args"][0])

    # syntax error -> fed back BEFORE the panel sees it
    _reset_guard(syntax=[{"ok": False, "checker": "node --check", "output": "SyntaxError: Unexpected token"},
                         {"ok": True}])
    (ok_result, _), issue, repo, frg, rec = _run(24)
    ok &= _check("syntax error -> corrected before review (panel only sees the fixed build)",
                ok_result is True and "Unexpected token" in ns["_llm_holder"]["calls"][1]["args"][0]
                and rec["guardrail_rounds"][0]["gate"] == "syntax")

    # reviewers unavailable -> flagged (not the code's fault), no correction turns
    # Capacity/unknown receipt cases need real checkpoint git semantics and live
    # in test_autonomy_recovery.py instead of this legacy fake-git self-test.
    for status in ("queue_for_retry", "local_unavailable"):
        _reset_guard(review=[{"status": status, "reason": status}])
        (ok_result, _), issue, repo, frg, rec = _run(25)
        ok &= _check(f"{status} -> flagged review_unavailable, no PR, no correction or review replay",
                    ok_result is False and repo.created_prs == [] and rec.get("flag_kind") == "review_unavailable"
                    and len(ns["_llm_holder"]["calls"]) == 1 and len(g["review_calls"]) == 1)

    # tool agent disabled by config -> back to the fix-pipeline hand-off
    _reset_guard()
    (ok_result, _), issue, repo, frg, rec = _run(26, cfg={**config, "feature_build_tool_agent": False})
    ok &= _check("feature_build_tool_agent=False -> hands off to the fix pipeline",
                ns["_handoffs"] == [("owner/repo", 26)])
    ns["_candidates_holder"]["candidates"] = saved_candidates
    _reset_guard()

    # ── closed / unverifiable issue: fresh GitHub check before each new step ──
    def _gate_from(call_no, why):
        """Fake issue_admits_work: open for calls before call_no, then (False, why)."""
        calls = []
        def gate(repo_name, number, issue_id, cfg):
            calls.append(1)
            return (True, "") if len(calls) < call_no else (False, why)
        ns["issue_admits_work"] = gate
        return calls

    real_gate = ns["issue_admits_work"]
    for why in ("Issue is closed on GitHub; no new work started",
                "GitHub issue state could not be verified; no new work started"):
        # Stopped before anything: no clone, agent, flag or PR, and history is untouched.
        _gate_from(1, why)
        (res_ok, msg), issue, repo, frg, rec = _run(30)
        ok &= _check(f"stopped at intake ({why[:12]}): non-success with the reason",
                    res_ok is False and msg == why)
        ok &= _check("stopped at intake: no agent call, no PR, no flag, no history write",
                    not ns["_llm_holder"]["calls"] and not repo.created_prs
                    and not issue.comments_posted and not issue.added_labels and rec == {})
        # Closed after the agent ran, before guardrails: no review/verify, no push.
        _reset_guard()
        calls = _gate_from(4, why)
        (res_ok, msg), issue, repo, frg, rec = _run(31)
        ok &= _check("stopped before guardrails: no review and no push or PR",
                    res_ok is False and not ns["_guard"]["review_calls"]
                    and not frg.remotes.origin.pushed and not repo.created_prs)
        # Closed right before the push: nothing pushed.
        _reset_guard()
        _gate_from(5, why)
        (res_ok, msg), issue, repo, frg, rec = _run(32)
        ok &= _check("stopped before push: nothing pushed, no PR, no failure record",
                    res_ok is False and not frg.remotes.origin.pushed
                    and not repo.created_prs and rec == {})
        # Closed after the push: branch publication stays, but no PR or labels.
        _reset_guard()
        ns["_journal"].clear()
        _gate_from(6, why)
        (res_ok, msg), issue, repo, frg, rec = _run(33)
        ok &= _check("stopped after push: publication kept, no PR, no labels, not rolled back",
                    res_ok is False and len(frg.remotes.origin.pushed) == 1
                    and not repo.created_prs and not repo.ensured_labels
                    and "owner/repo:33" in ns["_journal"] and "stays published" in msg)
        # No-model handoff and flag paths are guarded too.
        _reset_guard()
        saved_candidates = list(ns["_candidates_holder"]["candidates"])
        ns["_candidates_holder"]["candidates"] = []
        _gate_from(2, why)
        (res_ok, msg), issue, repo, frg, rec = _run(34)
        ok &= _check("stopped before no-model handoff: fix pipeline not started, record untouched",
                    res_ok is False and ns["_handoffs"] == [] and rec == {})
        _gate_from(2, why)
        (res_ok, msg), issue, repo, frg, rec = _run(35, cfg={**config, "feature_build_fix_pipeline_fallback": False})
        ok &= _check("stopped before no-model flag: no comment or label",
                    res_ok is False and not issue.comments_posted and not issue.added_labels)
        ns["_candidates_holder"]["candidates"] = saved_candidates
        _reset_guard()
    # A stop must never retire a completed row's receipts in build_feature's finally.
    import copy as _copy
    retired = []
    sys.modules["local_requests"].consume = lambda iid, *a, **k: retired.append(iid)
    for why in ("Issue is closed on GitHub; no new work started",
                "GitHub issue state could not be verified; no new work started"):
        for stop_call in (2, 4, 6):  # pre-clone, before guardrails, after push (lock is held)
            _reset_guard()
            row = {"status": "feature_flagged", "title": "t", "receipts": ["r1"], "pr_url": "u"}
            ns["_store"].clear()
            ns["_store"]["owner/repo:40"] = _copy.deepcopy(row)
            retired.clear()
            _gate_from(stop_call, why)
            frg = _FakeRepoGit(changed=["webui/sim-views.js", "docs/cs.md"])
            _patch_clone(frg)
            ns["_llm_holder"]["responses"] = ['{"pr_body": "built"}']
            res = ns["build_feature"](None, _FakeGhRepo(), _FakeGhIssue(number=40), classify_build, config)
            got = _copy.deepcopy(ns["_store"].get("owner/repo:40"))
            if stop_call == 6:
                # The push already happened, so preserve the write-ahead marker and receipts for
                # reconciliation instead of restoring the pre-push record or opening a PR.
                preserved = (res[0] is False and got.get("status") == row["status"]
                             and got.get("receipts") == ["r1"]
                             and ns["PUBLICATION_EVIDENCE"] in got
                             and "owner/repo:40" in ns["_journal"]
                             and len(frg.remotes.origin.pushed) == 1
                             and not repo.created_prs and retired == [])
            else:
                preserved = res[0] is False and got == row and not frg.remotes.origin.pushed and retired == []
            detail = (f"status={got.get('status')!r}, marker={ns['PUBLICATION_EVIDENCE'] in got}, "
                      f"journal={list(ns['_journal'])!r}, pushes={len(frg.remotes.origin.pushed)}, "
                      f"prs={len(repo.created_prs)}, retired={retired!r}")
            ok &= _check(f"stop at call {stop_call} ({why[:12]}): state and receipts remain safe ({detail})",
                         preserved)
            ok &= _check("stop releases the build lock", ns["_BUILD_LOCK"].acquire(blocking=False)
                        and (ns["_BUILD_LOCK"].release() or True))
    # Control: the same completed row IS retired when no stop happened.
    ns["issue_admits_work"] = real_gate
    _reset_guard()
    retired.clear()
    (ok_result, _), issue, repo, frg, rec = _run(41)
    ok &= _check("without a stop the completed build still retires its receipts",
                ok_result is True and retired == ["owner/repo:41"])
    sys.modules["local_requests"].consume = lambda _, *a, **k: None

    (ok_result, _), issue, repo, frg, rec = _run(36)
    ok &= _check("open path still builds and opens a PR", ok_result is True and len(repo.created_prs) == 1)
    _reset_guard()

    print()
    if ok:
        print("ALL CASES PASSED")
        return 0
    print("ONE OR MORE CASES FAILED")
    return 1


if __name__ == "__main__":
    from unittest.mock import patch
    print("Running feature_build orchestration self-test...")
    # This legacy harness uses nonlocal builders and must not boot appliance state.
    # Real local receipts and checkpoint recovery are tested in test_autonomy_recovery.
    with patch.dict(sys.modules, {"local_requests": SimpleNamespace(
            pending=lambda _: {}, ReceiptScope=str, evidence=lambda _: [],
            consume=lambda *a, **k: None, retire_completed=lambda _: None)}):
        sys.exit(main())


def _real_journal_case(monkeypatch, tmp_path, gate_factory, mode="agent", extra_config=None,
                       rows=None, delivered=(), responses=None, fake_git=None, fail_terminal=None):
    """Run the real build_feature and its finally with a real receipt journal and history record.

    Only mode, GitHub objects, the skill text, the admission gate and, when given, the clone are
    stubbed. The journal is a real file under tmp_path; history holds a real feature_failed record.
    `delivered` lists request IDs handed to this run's ReceiptScope, as complete() does after a real
    hand-off. `fail_terminal` ("store" or an exception class) makes this run's own terminal write raise.
    Returns (ns, journal_before, journal_after, record_before, record_after, outcome).
    """
    import json
    import main  # noqa: F401 - initialize the application's existing import cycle first
    import local_requests
    import workers
    monkeypatch.setattr(local_requests, "PATH", str(tmp_path / "requests.json"))
    monkeypatch.setattr(workers, "_get_hub_agent_client", lambda: None)  # a settled row needs no hub
    row = {"scope": "owner/repo:50", "task": "coding", "request_id": REQ_A,
           "result": {"status": "SUCCESS", "request_state": "done", "text": "finished"}}
    (tmp_path / "requests.json").write_text(json.dumps(rows if rows is not None else {KEY_A: row}))
    ns = _load_ns()
    ns["_build_mode"] = lambda config: mode
    ns["issue_admits_work"] = gate_factory(ns)
    ns["skills_loader"]._instructions["add-webui-control"] = "Recipe."
    if responses is not None:
        ns["_llm_holder"]["responses"] = list(responses)
    record = {"status": "feature_failed", "title": "t", "reason": "earlier"}
    ns["update_processed"](lambda current: current.update({"owner/repo:50": dict(record)}))
    journal_before = json.loads((tmp_path / "requests.json").read_text())
    if delivered:
        _deliver(monkeypatch, delivered)
    if fake_git is not None:
        _clone_into(monkeypatch, fake_git)
    if fail_terminal is not None:
        _refuse_terminal_writes(monkeypatch, ns, ns["ProcessedStoreError"] if fail_terminal == "store" else fail_terminal)
    try:
        outcome = ns["build_feature"](
            None, _FakeGhRepo(), _FakeGhIssue(number=50), {"skill": "add-webui-control", "reason": "r"},
            {"GITHUB_TOKEN": "tok", **(extra_config or {})})
    except ns["ProcessedStoreError"] as exc:
        outcome = ("raised", str(exc))
    return (ns, journal_before, json.loads((tmp_path / "requests.json").read_text()),
            record, ns["load_processed"]()["owner/repo:50"], outcome)


KEY_A, KEY_B = "b" * 64, "c" * 64
REQ_A, REQ_B = "1700000000-" + "a" * 32, "1700000001-" + "e" * 32
_TERMINAL_WRITERS = {"_mark_failed", "_mark_built", "_flag_incomplete", "_finalize_feature_built"}
_TERMINAL_PATHS = ("flag", "mark_failed", "mark_built")
_TERMINAL_STATUS = {"flag": "feature_flagged", "mark_failed": "feature_failed", "mark_built": "feature_built"}


def _deliver(monkeypatch, request_ids):
    """Make this run's ReceiptScope hold request_ids as delivered, as complete() does after a hand-off."""
    import local_requests
    base = local_requests.ReceiptScope

    class Delivered(base):
        """A scope that starts with the given deliveries; everything else is the real ReceiptScope."""
        def __new__(cls, value):
            instance = super().__new__(cls, value)
            instance.delivered.update(request_ids)
            return instance

    monkeypatch.setattr(local_requests, "ReceiptScope", Delivered)


def _clone_into(monkeypatch, fake_repo_git):
    """Replace git.Repo.clone_from with a fake checkout; the files exist for the syntax gate."""
    import os
    import git as real_git

    def _clone(url, path, branch=None):
        for rel in fake_repo_git._changed:
            full = os.path.join(path, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            open(full, "w").close()
        return fake_repo_git

    monkeypatch.setattr(real_git.Repo, "clone_from", staticmethod(_clone))


def _refuse_terminal_writes(monkeypatch, ns, error_type):
    """Fail only this run's terminal history writes; every other write and check stays real."""
    real_update = ns["update_processed"]

    def update(fn):
        """Raise for the replace closures of the three owned terminal writers, pass everything else."""
        if fn.__qualname__.split(".<locals>")[0] in _TERMINAL_WRITERS:
            raise error_type("terminal write refused")
        return real_update(fn)

    monkeypatch.setitem(ns, "update_processed", update)


def _two_rows():
    """Completed rows for owner/repo:50: REQ_A is this run's delivery, REQ_B another run's undelivered result."""
    result = {"status": "SUCCESS", "request_state": "done", "text": "finished"}
    return {KEY_A: {"scope": "owner/repo:50", "task": "coding", "request_id": REQ_A, "result": result},
            KEY_B: {"scope": "owner/repo:50", "task": "coding", "request_id": REQ_B, "result": result}}


def _terminal_path(monkeypatch, tmp_path, path, **kw):
    """Drive one owned terminal writer through the real build: flag, _mark_failed or _mark_built."""
    if path == "flag":
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)  # no token: flagged via _flag_incomplete
        return _real_journal_case(monkeypatch, tmp_path, lambda ns: (lambda *a: (True, "")),
                                  extra_config={"GITHUB_TOKEN": ""}, **kw)
    if path == "mark_failed":  # the agent makes no file changes: _mark_failed
        return _real_journal_case(monkeypatch, tmp_path, lambda ns: (lambda *a: (True, "")),
                                  fake_git=_FakeRepoGit(changed=[]),
                                  responses=['{"pr_body": "did nothing"}'], **kw)
    # The build changes files, touches docs and every gate passes: _mark_built
    return _real_journal_case(monkeypatch, tmp_path, lambda ns: (lambda *a: (True, "")),
                              fake_git=_FakeRepoGit(changed=["webui/sim-views.js", "docs/cs.md"]),
                              responses=['{"pr_body": "built"}'], **kw)


def _assert_lock_free(ns):
    """The build lock was released by the finally."""
    assert ns["_BUILD_LOCK"].acquire(blocking=False)
    ns["_BUILD_LOCK"].release()


@pytest.mark.parametrize("why", ["Issue is closed on GitHub; no new work started",
                                 "GitHub issue state could not be verified; no new work started"])
def test_real_receipt_journal_survives_returned_stop_after_lock(monkeypatch, tmp_path, why):
    """Intake passes, then a closed/unknown stop after the lock leaves the real row and record intact."""
    def factory(ns):
        calls = []
        def gate(repo_name, number, issue_id, cfg):
            calls.append(1)
            return (True, "") if len(calls) < 2 else (False, why)
        return gate

    ns, before, after, rec_before, rec_after, outcome = _real_journal_case(monkeypatch, tmp_path, factory)
    assert outcome == (False, why)
    assert before and after == before and rec_after == rec_before
    _assert_lock_free(ns)


def test_real_receipt_journal_survives_marker_save_failure_after_lock(monkeypatch, tmp_path):
    """ProcessedStoreError from the state check is reported and never lets the finally retire receipts."""
    def factory(ns):
        calls = []
        def gate(repo_name, number, issue_id, cfg):
            calls.append(1)
            if len(calls) < 2:
                return True, ""
            raise ns["ProcessedStoreError"]("could not save closed marker")
        return gate

    ns, before, after, rec_before, rec_after, outcome = _real_journal_case(monkeypatch, tmp_path, factory)
    assert outcome[0] is False and "could not save closed marker" in outcome[1]
    assert before and after == before and rec_after == rec_before
    _assert_lock_free(ns)


def test_real_receipt_journal_still_retired_without_stop(monkeypatch, tmp_path):
    """Control: with no stop, a build that records a flagged outcome consumes its delivered row."""
    # No token makes the build flag itself from inside the locked section (open gate, no stop).
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    ns, before, after, *_ = _real_journal_case(
        monkeypatch, tmp_path, lambda ns: (lambda *a: (True, "")), extra_config={"GITHUB_TOKEN": ""},
        delivered=[REQ_A])
    assert before and after == {}
    _assert_lock_free(ns)


@pytest.mark.parametrize("path", _TERMINAL_PATHS)
def test_failed_owned_terminal_write_leaves_completed_receipts_intact(monkeypatch, tmp_path, path):
    """A stale feature_failed record must not let a run whose own terminal write failed consume anything."""
    ns, before, after, rec_before, rec_after, outcome = _terminal_path(
        monkeypatch, tmp_path, path, rows=_two_rows(), delivered=[REQ_A], fail_terminal="store")
    assert "terminal write refused" in outcome[1]
    assert after == before == _two_rows()
    # A published PR leaves its write-ahead marker for manual reconciliation; nothing else changes.
    marker = rec_after.pop("publication_evidence", None) if path == "mark_built" else None
    assert (marker is not None) == (path == "mark_built")
    assert rec_after == rec_before and rec_after["status"] == "feature_failed"
    _assert_lock_free(ns)


@pytest.mark.parametrize("path", _TERMINAL_PATHS)
def test_base_exception_before_terminal_write_leaves_completed_receipts_intact(monkeypatch, tmp_path, path):
    """Any BaseException before the owned terminal write propagates and still leaves the journal untouched."""
    import json
    with pytest.raises(KeyboardInterrupt):
        _terminal_path(monkeypatch, tmp_path, path, rows=_two_rows(), delivered=[REQ_A],
                       fail_terminal=KeyboardInterrupt)
    assert json.loads((tmp_path / "requests.json").read_text()) == _two_rows()


@pytest.mark.parametrize("path", _TERMINAL_PATHS)
def test_owned_terminal_write_consumes_only_the_delivered_receipt(monkeypatch, tmp_path, path):
    """After this run's own successful terminal write it consumes its delivered receipt and keeps another run's."""
    ns, before, after, rec_before, rec_after, outcome = _terminal_path(
        monkeypatch, tmp_path, path, rows=_two_rows(), delivered=[REQ_A])
    assert after == {KEY_B: _two_rows()[KEY_B]}
    assert rec_after["status"] == _TERMINAL_STATUS[path]
    assert outcome[0] is (path == "mark_built")
    _assert_lock_free(ns)
