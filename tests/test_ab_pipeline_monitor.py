"""Tests for the AppBuilder fix-pipeline monitor's backlog-stagnation logic and
remediation task.

The monitor (scripts/ab_pipeline_monitor.py) has no test coverage. These guard the
two behaviours that drive the "BACKLOG_NOT_CLOSING" autonomous remediation loop:

  * ``_update_backlog_state`` credits delivery progress (a merged PR / a dropped
    issue count) so a genuinely advancing pipeline is NOT declared stalled, while
    a net-zero pipeline still is.
  * ``_build_diag_spec`` / ``_delivery_blocker_hint`` point a dispatched remediation
    at UNBLOCKING the merge/close chain instead of opening another unmergeable fix
    PR (the churn that kept the backlog from closing).

The module lives under scripts/ (not the repo root), so put that dir on the path.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ab_pipeline_monitor as m  # noqa: E402


def _point_state(tmp_path, monkeypatch, name="state.json"):
    path = tmp_path / name
    monkeypatch.setattr(m, "STATE_JSON_PATH", path)
    return path


def _cls(status="PROGRESS"):
    return {"status": status, "headline": "active with fix activity", "action_needed": "none"}


def _gh(lm_open=269, total_open=461, merged=None):
    gh = {
        "lm_open_issues_count": lm_open,
        "total_open_issues_count": total_open,
        "lm_merged_prs": merged or [],
        "ab_open_prs": [],
        "lm_open_prs": [],
    }
    return gh


# --- Stagnation counter ------------------------------------------------------


def test_first_tick_merge_resets_counter(tmp_path, monkeypatch):
    """A real merge observed on the first tick after a state reset is progress.

    Regression: the old code required ``prev_merged_pr is not None`` so the first
    observed merge after a reboot / watchdog restart / state.json loss was dropped,
    letting the counter falsely climb and dispatch a blind remediation.
    """
    _point_state(tmp_path, monkeypatch)
    state, stalled = m._update_backlog_state(
        _cls(), _gh(merged=[{"number": 500}])
    )
    assert state["stagnant_ticks"] == 0
    assert stalled is False
    assert state["last_lm_merged_pr"] == 500


def test_no_merge_fresh_state_still_climbs(tmp_path, monkeypatch):
    """Fix 1 must not over-correct: with no merge observed there is no progress."""
    _point_state(tmp_path, monkeypatch)
    state, _ = m._update_backlog_state(_cls(), _gh(merged=[]))
    assert state["stagnant_ticks"] == 1


def test_net_zero_steady_state_climbs(tmp_path, monkeypatch):
    """Closing N issues while N new ones file (net-zero, no new merge) is a stall."""
    _point_state(tmp_path, monkeypatch)
    # No merged PR in the window: nothing to credit, so each tick climbs.
    gh = _gh(merged=[])
    for _ in range(5):
        state, _ = m._update_backlog_state(_cls(), gh)
    assert state["stagnant_ticks"] == 5


def test_new_merge_resets_counter(tmp_path, monkeypatch):
    """A newly-merged PR (different number) resets the counter."""
    _point_state(tmp_path, monkeypatch)
    m._update_backlog_state(_cls(), _gh(merged=[{"number": 500}]))
    m._update_backlog_state(_cls(), _gh(merged=[{"number": 500}]))
    state, _ = m._update_backlog_state(_cls(), _gh(merged=[{"number": 501}]))
    assert state["stagnant_ticks"] == 0


def test_issue_count_drop_resets_counter(tmp_path, monkeypatch):
    """A dropped open-issue count is delivery progress and resets the counter."""
    _point_state(tmp_path, monkeypatch)
    m._update_backlog_state(_cls(), _gh(lm_open=269, total_open=461))
    state, _ = m._update_backlog_state(_cls(), _gh(lm_open=268, total_open=461))
    assert state["stagnant_ticks"] == 0


def test_stalled_requires_threshold(tmp_path, monkeypatch):
    """stalled requires stagnant>=3; two ticks of a large backlog do not stall."""
    _point_state(tmp_path, monkeypatch)
    m._update_backlog_state(_cls(), _gh(total_open=461))
    state, stalled = m._update_backlog_state(_cls(), _gh(total_open=461))
    assert state["stagnant_ticks"] == 2
    assert stalled is False


def test_stalled_true_at_three_ticks(tmp_path, monkeypatch):
    """Three stagnant ticks of a large backlog is stalled."""
    _point_state(tmp_path, monkeypatch)
    for _ in range(2):
        m._update_backlog_state(_cls(), _gh(total_open=461))
    state, stalled = m._update_backlog_state(_cls(), _gh(total_open=461))
    assert state["stagnant_ticks"] == 3
    assert stalled is True


def test_small_backlog_never_stalls(tmp_path, monkeypatch):
    """A backlog under 10 never climbs the counter nor stalls, regardless of ticks."""
    _point_state(tmp_path, monkeypatch)
    for _ in range(5):
        state, stalled = m._update_backlog_state(_cls(), _gh(total_open=5))
    assert state["stagnant_ticks"] == 0
    assert stalled is False


def test_idle_status_does_not_climb(tmp_path, monkeypatch):
    """A benign status outside the stall set does not increment the counter."""
    _point_state(tmp_path, monkeypatch)
    state, _ = m._update_backlog_state(_cls(status="HEALTHY_OK"), _gh())
    assert state["stagnant_ticks"] == 0


# --- Delivery blocker / remediation task ------------------------------------


def test_delivery_blocker_counts_fix_prs():
    hint = m._delivery_blocker_hint(
        {
            "ab_open_prs": [
                {"title": "AI Fix #908", "headRefName": "bug/908-x"},
                {"title": "AI Fix #938", "headRefName": "bug/938-x"},
                {"title": "docs: something", "headRefName": "feature/x"},
            ],
            "lm_open_prs": [
                {"title": "AI Fix #1", "headRefName": "fix/foo"},
                {"title": "chore: bar", "headRefName": "chore/bar"},
            ],
        }
    )
    assert "3 open fix PR(s) are unmerged" in hint
    assert "(2 in ab, 1 in lm)" in hint
    # Names the gates a fix must clear to unblock the chain.
    assert "feature_automerge_enabled" in hint
    assert "feature_automerge_repos" in hint
    assert "close_sweep_per_cycle" in hint


def test_delivery_blocker_zero_prs_still_explains_mechanism():
    hint = m._delivery_blocker_hint({"ab_open_prs": [], "lm_open_prs": []})
    assert "0 open fix PR(s) are unmerged" in hint
    assert "close_merged_ai_fixes" in hint  # the mechanism, even at zero


def test_build_diag_spec_includes_blocker_and_task():
    spec = m._build_diag_spec(
        "PROGRESS",
        {"headline": "h", "action_needed": "none"},
        {"raw": "log tail"},
        {"lm_open_issues_count": 269, "total_open_issues_count": 461,
         "ab_open_prs": [{"title": "AI Fix #908", "headRefName": "bug/908"}],
         "lm_open_prs": []},
        "BACKLOG_NOT_CLOSING (stagnant_ticks=21)",
    )
    assert "DELIVERY BLOCKER" in spec
    assert "Unblock the merge/close chain" in spec
    assert "YOUR TASK IN /Users/lbockenstedt/vscode/ab:" in spec
    assert "open=269" in spec and "total open=461" in spec
    assert "BACKLOG_NOT_CLOSING (stagnant_ticks=21)" in spec


def test_build_diag_spec_breakage_reason_passthrough():
    spec = m._build_diag_spec(
        "BREAKAGE", {"headline": "h", "action_needed": "x"},
        {"error": "boom"}, {"lm_open_issues_count": None, "total_open_issues_count": None},
        "BREAKAGE",
    )
    assert "BREAKAGE" in spec
    assert "PROBE EXCERPT:" in spec
    assert "boom" in spec


# --- Delivery-blocker gate (suppress PR-opening churn) ----------------------


def _gh_with_fix_prs(n_ab=5, n_lm=0):
    """A snapshot with n_ab + n_lm open unmerged fix PRs plus some non-fix noise."""
    ab = [{"title": f"AI Fix #{i}", "headRefName": f"bug/{i}"} for i in range(1, n_ab + 1)]
    ab += [
        {"title": "docs: snapshot", "headRefName": "docs/snapshot"},
        {"title": "chore: bump", "headRefName": "chore/bump"},
    ]
    lm = [{"title": f"AI Fix #{100 + i}", "headRefName": f"fix/{i}"} for i in range(1, n_lm + 1)]
    return {
        "ab_open_prs": ab,
        "lm_open_prs": lm,
        "lm_open_issues_count": 269,
        "total_open_issues_count": 464,
        "lm_merged_prs": [],
    }


def test_delivery_blocker_none_under_cap():
    """Under the cap the merge chain is not the bottleneck, so no blocker."""
    assert m._delivery_blocker(_gh_with_fix_prs(n_ab=4)) is None


def test_delivery_blocker_at_cap_returns_record():
    """At/over the cap the blocker record carries the count + per-repo split."""
    blk = m._delivery_blocker(_gh_with_fix_prs(n_ab=5, n_lm=1))
    assert blk is not None
    assert blk["open_fix_prs"] == 6
    assert blk["ab"] == 5
    assert blk["lm"] == 1
    assert blk["cap"] == m.OPEN_FIX_PR_BLOCKER_CAP
    assert blk["prs"]  # a short PR list for the record/markdown


def test_open_fix_prs_counts_across_repos_ignoring_noise():
    """_open_fix_prs sums ab + lm fix PRs and ignores docs/chore PRs."""
    gh = _gh_with_fix_prs(n_ab=3, n_lm=2)
    assert len(m._open_fix_prs(gh)) == 5


def _dispatch(monkeypatch, tmp_path, github, status, stalled):
    """Run one remediation decision with a faked (no real dispatch) subprocess."""
    monkeypatch.setattr(m, "STATE_JSON_PATH", tmp_path / "state.json")
    monkeypatch.setattr(m, "DIAG_TASK_PATH", tmp_path / "diag_task.txt")
    ask = tmp_path / "ask-local"
    ask.write_text("")
    monkeypatch.setattr(m, "ASK_LOCAL_BIN", ask)
    monkeypatch.setattr(m, "AB_REPO_DIR", tmp_path)
    calls: list = []

    def fake_run(cmd, **_kw):
        calls.append(cmd)
        proc = type("Proc", (), {})()
        proc.returncode = 0
        proc.stdout = "job-abc123 dispatched\n"
        proc.stderr = ""
        return proc

    monkeypatch.setattr(m.subprocess, "run", fake_run)
    cls = {"status": status, "headline": "h", "action_needed": "none"}
    state = {"active_remediation_job": "", "last_diag_epoch": 0, "stagnant_ticks": 3}
    result = m._maybe_trigger_autonomous_remediation(
        cls, {"raw": "tail"}, github, state, stalled, False
    )
    return result, calls


def test_dispatch_suppressed_when_delivery_blocked(monkeypatch, tmp_path):
    """A backlog stall whose blocker is unmerged fix PRs must NOT open another
    PR — it would only add to the block the close sweep cannot drain."""
    result, calls = _dispatch(monkeypatch, tmp_path, _gh_with_fix_prs(n_ab=5, n_lm=1), "PROGRESS", True)
    assert calls == []  # no --build job dispatched
    assert result is not None and result.startswith("delivery_blocker:")
    assert "unblock the" in result and "merge/close chain" in result


def test_dispatch_not_suppressed_under_cap(monkeypatch, tmp_path):
    """Under the cap the merge chain is not the bottleneck, so dispatch proceeds."""
    result, calls = _dispatch(monkeypatch, tmp_path, _gh_with_fix_prs(n_ab=4), "PROGRESS", True)
    assert calls  # a --build job was dispatched
    assert not (result or "").startswith("delivery_blocker:")


def test_dispatch_not_suppressed_for_breakage(monkeypatch, tmp_path):
    """A hard breakage must still fix even when fix PRs are piling up — the gate
    only applies to a backlog stall, never to BREAKAGE."""
    result, calls = _dispatch(monkeypatch, tmp_path, _gh_with_fix_prs(n_ab=6, n_lm=2), "BREAKAGE", False)
    assert calls  # BREAKAGE is never suppressed
    assert not (result or "").startswith("delivery_blocker:")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
