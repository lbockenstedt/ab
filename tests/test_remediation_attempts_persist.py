"""Self-test: remediation bookkeeping survives the per-scan record rebuild.

`record_pr_review` REBUILDS the whole per-PR record on every poll, carrying only
an explicit set of fields forward from the previous one. The remediation fields
are written by `pr_remediate` through `update_pr_review` and were not in that
set, so every scan reset the attempt counter, the terminal
"exhausted_human_review" state and the failed-model exclusion list.

The effect was a livelock rather than a crash: `remediation_pending` never saw
the ceiling bind, so it held the auto-merge forever while re-remediating the
same PR with the same model each cycle. Sixteen promotion PRs across the fleet
sat open that way.

The head-change case below is the load-bearing one: a remediation attempt PUSHES
A COMMIT, so the head always moves between attempts. Resetting the budget on head
movement would make it un-spendable and reinstate the loop.
"""
import ast
import threading
from datetime import datetime

import pytest

from pr_remediate import remediation_pending


def _extract(path, funcs):
    src = open(path, encoding="utf-8").read()
    segs = [ast.get_source_segment(src, n) for n in ast.parse(src).body
            if isinstance(n, ast.FunctionDef) and n.name in funcs]
    return "\n\n".join(segs)


class _DummyLogger:
    def warning(self, *a, **k): pass
    def info(self, *a, **k): pass
    def error(self, *a, **k): pass
    def exception(self, *a, **k): pass


@pytest.fixture
def pr_env():
    # Isolated AST extraction matches test_dual_panel_composite_scoring to test
    # record_pr_review / update_pr_review without importing main.py's full runtime;
    # _panel_dissent_stats is extracted because record_pr_review calls it directly
    # to compute reviewer dissent and rating aggregates.
    src = _extract("app_state.py",
                   {"record_pr_review", "_panel_dissent_stats", "_stamp_pr_state", "update_pr_review"})
    state = {"pr_reviews": {}}
    ns = {
        "state": state,
        "_task_state_lock": threading.Lock(),
        "datetime": datetime,
        "require_pr_state_owner": lambda: None,
        "save_pr_reviews": lambda x: None,
        "_PR_REVIEWS_MAX": 100,
        "logger": _DummyLogger(),
    }
    exec(src, ns)
    return ns["record_pr_review"], ns["update_pr_review"], state


def test_attempts_survive_rescan_at_same_head(pr_env):
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "sha1")
    update("o/r", 1, remediation_attempts=2, auto_remediate_status="failed",
           excluded_models=["m1"])
    record("o/r", 1, "t", "u", [], "sha1")
    rec = state["pr_reviews"]["o/r#1"]
    assert rec["remediation_attempts"] == 2
    assert rec["auto_remediate_status"] == "failed"
    assert rec["excluded_models"] == ["m1"]


def test_attempts_survive_head_change(pr_env):
    """The core of the livelock: our own fix commit moves the head."""
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "sha1")
    update("o/r", 1, remediation_attempts=2, auto_remediate_status="failed",
           excluded_models=["m1"])
    record("o/r", 1, "t", "u", [], "sha2")
    rec = state["pr_reviews"]["o/r#1"]
    assert rec["remediation_attempts"] == 2
    assert rec["excluded_models"] == ["m1"]


def test_terminal_exhausted_state_survives_head_change(pr_env):
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "sha1")
    update("o/r", 1, auto_remediate_status="exhausted_human_review")
    record("o/r", 1, "t", "u", [], "sha2")
    assert state["pr_reviews"]["o/r#1"]["auto_remediate_status"] == "exhausted_human_review"


def test_guardrail_block_survives_head_change(pr_env):
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "sha1")
    update("o/r", 1, auto_remediate_blocked=True)
    record("o/r", 1, "t", "u", [], "sha2")
    assert state["pr_reviews"]["o/r#1"]["auto_remediate_blocked"] is True


def test_a_rework_deferral_survives_a_rescan_but_not_a_new_head(pr_env):
    """A deferred rework waits a bounded time from its first deferral at a
    head (pr_remediate._rework_wait_over). Dropping the stamp on a re-review
    of that head would restart the wait on every scan, so it never ends; a
    new head starts a new wait."""
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "sha1")
    stamp = {"head": "sha1", "at": 1000.0}
    update("o/r", 1, remediation_rework_deferred=stamp)
    record("o/r", 1, "t", "u", [], "sha1")
    assert state["pr_reviews"]["o/r#1"]["remediation_rework_deferred"] == stamp
    record("o/r", 1, "t", "u", [], "sha2")
    assert state["pr_reviews"]["o/r#1"]["remediation_rework_deferred"] is None


def test_fresh_pr_starts_with_a_full_budget(pr_env):
    record, _update, state = pr_env
    record("o/r", 2, "t", "u", [], "sha1")
    rec = state["pr_reviews"]["o/r#2"]
    assert rec["remediation_attempts"] == 0
    assert rec["excluded_models"] == []
    assert rec["auto_remediate_status"] is None


def test_ceiling_binds_once_attempts_persist(pr_env):
    """What the wiped counter prevented: the gate releasing the merge once attempts persist."""
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "sha1")
    # Every budget is spent: the attempts, the premium turn and the consolidated rework.
    update("o/r", 1, remediation_attempts=3, premium_attempts=1, remediation_reworks=1)
    # Record rebuild across a push (head moves sha1 -> sha2) carries the counts forward
    review = {"verdict": "Approve", "confidence": 0.90, "critique": "ok"}
    record("o/r", 1, "t", "u", [], "sha2", review=review, review2=review)
    rec = state["pr_reviews"]["o/r#1"]
    assert rec["remediation_attempts"] == 3
    assert rec["remediation_reworks"] == 1
    pending, why = remediation_pending(
        rec, {"pr_auto_remediate_enabled": True, "pr_auto_remediate_max_attempts": 3})
    assert pending is False
    assert "exhausted" in why


def test_awaiting_local_kept_at_same_head(pr_env):
    """No capacity at this head: the status still holds on a rescan of the same head."""
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "sha1")
    update("o/r", 1, auto_remediate_status="awaiting_local")
    record("o/r", 1, "t", "u", [], "sha1")
    assert state["pr_reviews"]["o/r#1"]["auto_remediate_status"] == "awaiting_local"


def test_awaiting_local_cleared_on_new_head_and_counts_kept(pr_env):
    """A newer head is a new review: the stale no-capacity status goes, the budget stays."""
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "sha1")
    update("o/r", 1, auto_remediate_status="awaiting_local", auto_remediate_local_head="sha1",
           remediation_attempts=2, premium_attempts=1)
    record("o/r", 1, "t", "u", [], "sha2")
    rec = state["pr_reviews"]["o/r#1"]
    assert rec["auto_remediate_status"] is None
    assert rec["remediation_attempts"] == 2
    assert rec["premium_attempts"] == 1


@pytest.mark.parametrize("status", ["dispatch_outcome_unknown", "local_unavailable",
                                    "exhausted_human_review"])
def test_other_statuses_kept_on_new_head(pr_env, status):
    """Unknown dispatch, local_unavailable and exhausted are not cleared by a head change."""
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "sha1")
    update("o/r", 1, auto_remediate_status=status)
    record("o/r", 1, "t", "u", [], "sha2")
    assert state["pr_reviews"]["o/r#1"]["auto_remediate_status"] == status


@pytest.mark.parametrize("old_head, new_head", [("sha1", None), ("sha1", ""), (None, "sha2")])
def test_awaiting_local_kept_when_a_head_is_missing(pr_env, old_head, new_head):
    """Fail safe: if either head is unknown, we cannot prove the status is stale, so keep it."""
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], old_head)
    update("o/r", 1, auto_remediate_status="awaiting_local")
    record("o/r", 1, "t", "u", [], new_head)
    assert state["pr_reviews"]["o/r#1"]["auto_remediate_status"] == "awaiting_local"


def test_missing_origin_does_not_infer_it_from_rebuilt_record(pr_env):
    """A late wait can have an unknown origin even if the review has a head."""
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "shaB")
    update("o/r", 1, auto_remediate_status="awaiting_local", auto_remediate_local_head=None)
    record("o/r", 1, "t", "u", [], "shaC")
    assert state["pr_reviews"]["o/r#1"]["auto_remediate_status"] == "awaiting_local"


def test_stale_wait_written_after_head_b_reconstruction_clears_on_rescan(pr_env):
    """The in-flight race: the record was rebuilt at head B, then a remediation that
    started at head A wrote awaiting_local (origin A). Comparing only the record head
    (B) would keep the wait at B forever; the stored origin clears it, and the
    budgets survive."""
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "shaA")
    record("o/r", 1, "t", "u", [], "shaB")
    update("o/r", 1, remediation_attempts=2, premium_attempts=1,
           auto_remediate_status="awaiting_local", auto_remediate_local_head="shaA")
    record("o/r", 1, "t", "u", [], "shaB")
    rec = state["pr_reviews"]["o/r#1"]
    assert rec["auto_remediate_status"] is None
    assert rec["remediation_attempts"] == 2
    assert rec["premium_attempts"] == 1


def test_origin_head_is_carried_across_rescans(pr_env):
    """The origin must survive rebuilds, or the stale check falls back to the record head."""
    record, update, state = pr_env
    record("o/r", 1, "t", "u", [], "shaB")
    update("o/r", 1, auto_remediate_status="awaiting_local", auto_remediate_local_head="shaA")
    record("o/r", 1, "t", "u", [], "shaB")
    assert state["pr_reviews"]["o/r#1"]["auto_remediate_local_head"] == "shaA"
    assert state["pr_reviews"]["o/r#1"]["auto_remediate_status"] is None
