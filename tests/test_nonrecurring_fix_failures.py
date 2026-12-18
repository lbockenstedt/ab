"""Fleet rule 9.1: bug fixes get a test.

Asserts that "partial_edit_rejected" is in NONRECURRING_FIX_FAILURES so it is
retryable without requiring recurrence (the same class as no_json, no_edits,
edit_anchor_miss, etc.).

Run: pytest tests/test_nonrecurring_fix_failures.py -q
"""


def test_partial_edit_rejected_in_nonrecurring_fix_failures():
    """partial_edit_rejected must be a known non-recurring failure kind."""
    from workers import NONRECURRING_FIX_FAILURES
    assert "partial_edit_rejected" in NONRECURRING_FIX_FAILURES
