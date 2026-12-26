#!/bin/bash
cd /Users/lbockenstedt/vscode/ab
git add workers.py tests/test_close_exhausted_issues.py
git commit -m "fix(Workers): close stagnant issues across ALL statuses, not just failed

The stagnation-based close in close_exhausted_issues was gated behind
FAILED_RETRY_STATUSES (failed/non-actionable), so issues in intermediate
statuses (processing, in_progress, pending_verification, awaiting_review)
were never checked for stagnation and never closed.

Fix: Split candidate collection into two passes:
  Pass 1: retry-exhausted in FAILED_RETRY_STATUSES (existing)
  Pass 2: stagnant across ALL statuses (new - closes the backlog gap)

This fixes the BACKLOG_NOT_CLOSING issue where 116+ LM issues were stuck
open because they were in intermediate statuses that never triggered the
stagnation-based close.

Tests: 16/16 pass (3 new tests for intermediate status stagnation).
3558/3559 broader tests pass (1 unrelated ruff failure)."
rm commit_fix.sh
