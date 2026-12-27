"""Cloud escalation depends on completed local coding evidence, never queue pressure."""
from fix_progress import FixProgress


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


def test_unknown_kind_is_rejected_and_hoisted_ranks_drive_scoring():
    """Unknown failure kinds are unscored; record() scores via the hoisted rank dict (issue #849)."""
    from fix_progress import _FAILURE_KIND_RANKS
    progress = FixProgress("request")
    assert not progress.record({"kind": "not_a_real_kind"})
    assert progress.record({"kind": "no_json"})
    assert "no_json" in _FAILURE_KIND_RANKS


def test_unknown_kinds_are_excluded_from_the_evidence_pipeline():
    """Review follow-up #1158: a kind outside the rank vocabulary must never
    enter the evidence pipeline — no event, no stagnation count, no attempt
    counter, no cloud authorization — while a known kind still scores, so the
    exclusion is vocabulary-scoped and cannot silently over-exclude."""
    progress = FixProgress("request")
    for failure in ({"kind": "brand_new_kind"}, {"kind": ""}, {"kind": None},
                    {"kind": 123}, {}):
        assert not progress.record(failure)
    # Nothing leaked into the evidence: state is exactly as before the calls.
    assert not progress.data["events"]
    assert progress.data["stagnant"] == 0
    assert progress.data["best"] is None
    assert not progress.data["free_attempts"]
    assert not progress.data["cloud_attempts"]
    assert not progress.cloud_allowed({})
    # The known kind still records evidence and moves the counters.
    assert progress.record({"kind": "no_edits"})
    assert len(progress.data["events"]) == 1
    assert progress.data["stagnant"] == 1
    assert progress.data["free_attempts"] == 1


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
