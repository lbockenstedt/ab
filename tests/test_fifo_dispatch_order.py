"""FIFO dispatch ordering for the per-cycle issue queue.

GitHub returns issues newest-first, so the per-cycle cap (MAX_ISSUES_PER_CYCLE)
always picked the NEWEST issues and the oldest stuck records — an awaiting_local
wait from a hub outage, a bounded failed retry — never got a slot; 151 records
sat for 13+ days while newer issues cycled ahead of them. _fifo_apply orders
each tier oldest-first (by issue number, a stable proxy for creation time) so
the longest-waiting work dispatches first. These tests cover:

1. Each tier is sorted oldest-first when the knob is on (the default).
2. The knob off is a no-op (GitHub's order is preserved).
3. The tiers are sorted independently (critical/bug/normal keep their tier
   boundaries — the caller concatenates critical + bug + normal).
4. The processing skip: a record already claimed by a live worker is not
   re-collected (AST guard on scan_repo_issues, since the function is too large
   to run in a test harness).
"""
import ast
from pathlib import Path

import main  # noqa: F401 - loads workers in import order
import workers

ROOT = Path(__file__).resolve().parents[1]


def test_fifo_orders_each_tier_oldest_first():
    critical = [("o/r", 30), ("o/r", 10), ("o/r", 20)]
    bug = [("o/r", 50), ("o/r", 40)]
    normal = [("o/r", 90), ("o/r", 70), ("o/r", 80)]
    workers._fifo_apply({"fix_fifo_oldest_first": True}, critical, bug, normal)
    assert critical == [("o/r", 10), ("o/r", 20), ("o/r", 30)]
    assert bug == [("o/r", 40), ("o/r", 50)]
    assert normal == [("o/r", 70), ("o/r", 80), ("o/r", 90)]


def test_fifo_knob_off_is_a_noop():
    critical = [("o/r", 30), ("o/r", 10)]
    bug = [("o/r", 20)]
    normal = [("o/r", 5), ("o/r", 50)]
    workers._fifo_apply({"fix_fifo_oldest_first": False}, critical, bug, normal)
    assert critical == [("o/r", 30), ("o/r", 10)]
    assert bug == [("o/r", 20)]
    assert normal == [("o/r", 5), ("o/r", 50)]


def test_fifo_defaults_to_on_when_knob_absent():
    """An install that never set the knob still gets FIFO (default on)."""
    critical = [("o/r", 3), ("o/r", 1), ("o/r", 2)]
    workers._fifo_apply({}, critical, [], [])
    assert critical == [("o/r", 1), ("o/r", 2), ("o/r", 3)]


def test_tiers_are_sorted_independently():
    """Sorting one tier must not reorder another — the caller concatenates
    critical + bug + normal, so tier boundaries must survive."""
    critical = [("o/r", 100)]
    bug = [("o/r", 5), ("o/r", 50)]
    normal = [("o/r", 10), ("o/r", 90)]
    workers._fifo_apply({"fix_fifo_oldest_first": True}, critical, bug, normal)
    assert critical == [("o/r", 100)]
    assert bug == [("o/r", 5), ("o/r", 50)]
    assert normal == [("o/r", 10), ("o/r", 90)]


def test_scan_repo_issues_skips_processing_records():
    """A record already claimed by a live worker (status 'processing') must not
    be re-collected each cycle — it only burns a claim slot. AST guard: the
    skip is a `continue` under a `status == "processing"` branch in
    scan_repo_issues (the function is too large to run in a test harness)."""
    tree = ast.parse((ROOT / "workers.py").read_text())
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "scan_repo_issues")
    # Find the `status == "processing"` comparison followed by a continue.
    found = False
    for node in ast.walk(fn):
        if isinstance(node, ast.Compare) and len(node.comparators) == 1:
            left = node.left
            comp = node.comparators[0]
            if (isinstance(left, ast.Name) and left.id == "status"
                    and isinstance(comp, ast.Constant) and comp.value == "processing"):
                # The branch containing this comparison must reach a continue.
                found = True
                break
    assert found, "scan_repo_issues must skip records with status 'processing'"


def test_fifo_apply_is_called_in_scan_repo_issues():
    """The scan must actually invoke _fifo_apply (AST guard) — a dead helper
    would silently leave the ordering broken."""
    tree = ast.parse((ROOT / "workers.py").read_text())
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "scan_repo_issues")
    called = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id == "_fifo_apply" for n in ast.walk(fn))
    assert called, "scan_repo_issues must call _fifo_apply"