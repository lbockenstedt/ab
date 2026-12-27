"""The unknown-kind path of _failure_summary must never crash the failure report.

Review follow-up #1119 (filed by the review panel on the #883 fix): the reviewed
diff shipped without a test for the failure record's unknown-kind path. Fleet
rule 9.1: a fix gets a test that fails without it.

_failure_summary is the single consumer of last_failure's "kind" — the
operator-facing one-liner ("Reviewers rejected the fix after 3 attempt(s) —
...") shown truncated in the status table and posted as the failure comment.
The kind vocabulary is open-ended:

  * the pipeline records kinds the label table does not cover (fleet_rules,
    sandbox_unavailable, cloud_cap_reached, held_no_model, pr_closed_unmerged),
  * records predate the (kind, detail, confidence, threshold) shape entirely,
  * fix_failures.jsonl rows can be hand-edited, so a record may not even be a
    dict and a kind may not even be a string.

Every one of those must degrade to the generic "unknown" label rather than
raise AttributeError/TypeError inside the path that is already reporting a
failure — the tests below fail against the pre-#1119 body (which called
``.get`` on whatever it was handed).

fix_engine's import chain boots the app, so the pure helper is extracted with
ast — the same harness pattern test_already_resolved.py uses.

Run: pytest tests/test_failure_summary_unknown_kind.py -q
"""
import ast

import pytest

_WANT_FUNCS = {"_failure_summary"}
_WANT_ASSIGNS = {"_FAILURE_LABELS"}


def _load():
    """Extract _failure_summary + its label table from fix_engine.py (pure)."""
    tree = ast.parse(open("fix_engine.py", encoding="utf-8").read())
    ns = {}
    mod = ast.Module(body=[], type_ignores=[])
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in _WANT_FUNCS:
            mod.body.append(node)
        elif isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) in _WANT_ASSIGNS for t in node.targets):
            mod.body.append(node)
    exec(compile(mod, "fix_engine_extract", "exec"), ns)
    missing = sorted((_WANT_FUNCS | _WANT_ASSIGNS) - set(ns))
    if missing:
        raise AssertionError("extraction incomplete, missing: %s" % ", ".join(missing))
    return ns


@pytest.fixture(scope="module")
def ns():
    return _load()


@pytest.fixture(scope="module")
def summary(ns):
    return ns["_failure_summary"]


@pytest.fixture(scope="module")
def generic(ns):
    """The label table's own unknown entry — the fallback must BE that value,
    not a separately hardcoded sentence that can drift from it."""
    return ns["_FAILURE_LABELS"]["unknown"]


def test_known_kind_leads_with_its_own_label(summary):
    """The labeled path still works: cause first, attempt count after."""
    assert summary({"kind": "review_rejected"}, 3).startswith(
        "Reviewers rejected the fix after 3 attempt(s)")
    assert summary({"kind": "qa_failed", "detail": "pytest: 3 failed"}, 6).startswith(
        "Fix failed QA tests after 6 attempt(s) — pytest: 3 failed")


@pytest.mark.parametrize("kind", [
    # Kinds the pipeline really records that the label table does not cover.
    "fleet_rules", "sandbox_unavailable", "cloud_cap_reached",
    "held_no_model", "pr_closed_unmerged", "review_unavailable",
    # A kind that exists nowhere in the codebase.
    "brand_new_kind",
])
def test_unlabeled_kind_falls_back_to_the_generic_label(summary, generic, kind):
    """An unrecognized kind reads as the generic unknown label — never a
    KeyError, never a blank cell."""
    assert summary({"kind": kind}, 2).startswith(generic + " after 2 attempt(s)")


@pytest.mark.parametrize("last_failure", [
    {},                    # no kind at all
    {"kind": ""},          # empty kind
    {"kind": None},        # null kind
    None,                  # no record
])
def test_missing_or_empty_kind_reads_as_unknown(summary, generic, last_failure):
    """A record without a usable kind takes the same generic fallback."""
    assert summary(last_failure, 1).startswith(generic + " after 1 attempt(s)")


@pytest.mark.parametrize("last_failure", [
    "error",                       # a bare string where a dict belongs
    42,                            # a number
    ["no_edits"],                  # a list
    True,                          # a bool
    ("kind", "detail"),            # a tuple
])
def test_malformed_record_never_raises(summary, generic, last_failure):
    """Fleet rule 9.1: these all raise AttributeError against the pre-#1119
    body (``(last_failure or {}).get(...)``). A hand-edited or legacy record
    must degrade to the generic label, not crash the failure report."""
    assert summary(last_failure, 3).startswith(generic + " after 3 attempt(s)")


@pytest.mark.parametrize("kind", [
    123,                       # non-string kind
    ["no_edits"],              # unhashable kind — TypeError on .get pre-#1119
    {"a": 1},                  # unhashable kind
    True,                      # bool kind
])
def test_non_string_kind_never_raises(summary, generic, kind):
    """A kind that is not a non-empty string reads as unknown."""
    assert summary({"kind": kind}, 2).startswith(generic + " after 2 attempt(s)")


def test_confidence_numbers_render_and_garbage_does_not_crash(summary):
    """The confidence/threshold bits still format on the labeled path, and a
    non-numeric confidence is dropped silently (existing guard) rather than
    leaking a TypeError past the label."""
    out = summary({"kind": "low_confidence", "confidence": 0.63, "threshold": 0.8}, 6)
    assert out.startswith("Confidence below threshold after 6 attempt(s)")
    assert "confidence 63% < required 80%" in out
    # Garbage numbers: label survives, no bits.
    out = summary({"kind": "low_confidence", "confidence": "very", "threshold": "high"}, 6)
    assert out == "Confidence below threshold after 6 attempt(s)"
    # Confidence without a threshold.
    out = summary({"kind": "low_confidence", "confidence": 0.42}, 6)
    assert "confidence 42%" in out and "required" not in out


def test_detail_is_appended_and_bounded(summary):
    """The detail text rides after the label, truncated to its 160-char bound."""
    out = summary({"kind": "error", "detail": "x" * 400}, 1)
    assert out.startswith("Error during fix after 1 attempt(s) — ")
    assert "x" * 160 in out
    assert "x" * 161 not in out