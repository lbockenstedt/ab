#!/usr/bin/env python3
import main  # noqa: F401
"""Stage 1 delivery tests: AI-Fix auto-merge, post-merge issue closure, transient retry guard.

Tests _maybe_auto_merge_ai_fix, close_merged_ai_fixes, and failed_retry_decision
for transient infrastructure failures using mocks/MagicMock for offline testing.
Run: PYTHONPATH=. pytest tests/test_stage1_delivery.py -v
"""
import sys
from datetime import datetime, timedelta
from unittest import mock

import pytest


class TestMaybeAutoMergeAiFix:
    """Tests for _maybe_auto_merge_ai_fix function."""

    def test_maybe_auto_merge_ai_fix_success(self):
        """Merges on CI "success" when feature_automerge_enabled=True and dev in target_branches."""
        from pr_review import _maybe_auto_merge_ai_fix

        # Mock PR with CI success
        pr = mock.MagicMock()
        pr.title = "AI Fix #123"
        pr.number = 123
        pr.head.sha = "abc123"
        pr.head.ref = "bug/fix-123"
        pr.base.ref = "dev"
        pr.merged = False
        pr.draft = False
        pr.state = "open"
        pr.mergeable = True

        # Mock repo
        repo = mock.MagicMock()
        repo.full_name = "lbockenstedt/ab"
        repo.default_branch = "main"

        # Mock config with automerge enabled
        config = {
            "feature_automerge_enabled": True,
            "feature_automerge_repos": ["lbockenstedt/ab"],
            "feature_automerge_target_branches": ["dev", "qa"],
            "feature_automerge_allow_release_branch": False,
            "_state": {},
            "github_token": "test_token",
            "pr_auto_remediate_enabled": True,
        }

        # Mock gh client
        gh = mock.MagicMock()

        # Mock head_ci_conclusion to return success
        with mock.patch("pr_actions.head_ci_conclusion", return_value=("success", None)):
            with mock.patch("pr_review.approve_pr") as mock_approve:
                with mock.patch("pr_review.merge_pr", return_value=(200, {"status": "success"})):
                    with mock.patch("fix_engine._claim_issue", return_value=True):
                        with mock.patch("fix_engine._release_issue"):
                            result = _maybe_auto_merge_ai_fix(gh, repo, pr, config)
                            assert result is True
                            mock_approve.assert_called_once()

    def test_maybe_auto_merge_ai_fix_pending_holds(self):
        """Holds (does not call merge_pr) when CI is "pending"."""
        from pr_review import _maybe_auto_merge_ai_fix

        pr = mock.MagicMock()
        pr.title = "AI Fix #123"
        pr.number = 123
        pr.head.sha = "abc123"
        pr.base.ref = "dev"
        pr.merged = False
        pr.draft = False
        pr.state = "open"
        pr.mergeable = True

        repo = mock.MagicMock()
        repo.full_name = "lbockenstedt/ab"
        repo.default_branch = "main"

        config = {
            "feature_automerge_enabled": True,
            "feature_automerge_repos": ["lbockenstedt/ab"],
            "feature_automerge_target_branches": ["dev"],
            "feature_automerge_allow_release_branch": False,
            "_state": {},
            "github_token": "test_token",
        }

        gh = mock.MagicMock()

        # Mock head_ci_conclusion to return pending
        with mock.patch("pr_actions.head_ci_conclusion", return_value=("pending", None)):
            with mock.patch("fix_engine._claim_issue", return_value=True):
                with mock.patch("fix_engine._release_issue"):
                    result = _maybe_auto_merge_ai_fix(gh, repo, pr, config)
                    assert result is False

    def test_maybe_auto_merge_ai_fix_failure_remediates(self):
        """Invokes _maybe_auto_remediate when CI is "failure" and pr_auto_remediate_enabled=True."""
        from pr_review import _maybe_auto_merge_ai_fix

        pr = mock.MagicMock()
        pr.title = "AI Fix #123"
        pr.number = 123
        pr.head.sha = "abc123"
        pr.base.ref = "dev"
        pr.merged = False
        pr.draft = False
        pr.state = "open"
        pr.mergeable = True

        repo = mock.MagicMock()
        repo.full_name = "lbockenstedt/ab"
        repo.default_branch = "main"

        config = {
            "feature_automerge_enabled": True,
            "feature_automerge_repos": ["lbockenstedt/ab"],
            "feature_automerge_target_branches": ["dev"],
            "feature_automerge_allow_release_branch": False,
            "_state": {},
            "github_token": "test_token",
            "pr_auto_remediate_enabled": True,
        }

        gh = mock.MagicMock()

        # Mock head_ci_conclusion to return failure
        with mock.patch("pr_actions.head_ci_conclusion", return_value=("failure", "CI failed")):
            with mock.patch("pr_review._maybe_auto_remediate") as mock_remediate:
                with mock.patch("fix_engine._claim_issue", return_value=True):
                    with mock.patch("fix_engine._release_issue"):
                        result = _maybe_auto_merge_ai_fix(gh, repo, pr, config)
                        assert result is False
                        mock_remediate.assert_called_once()

    def test_maybe_auto_merge_ai_fix_disabled_noop(self):
        """No-ops when feature_automerge_enabled=False."""
        from pr_review import _maybe_auto_merge_ai_fix

        pr = mock.MagicMock()
        pr.title = "AI Fix #123"
        pr.number = 123
        pr.mergeable = True

        repo = mock.MagicMock()
        repo.full_name = "lbockenstedt/ab"

        config = {
            "feature_automerge_enabled": False,
            "feature_automerge_repos": ["lbockenstedt/ab"],
            "feature_automerge_target_branches": ["dev"],
            "_state": {},
        }

        gh = mock.MagicMock()

        with mock.patch("fix_engine._claim_issue", return_value=True):
            with mock.patch("fix_engine._release_issue"):
                result = _maybe_auto_merge_ai_fix(gh, repo, pr, config)
                assert result is False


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


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
