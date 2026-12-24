"""AppBuilder's own AI Fix PRs take the standard head-scoped review and merge path.

ab#974 / ab#881: _review_one skipped every "AI Fix #N" / bug/ PR as "already
vetted" and sent it to a shortcut that labelled it approved and called
merge_pr without a review record for its head. merge_pr (correctly) refused
every time: {needs_approval, head_moved, "review changed; the merge must be
reconsidered"}. fix_engine opens such a PR exactly when its own panel did NOT
clear the fix for a direct push (non-Approve verdict, a boundary path or an
untrusted repo), so the publication is never evidence of approval.

These tests drive the real _review_one, the real per-head review record, the
real _maybe_auto_merge/_automerge_decision gate and the real merge_pr. Only the
external edges are faked: GitHub objects, the hub, the panel model call, CI.
"""
from types import SimpleNamespace

import pytest

import main  # noqa: F401  (import first to break the main <-> llm_client cycle)
import app_state
import fix_engine
import llm_client
import pr_actions
import pr_remediate
import pr_review
import test_pr_panel_receipts as _receipts
from test_pr_panel_receipts import HEAD, NUM, REPO, FakeHub, Harness, ReviewPR, _rec, _use_hub

# Reuse the receipt suite's fixtures; pytest finds them by name at module level.
harness = _receipts.harness
journal = _receipts.journal
panel_review = _receipts.panel_review
store = _receipts.store

NEW_HEAD = "b" * 40
STRONG = {"verdict": "Approve", "confidence": 0.97, "critique": "ok"}
_REAL_MAYBE_AUTO_MERGE = pr_review._maybe_auto_merge
_REAL_REVIEW_FIX = fix_engine.review_fix
_REAL_MAYBE_AUTO_REMEDIATE = pr_review._maybe_auto_remediate
LOCAL_ONLY = {"lm_llm_tasks": {"review": "review"}}
CLOUD = {"key": ("cloud", "", "frontier"), "provider": "cloud", "model": "frontier"}


class FixPR(ReviewPR):
    """An AppBuilder fix PR as fix_engine publishes it: "AI Fix #N" on bug/, targeting dev."""

    def __init__(self, sha=HEAD, paths=("report.py",)):
        super().__init__(title="AI Fix #938", body="Fixes #938.", sha=sha)
        self.head = SimpleNamespace(sha=sha, ref="bug/938-fix")
        self.base = SimpleNamespace(ref="dev")
        self.state, self.merged, self.mergeable = "open", False, True
        self.paths = paths
        self.merges = []

    def get_files(self):
        """The changed files, shaped like PyGithub's."""
        return [SimpleNamespace(filename=p, status="modified", additions=1, deletions=1,
                                patch="@@\n-a\n+b\n") for p in self.paths]

    def merge(self, **kwargs):
        """Record the merge call; GitHub confirms it."""
        self.merges.append(kwargs)
        self.merged = True
        return SimpleNamespace(merged=True, message="merged")

    def update(self):
        """Nothing to refresh."""


class FixRepo:
    """The repository fake both _review_one and merge_pr read."""
    full_name = REPO
    default_branch = "main"

    def __init__(self, pr):
        self.pr = pr

    def get_commit(self, sha):
        """A commit whose status write always works."""
        return SimpleNamespace(create_status=lambda **kw: None)

    def get_pull(self, number):
        """The single PR under test."""
        return self.pr


MERGE_CONFIG = {
    "pr_review_llm_enabled": True, "pr_review_state_logic_enabled": True,
    "feature_drive_enabled": True, "feature_automerge_enabled": True,
    "feature_automerge_repos": [REPO], "feature_automerge_target_branches": ["dev"],
    "feature_automerge_require_allowlist": False, "feature_automerge_min_confidence": 0.90,
    "feature_boundaries": [{"id": "controlled-canary", "paths": ["core/**"], "enabled": True}],
}


@pytest.fixture
def merge_env(store, journal, panel_review, monkeypatch):
    """Real review + real merge gate + real merge_pr; returns (run, approvals, hub, calls)."""
    hub = FakeHub()
    calls = panel_review(hub, verdict=STRONG)
    _use_hub(monkeypatch, hub)
    Harness(monkeypatch)  # stubs Tier-1, comment rendering and remediation only
    monkeypatch.setattr(pr_review, "_maybe_auto_merge", _REAL_MAYBE_AUTO_MERGE)
    approvals = []
    monkeypatch.setattr(pr_review, "approve_pr",
                        lambda gh, repo, number, actor=None: approvals.append(actor))
    monkeypatch.setattr(pr_review, "_update_automerge_comment", lambda *a, **k: None)
    monkeypatch.setattr(pr_actions, "head_ci_conclusion", lambda *a, **k: ("success", ""))
    monkeypatch.setattr(pr_actions, "_delete_pr_branch", lambda *a, **k: None)

    def run(pr, config=MERGE_CONFIG):
        """One scan of the PR through the real _review_one."""
        repo = FixRepo(pr)
        gh = SimpleNamespace(get_repo=lambda name: repo)
        pr_review._review_one(gh, repo, pr, dict(config))
    return run, approvals, hub, calls


def test_ai_fix_pr_gets_both_panels_and_a_record_for_its_head(harness):
    """The own fix PR is reviewed like any PR; the standard merge gate sees a fresh record."""
    h, hub, _pr, calls = harness
    pr = FixPR()
    h.scan(pr)
    scopes = sorted(str(c["scope"]) for c in calls)
    assert scopes == ["pr-review:o/r#7:panel1", "pr-review:o/r#7:panel2"]
    assert _rec()["head"] == HEAD
    assert _rec()["panel_verdict"] == "Approve" and _rec()["panel2_verdict"] == "Approve"
    assert h.merged == [HEAD] and h.remediated == [HEAD]


def test_new_head_is_reviewed_afresh_and_old_approval_is_not_carried(harness):
    """A pushed commit (e.g. remediation) is a new review; approval never transfers."""
    h, hub, _pr, calls = harness
    h.scan(FixPR())
    assert app_state.mark_pr_approved(REPO, NUM, True, expected_head=HEAD)
    h.scan(FixPR(sha=NEW_HEAD))
    assert len(calls) == 4
    assert _rec()["head"] == NEW_HEAD and not _rec().get("approved")
    assert h.merged[-1] == NEW_HEAD


def test_clean_fix_pr_merges_through_the_real_gate_bound_to_its_head(merge_env):
    """Both panels Approve at the head, CI green, no boundary: merged with sha=head."""
    run, approvals, _hub, calls = merge_env
    pr = FixPR()
    run(pr)
    assert len(calls) == 2
    assert approvals == ["ab-auto"]
    assert pr.merges == [{"sha": HEAD}]
    assert _rec().get("auto_merged") is True and _rec().get("approved") is True


def test_boundary_fix_pr_is_held_even_with_both_panels_approving(merge_env):
    """fix_engine's "human-reviewed PR required" boundary stays an authorization hold."""
    run, approvals, _hub, _calls = merge_env
    pr = FixPR(paths=("core/canary.py",))
    run(pr)
    assert pr.merges == [] and approvals == []
    assert "boundary" in (_rec().get("auto_merge_blocked_reason") or "")
    assert not _rec().get("approved")


def _real_review_fix(monkeypatch, ladder, local_vote, frontier_vote=None):
    """Use the real fix_engine.review_fix with the given seats; only the model calls are faked."""
    monkeypatch.setattr(fix_engine, "review_fix", _REAL_REVIEW_FIX)
    monkeypatch.setattr(fix_engine, "load_config", lambda: dict(LOCAL_ONLY))
    monkeypatch.setattr(fix_engine, "_progress", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "reviewer_prompt", lambda *a: "review")
    monkeypatch.setattr(fix_engine, "_select_review_panel", lambda *a, **k: [])
    monkeypatch.setattr(fix_engine, "_panel_allowlist", lambda *a: ["claude-opus-*", "gpt-*"])
    monkeypatch.setattr(fix_engine, "_review_ladder", lambda config, **k: None if not ladder else {
        "filters": fix_engine._lm_review_filters(config), "frontier": CLOUD,
        "pass_confidence": fix_engine._REVIEW_PASS_FLOOR})
    seen = []

    def vote(reviewer, *args, **kwargs):
        """The local seat answers local_vote; the frontier seat answers frontier_vote."""
        model = reviewer["candidate"]["model"]
        seen.append(model)
        answer = frontier_vote if model == "frontier" else local_vote
        if answer is None:
            return None, reviewer["name"]
        return {"reviewer": reviewer["name"], **answer}, None
    monkeypatch.setattr(fix_engine, "_reviewer_vote", vote)
    return seen


def test_empty_review_pool_holds_a_green_ci_fix_pr(merge_env, monkeypatch):
    """SYNTHETIC empty-candidate case, NOT the live interim config: _select_review_panel
    is forced to [] (no allowlisted model at all, local seats included). The real
    review_fix then refuses to let the LM filter seats stand in for the absent panel,
    so the PR is held. The live config seats the local pool; see the next tests."""
    run, approvals, _hub, _calls = merge_env
    seen = _real_review_fix(monkeypatch, ladder=False, local_vote=STRONG)
    pr = FixPR()
    run(pr)
    assert seen == []  # nothing was asked to approve on its own
    assert pr.merges == [] and approvals == []
    assert "could not run" in (_rec().get("auto_merge_blocked_reason") or "")


def _live_like_local_only(monkeypatch, vote_answer):
    """The interim live shape, through the REAL picker: Opus/GPT are not offered, the
    LM pool has review and review_deep entries (provider lm_pool, model = pool task),
    and the panel allowlist names them literally next to the frontier patterns. Live
    logs on 2026-12-21 show the result: "review panel (allowlist): seated
    ['review', 'review_deep']" and Reviewer (lm/lm:review) / (lm/lm:review_deep) run.
    Only the configured candidates and each seat's model reply are faked."""
    def cand(model):
        """An LM-pool candidate as llm_client._enumerate_candidates lists it."""
        return {"key": ("lm_pool", "", model), "provider": "lm_pool", "model": model,
                "base_url": "", "api_key": "", "rpm": 0, "available": True,
                "unavailable_reason": None,
                "caps": {"supports_tools": False, "native_agentic_tools": False,
                         "supports_mutating_agent": False, "supports_structured_output": True,
                         "cost_tier": "free", "max_complexity": "large",
                         "context_window": 64000}}
    config = {"lm_llm_tasks": {"review": "review", "review_deep": "review_deep"},
              "pr_review_panel_allowlist": [*fix_engine.DEFAULT_PANEL_ALLOWLIST,
                                            "review", "review_deep"]}
    monkeypatch.setattr(fix_engine, "review_fix", _REAL_REVIEW_FIX)
    monkeypatch.setattr(fix_engine, "load_config", lambda: dict(config))
    monkeypatch.setattr(fix_engine, "_progress", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "reviewer_prompt", lambda *a: "review")
    monkeypatch.setattr(llm_client, "_enumerate_candidates",
                        lambda cfg: [cand("review"), cand("review_deep")])
    monkeypatch.setattr(llm_client, "get_llm_perf_snapshot", lambda: {})
    seen = []

    def vote(reviewer, *args, **kwargs):
        """Every seat answers vote_answer."""
        seen.append(reviewer["candidate"]["model"])
        return {"reviewer": reviewer["name"], **vote_answer}, None
    monkeypatch.setattr(fix_engine, "_reviewer_vote", vote)
    return seen


def test_live_local_only_panel_is_seated_by_the_real_picker(merge_env, monkeypatch, caplog):
    """With frontier reviewers off, the real ladder steps aside (no frontier candidate)
    and the real allowlist picker seats the LM pool, as the live log shows. Strong
    local votes are a real panel result, and the standard gate merges at the head."""
    run, approvals, _hub, _calls = merge_env
    seen = _live_like_local_only(monkeypatch, STRONG)
    caplog.set_level("INFO", logger="AppBuilder")
    pr = FixPR()
    run(pr)
    assert "review panel (allowlist): seated ['review', 'review_deep']" in caplog.text
    assert {"lm:review", "lm:review_deep", "review", "review_deep"} <= set(seen)
    assert _rec()["panel_verdict"] == "Approve" and _rec()["panel2_verdict"] == "Approve"
    assert pr.merges == [{"sha": HEAD}] and approvals == ["ab-auto"]


def test_live_local_only_panel_below_the_merge_bar_is_held(merge_env, monkeypatch):
    """Same live shape, local seats Approve at 0.85: the panel's majority Approve is
    recorded, but feature_automerge_min_confidence (0.90) still holds the merge."""
    run, approvals, _hub, _calls = merge_env
    _live_like_local_only(monkeypatch, {"verdict": "Approve", "confidence": 0.85, "critique": "ok"})
    pr = FixPR()
    run(pr)
    assert pr.merges == [] and approvals == []
    assert _rec().get("auto_merge_blocked_reason")


def test_live_local_only_panel_still_holds_a_boundary_fix_pr(merge_env, monkeypatch):
    """Live shape, strong local votes, boundary path: held for the owner's Approve."""
    run, approvals, _hub, _calls = merge_env
    _live_like_local_only(monkeypatch, STRONG)
    pr = FixPR(paths=("core/canary.py",))
    run(pr)
    assert pr.merges == [] and approvals == []
    assert "boundary" in (_rec().get("auto_merge_blocked_reason") or "")


def test_seated_frontier_without_a_verdict_lets_strong_local_seats_stand(merge_env, monkeypatch):
    """Ladder seated but the frontier gives no verdict: the existing logged local_fallback
    (LM seats Approve at >= 0.90) is the panel result, and the standard gate merges."""
    run, approvals, _hub, _calls = merge_env
    seen = _real_review_fix(monkeypatch, ladder=True, local_vote=STRONG, frontier_vote=None)
    pr = FixPR()
    run(pr)
    assert "frontier" in seen
    assert _rec()["panel_verdict"] == "Approve" and _rec()["panel2_verdict"] == "Approve"
    assert pr.merges == [{"sha": HEAD}] and approvals == ["ab-auto"]


def test_local_seat_below_the_bar_is_not_enough(merge_env, monkeypatch):
    """A local Approve under 0.90 never carries the PR, frontier or not."""
    run, approvals, _hub, _calls = merge_env
    _real_review_fix(monkeypatch, ladder=True,
                     local_vote={"verdict": "Approve", "confidence": 0.85, "critique": "ok"})
    pr = FixPR()
    run(pr)
    assert pr.merges == [] and approvals == []


def test_failing_ci_holds_the_fix_pr(merge_env, monkeypatch):
    """CI failure on the reviewed head is a hold, never a merge (remediation stubbed out)."""
    run, approvals, _hub, _calls = merge_env
    monkeypatch.setattr(pr_actions, "head_ci_conclusion", lambda *a, **k: ("failure", "tests"))
    pr = FixPR()
    run(pr)
    assert pr.merges == [] and approvals == []
    assert "CI is failing" in (_rec().get("auto_merge_blocked_reason") or "")


def test_head_moved_after_review_is_not_merged(merge_env, monkeypatch):
    """If GitHub's head differs from the reviewed one at merge time, merge_pr refuses."""
    run, _approvals, _hub, _calls = merge_env
    pr = FixPR()
    real_merge_pr = pr_review.merge_pr

    def moved(gh, repo, number, **kwargs):
        """Move the head just before the real merge_pr reads it."""
        pr.head = SimpleNamespace(sha=NEW_HEAD, ref="bug/938-fix")
        return real_merge_pr(gh, repo, number, **kwargs)
    monkeypatch.setattr(pr_review, "merge_pr", moved)
    run(pr)
    assert pr.merges == []
    assert not _rec().get("approved") and not _rec().get("auto_merged")


def test_failing_ci_without_evidence_dispatches_no_coder_and_holds(merge_env, monkeypatch):
    """Red build, both panels approve: the real remediation path (the real
    _maybe_auto_remediate and auto_remediate_pr) records the failing checks
    and holds the PR. pr_review.fix_one_pr is never called (only check names
    are known, nothing a coder could act on), no attempt is charged, and the
    red head is not merged. A later green head merges normally."""
    run, approvals, _hub, calls = merge_env
    monkeypatch.setattr(pr_review, "_maybe_auto_remediate", _REAL_MAYBE_AUTO_REMEDIATE)
    monkeypatch.setattr(pr_remediate, "_fleet_owned_reason", lambda *a, **k: "")
    ci = {HEAD: ("failure", "test: failure"), NEW_HEAD: ("success", "")}
    monkeypatch.setattr(pr_actions, "head_ci_conclusion", lambda repo, sha, token, **k: ci[sha])
    coder = []
    monkeypatch.setattr(pr_review, "fix_one_pr", lambda *a, **k: coder.append(a) or (True, "pushed"))
    pr = FixPR()
    run(pr)
    rec = _rec()
    assert coder == []
    assert rec["auto_remediate_reason"] == (
        "CI is failing on AppBuilder fix PR head %s (test: failure)" % HEAD[:8]
        + pr_remediate.AI_FIX_CI_NO_EVIDENCE)
    assert not rec.get("remediation_attempts") and not rec.get("local_remediation_attempts")
    assert not rec.get("auto_remediate_status")
    assert pr.merges == [] and approvals == []  # never merged on the red head
    # A new green head is reviewed by both panels again and merges at that head.
    pr2 = FixPR(sha=NEW_HEAD)
    run(pr2)
    assert len(calls) == 4 and _rec()["head"] == NEW_HEAD and coder == []
    assert pr2.merges == [{"sha": NEW_HEAD}] and approvals == ["ab-auto"]


def _remediation_with(monkeypatch, fix):
    """Run the real _maybe_auto_remediate and auto_remediate_pr with ``fix`` as the coder."""
    monkeypatch.setattr(pr_review, "_maybe_auto_remediate", _REAL_MAYBE_AUTO_REMEDIATE)
    monkeypatch.setattr(pr_remediate, "_fleet_owned_reason", lambda *a, **k: "")
    real = pr_remediate.auto_remediate_pr
    monkeypatch.setattr(pr_remediate, "maybe_auto_remediate",
                        lambda gh, repo, pr, config=None, outcome=None:
                        real(gh, repo, pr, config, fix_fn=fix, outcome=outcome))


def _scan(merge_env, monkeypatch, fix):
    """One real scan with ``fix`` as the coder; returns (pr, approvals, fix calls, merge calls)."""
    run, approvals, _hub, _calls = merge_env
    fixes, merges = [], []

    def coder(*args, **kwargs):
        fixes.append(1)
        return fix(*args, **kwargs)
    _remediation_with(monkeypatch, coder)
    real = pr_review._maybe_auto_merge
    monkeypatch.setattr(pr_review, "_maybe_auto_merge",
                        lambda *a, **k: merges.append(1) or real(*a, **k))
    pr = FixPR()
    run(pr)
    return pr, approvals, fixes, merges


@pytest.mark.parametrize("mutated", [True, "raises"])
def test_possibly_mutated_remediation_blocks_the_auto_merge(merge_env, monkeypatch, mutated):
    """A fix that may have pushed or edited the PR defers the merge of the stale approval."""
    def fix(*args, used_model_out=None, **kwargs):
        used_model_out["mutation_possible"] = True
        if mutated == "raises":
            raise RuntimeError("push outcome unknown")
        return False, "Fix pushed, but the local fix marker could not be cleared"
    pr, approvals, fixes, merges = _scan(merge_env, monkeypatch, fix)
    assert fixes == [1], "the fix must really run"
    assert merges == [] and pr.merges == [] and approvals == []


def test_head_admission_refusal_blocks_the_auto_merge(merge_env, monkeypatch):
    """The fix refused because the PR moved since the scan: the old approval must not merge."""
    def fix(*args, used_model_out=None, **kwargs):
        used_model_out["head_admission_blocked"] = True
        return False, "stale head"
    pr, approvals, fixes, merges = _scan(merge_env, monkeypatch, fix)
    assert fixes == [1] and merges == [] and pr.merges == [] and approvals == []


def test_known_no_mutation_refusal_still_reaches_the_merge_check(merge_env, monkeypatch):
    """A refusal that changed nothing does not defer: _maybe_auto_merge still runs."""
    _pr, _approvals, fixes, merges = _scan(
        merge_env, monkeypatch, lambda *a, **k: (False, "no model available"))
    assert fixes == [1] and merges == [1]
