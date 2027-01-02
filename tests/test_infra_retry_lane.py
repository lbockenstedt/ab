"""Transient-infra retry lane for git/disk infrastructure failures.

The failed bucket was dominated by git clone (68) / git push (16) / sandbox
(15) infrastructure failures — a full /tmp disk made clones exit 128. The
generic process_single_issue handler records those with NO failure_kind and
no recurrence stamp, so failed_retry_decision found them neither "recurred"
nor "recoverable" and returned "wait" forever: 147 of the 155 failed records
had auto_retries == 0. The retry lane could never fire for the dominant
failure mode.

_transient_infra_kind closes the gap two ways: stamped infra kinds
(sandbox_unavailable, clone_disk_full) join TRANSIENT_INFRA_FAILURES, and
UNSTAMPED git/disk errors are classified from the stored error/reason text —
so existing stuck records re-enter the lane without a data migration.

These tests cover:
1. An unstamped clone-failure record (the stuck mode) decides "retry".
2. A non-infra failure with no recurrence still waits.
3. Stamped sandbox_unavailable / clone_disk_full kinds are transient.
4. A recent failure (< failed_retry_hours) still waits (backoff honored).
5. The reason field (not just error) is classified.
6. Over-cap transient records honor the backoff window.
"""
from datetime import datetime, timedelta

import main  # noqa: F401 - loads workers in import order
import workers

NOW = datetime(2027, 1, 2, 9, 0, 0)
CONFIG = {"failed_retry_max": 2, "failed_retry_hours": 24}
OLD_STAMP = "2026-12-27 21:39:23"  # > 24h before NOW


def _rec(**over):
    base = {"status": "failed", "timestamp": OLD_STAMP}
    base.update(over)
    return base


def test_unstamped_clone_failure_retries():
    """The exact stuck mode: git clone exit 128, no failure_kind, no recurrence."""
    rec = _rec(error="Cmd('git') failed due to: exit code(128)\n  cmdline: git clone -v --branch=dev -- ...")
    assert workers.failed_retry_decision(rec, CONFIG, now=NOW) == "retry"


def test_unstamped_push_failure_retries():
    rec = _rec(error="Cmd('git') failed due to: exit code(1)\n  cmdline: git push - ...")
    assert workers.failed_retry_decision(rec, CONFIG, now=NOW) == "retry"


def test_enospc_text_retries():
    rec = _rec(error="[Errno 28] No space left on device: '/tmp/ab_fix/lm'")
    assert workers.failed_retry_decision(rec, CONFIG, now=NOW) == "retry"


def test_non_infra_failure_without_recurrence_waits():
    """A code failure that never recurred is not infrastructure — it waits."""
    rec = _rec(error="some model output bug")
    assert workers.failed_retry_decision(rec, CONFIG, now=NOW) == "wait"


def test_stamped_sandbox_unavailable_is_transient():
    rec = _rec(failure_kind="sandbox_unavailable", error="sandbox missing")
    assert workers.failed_retry_decision(rec, CONFIG, now=NOW) == "retry"


def test_stamped_clone_disk_full_is_transient():
    rec = _rec(failure_kind="clone_disk_full", error="Clone blocked: disk full")
    assert workers.failed_retry_decision(rec, CONFIG, now=NOW) == "retry"


def test_recent_failure_still_waits():
    """Backoff is honored: a failure < failed_retry_hours old does not retry."""
    rec = _rec(
        error="git clone failed exit 128",
        timestamp=(NOW - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"),
    )
    assert workers.failed_retry_decision(rec, CONFIG, now=NOW) == "wait"


def test_reason_field_is_classified():
    """Records store the git error under reason as well as error."""
    rec = _rec(reason="Cmd('git') failed due to: exit code(128) cmdline: git checkout ...")
    assert workers.failed_retry_decision(rec, CONFIG, now=NOW) == "retry"


def test_over_cap_transient_honors_backoff_window():
    """Over-cap transient records retry only after the backoff window passes."""
    recent_fail = (NOW - timedelta(hours=12)).strftime("%Y-%m-%d %H:%M:%S")
    rec = _rec(error="git clone failed", auto_retries=5, timestamp=recent_fail)
    # 12h old, backoff is max(24h, 1h) = 24h -> wait
    assert workers.failed_retry_decision(rec, CONFIG, now=NOW) == "wait"
    older = _rec(error="git clone failed", auto_retries=5, timestamp=OLD_STAMP)
    # > 24h old -> retry
    assert workers.failed_retry_decision(older, CONFIG, now=NOW) == "retry"


def test_needs_human_at_still_wins():
    """A record already handed to a human is never auto-retried."""
    rec = _rec(error="git clone failed", needs_human_at=OLD_STAMP)
    assert workers.failed_retry_decision(rec, CONFIG, now=NOW) == "wait"


def test_infra_kinds_in_transient_set():
    for kind in ("git_infra", "sandbox_unavailable", "clone_disk_full"):
        assert kind in workers.TRANSIENT_INFRA_FAILURES


def test_classifier_does_not_match_unrelated_text():
    assert workers._transient_infra_kind(_rec(error="LLM returned garbage")) is None
    assert workers._transient_infra_kind(_rec(failure_kind="qa_failed")) is None