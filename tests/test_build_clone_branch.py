"""AppBuilder's builders must clone the integration branch (dev).

A plain clone checks out the default branch, which is main. A fix or
feature forked from main and opened into dev carries main's VERSION files
and promotion commits with it (seen on cs#258 and lm#1903, both flagged
"VERSION is branch-owned"). process_single_issue is too large to run here,
so this checks the clone call itself.
"""
import ast
from pathlib import Path

from _paths import FIX_ENGINE, repo_path


def _clone_calls(filename, function):
    tree = ast.parse(Path(repo_path(filename)).read_text())
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == function)
    return [n for n in ast.walk(fn) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == "clone_from"]


def _fix_clone_calls_via_helper():
    """The fix clone lives in _clone_fix_repo (disk guard + bounded retry,
    #1196-class); process_single_issue calls it with base_branch. Follow the
    call so the integration-branch guard still covers the real clone site."""
    tree = ast.parse(Path(FIX_ENGINE).read_text())
    helper = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef) and n.name == "_clone_fix_repo")
    proc = next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "process_single_issue")
    calls = [n for n in ast.walk(helper) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == "clone_from"]
    assert calls, "the fix clone must live in _clone_fix_repo"
    for call in calls:
        branch = [k.value for k in call.keywords if k.arg == "branch"]
        assert branch and getattr(branch[0], "id", None) == "branch", (
            f"fix_engine.py:{call.lineno} clones the default branch (main)")
    # process_single_issue must route through the helper with base_branch.
    routed = [n for n in ast.walk(proc) if isinstance(n, ast.Call)
              and isinstance(n.func, ast.Name) and n.func.id == "_clone_fix_repo"]
    assert routed, "process_single_issue must clone via _clone_fix_repo"
    for call in routed:
        # Positional args: (url, path, branch, issue_id); branch is index 2.
        assert len(call.args) >= 3 and isinstance(call.args[2], ast.Name) \
            and call.args[2].id == "base_branch", (
                "process_single_issue must pass base_branch to _clone_fix_repo")


def test_fix_and_feature_builds_clone_the_integration_branch():
    _fix_clone_calls_via_helper()
    for filename, function in (("feature_build.py", "_build_feature"),):
        calls = _clone_calls(filename, function)
        assert calls, (filename, function)
        for call in calls:
            branch = [k.value for k in call.keywords if k.arg == "branch"]
            assert branch and getattr(branch[0], "id", None) == "base_branch", (
                f"{filename}:{call.lineno} clones the default branch (main)")


def test_fix_clone_sets_a_commit_identity_for_the_rebase():
    """`pull --rebase` failed "unable to auto-detect email address" (ab#556)."""
    tree = ast.parse(Path(FIX_ENGINE).read_text())
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "process_single_issue")
    sets = {(c.args[0].value, c.args[1].value) for c in ast.walk(fn)
            if isinstance(c, ast.Call) and getattr(c.func, "attr", None) == "set_value"
            and len(c.args) == 3 and isinstance(c.args[1], ast.Constant)}
    assert ("user", "name") in sets and ("user", "email") in sets
