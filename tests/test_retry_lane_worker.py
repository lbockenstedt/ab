"""The retry lane resumes review-queued fixes when their 1-hour timer expires,
instead of waiting for the next full scan cycle to reach them.

The 1h gate in process_single_issue only ever ran inside a scan cycle — long,
capped (MAX_ISSUES_PER_CYCLE) and spaced by POLL_INTERVAL_SECONDS — so retries
measured ~12-14h late (lm:2463/2477 sat idle overnight). retry_lane_worker
checks the processed store every retry_lane_poll_s and resumes what is due,
bypassing the batch cap; the per-issue claim guard keeps it from racing the
main cycle for the same issue."""
import copy
from datetime import datetime, timedelta

import main  # noqa: F401 - loads workers in import order
import workers
from _history import patch_history

# Anchored to the real clock: retry_lane_pass defaults to datetime.now(), so
# record timestamps must be relative to it for the pass tests to be due.
NOW = datetime.now()


def _rec(seconds_old, status="awaiting_review"):
    return {"status": status,
            "timestamp": (NOW - timedelta(seconds=seconds_old)).isoformat()}


def test_only_expired_awaiting_review_records_are_due():
    processed = {
        "lbockenstedt/lm:2463": _rec(5400),                              # due
        "lbockenstedt/lm:2477": _rec(1800),                              # timer not up
        "lbockenstedt/lm:2391": _rec(18000, status="awaiting_spend_gate"),  # gate, not clock
        "lbockenstedt/lm:2455": _rec(18000, status="awaiting_local"),    # tracked dispatch
        "lbockenstedt/lm:2450": _rec(18000, status="fixed"),            # terminal
        "lbockenstedt/lm:2400": {"status": "awaiting_review"},           # no timestamp
        "lbockenstedt/lm:2401": {"status": "awaiting_review",
                                  "timestamp": "not-a-date"},             # unparseable
        "lbockenstedt/lm:2402": "not-a-dict",                            # malformed record
    }
    assert [i for i, _ in workers._retry_lane_due(processed, NOW)] == ["lbockenstedt/lm:2463"]


def test_selection_is_oldest_first():
    processed = {
        "lm:1": _rec(4320),
        "lm:2": _rec(32400),
        "lm:3": _rec(10800),
    }
    assert [i for i, _ in workers._retry_lane_due(processed, NOW)] == ["lm:2", "lm:3", "lm:1"]


def test_threshold_boundary_matches_the_gate_in_process_single_issue():
    # The resume gate returns "not yet" while age < 3600, so exactly 3600 is due.
    assert workers._retry_lane_due({"lm:9": _rec(3600)}, NOW) == [("lm:9", 3600.0)]
    assert workers._retry_lane_due({"lm:9": _rec(3599)}, NOW) == []


def test_pass_resumes_due_issues_oldest_first_up_to_the_cap(monkeypatch):
    calls = []

    def fake_process(repo_name, issue_num, **kw):
        calls.append((repo_name, issue_num))
        return True, "ok"

    monkeypatch.setattr(main, "process_single_issue", fake_process)
    processed = {
        "lbockenstedt/lm:2463": _rec(7200),
        "lbockenstedt/lm:2477": _rec(5400),
        "lbockenstedt/lm:2391": _rec(3600),
        "lbockenstedt/lm:2455": _rec(3000),   # fourth-oldest: over the cap
        "lbockenstedt/lm:2450": _rec(60),     # not due
        "bad-id": _rec(9999),                 # unparseable id: skipped, not counted
    }
    resumed = workers.retry_lane_pass(processed, max_resume=3)
    assert resumed == 3
    assert calls == [("lbockenstedt/lm", 2463), ("lbockenstedt/lm", 2477),
                     ("lbockenstedt/lm", 2391)]


def test_pass_continues_past_a_failing_resume(monkeypatch):
    def fake_process(repo_name, issue_num, **kw):
        if issue_num == 2463:
            raise RuntimeError("pool exploded")
        return True, "ok"

    monkeypatch.setattr(main, "process_single_issue", fake_process)
    processed = {
        "lbockenstedt/lm:2463": _rec(7200),   # raises
        "lbockenstedt/lm:2477": _rec(5400),   # still resumed
    }
    assert workers.retry_lane_pass(processed, max_resume=3) == 1


def test_empty_and_missing_stores_are_quiet():
    assert workers._retry_lane_due({}, NOW) == []
    assert workers._retry_lane_due(None, NOW) == []
    assert workers.retry_lane_pass({}) == 0


def test_closed_marker_keeps_a_review_record_out_of_the_lane():
    processed = {
        "lbockenstedt/lm:2463": {**_rec(5400), "github_issue_state": "closed"},  # closed on GitHub
        "lbockenstedt/lm:2477": _rec(5400),
    }
    assert [i for i, _ in workers._retry_lane_due(processed, NOW)] == ["lbockenstedt/lm:2477"]


def test_closed_marker_blocks_hold_requeue(monkeypatch):
    held = {"status": "awaiting_human", "reason": workers.HELD_NO_MODEL_REASON,
            "timestamp": "2020-01-01T00:00:00"}
    store = {"lbockenstedt/lm:2463": {**held, "github_issue_state": "closed"},
             "lbockenstedt/lm:2477": dict(held)}
    patch_history(monkeypatch, workers, copy.deepcopy(store))
    processed = copy.deepcopy(store)
    assert workers.requeue_stale_holds(processed, True, {}) == ["lbockenstedt/lm:2477"]
    assert processed["lbockenstedt/lm:2463"]["status"] == "awaiting_human"
