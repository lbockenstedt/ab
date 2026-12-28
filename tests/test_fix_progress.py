"""Cloud escalation depends on completed local coding evidence, never queue pressure."""
import os

import fix_progress
from fix_progress import FixProgress

_DOCS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "ab.md")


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


def test_ranks_dict_is_persisted_across_restarts():
    """The ranks dict lives in self.data and survives restarts (issue #1095)."""
    progress = FixProgress("request")
    # The ranks dict is present in self.data from the start.
    assert "ranks" in progress.data
    assert isinstance(progress.data["ranks"], dict)
    # Known kinds have their default ranks.
    assert progress.data["ranks"]["no_json"] == 0
    assert progress.data["ranks"]["low_confidence"] == 4
    # Persist and restore: ranks survive the round-trip.
    progress.record({"kind": "no_json"})
    restored = FixProgress("request", progress.data)
    assert restored.data["ranks"]["no_json"] == 0
    assert restored.data["ranks"]["low_confidence"] == 4


def test_ranks_dict_survives_identity_mismatch():
    """Even when identity mismatches, the old ranks dict is carried forward."""
    p1 = FixProgress("request")
    p1.record({"kind": "no_json"})
    old_ranks = dict(p1.data["ranks"])
    # Force identity mismatch by mutating the saved data.
    p1.data["identity"] = "stale"
    p2 = FixProgress("request", p1.data)
    # New identity, but the ranks dict from the stale save is still there.
    assert p2.data["identity"] != "stale"
    assert p2.data["ranks"] == old_ranks


def test_ranks_dict_includes_new_kinds_after_dynamic_assignment():
    """When a caller assigns a rank to a new kind, it persists in self.data."""
    progress = FixProgress("request")
    # Simulate a dynamic rank assignment (as a caller might do).
    progress.data["ranks"]["my_new_kind"] = 5
    # Persist and restore: the new kind's rank survives.
    restored = FixProgress("request", progress.data)
    assert restored.data["ranks"]["my_new_kind"] == 5
    assert restored.data["ranks"]["no_json"] == 0  # defaults still present


def test_rank_vocabulary_is_capped_against_unbounded_growth():
    """Issue #1147: the persisted ranks dict refuses new kinds past the cap.

    A pathological caller (or a bug emitting high-cardinality kind strings
    like timestamps/UUIDs) assigning ranks for many distinct unknown kinds
    cannot grow the dict without bound: writes past ``MAX_FAILURE_KIND_RANKS``
    are ignored while existing entries stay writable.
    """
    cap = fix_progress.MAX_FAILURE_KIND_RANKS
    progress = FixProgress("request")
    ranks = progress.data["ranks"]
    baseline = len(ranks)
    assert baseline <= cap
    # Flood with far more distinct unknown kinds than the cap allows.
    for i in range(cap + 50):
        ranks[f"kind_{i}"] = 5
    assert len(ranks) <= cap
    # Existing (canonical) entries remain writable past the flood.
    ranks["no_json"] = 0
    assert ranks["no_json"] == 0
    # The module-level hoisted vocabulary is capped the same way; snapshot and
    # restore in place so no other test (or xdist worker) sees the mutation.
    snapshot = dict(fix_progress._FAILURE_KIND_RANKS)
    try:
        for i in range(cap + 10):
            fix_progress._FAILURE_KIND_RANKS[f"overflow_{i}"] = 1
        assert len(fix_progress._FAILURE_KIND_RANKS) <= cap
    finally:
        fix_progress._FAILURE_KIND_RANKS.clear()
        fix_progress._FAILURE_KIND_RANKS.update(snapshot)
    assert dict(fix_progress._FAILURE_KIND_RANKS) == snapshot


def test_oversized_persisted_ranks_are_trimmed_on_load():
    """Issue #1147: a corrupted/pathologically large persisted ranks dict is
    trimmed to the cap when loaded, so unbounded growth cannot be smuggled
    back in across restarts (issue #1095 persistence path)."""
    cap = fix_progress.MAX_FAILURE_KIND_RANKS
    progress = FixProgress("request")
    saved = dict(progress.data)
    # Simulate a persisted save whose ranks dict blew past the cap.
    saved["ranks"] = {f"kind_{i}": i for i in range(cap + 100)}
    saved["ranks"].update(dict(fix_progress._FAILURE_KIND_RANKS))
    restored = FixProgress("request", saved)
    ranks = restored.data["ranks"]
    assert len(ranks) <= cap
    # The canonical vocabulary still loads (defaults are merged back in).
    assert ranks["no_json"] == 0
    assert ranks["low_confidence"] == 4
    # The restored dict is capped for subsequent writes too.
    for i in range(cap + 5):
        ranks[f"late_{i}"] = 1
    assert len(ranks) <= cap


def test_docs_explain_the_unknown_kind_contract():
    """The rejection is internal tracking logic, so the docs are the only place an
    operator learns unscored infrastructure can never drive stagnation or unlock a
    paid cloud turn (issue #1102)."""
    with open(_DOCS, encoding="utf-8") as fh:
        docs = fh.read()
    assert "_FAILURE_KIND_RANKS" in docs
    assert "unscored_errors" in docs
    assert "Unknown failure kinds are rejected, not scored" in docs
