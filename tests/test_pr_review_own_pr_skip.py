#!/usr/bin/env python3
"""Pin that pr_review._review_one reviews AppBuilder's own PRs like any other PR.

AI Fix PRs ("AI Fix #N" on a bug/ branch) used to be skipped as "already
vetted by the fix panel" and merged by a separate shortcut. fix_engine opens
a PR exactly when its own panel did not clear the fix for a direct push (a
non-Approve verdict, a boundary path or an untrusted repo), so the skip left
those PRs without a review record for their head and the merge refused them
forever (ab#974, ab#881). Feature PRs ("AI Feature #N") were never skipped.

Behaviour is covered end to end in test_ai_fix_pr_standard_review.py; this
file guards the source shape so a title/branch skip is not reintroduced.
"""
import ast
from pathlib import Path

import branch_policy

SRC = Path(__file__).resolve().parents[1] / "pr_review.py"


def _review_one_source():
    """Source of _review_one, taken from the real module file."""
    tree = ast.parse(SRC.read_text())
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == "_review_one")
    return ast.get_source_segment(SRC.read_text(), node)


def test_review_one_has_no_own_pr_title_or_branch_skip():
    """No "AI Fix #"/bug/ (or feature) prefix test decides whether a PR is reviewed."""
    body = _review_one_source()
    assert '"AI Fix #"' not in body
    assert '"AI Feature #"' not in body
    assert "AUTO_BRANCH_PREFIXES_BY_KIND" not in body
    assert "skipping AppBuilder's own fix PR" not in body


def test_ai_fix_shortcut_merge_is_gone():
    """The separate AI Fix merge shortcut (approval without a head-bound record) is removed."""
    src = SRC.read_text()
    assert "def _maybe_auto_merge_ai_fix" not in src
    assert "_maybe_auto_merge(gh, repo, pr, config)" in _review_one_source()


def test_branch_kinds_still_distinct():
    """fix_engine and feature_build still publish on distinct auto-branch prefixes."""
    bug = branch_policy.auto_branch_name("bug", description="null pointer")
    feature = branch_policy.auto_branch_name("feature", description="clear-dongles button")
    assert bug.startswith(branch_policy.AUTO_BRANCH_PREFIXES_BY_KIND["bug"])
    assert feature.startswith(branch_policy.AUTO_BRANCH_PREFIXES_BY_KIND["feature"])
    assert not feature.startswith(branch_policy.AUTO_BRANCH_PREFIXES_BY_KIND["bug"])
