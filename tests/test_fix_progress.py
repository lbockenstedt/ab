"""Cloud escalation depends on completed local coding evidence, never queue pressure."""
import sys
import threading
import uuid

import pytest

import fix_progress
from fix_progress import FixProgress


def _snapshot_ranks():
    """Copy the hoisted failure-kind rank vocabulary (issue #849)."""
    return dict(fix_progress._FAILURE_KIND_RANKS)


def _restore_ranks(snapshot):
    """Restore the rank vocabulary in place so aliases held by callers stay valid."""
    fix_progress._FAILURE_KIND_RANKS.clear()
    fix_progress._FAILURE_KIND_RANKS.update(snapshot)


@pytest.fixture(autouse=True)
def _isolate_failure_kind_ranks():
    """Confine any mutation of the module-level rank vocabulary to one test.

    Review follow-up #1165 (#883): tests may clear and repopulate
    ``_FAILURE_KIND_RANKS`` to prove ``record()`` scores via the hoisted dict.
    That module-level state is shared, so without isolation a mutation could
    leak into later tests in the same process (or a pytest-xdist worker).
    Snapshot before each test and restore in place afterwards so every test —
    and any consumer of the original ranks — always sees the canonical set.
    """
    snapshot = _snapshot_ranks()
    yield
    _restore_ranks(snapshot)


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


def test_high_cardinality_unknown_kinds_cannot_grow_the_rank_vocabulary():
    """Review follow-up #1164 (#883): kind strings carrying timestamps or
    UUIDs are high-cardinality by construction. record() rejects them instead
    of memoizing them, so hundreds of distinct runaway kinds leave the hoisted
    vocabulary exactly as it was — no entry is ever added for an unknown kind.
    """
    before = _snapshot_ranks()
    progress = FixProgress("request")
    for i in range(250):
        runaway = f"runaway_{uuid.uuid4()}_{i}"
        assert not progress.record({"kind": runaway})
    assert fix_progress._FAILURE_KIND_RANKS == before
    assert len(fix_progress._FAILURE_KIND_RANKS) <= fix_progress.MAX_FAILURE_KIND_RANKS
    # The runaway kinds produced no evidence either (issue #1158 guarantee).
    assert not progress.data["events"]


def test_rank_vocabulary_refuses_growth_past_the_cap():
    """Review follow-up #1164 (#883): the cap bounds the vocabulary even for a
    direct write path — once MAX_FAILURE_KIND_RANKS entries are held, new kinds
    are ignored while existing entries stay writable, so the dict cannot grow
    without bound. The isolation fixture restores the canonical set after.
    """
    canonical = _snapshot_ranks()
    fix_progress._FAILURE_KIND_RANKS.clear()
    cap = fix_progress.MAX_FAILURE_KIND_RANKS
    for i in range(cap + 10):
        fix_progress._FAILURE_KIND_RANKS[f"capped_kind_{i}"] = i % 5
    assert len(fix_progress._FAILURE_KIND_RANKS) == cap
    # Overflow is ignored, but existing entries stay writable.
    fix_progress._FAILURE_KIND_RANKS["capped_kind_0"] = 9
    assert fix_progress._FAILURE_KIND_RANKS["capped_kind_0"] == 9
    assert len(fix_progress._FAILURE_KIND_RANKS) == cap
    # An overflow kind is unknown to record() like any out-of-vocabulary kind:
    # unscored, no evidence. An in-vocabulary kind still scores.
    progress = FixProgress("request")
    assert not progress.record({"kind": f"capped_kind_{cap}"})
    assert progress.record({"kind": "capped_kind_0"})
    _restore_ranks(canonical)
    assert fix_progress._FAILURE_KIND_RANKS == canonical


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


def test_rank_mutation_is_confined_to_the_test_and_does_not_leak():
    """Review follow-up #1165 (#883): a test that clears and repopulates the
    hoisted rank vocabulary must not leak that mutation. ``record()`` reads the
    dict dynamically, so the fake vocabulary is in effect mid-test; restoring it
    (as the isolation fixture's teardown does) returns the canonical behavior,
    proving the interference risk is contained for later tests and xdist workers.
    """
    canonical = _snapshot_ranks()
    fix_progress._FAILURE_KIND_RANKS.clear()
    fix_progress._FAILURE_KIND_RANKS.update({"only_a_fake_kind": 99})

    progress = FixProgress("request")
    # The canonical kind is gone from the vocabulary, so it is unscored now.
    assert not progress.record({"kind": "no_json"})
    # The fake kind scores via the hoisted dict.
    assert progress.record({"kind": "only_a_fake_kind"})

    # Restore exactly as the isolation fixture's teardown would.
    _restore_ranks(canonical)
    assert fix_progress._FAILURE_KIND_RANKS == canonical

    # Canonical behavior is back for the next test / worker.
    fresh = FixProgress("request")
    assert fresh.record({"kind": "no_json"})
    assert not fresh.record({"kind": "only_a_fake_kind"})


def test_cap_check_and_write_are_serialized_under_the_lock():
    """Review follow-up #1178 (#883): the cap check and the write happen under
    one lock acquisition, so a concurrent new-kind writer blocks until the
    holder releases instead of racing past the check (TOCTOU). The isolation
    fixture restores the vocabulary afterwards."""
    ranks = fix_progress._FAILURE_KIND_RANKS
    ranks.clear()
    for i in range(10):
        ranks[f"seed_kind_{i}"] = i
    lock = fix_progress._CappedKindRanks._cap_lock
    held = threading.Event()
    release = threading.Event()
    writer_done = threading.Event()

    def hold():
        with lock:
            held.set()
            release.wait(timeout=10)

    def write():
        ranks["late_kind"] = 3
        writer_done.set()

    holder = threading.Thread(target=hold)
    writer = threading.Thread(target=write)
    holder.start()
    assert held.wait(timeout=10)
    writer.start()
    # The writer cannot complete while the lock is held: its check-then-write
    # is atomic, so it waits for the holder instead of slipping past the check.
    assert not writer_done.wait(timeout=0.5)
    release.set()
    assert writer_done.wait(timeout=10)
    holder.join(timeout=10)
    writer.join(timeout=10)
    # The blocked write applied exactly once, after the check.
    assert ranks["late_kind"] == 3


def test_malformed_records_cannot_crash_the_unknown_kind_path():
    """Review follow-up #1177 (#883): the unknown-kind path must degrade for
    records that cannot even be looked up — a non-dict failure has no ``.get``
    (AttributeError) and an unhashable kind cannot be tested for membership
    (TypeError). Both are rejected like any out-of-vocabulary kind: unscored,
    no evidence, no crash. Fleet rule 9.1: this test fails without the
    hardening in ``record()``.
    """
    progress = FixProgress("request")
    for malformed in ("no_edits", 42, ["no_edits"], True,
                      {"kind": ["no_edits"]}, {"kind": {"a": 1}},
                      {"kind": 123}, {"kind": None}, {}):
        assert not progress.record(malformed)
    # Nothing leaked into the evidence pipeline (the #1158 guarantee holds).
    assert not progress.data["events"]
    assert progress.data["stagnant"] == 0
    assert progress.data["best"] is None
    assert not progress.data["free_attempts"]
    assert not progress.data["cloud_attempts"]
    assert not progress.cloud_allowed({})
    # A well-formed unknown kind is still rejected; a known kind still scores.
    assert not progress.record({"kind": "brand_new_kind"})
    assert progress.record({"kind": "no_edits"})
    assert len(progress.data["events"]) == 1


def test_concurrent_writers_cannot_push_the_vocabulary_past_the_cap():
    """Review follow-up #1178 (#883): many threads race to add new kinds at
    once; the lock serializes check-then-write, so the vocabulary lands exactly
    on the cap — never past it. The isolation fixture restores the vocabulary
    afterwards."""
    ranks = fix_progress._FAILURE_KIND_RANKS
    ranks.clear()
    cap = fix_progress.MAX_FAILURE_KIND_RANKS
    writers = 8
    per_writer = cap
    barrier = threading.Barrier(writers)
    failures = []

    def writer(tid):
        try:
            barrier.wait(timeout=10)
            for i in range(per_writer):
                ranks[f"race_{tid}_{i}"] = i % 5
        except Exception as exc:
            failures.append(exc)

    old_interval = sys.getswitchinterval()
    # Force frequent GIL handoffs so the check-then-write window is actually hit.
    sys.setswitchinterval(1e-6)
    try:
        threads = [threading.Thread(target=writer, args=(t,)) for t in range(writers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
    finally:
        sys.setswitchinterval(old_interval)
    assert not failures
    assert len(ranks) == cap


def test_rank_vocabulary_is_a_process_lifetime_singleton():
    """Review follow-up #1176 (#883): the hoisted rank vocabulary lives for
    the whole process on purpose (fleet rule 8.2) — one instance built at
    import and shared by every FixProgress, never evicted or rebuilt. The
    canonical kind set is small and fixed, so normal scoring stays far below
    the cap; the cap is defense-in-depth, not a limit routine use reaches.
    """
    ranks = fix_progress._FAILURE_KIND_RANKS
    a = FixProgress("lifetime-a")
    b = FixProgress("lifetime-b")
    assert a.record({"kind": "no_json"})
    assert b.record({"kind": "no_edits"})
    # Scoring resolved through the same single instance every time: nothing
    # rebuilt or rebound the vocabulary between owners or between calls.
    assert fix_progress._FAILURE_KIND_RANKS is ranks
    # The canonical vocabulary is nowhere near the cap in normal operation.
    assert len(ranks) < fix_progress.MAX_FAILURE_KIND_RANKS
