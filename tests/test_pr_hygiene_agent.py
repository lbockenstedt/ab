"""pr_hygiene_agent — the protected-code gate, conflict-repair planning with
an injected git runner, and the backmerge edge logic.

The git and GitHub touches are all injectable, so these tests never run a
real git and never touch the network. The rebase tests use a scripted fake
runner that records every argv it sees, which is how the "throwaway worktree,
never the service checkout" contract gets pinned.
"""
import pytest

import pr_hygiene_agent as pha


# ---------------------------------------------------------------------------
# Protected-code gate (pure)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("path", [
    "VERSION",
    ".env",
    ".env.local",
    "providers.json",
    "config/providers.json",       # nested copy is still secrets
    "keys.json",
    "hub_secret.json",
    "secrets.json",
    "oauth_creds.json",
    "deploy.key",
    "certs/site.pem",
])
def test_gate_blocks_baseline_protected_paths(path):
    assert pha.is_protected_path(path) is True
    assert pha.gate_violations([path]) == [path]


@pytest.mark.parametrize("path", [
    "main.py",
    "docs/ab.md",
    "tests/test_pr_hygiene_agent.py",
    "version.txt",          # not the branch-owned VERSION
    "env.example",          # not a .env secret file
    "providers.json.bak",   # hmm — see note: suffix rule is exact-name only
])
def test_gate_allows_ordinary_paths(path):
    if path == "providers.json.bak":
        # Exact-name matching: the .bak is not providers.json itself.
        assert pha.is_protected_path(path) is False
    else:
        assert pha.is_protected_path(path) is False


def test_gate_honors_operator_additions():
    config = {"pr_hygiene_protected_paths": ["deploy/", "secrets.yaml"]}
    assert pha.is_protected_path("deploy/install.sh", config) is True
    assert pha.is_protected_path("secrets.yaml", config) is True
    assert pha.is_protected_path("deployment/install.sh", config) is False  # prefix, not substring
    assert pha.is_protected_path("main.py", config) is False


def test_gate_violations_filters_and_preserves_order():
    changed = ["main.py", "VERSION", "docs/x.md", ".env", "tests/y.py"]
    assert pha.gate_violations(changed) == ["VERSION", ".env"]
    assert pha.gate_violations([]) == []
    assert pha.gate_violations(None) == []


# ---------------------------------------------------------------------------
# Conflict-repair planning (pure)
# ---------------------------------------------------------------------------
def test_plan_picks_only_conflicting_open_promotion_prs():
    prs = [
        {"number": 1, "head": "promote/dev-to-qa", "base": "qa",
         "mergeable": "CONFLICTING", "state": "OPEN"},
        {"number": 2, "head": "promote/qa-to-main", "base": "main",
         "mergeable": "CLEAN", "state": "OPEN"},                      # not conflicting
        {"number": 3, "head": "promote/dev-to-qa", "base": "qa",
         "mergeable": "CONFLICTING", "state": "CLOSED"},              # not open
        {"number": 4, "head": "feature/x", "base": "dev",
         "mergeable": "CONFLICTING", "state": "OPEN"},                # not a promotion route
    ]
    picked = pha.plan_conflict_repairs(prs)
    assert [p["number"] for p in picked] == [1]


def test_plan_is_bounded_and_stably_ordered():
    prs = [{"number": n, "head": "promote/dev-to-qa", "base": "qa",
            "mergeable": "CONFLICTING", "state": "OPEN"} for n in (5, 2, 9)]
    picked = pha.plan_conflict_repairs(prs, {"pr_hygiene_max_conflicts_per_cycle": 2})
    assert [p["number"] for p in picked] == [2, 5]  # sorted by number, bounded


# ---------------------------------------------------------------------------
# Deterministic rebase in a throwaway worktree (scripted fake git runner)
# ---------------------------------------------------------------------------
class ScriptedGit:
    """Records every argv; answers from a per-command script."""

    def __init__(self, rebase_rc=0, worktree_rc=0):
        self.calls = []
        self.rebase_rc = rebase_rc
        self.worktree_rc = worktree_rc

    def __call__(self, args, cwd=None, timeout=None):
        argv = tuple(args)
        self.calls.append((argv, cwd))
        if argv[:2] == ("worktree", "add"):
            return self.worktree_rc, "", "" if self.worktree_rc == 0 else "bad ref"
        if argv[:2] == ("rebase", "--abort"):
            return 0, "", ""
        if argv[:1] == ("rebase",):
            return self.rebase_rc, "", "" if self.rebase_rc == 0 else "CONFLICT (content)"
        if argv[:2] == ("diff", "--name-only"):
            return 0, "main.py\n", ""
        if argv[:2] == ("worktree", "remove"):
            return 0, "", ""
        return 0, "", ""


def test_rebase_success_uses_detached_worktree_and_cleans_up(tmp_path):
    git = ScriptedGit(rebase_rc=0)
    ok, detail = pha.rebase_in_worktree(str(tmp_path), "promote/dev-to-qa", "qa",
                                        run_git=git, timeout=5)
    assert ok is True
    # The worktree is detached (never checks out a live branch)...
    add = [c for c in git.calls if c[0][:2] == ("worktree", "add")][0]
    assert "--detach" in add[0]
    # ...and it is always torn down afterwards.
    assert any(c[0][:2] == ("worktree", "remove") for c in git.calls)


def test_rebase_conflict_reports_files_and_aborts(tmp_path):
    git = ScriptedGit(rebase_rc=1)
    ok, detail = pha.rebase_in_worktree(str(tmp_path), "promote/dev-to-qa", "qa",
                                        run_git=git)
    assert ok is False
    assert "main.py" in detail          # the conflicted files are named
    assert "conflicted" in detail
    # The rebase is aborted so teardown is clean.
    assert ("rebase", "--abort") in [c[0][:2] for c in git.calls]
    assert any(c[0][:2] == ("worktree", "remove") for c in git.calls)


def test_rebase_timeout_is_an_outcome_not_a_crash(tmp_path):
    import subprocess

    def timing_out(args, cwd=None, timeout=None):
        raise subprocess.TimeoutExpired(cmd="git", timeout=timeout)

    ok, detail = pha.rebase_in_worktree(str(tmp_path), "h", "b", run_git=timing_out)
    assert ok is False
    assert "timed out" in detail


def test_rebase_worktree_add_failure_short_circuits(tmp_path):
    git = ScriptedGit(worktree_rc=128)
    ok, detail = pha.rebase_in_worktree(str(tmp_path), "h", "b", run_git=git)
    assert ok is False
    assert "worktree add failed" in detail
    # No rebase was attempted against a worktree that never existed.
    assert not any(c[0][:1] == ("rebase",) for c in git.calls)


# ---------------------------------------------------------------------------
# Backmerge edge logic (pure)
# ---------------------------------------------------------------------------
def test_backmerge_edges_are_the_downward_ones_when_ahead():
    shas = {"main": "m1", "qa": "q1", "dev": "d1",
            "__ahead__": {("main", "qa"): True, ("main", "dev"): True, ("qa", "dev"): False}}
    needed = pha.backmerge_needed(shas)
    assert needed == [("main", "qa"), ("main", "dev")]


def test_backmerge_skips_missing_branches_and_missing_ahead_flags():
    # dev does not exist locally: the qa->dev edge is skipped, not guessed.
    shas = {"main": "m1", "qa": "q1", "__ahead__": {("main", "qa"): True}}
    assert pha.backmerge_needed(shas) == [("main", "qa")]
    # No __ahead__ mapping at all: nothing is decided.
    assert pha.backmerge_needed({"main": "m", "qa": "q", "dev": "d"}) == []


def test_backmerge_sub_switch_off_returns_nothing():
    shas = {"main": "m", "qa": "q", "dev": "d",
            "__ahead__": {("main", "qa"): True, ("main", "dev"): True, ("qa", "dev"): True}}
    assert pha.backmerge_needed(shas, {"pr_hygiene_backmerge_enabled": False}) == []


def test_check_branch_ahead_maps_merge_base_rc():
    # rc==0 means tgt IS an ancestor of src -> src is ahead.
    git_ok = lambda args, cwd=None, timeout=None: (0, "", "")
    git_no = lambda args, cwd=None, timeout=None: (1, "", "")
    assert pha.check_branch_ahead("/repo", "main", "qa", run_git=git_ok) is True
    assert pha.check_branch_ahead("/repo", "main", "qa", run_git=git_no) is False


# ---------------------------------------------------------------------------
# Full cycle with injected hooks
# ---------------------------------------------------------------------------
def test_run_cycle_repairs_conflicts_and_escalates_non_mechanical():
    escalated = []
    prs = [
        {"number": 10, "head": "promote/dev-to-qa", "base": "qa",
         "mergeable": "CONFLICTING", "state": "OPEN"},
        {"number": 11, "head": "promote/dev-to-qa", "base": "qa",
         "mergeable": "CONFLICTING", "state": "OPEN"},
    ]

    def run_git(args, cwd=None, timeout=None):
        argv = tuple(args)
        # PR 10 rebases cleanly; PR 11 conflicts.
        if argv[:2] == ("rebase", "--abort"):
            return 0, "", ""
        if argv[:1] == ("rebase",):
            run_git.n = getattr(run_git, "n", 0) + 1
            if run_git.n == 1:
                return 0, "", ""
            return 1, "", "CONFLICT"
        if argv[:2] == ("worktree", "add"):
            return 0, "", ""
        if argv[:2] == ("worktree", "remove"):
            return 0, "", ""
        if argv[:2] == ("diff", "--name-only"):
            return 0, "", ""
        if argv[:1] == ("rev-parse",):
            return 0, "sha\n", ""
        if argv[:2] == ("merge-base", "--is-ancestor"):
            return 0, "", ""
        return 0, "", ""

    summary = pha.run_cycle(
        {"pr_hygiene_max_conflicts_per_cycle": 5, "pr_hygiene_backmerge_enabled": False},
        "/repo", run_git=run_git,
        list_prs=lambda repo: prs,
        open_pr=lambda repo, s, t: None,
        dispatch_fix=lambda pr, detail: escalated.append(pr["number"]) or "job-1",
    )
    assert summary["conflicts_checked"] == 2
    assert summary["rebased"] == [10]
    assert summary["escalated"] == [{"pr": 11, "job": "job-1"}]
    assert escalated == [11]


def test_run_cycle_backmerges_when_main_is_ahead():
    opened = []
    run_git_calls = {"rev-parse": 0}

    def run_git(args, cwd=None, timeout=None):
        argv = tuple(args)
        if argv[:1] == ("rev-parse",):
            run_git_calls["rev-parse"] += 1
            return 0, f"sha-{argv[1]}\n", ""
        if argv[:2] == ("merge-base", "--is-ancestor"):
            # argv is [merge-base, --is-ancestor, tgt, src]: main (src) ahead
            # of qa and dev (tgt); qa not ahead of dev.
            return (0, "", "") if argv[3] == "main" and argv[2] in ("qa", "dev") else (1, "", "")
        if argv[:2] == ("diff", "--name-only"):
            return 0, "", ""
        if argv[:1] == ("worktree",):
            return 0, "", ""
        return 0, "", ""

    summary = pha.run_cycle(
        {"pr_hygiene_backmerge_enabled": True},
        "/repo", run_git=run_git,
        list_prs=lambda repo: [],
        open_pr=lambda repo, s, t: opened.append((s, t)) or 100 + len(opened),
    )
    assert opened == [("main", "qa"), ("main", "dev")]
    assert summary["backmerges"] == [{"src": "main", "tgt": "qa", "pr": 101},
                                     {"src": "main", "tgt": "dev", "pr": 102}]


def test_run_cycle_gate_reports_protected_edits():
    def run_git(args, cwd=None, timeout=None):
        if tuple(args)[:2] == ("diff", "--name-only"):
            return 0, "main.py\nVERSION\n.env\n", ""
        return 0, "", ""

    summary = pha.run_cycle({"pr_hygiene_backmerge_enabled": False}, "/repo",
                            run_git=run_git)
    assert summary["gate_blocks"] == ["VERSION", ".env"]


def test_run_cycle_survives_broken_hooks():
    def exploding(args, cwd=None, timeout=None):
        raise RuntimeError("git exploded")

    # A hook that raises must not propagate out of the cycle.
    summary = pha.run_cycle({}, "/repo", run_git=exploding,
                            list_prs=lambda repo: (_ for _ in ()).throw(RuntimeError("gh down")),
                            open_pr=lambda repo, s, t: (_ for _ in ()).throw(RuntimeError("gh down")))
    assert summary["conflicts_checked"] == 0
    assert summary["backmerges"] == []