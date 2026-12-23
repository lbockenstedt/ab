#!/usr/bin/env python3
import main  # noqa: F401
"""Stage 1 delivery tests: post-merge issue closure, transient retry guard.

AI Fix PRs merge through the standard review and merge gate; see
test_ai_fix_pr_standard_review.py. Tests close_merged_ai_fixes and failed_retry_decision
for transient infrastructure failures using mocks/MagicMock for offline testing.
Run: PYTHONPATH=. pytest tests/test_stage1_delivery.py -v
"""
import sys
from datetime import datetime, timedelta
from unittest import mock

import pytest


class TestCloseMergedAiFixes:
    """Tests for close_merged_ai_fixes function."""

    def test_close_merged_ai_fixes_dev_merge(self):
        """Closes open GitHub issue when AI Fix PR merged to dev and stamps issue_closed_at."""
        from workers import close_merged_ai_fixes

        # Mock processed records
        processed = {
            "lbockenstedt/ab:456": {
                "status": "pr_opened",
                "pr_url": "https://github.com/lbockenstedt/ab/pull/789",
                "fix_close_checked_at": None,
            }
        }

        # Mock PR that is merged to dev
        pr = mock.MagicMock()
        pr.merged = True
        pr.base.ref = "dev"
        pr.html_url = "https://github.com/lbockenstedt/ab/pull/789"

        # Mock repo
        repo = mock.MagicMock()
        repo.default_branch = "main"

        # Mock issue that is open
        issue = mock.MagicMock()
        issue.state = "open"
        issue.number = 456

        # Mock config
        config = {
            "close_ai_fix_on_dev_merge": True,
            "post_deploy_branch": "main",
        }

        # Mock gh_current
        gh_current = mock.MagicMock()
        gh_current.get_repo.return_value = repo

        with mock.patch("workers.load_processed", return_value=processed):
            with mock.patch("workers.update_processed", side_effect=lambda fn: fn(processed)):
                with mock.patch.object(repo, "get_pull", return_value=pr):
                    with mock.patch.object(repo, "get_issue", return_value=issue):
                        with mock.patch("workers.main._apply_closed_label", create=True):
                            result = close_merged_ai_fixes(gh_current, config, shared=None)
                            assert "lbockenstedt/ab:456" in result
                            assert processed["lbockenstedt/ab:456"].get("issue_closed_at")
                            issue.edit.assert_called_once_with(state="closed")

    def test_close_merged_ai_fixes_unmerged_skipped(self):
        """Does NOT close issue when PR is still unmerged."""
        from workers import close_merged_ai_fixes

        processed = {
            "lbockenstedt/ab:456": {
                "status": "pr_opened",
                "pr_url": "https://github.com/lbockenstedt/ab/pull/789",
                "fix_close_checked_at": None,
            }
        }

        # Mock PR that is NOT merged
        pr = mock.MagicMock()
        pr.merged = False
        pr.base.ref = "dev"

        repo = mock.MagicMock()
        repo.default_branch = "main"

        issue = mock.MagicMock()
        issue.state = "open"
        issue.number = 456

        config = {
            "close_ai_fix_on_dev_merge": True,
            "post_deploy_branch": "main",
        }

        gh_current = mock.MagicMock()
        gh_current.get_repo.return_value = repo

        with mock.patch("workers.load_processed", return_value=processed):
            with mock.patch("workers.update_processed", side_effect=lambda fn: fn(processed)):
                with mock.patch.object(repo, "get_pull", return_value=pr):
                    with mock.patch.object(repo, "get_issue", return_value=issue):
                        with mock.patch("workers.main._apply_closed_label", create=True):
                            result = close_merged_ai_fixes(gh_current, config, shared=None)
                            assert len(result) == 0
                            issue.edit.assert_not_called()

    def test_close_merged_ai_fixes_resolved_zombie_reconciled(self):
        """Closes open GitHub issue when record has status=="resolved" and no issue_closed_at."""
        from workers import close_merged_ai_fixes

        processed = {
            "lbockenstedt/ab:456": {
                "status": "resolved",
                "pr_url": None,
                "resolution": "fixed by manual edit",
                "fix_close_checked_at": None,
            }
        }

        repo = mock.MagicMock()
        repo.default_branch = "main"

        issue = mock.MagicMock()
        issue.state = "open"
        issue.number = 456

        config = {}

        gh_current = mock.MagicMock()
        gh_current.get_repo.return_value = repo

        with mock.patch("workers.load_processed", return_value=processed):
            with mock.patch("workers.update_processed", side_effect=lambda fn: fn(processed)):
                with mock.patch.object(repo, "get_issue", return_value=issue):
                    with mock.patch("workers.main._apply_closed_label", create=True):
                        result = close_merged_ai_fixes(gh_current, config, shared=None)
                        assert "lbockenstedt/ab:456" in result
                        assert processed["lbockenstedt/ab:456"].get("issue_closed_at")
                        issue.edit.assert_called_once_with(state="closed")


def _merged_sweep(record, issue_state="closed", merged=True, pr_state=None, concurrent=None,
                  config=None):
    """Run the real close_merged_ai_fixes on one record; return (result, record, issue, notify).

    concurrent(rec) runs on the stored record after the sweep's first read, as
    another writer (a new publication, an operator, the state sync) would."""
    from workers import close_merged_ai_fixes
    processed = {"lbockenstedt/ab:938": dict(record)}
    pr = mock.MagicMock(merged=merged, html_url="https://github.com/lbockenstedt/ab/pull/974",
                        state=pr_state or ("closed" if merged else "open"))
    pr.base.ref = "dev"
    repo = mock.MagicMock(default_branch="main")
    repo.get_pull.return_value = pr
    issue = mock.MagicMock(state=issue_state, number=938)
    repo.get_issue.return_value = issue
    gh_current = mock.MagicMock()
    gh_current.get_repo.return_value = repo
    config = config or {"close_ai_fix_on_dev_merge": True, "post_deploy_branch": "main"}
    reads = []

    def load():
        """The store: a copy, and the concurrent writer acts after the first read."""
        reads.append(1)
        if concurrent and len(reads) == 2:
            concurrent(processed["lbockenstedt/ab:938"])
        return {k: dict(v) for k, v in processed.items()}

    def update(fn):
        """The locked read-modify-write, after any concurrent change."""
        if concurrent and len(reads) < 2:
            concurrent(processed["lbockenstedt/ab:938"])
            reads.append(1)
        return fn(processed)
    with mock.patch("workers.load_processed", side_effect=load), \
            mock.patch("workers.update_processed", side_effect=update), \
            mock.patch("workers.main._apply_closed_label", create=True), \
            mock.patch("fix_engine._notify_bug_fixed") as notify:
        result = close_merged_ai_fixes(gh_current, config, shared=None)
    return result, processed["lbockenstedt/ab:938"], issue, notify


PR_RECORD = {"pr_url": "https://github.com/lbockenstedt/ab/pull/974", "commit_type": "Pull Request"}


class TestMergedFixReconciliation:
    """Fix PR records whose issue closed before the merge (ab#938 / #974, #881)."""

    @pytest.mark.parametrize("record", [
        {**PR_RECORD, "status": "closed", "status_before_close": "pending_verification"},
        {**PR_RECORD, "status": "pending_verification"},
    ])
    def test_merged_pr_reconciles_an_already_closed_issue_without_touching_it(self, record):
        """Merged: the record becomes resolved; the closed issue is never reopened or edited."""
        result, rec, issue, notify = _merged_sweep(record)
        assert rec["status"] == "resolved" and rec.get("issue_closed_at")
        assert result == []  # nothing was closed by this sweep
        issue.edit.assert_not_called()
        issue.create_comment.assert_not_called()
        notify.assert_not_called()

    def test_unmerged_pr_leaves_a_closed_record_alone(self):
        """No merge yet: the closed record keeps its state and history."""
        record = {**PR_RECORD, "status": "closed", "status_before_close": "pending_verification"}
        _result, rec, issue, _notify = _merged_sweep(record, merged=False)
        assert rec["status"] == "closed" and not rec.get("issue_closed_at")
        issue.edit.assert_not_called()

    @pytest.mark.parametrize("before", ["failed", "non-actionable", "ops-alert", None])
    def test_other_closed_states_are_never_rewritten(self, before):
        """A closed record that was not awaiting its PR (manual or failed) stays as it is."""
        record = {**PR_RECORD, "status": "closed", "status_before_close": before}
        _result, rec, issue, _notify = _merged_sweep(record)
        assert rec["status"] == "closed" and not rec.get("issue_closed_at")
        issue.edit.assert_not_called()

    def test_open_issue_is_closed_and_reported_fixed_on_merge(self):
        """The normal new path: the issue stayed open while the PR was reviewed."""
        result, rec, issue, notify = _merged_sweep(
            {**PR_RECORD, "status": "pending_verification"}, issue_state="open")
        assert result == ["lbockenstedt/ab:938"] and rec["status"] == "resolved"
        issue.edit.assert_called_once_with(state="closed")
        notify.assert_called_once_with(issue)


class TestClosedUnmergedFixPr:
    """A fix PR closed without merging must not strand its open issue."""

    WAITING = {**PR_RECORD, "status": "pending_verification", "commit": "abc1234",
               "timestamp": "2026-12-20T10:00:00"}

    def test_open_issue_goes_back_to_the_bounded_retry_lane(self):
        """pending_verification + PR closed unmerged + issue open: failed/pr_closed_unmerged."""
        from workers import FAILED_RETRY_STATUSES, failed_retry_decision
        _result, rec, issue, notify = _merged_sweep(
            self.WAITING, issue_state="open", merged=False, pr_state="closed")
        assert rec["status"] in FAILED_RETRY_STATUSES
        assert rec["failure_kind"] == "pr_closed_unmerged"
        assert rec["pr_url"] == PR_RECORD["pr_url"] and not rec.get("issue_closed_at")
        issue.edit.assert_not_called()
        notify.assert_not_called()
        assert "closed without merging" in issue.create_comment.call_args[0][0]
        # Retried after failed_retry_hours, at most failed_retry_max times, then a human.
        cfg = {"failed_retry_max": 2, "failed_retry_hours": 24}
        assert failed_retry_decision(rec, cfg) == "wait"
        later = datetime.fromisoformat(rec["timestamp"]) + timedelta(hours=25)
        assert failed_retry_decision(rec, cfg, now=later) == "retry"
        assert failed_retry_decision({**rec, "auto_retries": 2}, cfg, now=later) == "needs_human"

    def test_scanner_no_longer_skips_the_requeued_issue(self):
        """The pending skip (pending_verification + commit) no longer applies."""
        _result, rec, _issue, _notify = _merged_sweep(
            self.WAITING, issue_state="open", merged=False, pr_state="closed")
        assert not (rec["status"] == "pending_verification" and rec.get("commit"))

    @pytest.mark.parametrize("merged,pr_state,issue_state", [
        (False, "open", "open"),      # PR still under review
        (True, "closed", "open"),     # merged: closed as fixed, never retried
        (False, "closed", "closed"),  # issue closed (by a person or the sync): left alone
    ])
    def test_other_pr_states_never_requeue(self, merged, pr_state, issue_state):
        """Only closed-unmerged with the issue still open is requeued."""
        _result, rec, _issue, _notify = _merged_sweep(
            self.WAITING, issue_state=issue_state, merged=merged, pr_state=pr_state)
        assert rec.get("failure_kind") != "pr_closed_unmerged"
        assert rec["status"] in ("pending_verification", "resolved")

    def test_closed_record_with_closed_unmerged_pr_stays_closed(self):
        """A record the state sync closed is a genuine closed state; never reopened."""
        record = {**PR_RECORD, "status": "closed", "status_before_close": "pending_verification"}
        _result, rec, issue, _notify = _merged_sweep(
            record, issue_state="closed", merged=False, pr_state="closed")
        assert rec["status"] == "closed" and rec.get("failure_kind") is None
        issue.create_comment.assert_not_called()

    @pytest.mark.parametrize("before", ["pending_verification", "pr_opened"])
    def test_closed_record_awaiting_its_pr_is_requeued_when_pr_closed_unmerged(self, before):
        """State-synced closed record, awaiting status before close, PR closed unmerged, issue open: failed/pr_closed_unmerged."""
        record = {**self.WAITING, "status": "closed", "status_before_close": before}
        _result, rec, issue, notify = _merged_sweep(
            record, issue_state="open", merged=False, pr_state="closed")
        assert rec["status"] == "failed" and rec["failure_kind"] == "pr_closed_unmerged"
        assert rec["pr_url"] == PR_RECORD["pr_url"] and not rec.get("issue_closed_at")
        issue.edit.assert_not_called()
        notify.assert_not_called()

    @pytest.mark.parametrize("before", ["pending_verification", "pr_opened"])
    @pytest.mark.parametrize("pr_state,issue_state", [
        ("open", "open"),      # PR still under review: no requeue
        ("closed", "closed"),  # issue already closed: left alone
    ])
    def test_closed_record_awaiting_its_pr_not_requeued_by_other_states(self, before, pr_state, issue_state):
        """Closed record: requeue needs both the PR closed unmerged and the issue still open."""
        record = {**self.WAITING, "status": "closed", "status_before_close": before}
        _result, rec, issue, _notify = _merged_sweep(
            record, issue_state=issue_state, merged=False, pr_state=pr_state)
        assert rec["status"] == "closed" and rec.get("failure_kind") is None
        issue.edit.assert_not_called()

    @pytest.mark.parametrize("before", ["fixed", "resolved", "failed", "non-actionable", None])
    def test_closed_record_not_awaiting_its_pr_is_never_requeued(self, before):
        """Closed record whose status before close is not awaiting a PR stays closed, even if the PR was closed unmerged."""
        record = {**self.WAITING, "status": "closed", "status_before_close": before}
        _result, rec, issue, _notify = _merged_sweep(
            record, issue_state="open", merged=False, pr_state="closed")
        assert rec["status"] == "closed" and rec.get("failure_kind") is None
        issue.create_comment.assert_not_called()

    def test_closed_record_changed_before_requeue_is_not_overwritten(self):
        """Compare-and-set: a closed record whose status_before_close changed after the read keeps the newer state."""
        record = {**self.WAITING, "status": "closed", "status_before_close": "pending_verification"}
        _result, rec, issue, _notify = _merged_sweep(
            record, issue_state="open", merged=False, pr_state="closed",
            concurrent=lambda r: r.update({"status_before_close": "failed"}))
        assert rec["status"] == "closed" and rec["status_before_close"] == "failed"
        assert rec.get("failure_kind") is None
        issue.create_comment.assert_not_called()

    @pytest.mark.parametrize("change", [
        {"pr_url": "https://github.com/lbockenstedt/ab/pull/990", "timestamp": "2026-12-21T09:00:00"},
        {"status": "awaiting_human"},
        {"status": "closed", "status_before_close": "pending_verification"},
        {"needs_human_at": "2026-12-21T09:00:00"},
    ])
    def test_a_newer_decision_is_never_overwritten(self, change):
        """A new publication, an operator's decision or the state sync after the read wins."""
        _result, rec, issue, _notify = _merged_sweep(
            self.WAITING, issue_state="open", merged=False, pr_state="closed",
            concurrent=lambda r: r.update(change))
        assert rec.get("failure_kind") != "pr_closed_unmerged"
        for k, v in change.items():
            assert rec[k] == v
        issue.create_comment.assert_not_called()


class TestSweepCompareAndSet:
    """The merged-PR outcomes apply only to the record identity the sweep read."""

    @pytest.mark.parametrize("change", [
        {"pr_url": "https://github.com/lbockenstedt/ab/pull/990", "timestamp": "2026-12-21T09:00:00"},
        {"status": "failed"},
        {"status": "closed", "status_before_close": "pending_verification"},
    ])
    def test_open_issue_is_not_closed_when_the_record_changed(self, change):
        """Merged PR, open issue, but the record moved on: neither the issue nor the record is touched."""
        result, rec, issue, notify = _merged_sweep(
            {**PR_RECORD, "status": "pending_verification", "timestamp": "2026-12-20T10:00:00"},
            issue_state="open", concurrent=lambda r: r.update(change))
        assert result == []
        issue.edit.assert_not_called()
        notify.assert_not_called()
        assert rec.get("issue_closed_at") is None
        for k, v in change.items():
            assert rec[k] == v

    @pytest.mark.parametrize("change", [
        {"pr_url": "https://github.com/lbockenstedt/ab/pull/990"},
        {"status_before_close": "failed"},
        {"status": "resolved", "issue_closed_at": "2026-12-21T09:00:00"},
    ])
    def test_reconcile_skips_a_record_that_changed(self, change):
        """Already-closed issue, merged PR: reconciliation never rewrites a changed record."""
        record = {**PR_RECORD, "status": "closed", "status_before_close": "pending_verification"}
        _result, rec, issue, _notify = _merged_sweep(record, concurrent=lambda r: r.update(change))
        for k, v in change.items():
            assert rec[k] == v
        assert rec["status"] != "resolved" or change.get("status") == "resolved"
        issue.edit.assert_not_called()


class TestFailedRetryDecisionTransient:
    """Tests for failed_retry_decision transient failure handling."""

    def test_failed_retry_decision_transient_never_needs_human(self):
        """Returns "retry" (after wait) instead of "needs_human" when failure_kind is transient."""
        from workers import failed_retry_decision, TRANSIENT_INFRA_FAILURES

        # Verify transient set includes expected failures
        assert "empty_response" in TRANSIENT_INFRA_FAILURES
        assert "provider_timeout" in TRANSIENT_INFRA_FAILURES

        config = {
            "failed_retry_max": 2,
            "failed_retry_hours": 1,
        }

        # Transient failure record at cap
        rec = {
            "status": "failed",
            "failure_kind": "empty_response",
            "auto_retries": 2,
            "timestamp": (datetime.now() - timedelta(hours=2)).isoformat(),
        }

        # Past backoff window: should return "retry", not "needs_human"
        result = failed_retry_decision(rec, config)
        assert result == "retry"

        # Before backoff window: should return "wait"
        rec_recent = {
            "status": "failed",
            "failure_kind": "empty_response",
            "auto_retries": 2,
            "timestamp": datetime.now().isoformat(),
        }
        result_recent = failed_retry_decision(rec_recent, config)
        assert result_recent == "wait"

    def test_failed_retry_decision_non_transient_needs_human(self):
        """Non-transient failures (like "no_edits") still return "needs_human" when cap exceeded."""
        from workers import failed_retry_decision, TRANSIENT_INFRA_FAILURES

        config = {
            "failed_retry_max": 2,
            "failed_retry_hours": 1,
        }

        # Non-transient failure record at cap
        rec = {
            "status": "failed",
            "failure_kind": "no_edits",
            "auto_retries": 2,
            "timestamp": (datetime.now() - timedelta(hours=2)).isoformat(),
        }

        # Past backoff window: should return "needs_human"
        result = failed_retry_decision(rec, config)
        assert result == "needs_human"


class TestReapStaleIssues:
    """Tests for reap_stale_issues — the stale-tail sweep that drains issues
    no other sweep closes (handed-to-human-and-ignored, or fix PR closed
    unmerged). The sweep must fail closed: an unreadable/absent recorded PR
    means "cannot prove no live fix", so the issue is left alone."""

    NOW = datetime(2026, 12, 23, 12, 0, 0)

    def _reap(self, processed, config=None, pr=None, issue_state="open"):
        from workers import reap_stale_issues

        repo = mock.MagicMock()
        repo.full_name = "lbockenstedt/ab"
        issue = mock.MagicMock()
        issue.state = issue_state
        issue.number = 456
        repo.get_issue.return_value = issue
        if pr is not None:
            repo.get_pull.return_value = pr
        gh_current = mock.MagicMock()
        gh_current.get_repo.return_value = repo
        cfg = config if config is not None else {}
        with mock.patch("workers.load_processed", return_value=processed), \
                mock.patch("workers.update_processed", side_effect=lambda fn: fn(processed)), \
                mock.patch("workers.main._apply_closed_label", create=True):
            result = reap_stale_issues(gh_current, cfg, shared=None, now=self.NOW)
        return result, issue

    def test_reap_needs_human_stale_closes(self):
        """Handed-to-human 45d ago, recorded PR closed unmerged, issue open: reaped."""
        old = (self.NOW - timedelta(days=45)).isoformat()
        processed = {"lbockenstedt/ab:456": {
            "status": "failed",
            "needs_human_at": old,
            "pr_url": "https://github.com/lbockenstedt/ab/pull/974",
        }}
        pr = mock.MagicMock(state="closed", merged=False)
        result, issue = self._reap(processed, pr=pr)
        assert "lbockenstedt/ab:456" in result
        issue.create_comment.assert_called_once()
        issue.edit.assert_called_once_with(state="closed")
        rec = processed["lbockenstedt/ab:456"]
        assert rec["status"] == "resolved" and rec["resolution"] == "stale_reap"
        assert rec.get("issue_closed_at") and rec.get("stale_reaped_at")

    def test_reap_stale_pr_class_closes(self):
        """pr_opened record whose PR died closed-unmerged 40d ago: reaped."""
        old = (self.NOW - timedelta(days=40)).isoformat()
        processed = {"lbockenstedt/ab:456": {
            "status": "pr_opened",
            "pr_url": "https://github.com/lbockenstedt/ab/pull/974",
            "timestamp": old,
        }}
        pr = mock.MagicMock(state="closed", merged=False)
        result, issue = self._reap(processed, pr=pr)
        assert "lbockenstedt/ab:456" in result
        issue.edit.assert_called_once_with(state="closed")

    def test_reap_skips_open_pr(self):
        """A live (open) PR means a fix is in flight: never reaped."""
        old = (self.NOW - timedelta(days=45)).isoformat()
        processed = {"lbockenstedt/ab:456": {
            "status": "failed",
            "needs_human_at": old,
            "pr_url": "https://github.com/lbockenstedt/ab/pull/974",
        }}
        pr = mock.MagicMock(state="open", merged=False)
        result, issue = self._reap(processed, pr=pr)
        assert result == []
        issue.edit.assert_not_called()

    def test_reap_skips_merged_pr(self):
        """A merged PR is owned by close_merged_ai_fixes: never reaped."""
        old = (self.NOW - timedelta(days=45)).isoformat()
        processed = {"lbockenstedt/ab:456": {
            "status": "failed",
            "needs_human_at": old,
            "pr_url": "https://github.com/lbockenstedt/ab/pull/974",
        }}
        pr = mock.MagicMock(state="closed", merged=True)
        result, issue = self._reap(processed, pr=pr)
        assert result == []
        issue.edit.assert_not_called()

    def test_reap_skips_fresh_record(self):
        """Inside the grace window (2d old vs 30d default): never reaped."""
        fresh = (self.NOW - timedelta(days=2)).isoformat()
        processed = {"lbockenstedt/ab:456": {
            "status": "failed",
            "needs_human_at": fresh,
            "pr_url": "https://github.com/lbockenstedt/ab/pull/974",
        }}
        pr = mock.MagicMock(state="closed", merged=False)
        result, issue = self._reap(processed, pr=pr)
        assert result == []
        issue.edit.assert_not_called()

    def test_reap_skips_record_without_pr(self):
        """No recorded PR: cannot prove the absence of a live fix. Fail closed."""
        old = (self.NOW - timedelta(days=45)).isoformat()
        processed = {"lbockenstedt/ab:456": {
            "status": "failed",
            "needs_human_at": old,
        }}
        result, issue = self._reap(processed, pr=None)
        assert result == []
        issue.edit.assert_not_called()

    def test_reap_skips_already_closed_issue(self):
        """Issue already closed on GitHub: left alone."""
        old = (self.NOW - timedelta(days=45)).isoformat()
        processed = {"lbockenstedt/ab:456": {
            "status": "failed",
            "needs_human_at": old,
            "pr_url": "https://github.com/lbockenstedt/ab/pull/974",
        }}
        pr = mock.MagicMock(state="closed", merged=False)
        result, issue = self._reap(processed, pr=pr, issue_state="closed")
        assert result == []
        issue.edit.assert_not_called()

    def test_reap_disabled_by_config(self):
        """stale_issue_reap_enabled=False disables the whole sweep."""
        old = (self.NOW - timedelta(days=45)).isoformat()
        processed = {"lbockenstedt/ab:456": {
            "status": "failed",
            "needs_human_at": old,
            "pr_url": "https://github.com/lbockenstedt/ab/pull/974",
        }}
        pr = mock.MagicMock(state="closed", merged=False)
        result, issue = self._reap(processed, config={"stale_issue_reap_enabled": False}, pr=pr)
        assert result == []
        issue.edit.assert_not_called()

    def test_reap_caps_at_limit_oldest_first(self):
        """More candidates than the per-cycle cap: the most-abandoned drain
        first, and the cap never reaps more than ``limit`` issues."""
        from workers import STALE_REAP_PER_CYCLE, reap_stale_issues

        processed = {}
        issues = {}
        for i in range(12):
            # 40..51 days idle: issue 511 is the most abandoned, 500 the newest.
            iid = f"lbockenstedt/ab:{500 + i}"
            processed[iid] = {
                "status": "failed",
                "needs_human_at": (self.NOW - timedelta(days=40 + i)).isoformat(),
                "pr_url": f"https://github.com/lbockenstedt/ab/pull/{900 + i}",
            }
            issue = mock.MagicMock()
            issue.state = "open"
            issues[500 + i] = issue
        repo = mock.MagicMock()
        repo.full_name = "lbockenstedt/ab"
        repo.get_issue.side_effect = lambda n: issues[n]
        repo.get_pull.return_value = mock.MagicMock(state="closed", merged=False)
        gh_current = mock.MagicMock()
        gh_current.get_repo.return_value = repo
        with mock.patch("workers.load_processed", return_value=processed), \
                mock.patch("workers.update_processed", side_effect=lambda fn: fn(processed)), \
                mock.patch("workers.main._apply_closed_label", create=True):
            result = reap_stale_issues(gh_current, {}, shared=None, now=self.NOW)
        assert len(result) == STALE_REAP_PER_CYCLE
        # The 10 oldest (51..42 days idle) drain; the 2 newest are left open.
        assert "lbockenstedt/ab:511" in result
        assert "lbockenstedt/ab:502" in result
        assert "lbockenstedt/ab:501" not in result
        assert "lbockenstedt/ab:500" not in result
        issues[500].edit.assert_not_called()
        issues[511].edit.assert_called_once_with(state="closed")

    def test_reap_cross_repo_pr_url(self):
        """pr_url naming a different repo: the PR is fetched from THAT repo
        (gh_current.get_repo), and a closed-unmerged PR there still marks the
        issue stuck for reap."""
        from workers import reap_stale_issues

        old = (self.NOW - timedelta(days=45)).isoformat()
        processed = {"lbockenstedt/ab:456": {
            "status": "failed",
            "needs_human_at": old,
            "pr_url": "https://github.com/lbockenstedt/other/pull/99",
        }}
        issue = mock.MagicMock()
        issue.state = "open"
        ab_repo = mock.MagicMock()
        ab_repo.full_name = "lbockenstedt/ab"
        ab_repo.get_issue.return_value = issue
        other_repo = mock.MagicMock()
        other_repo.get_pull.return_value = mock.MagicMock(state="closed", merged=False)
        gh_current = mock.MagicMock()
        gh_current.get_repo.side_effect = lambda name: {
            "lbockenstedt/ab": ab_repo, "lbockenstedt/other": other_repo,
        }[name]
        with mock.patch("workers.load_processed", return_value=processed), \
                mock.patch("workers.update_processed", side_effect=lambda fn: fn(processed)), \
                mock.patch("workers.main._apply_closed_label", create=True):
            result = reap_stale_issues(gh_current, {}, shared=None, now=self.NOW)
        assert result == ["lbockenstedt/ab:456"]
        other_repo.get_pull.assert_called_once_with(99)
        issue.edit.assert_called_once_with(state="closed")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
