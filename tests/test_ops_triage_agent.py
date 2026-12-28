"""ops_triage_agent — placeholder-issue triage, processed-store sync, CI
remediation job building, and worker pre-flight.

Every gh-CLI / GitHub / HTTP touch is injectable, so these tests never run a
real gh and never touch the network.
"""
import pytest

import ops_triage_agent as ota


# ---------------------------------------------------------------------------
# 1. Placeholder detection (pure)
# ---------------------------------------------------------------------------
def test_placeholder_bodies():
    assert ota.is_placeholder_issue({"body": "**"}) is True
    assert ota.is_placeholder_issue({"body": ""}) is True
    assert ota.is_placeholder_issue({"body": None}) is True
    assert ota.is_placeholder_issue({"body": "   \n  "}) is True


def test_real_bodies_are_not_placeholders():
    assert ota.is_placeholder_issue({"body": "Service offline since 03:12"}) is False
    # A body that merely CONTAINS the marker is still a real report.
    assert ota.is_placeholder_issue({"body": "Error: ** failed to start"}) is False


# ---------------------------------------------------------------------------
# Processed-store sync (pure)
# ---------------------------------------------------------------------------
def test_sync_marks_waiting_records_closed():
    processed = {
        "o/lm:1": {"status": "failed"},
        "o/lm:2": {"status": "waiting"},
        "o/lm:3": {"status": "closed"},          # terminal: untouched
        "o/lm:4": {"status": "merged"},          # terminal: untouched
        "o/lm:5": {"status": "non-actionable"},  # terminal: untouched
    }
    changed, snap = ota.sync_closed_issues(processed, ["o/lm:1", "o/lm:2", "o/lm:3", "o/lm:9"])
    assert changed == 2
    assert snap["o/lm:1"]["status"] == "closed"
    assert snap["o/lm:1"]["closed_source"] == "ops_triage_sync"
    assert "closed_at" in snap["o/lm:1"]
    # Terminal records and unknown ids are left exactly as they were.
    assert snap["o/lm:3"] == {"status": "closed"}
    assert "o/lm:9" not in snap


def test_sync_with_no_closed_ids_is_a_noop():
    processed = {"o/lm:1": {"status": "failed"}}
    changed, snap = ota.sync_closed_issues(processed, [])
    assert changed == 0
    assert snap == processed


# ---------------------------------------------------------------------------
# 2. CI remediation job building (pure)
# ---------------------------------------------------------------------------
def test_build_fix_job_caps_log_excerpt_from_the_tail():
    run = {"databaseId": 42, "name": "promote", "headBranch": "dev",
           "url": "https://github.com/o/lm/actions/runs/42"}
    log = "x" * 10000 + "AssertionError: the part that matters"
    job = ota.build_fix_job(run, log, {"ops_triage_log_excerpt_chars": 500})
    assert job["kind"] == "ci_remediation"
    assert job["run_id"] == 42
    assert job["branch"] == "dev"
    assert len(job["log_excerpt"]) == 500
    # The tail is kept: the assertion that matters is at the END of a pytest log.
    assert job["log_excerpt"].endswith("the part that matters")
    assert job["truncated"] is True


def test_build_fix_job_short_log_is_not_truncated():
    run = {"databaseId": 7, "name": "ci", "headBranch": "qa"}
    job = ota.build_fix_job(run, "short log")
    assert job["log_excerpt"] == "short log"
    assert job["truncated"] is False
    assert job["log_excerpt"] != ""


# ---------------------------------------------------------------------------
# 3. Worker pre-flight (pure orchestration over an injected probe)
# ---------------------------------------------------------------------------
def test_preflight_disabled_always_passes():
    probe = lambda url: (_ for _ in ()).throw(AssertionError("must not probe"))
    assert ota.preflight_ok("http://worker", {"ops_triage_preflight_enabled": False},
                            probe_worker=probe) is True


def test_preflight_rejects_unreachable_and_429_workers():
    assert ota.preflight_ok("http://worker", {}, probe_worker=lambda url: (False, False)) is False
    assert ota.preflight_ok("http://worker", {}, probe_worker=lambda url: (True, True)) is False
    assert ota.preflight_ok("http://worker", {}, probe_worker=lambda url: (True, False)) is True
    # No URL to probe against: nothing to pre-flight, dispatch is held.
    assert ota.preflight_ok("", {}, probe_worker=lambda url: (True, False)) is False


# ---------------------------------------------------------------------------
# Full cycle with injected hooks
# ---------------------------------------------------------------------------
def _cfg(**over):
    cfg = {"self_diagnosis_repo": "o/lm", "ops_triage_max_closes_per_cycle": 10,
           "ops_triage_max_fixes_per_cycle": 2}
    cfg.update(over)
    return cfg


def test_cycle_closes_placeholders_within_bound():
    closed = []
    issues = [
        {"number": 1, "title": "bug", "body": "**"},       # placeholder
        {"number": 2, "title": "bug", "body": "real report"},
        {"number": 3, "title": "bug", "body": ""},         # placeholder
        {"number": 4, "title": "bug", "body": "**"},       # placeholder
    ]
    summary = ota.run_cycle(
        _cfg(ops_triage_max_closes_per_cycle=2),
        list_issues=lambda repo: issues,
        close_issue=lambda repo, n: closed.append(n) or True,
    )
    # Bounded to 2 closes even though 3 placeholders exist; order preserved.
    assert summary["closed"] == [1, 3]
    assert closed == [1, 3]


def test_cycle_close_failure_does_not_consume_the_bound():
    closed = []

    def close(repo, n):
        if n == 1:
            raise RuntimeError("gh 500")
        closed.append(n)
        return True

    issues = [{"number": 1, "body": "**"}, {"number": 2, "body": "**"}]
    summary = ota.run_cycle(_cfg(), list_issues=lambda repo: issues, close_issue=close)
    assert summary["closed"] == [2]


def test_cycle_syncs_closed_ids_into_processed_store():
    persisted = []
    processed = {"o/lm:1": {"status": "failed"}, "o/lm:2": {"status": "closed"}}
    summary = ota.run_cycle(
        _cfg(),
        closed_issue_ids=lambda repo: ["o/lm:1", "o/lm:2"],
        processed=processed,
        persist_processed=lambda ids: persisted.append(ids),
    )
    # One record changed (the other was already terminal); persist fired once.
    assert summary["synced"] == 1
    assert persisted == [["o/lm:1", "o/lm:2"]]


def test_cycle_dispatches_ci_fixes_with_preflight_and_bounds():
    dispatched = []
    runs = {
        "dev": [{"databaseId": 11, "name": "promote", "headBranch": "dev"},
                {"databaseId": 12, "name": "promote", "headBranch": "dev"}],
        "qa": [{"databaseId": 13, "name": "promote", "headBranch": "qa"}],
    }
    summary = ota.run_cycle(
        _cfg(ops_triage_max_fixes_per_cycle=2),
        gh_run_list=lambda branch: runs.get(branch, []),
        gh_log_failed=lambda run_id: f"log for {run_id}",
        dispatch_fix=lambda job: dispatched.append(job["run_id"]) or f"ci-{job['run_id']}",
        probe_worker=lambda url: (True, False),
    )
    # dev has 2 failures, qa has 1; the cycle bound is 2 total, dev first.
    assert dispatched == [11, 12]
    assert len(summary["fixes"]) == 2
    assert summary["deferred"] == []


def test_cycle_defers_fixes_when_worker_preflight_fails():
    dispatched = []
    summary = ota.run_cycle(
        _cfg(ops_triage_worker_url="http://worker", ops_triage_preflight_enabled=True),
        gh_run_list=lambda branch: [{"databaseId": 21, "name": "promote",
                                     "headBranch": branch}],
        gh_log_failed=lambda run_id: "log",
        dispatch_fix=lambda job: dispatched.append(job) or "job",
        probe_worker=lambda url: (False, False),  # unreachable
    )
    assert dispatched == []
    # Both promotion branches deferred their run instead of burning a job.
    assert sorted(summary["deferred"]) == [21, 21]  # one per branch (dev, qa)


def test_cycle_survives_exploding_hooks():
    def boom(*a, **k):
        raise RuntimeError("gh down")

    summary = ota.run_cycle(_cfg(), list_issues=boom, close_issue=boom,
                            gh_run_list=boom, gh_log_failed=boom,
                            dispatch_fix=boom, processed=boom,
                            persist_processed=boom, closed_issue_ids=boom)
    assert summary == {"closed": [], "synced": 0, "fixes": [], "deferred": []}