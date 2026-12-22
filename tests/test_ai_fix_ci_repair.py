"""A red build on AppBuilder's own fix PR is recorded, never dispatched blind.

should_remediate is driven by the panels, which never see CI. When both panels
are content with an AI Fix PR but its build is red, maybe_auto_remediate reads
CI, but only inside every existing containment (pr_auto_remediate_enabled,
guardrail latch, attempt limit, review for THIS head, a panel that actually ran,
and exactly the holds should_remediate honours, on either panel).
head_ci_conclusion gives only failing check names, nothing a coder could fix,
so the failure is recorded on the PR, no coder is dispatched and no attempt is
charged.
"""
from types import SimpleNamespace

import pytest

import main  # noqa: F401  (import first to break the main <-> llm_client cycle)
import app_state
import pr_actions
import pr_remediate

HEAD = "c" * 40
KEY = "lbockenstedt/ab#974"
APPROVED = {"head": HEAD, "panel_verdict": "Approve", "panel_confidence": 0.97,
            "panel2_verdict": "Approve", "panel2_confidence": 0.97, "errors": 0, "warnings": 0}


class _PR:
    """An open PR on the given head branch."""

    def __init__(self, ref="bug/938-fix", sha=HEAD):
        self.number = 974
        self.head = SimpleNamespace(sha=sha, ref=ref)
        self.state, self.merged, self.draft = "open", False, False

    def get_files(self):
        """One code file."""
        return [SimpleNamespace(filename="report.py", status="modified", patch="@@\n-a\n+b\n")]


@pytest.fixture
def run(monkeypatch):
    """maybe_auto_remediate on one record; returns (pushed?, reason, repairs, ci_reads)."""
    monkeypatch.setattr(pr_remediate, "_fleet_owned_reason", lambda *a, **k: "")
    monkeypatch.setattr(app_state, "save_pr_reviews", lambda reviews: None)  # never touch disk
    repairs, ci_reads = [], []

    def go(rec, pr=None, ci=("failure", "tests"), config=None):
        """Run once with this record, PR and CI verdict."""
        pr_remediate.state["pr_reviews"] = {KEY: dict(rec)}
        monkeypatch.setattr(pr_actions, "head_ci_conclusion",
                            lambda repo, sha, token, **k: ci_reads.append(sha) or ci)
        monkeypatch.setattr(pr_remediate, "auto_remediate_pr",
                            lambda *a, **k: repairs.append(k) or (True, "pushed"))
        ok, reason = pr_remediate.maybe_auto_remediate(
            None, SimpleNamespace(full_name="lbockenstedt/ab"), pr or _PR(),
            {"pr_auto_remediate_enabled": True, **(config or {})})
        return ok, reason, repairs, ci_reads
    yield go
    pr_remediate.state.get("pr_reviews", {}).pop(KEY, None)


def test_red_build_on_approved_fix_pr_is_recorded_not_dispatched(run):
    """Both panels approve this head, CI fails: the failure is recorded, no coder runs."""
    ok, reason, repairs, ci_reads = run(APPROVED)
    assert ok is False and repairs == []
    assert ci_reads == [HEAD]
    expected = ("CI is failing on AppBuilder fix PR head %s (tests)" % HEAD[:8]
                + pr_remediate.AI_FIX_CI_NO_EVIDENCE)
    assert reason == expected
    rec = pr_remediate.state["pr_reviews"][KEY]
    assert rec["auto_remediate_reason"] == expected
    assert not rec.get("remediation_attempts") and not rec.get("auto_remediate_status")


@pytest.mark.parametrize("ci", [("success", ""), ("pending", ""), ("infra", "x"), ("unknown", "")])
def test_no_repair_unless_ci_actually_failed(run, ci):
    """Green, pending, infra and unknown CI never trigger a CI-driven fix."""
    ok, _reason, repairs, _reads = run(APPROVED, ci=ci)
    assert ok is False and repairs == []


@pytest.mark.parametrize("ref", ["ai-feature/12-x", "fix/hand-written", "promote/dev-to-qa"])
def test_only_appbuilder_fix_prs(run, ref):
    """Feature, human and promotion PRs keep the existing hold-for-a-person policy."""
    ok, _reason, repairs, ci_reads = run(APPROVED, pr=_PR(ref=ref))
    assert ok is False and repairs == [] and ci_reads == []


@pytest.mark.parametrize("change", [
    {"head": "d" * 40},                                       # review is for another head
    {"panel_verdict": None, "panel_status": "queue_for_retry",
     "panel2_verdict": None, "panel2_status": "queue_for_retry"},  # no panel ran
    # Either panel's unresolved dispatch or unreachable seat holds, even when
    # the other panel approved (should_remediate's per-panel holds).
    {"panel_status": "dispatch_outcome_unknown"},
    {"panel2_status": "dispatch_outcome_unknown"},
    {"panel_status": "local_unavailable"},
    {"panel2_status": "local_unavailable"},
    {"panel_verdict": None, "panel_status": "dispatch_outcome_unknown"},
    {"panel2_verdict": None, "panel2_status": "local_unavailable"},
    {"human_override": True},
    {"local_in_flight": True},
    {"auto_remediate_status": "dispatch_outcome_unknown"},
    {"local_hold": True},
    {"auto_remediate_status": "local_unavailable"},
    {"auto_remediate_status": "exhausted_human_review"},      # attempts spent
    {"auto_remediate_blocked": True, "auto_remediate_blocked_head": HEAD},  # guardrail latch
])
def test_existing_containment_still_applies(run, change):
    """Every gate that stops a panel-driven fix also stops a CI-driven one."""
    ok, _reason, repairs, ci_reads = run({**APPROVED, **change})
    assert ok is False and repairs == [] and ci_reads == []


def test_kill_switch_stops_it(run):
    """pr_auto_remediate_enabled=false: nothing runs, CI is not even read."""
    ok, _reason, repairs, ci_reads = run(APPROVED, config={"pr_auto_remediate_enabled": False})
    assert ok is False and repairs == [] and ci_reads == []


def test_ready_check_is_pure_and_explains_itself():
    """ai_fix_ci_repair_ready names why it refuses."""
    ready, why = pr_remediate.ai_fix_ci_repair_ready(APPROVED, HEAD, "bug/1-x")
    assert ready and why == ""
    assert pr_remediate.ai_fix_ci_repair_ready({}, HEAD, "bug/1-x") == (
        False, "no review recorded for this head yet")


@pytest.mark.parametrize("hold", [
    {"panel_status": "dispatch_outcome_unknown"}, {"panel2_status": "local_unavailable"},
    {"local_hold": True}, {"auto_remediate_status": "local_unavailable"},
])
def test_ci_readiness_and_should_remediate_share_one_hold_list(hold):
    """A mixed record (one panel Deny, one held) is held by both triggers alike."""
    rec = {**APPROVED, "panel_verdict": "Deny", "panel_confidence": 0.2, **hold}
    should, why, _deficit = pr_remediate.should_remediate(rec, {})
    ready, ready_why = pr_remediate.ai_fix_ci_repair_ready(rec, HEAD, "bug/1-x")
    assert should is False and ready is False
    assert why == ready_why == pr_remediate.remediation_hold_reason(rec) != ""
