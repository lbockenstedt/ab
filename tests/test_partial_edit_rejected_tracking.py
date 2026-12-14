"""partial_edit_rejected is preserved as a distinct kind in progress tracking.

Both partial_edit_rejected and edit_anchor_miss share the same stagnation rank
(1) and retry requirements, but telemetry must record them as distinct kinds
so the partial-application state is visible in event logs.

Run: pytest tests/test_partial_edit_rejected_tracking.py -q
"""


def test_partial_edit_rejected_is_recognized_in_progress():
    """FixProgress.record() accepts partial_edit_rejected as a valid kind."""
    from fix_progress import FixProgress

    prog = FixProgress(identity={"test": "partial_edit_rejected_tracking"})
    result = prog.record({"kind": "partial_edit_rejected", "detail": "some edits failed"})
    assert result is True
    assert prog.data["best"] is not None
    # The recorded event preserves the distinct kind.
    assert prog.data["events"][-1]["kind"] == "partial_edit_rejected"


def test_partial_edit_rejected_has_same_rank_as_edit_anchor_miss():
    """Both kinds share stagnation rank 1 (same escalation semantics)."""
    from fix_progress import FixProgress

    prog1 = FixProgress(identity={"test": "rank_anchor"})
    prog1.record({"kind": "edit_anchor_miss", "detail": "anchor not found"})

    prog2 = FixProgress(identity={"test": "rank_partial"})
    prog2.record({"kind": "partial_edit_rejected", "detail": "partial applied"})

    # Same rank means same best score structure.
    assert prog1.data["best"][0] == prog2.data["best"][0]


def test_partial_edit_rejected_distinct_from_edit_anchor_miss_in_events():
    """Telemetry events carry the distinct kind string, not a collapsed one."""
    from fix_progress import FixProgress

    prog = FixProgress(identity={"test": "distinct_kinds"})
    prog.record({"kind": "partial_edit_rejected", "detail": "partial"})
    prog.record({"kind": "edit_anchor_miss", "detail": "miss"})

    kinds = [ev["kind"] for ev in prog.data["events"]]
    assert "partial_edit_rejected" in kinds
    assert "edit_anchor_miss" in kinds
