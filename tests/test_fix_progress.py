"""Cloud escalation depends on completed local coding evidence, never queue pressure."""
from fix_progress import FixProgress, _FAILURE_KIND_RANKS


def test_stagnation_and_advancing_gates():
    """Two non-improving outcomes permit escalation; an advancing gate resets the counter."""
    progress = FixProgress("request")
    progress.record({"kind": "no_json"})
    assert not progress.cloud_allowed({})
    progress.record({"kind": "no_json"})
    assert progress.cloud_allowed({})
    progress.record({"kind": "qa_failed", "detail": "7 failed"})
    assert not progress.cloud_allowed({})
    progress.record({"kind": "qa_failed", "detail": "2 failed"})
    assert progress.data["stagnant"] == 0
    progress.record({"kind": "qa_failed", "detail": "2 failed"})
    progress.record({"kind": "qa_failed", "detail": "2 failed"})
    assert progress.cloud_allowed({})
    assert not progress.cloud_allowed({"fix_frontier_last_attempt": False})


def test_infrastructure_and_identity_do_not_authorize_cloud():
    """Infrastructure is unscored and stale input cannot inherit escalation permission."""
    progress = FixProgress("request")
    for kind in ("awaiting_local", "dispatch_outcome_unknown", "error", "sandbox_unavailable"):
        progress.record({"kind": kind})
    assert not progress.data["events"]
    for _ in range(12):
        progress.record({"kind": "no_edits"})
    assert len(progress.data["events"]) == 8
    assert progress.cloud_allowed({})
    assert not FixProgress("changed request", progress.data).cloud_allowed({})
    progress.record({"kind": "no_edits"}, "copilot")
    assert progress.cloud_allowed({})


def test_cloud_failures_preserve_but_do_not_create_local_evidence():
    """Cloud failures cannot unlock escalation, but cannot undo the local evidence."""
    progress = FixProgress("request")
    progress.record({"kind": "no_json"}, "lm")
    progress.record({"kind": "no_json"}, "copilot")
    assert not progress.cloud_allowed({})
    progress.record({"kind": "no_json"}, "lm")
    progress.record({"kind": "no_json"}, "copilot")
    restored = FixProgress("request", progress.data)
    assert restored.cloud_allowed({})
    assert not restored.cloud_allowed({"fix_frontier_last_attempt": False})
    restored.record({"kind": "qa_failed", "detail": "7 failed"}, "copilot")
    assert not restored.cloud_allowed({})
    restored.record({"kind": "qa_failed", "detail": "7 failed"}, "lm")
    assert not restored.cloud_allowed({})
    restored.record({"kind": "qa_failed", "detail": "7 failed"}, "lm")
    assert restored.cloud_allowed({})


def test_unknown_kinds_are_rejected_without_touching_state():
    """False for unknown kinds is a load-bearing contract: callers bound unscored infrastructure separately (issue #1146)."""
    progress = FixProgress("request")
    untouched = dict(progress.data)
    untouched["events"] = list(progress.data["events"])
    for kind in ("error", "awaiting_local", "dispatch_outcome_unknown", "not_a_real_kind"):
        assert progress.record({"kind": kind}) is False
    assert progress.data == untouched
    # A rejected record leaves the gate intact: the next known kind still scores.
    assert progress.record({"kind": "no_json"}) is True
    assert [event["kind"] for event in progress.data["events"]] == ["no_json"]


def test_missing_kind_is_rejected_and_rank_vocabulary_is_not_mutated():
    """Fleet-rule-9.1 pin for the #883/#1114 chain: a failure with no kind (or
    ``None``) is rejected like any out-of-vocabulary kind, ``record()`` touches
    no state, and it never grows the hoisted ``_FAILURE_KIND_RANKS`` dict.
    The explicit ``kind is None`` guard (issue #1116) must reject before any
    scoring, even when the failure dict carries otherwise recordable fields."""
    progress = FixProgress("request")
    vocabulary_before = dict(_FAILURE_KIND_RANKS)
    untouched = dict(progress.data)
    untouched["events"] = list(progress.data["events"])
    for failure in ({}, {"kind": None}, {"kind": "not_a_real_kind"}):
        assert progress.record(failure) is False
    # #1116: a None kind with full detail/receipts is still rejected, not scored.
    assert progress.record({"kind": None, "detail": "3 failed",
                            "receipt_ids": ["r-1"], "provider": "lm"}) is False
    assert progress.data == untouched
    assert dict(_FAILURE_KIND_RANKS) == vocabulary_before
    # The gate remains intact afterwards: a valid kind still scores and counts.
    assert progress.record({"kind": "no_json"}) is True
    assert progress.data["events"][-1]["kind"] == "no_json"


def test_recovered_receipt_cannot_count_as_a_second_local_failure():
    """A crash between progress persistence and receipt cleanup is not fresh stagnation."""
    progress = FixProgress("request")
    failure = {"kind": "invalid_json", "receipt_ids": ["one-completed-request"]}
    assert progress.record(failure)
    restored = FixProgress("request", progress.data)
    assert not restored.record(failure)
    assert not restored.cloud_allowed({})
    assert restored.record({**failure, "receipt_ids": ["a-different-completed-request"]})
    assert restored.cloud_allowed({})
