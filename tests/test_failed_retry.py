"""A failed/non-actionable issue whose error kept recurring was skipped forever
(lm#1931, netbox#290). It is now retried on a bounded schedule, then handed to
a person with the ab-needs-human label."""
import copy
from datetime import datetime
from types import SimpleNamespace as N

import main  # noqa: F401 - loads workers in import order
import workers
from _history import patch_history

CFG = {"failed_retry_hours": 24, "failed_retry_max": 2}
NOW = datetime(2026, 5, 3, 12, 0, 0)


def _rec(**kw):
    rec = {"status": "failed", "timestamp": "2026-05-01 10:00:00",
           "last_recurrence_at": "2026-05-02T09:00:00"}
    rec.update(kw)
    return rec


def test_recurring_failure_is_retried_after_the_wait():
    assert workers.failed_retry_decision(_rec(), CFG, NOW) == "retry"


def test_no_retry_without_a_new_recurrence_or_before_the_wait():
    assert workers.failed_retry_decision(_rec(last_recurrence_at=None), CFG, NOW) == "wait"
    assert workers.failed_retry_decision(
        _rec(last_recurrence_at="2026-05-01T09:00:00"), CFG, NOW) == "wait"
    assert workers.failed_retry_decision(_rec(), CFG, datetime(2026, 5, 2, 9, 0)) == "wait"


def test_after_the_cap_it_goes_to_a_human_once():
    assert workers.failed_retry_decision(_rec(auto_retries=2), CFG, NOW) == "needs_human"
    assert workers.failed_retry_decision(
        _rec(auto_retries=2, needs_human_at="x"), CFG, NOW) == "wait"
    assert workers.failed_retry_decision(
        _rec(auto_retries=2, last_recurrence_at=None), CFG, NOW) == "wait"
    assert workers.failed_retry_decision(_rec(), {"failed_retry_max": 0}, NOW) == "wait"


def test_known_fix_failures_retry_without_recurrence_but_handoffs_do_not():
    for kind in ("no_json", "no_edits", "edit_anchor_miss", "review_rejected", "held_no_model"):
        rec = _rec(last_recurrence_at=None, failure_kind=kind)
        assert workers.failed_retry_decision(rec, CFG, NOW) == "retry"
        assert workers.failed_retry_decision(dict(rec, auto_retries=2), CFG, NOW) == "needs_human"
        assert workers.failed_retry_decision(dict(rec, needs_human_at="x"), CFG, NOW) == "wait"
        assert workers.failed_retry_decision(rec, {"failed_retry_max": 0}, NOW) == "wait"
        assert workers.failed_retry_decision(dict(rec, status="non-actionable"), CFG, NOW) == "wait"
    assert workers.failed_retry_decision(_rec(last_recurrence_at=None, failure_kind="error"), CFG, NOW) == "wait"


def test_sandbox_unavailable_retries_as_transient_infra_not_a_fix_failure():
    """A spoke repo (one that inherits BaseSpoke from lm) fails verification when
    prepare_environment cannot check the lm core out into _lm -- a network blip or
    bwrap hiccup on the 1-vCPU box, not a defect in the diff (netbox#371: "could
    not check out the lm core dependency (rc 254)"). Before this it landed in a
    kind in neither retry set, so the issue waited for a recurrence that may never
    come and the backlog would not shrink. feature_build.py:341 and
    test_fix_progress.py already treat it as "not the code's fault"; the retry lane
    must agree: retry with backoff, never hand it to a human."""
    assert "sandbox_unavailable" in workers.TRANSIENT_INFRA_FAILURES
    assert "sandbox_unavailable" not in workers.NONRECURRING_FIX_FAILURES
    # Past the retry window with no recurrence: retry -- the unblock. The issue is
    # re-picked and re-verified once the _lm checkout blip clears.
    assert workers.failed_retry_decision(
        _rec(last_recurrence_at=None, failure_kind="sandbox_unavailable"), CFG, NOW) == "retry"
    # A transient never reaches a human even past the cap -- it just backs off and
    # retries again.
    assert workers.failed_retry_decision(
        _rec(last_recurrence_at=None, failure_kind="sandbox_unavailable", auto_retries=9),
        CFG, NOW) == "retry"
    # Retries switched off -> no retry.
    assert workers.failed_retry_decision(
        _rec(last_recurrence_at=None, failure_kind="sandbox_unavailable"),
        {"failed_retry_max": 0}, NOW) == "wait"
    # A non-actionable record is not recoverable without a recurrence.
    assert workers.failed_retry_decision(
        dict(_rec(last_recurrence_at=None, failure_kind="sandbox_unavailable"),
             status="non-actionable"), CFG, NOW) == "wait"


def test_local_issue_routing_is_not_blocked_by_cloud_cooldowns():
    assert workers._can_attempt_local_issue({})
    assert workers._can_attempt_local_issue({"lm_llm_tasks": {"fix": "coding"}})
    assert not workers._can_attempt_local_issue({"lm_llm_tasks": {}})
    assert not workers._can_attempt_local_issue({"lm_pool_only": False})


class _Issue:
    def __init__(self):
        self.labels, self.comments = [], []
        self.repository, self.number = N(), 1

    def add_to_labels(self, name):
        self.labels.append(name)

    def create_comment(self, body):
        self.comments.append(body)


def _store(monkeypatch, rec):
    ns = patch_history(monkeypatch, workers, {"o/lm:1": rec})
    monkeypatch.setattr(main, "_ensure_label", lambda repo, name: None)
    return {"data": ns["_store"]}


def test_a_retry_is_charged_only_when_dispatched(monkeypatch):
    store = _store(monkeypatch, _rec(timestamp="2000-01-01 00:00:00"))
    processed = copy.deepcopy(store["data"])
    assert workers._retry_failed_issue(_Issue(), "o/lm:1", processed, CFG) is True
    assert "auto_retries" not in store["data"]["o/lm:1"]
    workers._count_retry("o/lm:1", processed, CFG)
    assert store["data"]["o/lm:1"]["auto_retries"] == processed["o/lm:1"]["auto_retries"] == 1


def test_cap_labels_and_comments_once(monkeypatch):
    store = _store(monkeypatch, _rec(timestamp="2000-01-01 00:00:00", auto_retries=2,
                                     error="Reviewers rejected the fix"))
    processed = copy.deepcopy(store["data"])
    issue = _Issue()
    assert workers._retry_failed_issue(issue, "o/lm:1", processed, CFG) is False
    assert issue.labels == ["ab-needs-human"] and len(issue.comments) == 1
    assert "Reviewers rejected the fix" in issue.comments[0]
    assert workers._retry_failed_issue(issue, "o/lm:1", processed, CFG) is False
    assert len(issue.comments) == 1


def test_a_comment_failure_leaves_the_label_off_so_the_next_scan_retries(monkeypatch):
    """The label makes the scan skip an issue, so it is only added after the comment posts."""
    _store(monkeypatch, _rec(auto_retries=2))
    issue = _Issue()

    def fail_comment(body):
        raise RuntimeError("GitHub unavailable")

    issue.create_comment = fail_comment
    assert workers._hand_to_human(issue, _rec(auto_retries=2)) is False
    assert issue.labels == []


def test_handoff_comment_says_to_remove_the_label_before_retry(monkeypatch):
    _store(monkeypatch, _rec(auto_retries=2))
    issue = _Issue()
    assert workers._hand_to_human(issue, _rec(auto_retries=2)) is True
    assert issue.labels == ["ab-needs-human"] and len(issue.comments) == 1
    body = issue.comments[0]
    assert "remove the ab-needs-human label" in body
    assert body.index("remove the ab-needs-human label") < body.index("Retry")


def test_a_failed_hand_off_is_tried_again(monkeypatch):
    store = _store(monkeypatch, _rec(auto_retries=2))
    monkeypatch.setattr(main, "_ensure_label", lambda repo, name: 1 / 0)
    assert workers._retry_failed_issue(_Issue(), "o/lm:1", {}, CFG) is False
    assert "needs_human_at" not in store["data"]["o/lm:1"]


def test_every_unfinished_record_write_keeps_the_retry_budget():
    """A record rewritten without auto_retries reset the budget, so a failed
    issue (e.g. one that went through awaiting_review) was retried forever."""
    import ast
    tree = ast.parse(open("fix_engine.py").read())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "process_single_issue")
    unfinished = {"failed", "non-actionable", "awaiting_review", "awaiting_human", "triaged"}
    seen = set()
    for d in (n for n in ast.walk(fn) if isinstance(n, ast.Dict)):
        status = [v.value for k, v in zip(d.keys, d.values)
                  if isinstance(k, ast.Constant) and k.value == "status" and isinstance(v, ast.Constant)]
        if not status or status[0] not in unfinished:
            continue
        seen.add(status[0])
        spreads = [ast.unparse(v) for k, v in zip(d.keys, d.values) if k is None]
        assert any(s.startswith("_retry_budget(") or s == "current.get(issue_id, {})" for s in spreads), (
            f"fix_engine.py:{d.lineno} writes {status[0]} without the retry budget")
    assert seen == unfinished
