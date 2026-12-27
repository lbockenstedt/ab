"""Unknown failure kinds are excluded from the evidence gates in fix_engine.

Review follow-up #1158 (filed by the review panel on the #882 fix): the
reviewed diff shipped without a pytest-collected test asserting that unknown
kinds are properly excluded from the evidence pipeline. Fleet rule 9.1: a fix
gets a test that fails without it.

The failure-kind vocabulary is open-ended (fix_failures.jsonl rows can be
hand-edited, records predate the current shape, and the pipeline records kinds
no gate covers). Two pure gates read that vocabulary and must reject anything
outside it — a refactor that widens membership, or defaults a missing kind
into the pipeline, would silently let unvalidated kinds drive retry context
or the already-resolved check:

  * _prior_failure_context replays only _REPLAYABLE_FAILURE_KINDS; an unknown
    kind says nothing about the code, so the retry prompt must stay unchanged.
  * _should_check_already_resolved verifies only _RESOLVED_CHECK_KINDS;
    mechanical output failures and infrastructure are never evidence of an
    already-fixed tree.

(The FixProgress side of the pipeline is covered in tests/test_fix_progress.py.)

fix_engine's import chain boots the app, so the pure helpers are extracted
with ast — the same harness pattern test_failure_summary_unknown_kind.py uses.

Run: pytest tests/test_unknown_kind_exclusion.py -q
"""
import ast

import pytest

_WANT_FUNCS = {"_prior_failure_context", "_should_check_already_resolved"}
_WANT_ASSIGNS = {"_REPLAYABLE_FAILURE_KINDS", "_RESOLVED_CHECK_KINDS"}


def _load():
    """Extract the two gates and their kind vocabularies from fix_engine.py."""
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
def prior(ns):
    return ns["_prior_failure_context"]


@pytest.fixture(scope="module")
def should(ns):
    return ns["_should_check_already_resolved"]


# ---------------------------------------------------------------------------
# _prior_failure_context — replay evidence
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", [
    # Kinds the pipeline really records that the replay vocabulary does not
    # cover: mechanical output failures, QA, confidence, infrastructure.
    "no_json", "invalid_json", "syntax", "tests_failed", "low_confidence",
    "fleet_rules", "sandbox_unavailable", "cloud_cap_reached",
    # A kind that exists nowhere in the codebase.
    "brand_new_kind",
])
def test_unknown_kind_is_not_replayed(prior, kind):
    """A kind outside the replay vocabulary yields no context, even when a
    rich failure detail that would be perfect retry feedback is present."""
    info = {"status": "failed", "failure_kind": kind,
            "failure_detail": "the reviewer said the bug lives in widget.py:42"}
    assert prior(info) == ""


@pytest.mark.parametrize("last_failure", [
    {"status": "failed", "failure_detail": "detail here"},  # no kind at all
    {"status": "failed", "failure_kind": "", "failure_detail": "detail"},
    {"status": "failed", "failure_kind": None, "failure_detail": "detail"},
    {"status": "failed", "failure_kind": 123, "failure_detail": "detail"},
])
def test_missing_or_non_string_kind_is_not_replayed(prior, last_failure):
    """A record without a usable kind is not replayable — the empty-string
    fallback must not land inside the vocabulary."""
    assert prior(last_failure) == ""


@pytest.mark.parametrize("issue_info", [
    None,                       # no record
    "failed",                   # a bare string where a dict belongs
    ["review_rejected"],        # a list
    42,                         # a number
])
def test_malformed_record_is_not_replayed(prior, issue_info):
    """A hand-edited or legacy record that is not a dict yields no context."""
    assert prior(issue_info) == ""


def test_known_kind_still_replays(prior):
    """The exclusion is vocabulary-scoped, not a blanket reject: a replayable
    kind with detail still produces the retry context block."""
    info = {"status": "failed", "failure_kind": "review_rejected",
            "failure_detail": "wrong file edited", "attempts": 3}
    out = prior(info)
    assert "WHY THE PREVIOUS RUN FAILED" in out
    assert "wrong file edited" in out


def test_replayable_vocabulary_is_the_documented_set(ns):
    """Guard the hoisted vocabulary itself: a refactor that quietly adds a
    kind to _REPLAYABLE_FAILURE_KINDS changes what retries are told."""
    assert tuple(ns["_REPLAYABLE_FAILURE_KINDS"]) == (
        "review_rejected", "no_edits", "qa_failed", "error")


# ---------------------------------------------------------------------------
# _should_check_already_resolved — already-resolved evidence gate
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", [
    # Mechanical output failures and QA: a change WAS attempted or made, so
    # "the code is already correct" is not a plausible explanation.
    "no_json", "invalid_json", "edit_anchor_miss", "syntax",
    "qa_failed", "tests_failed",
    # Infrastructure and pipeline kinds the vocabulary does not cover.
    "fleet_rules", "sandbox_unavailable", "cloud_cap_reached",
    "brand_new_kind",
])
def test_unknown_kind_does_not_trigger_the_resolved_check(should, kind):
    """Only 'no accepted change' kinds are worth an already-resolved check;
    anything else must not run the verification."""
    assert should({"kind": kind}, {}) is False


@pytest.mark.parametrize("last_failure", [
    {},                     # no kind at all
    {"kind": ""},           # empty kind
    {"kind": None},         # null kind
    None,                   # no record
    {"kind": 123},          # non-string kind
])
def test_missing_kind_does_not_trigger_the_resolved_check(should, last_failure):
    """A missing/unknown kind is NOT eligible: the 'unknown' fallback must
    never land inside the vocabulary."""
    assert should(last_failure, {}) is False


@pytest.mark.parametrize("kind", ["no_edits", "review_rejected", "low_confidence"])
def test_known_kinds_still_trigger_the_resolved_check(should, kind):
    """The gate still fires for the kinds that mean 'the model engaged but
    produced no accepted change'."""
    assert should({"kind": kind}, {}) is True


def test_feature_switch_still_gates(should):
    """The config off-switch wins over any kind."""
    assert should({"kind": "no_edits"}, {"verify_already_resolved": False}) is False


def test_resolved_check_vocabulary_is_the_documented_set(ns):
    """Guard the hoisted vocabulary itself: these are the only states where
    'the code is already correct' is a plausible explanation."""
    assert ns["_RESOLVED_CHECK_KINDS"] == frozenset(
        {"no_edits", "review_rejected", "low_confidence"})