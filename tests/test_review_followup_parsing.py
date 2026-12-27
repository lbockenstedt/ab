"""Tests for the 'Follow-ups' parsing that files an approving review's
non-blocking corner cases as tracked issues (fix_engine #1129).

WHY: issue #1070's approval review carried a reviewer's null answer
("Follow-ups: **None. This is the complete fix for the tracked gap.**"), but
two defects compounded into a garbage auto-filed issue (#1129):

1. ``_parse_review_followups`` treated ANY inline capture after the header as
   a real item -- a "None" answer was filed verbatim.
2. ``_build_critique_reviews`` joins the panel's critiques into one " | "
   string, so the header's inline ``(.*)`` capture swallowed the ENTIRE rest
   of the panel (every other reviewer's "[Name] " prefix and prose) as a
   single 200-char-titled issue.

The fix: a null-answer check (``_is_null_followup``) plus per-reviewer
parsing (``_collect_review_followups`` prefers the structured ``reviews``
list; without it, splits the joined string at the reviewer-join boundary).

fix_engine imports the app (circular at import time), so -- like the other
reviewer tests -- the pure helpers are extracted with ast and exec'd.
"""
import ast
import re

import pytest

_FE_FUNCS = {"_is_null_followup", "_is_content_free_followup",
             "_parse_review_followups", "_collect_review_followups"}
_FE_ASSIGNS = {"_FOLLOWUP_FILE_MAX", "_FOLLOWUP_HEADER_RE", "_FOLLOWUP_ITEM_RE",
               "_FOLLOWUP_NULL_RE", "_REVIEWER_JOIN_RE"}


def _extract(path, funcs, assigns):
    src = open(path).read()
    segs = []
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name in funcs:
            segs.append(ast.get_source_segment(src, node))
        elif isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) in assigns for t in node.targets):
            segs.append(ast.get_source_segment(src, node))
    return segs


@pytest.fixture
def fe():
    ns = {"re": re}
    exec("\n\n".join(_extract("fix_engine.py", _FE_FUNCS, _FE_ASSIGNS)), ns)
    missing = sorted((_FE_FUNCS | _FE_ASSIGNS) - set(ns))
    assert not missing, "extraction incomplete: %s" % missing
    return ns


# The exact shape of #1129: reviewer A's critique ends with a null "Follow-ups"
# answer as its LAST line, so the panel join puts reviewer B's "[Name] " prefix
# on the same line; reviewer B and C then add their own prose.
_CRIT_A = ("The change is correct and complete.\n"
           "Follow-ups: ** None. This is the complete fix for the tracked gap.")
_CRIT_B = ("The diff is a single-line docs change in docs/ab.md that adds "
           "backmerge/* to the list of ignored paths.")
_CRIT_C = "No concerns; the fix matches the tracked gap."
_JOINED_1129 = " | ".join([
    "[Reviewer (lm_pool/review)] " + _CRIT_A,
    "[Reviewer (lm_pool/review_deep)] " + _CRIT_B,
    "[Reviewer (lm_pool/scout)] " + _CRIT_C,
])


# ── the #1129 regression ────────────────────────────────────────────────────

def test_issue_1129_joined_critique_files_nothing(fe):
    # Fallback path (no structured reviews): the joined string must split at the
    # reviewer boundary and the null answer must be dropped.
    assert fe["_collect_review_followups"](_JOINED_1129) == []


def test_issue_1129_structured_reviews_file_nothing(fe):
    reviews = [
        {"reviewer": "Reviewer (lm_pool/review)", "critique": _CRIT_A},
        {"reviewer": "Reviewer (lm_pool/review_deep)", "critique": _CRIT_B},
        {"reviewer": "Reviewer (lm_pool/scout)", "critique": _CRIT_C},
    ]
    assert fe["_collect_review_followups"](_JOINED_1129, reviews) == []


def test_plain_parse_of_null_answer_drops_it(fe):
    # Even parsed on its own, "Follow-ups: **None. ...**" is a null answer.
    assert fe["_parse_review_followups"](_CRIT_A) == []


# ── null-answer recognition ─────────────────────────────────────────────────

@pytest.mark.parametrize("value", [
    "None", "none.", "None.", "**None.**", "None!", "N/A", "n/a", "NA", "na",
    "nil", "nothing", "zero", "no follow-ups", "no-follow-ups", "--", "—",
])
def test_null_values_are_null(fe, value):
    assert fe["_is_null_followup"](value) is True


@pytest.mark.parametrize("critique", [
    "Follow-ups: None",
    "Follow-ups: none.",
    "Follow-ups: N/A",
    "Follow-ups: no follow-ups",
    "Follow-ups: —",
    "**Follow-ups**\n**None.**",
    "Follow-ups (non-blocking): None.",
])
def test_null_headers_file_nothing(fe, critique):
    assert fe["_parse_review_followups"](critique) == []


@pytest.mark.parametrize("item", [
    "None of the tests cover the empty-diff case",
    "Nothing here yet",
    "Zero-diff branches need a look",
])
def test_null_word_followed_by_words_is_a_real_item(fe, item):
    # The null word only means "none" when punctuation or the end follows it;
    # "None of the tests cover X" is a REAL item and still files (#1129
    # docstring contract -- losing a follow-up is worse than a rare duplicate).
    assert fe["_parse_review_followups"]("Follow-ups: " + item) == [item]


def test_is_null_followup_tolerates_none_and_empty(fe):
    assert fe["_is_null_followup"](None) is False
    assert fe["_is_null_followup"]("") is False


# ── the #1157 regression: content-free artifacts are not follow-ups ────────
# A reviewer response truncated mid-markdown can end right after a bold open
# ("Follow-ups:" plus a dangling "* **"); the parser used to file the artifact
# as a real corner case and the engine filed issue #1157
# ("Review follow-up (#882): **") whose entire quoted item is "**". An item
# with no letter or digit describes nothing and must never file.

@pytest.mark.parametrize("value", ["**", "***", "__", "()", ":", "•", "??", "-"])
def test_content_free_values_are_content_free(fe, value):
    assert fe["_is_content_free_followup"](value) is True


@pytest.mark.parametrize("value", [
    "None", "watch the rate limit", "C++", "the 42nd path", "é",
])
def test_real_values_are_not_content_free(fe, value):
    assert fe["_is_content_free_followup"](value) is False


@pytest.mark.parametrize("critique", [
    # Truncated right after a bold bullet opens: the exact #1157 artifact.
    "The fix is correct.\nFollow-ups:\n* **",
    "The fix is correct.\nFollow-ups:\n- **",
    # Truncated right after the header's colon.
    "Approve.\nFollow-ups: **",
    "Approve.\n**Follow-ups:** **",
])
def test_issue_1157_truncated_artifact_files_nothing(fe, critique):
    assert fe["_parse_review_followups"](critique) == []


def test_bold_real_item_still_files(fe):
    # The artifact drop is content-scoped, not bold-scoped: a real item that
    # merely starts with bold markers still files.
    critique = ("Follow-ups:\n"
                "- **Edge case**: the parser may misfire on unescaped quotes")
    assert fe["_parse_review_followups"](critique) == [
        "**Edge case**: the parser may misfire on unescaped quotes"]


# ── real items still parse ──────────────────────────────────────────────────

def test_bulleted_items_after_header(fe):
    critique = ("Looks good overall.\n"
                "Follow-ups:\n"
                "- Consider adding a test for the empty-diff case\n"
                "- Document the backmerge path in docs/ab.md\n")
    assert fe["_parse_review_followups"](critique) == [
        "Consider adding a test for the empty-diff case",
        "Document the backmerge path in docs/ab.md",
    ]


def test_inline_item_after_header(fe):
    critique = "Approve.\nFollow-ups: watch the rate limit on large repos"
    assert fe["_parse_review_followups"](critique) == ["watch the rate limit on large repos"]


def test_numbered_items(fe):
    critique = "Follow-ups:\n1. first\n2) second\n* bullet third"
    assert fe["_parse_review_followups"](critique) == [
        "first", "second", "bullet third"]


def test_section_ends_at_first_non_item_line(fe):
    critique = ("Follow-ups:\n- real item\n\nSome unrelated prose here.\n"
                "- not a follow-up, it is after the section ended")
    assert fe["_parse_review_followups"](critique) == ["real item"]


def test_prose_mentioning_followup_without_header_shape_is_not_a_section(fe):
    critique = ("The follow-up issue should be filed separately by the owner; "
                "nothing in this diff needs it.")
    assert fe["_parse_review_followups"](critique) == []


def test_dedupe_and_cap(fe):
    dup = "duplicate item"
    items = [dup] + ["item %d" % i for i in range(12)]
    critique = "Follow-ups:\n" + "\n".join("- " + i for i in items)
    out = fe["_parse_review_followups"](critique)
    assert out.count(dup) == 1
    assert len(out) == fe["_FOLLOWUP_FILE_MAX"]


# ── per-reviewer separation (no bleed) ──────────────────────────────────────

def test_structured_reviews_keep_items_per_reviewer(fe):
    reviews = [
        {"reviewer": "r1", "critique": "Fine.\nFollow-ups:\n- file the cache-token item"},
        {"reviewer": "r2", "critique": "Also fine.\nFollow-ups: None"},
        {"reviewer": "r3", "critique": "Fine.\nFollow-ups:\n- note the docs drift"},
    ]
    assert fe["_collect_review_followups"]("", reviews) == [
        "file the cache-token item", "note the docs drift"]


def test_fallback_split_prevents_bleed_into_next_reviewer(fe):
    # The #1129 shape with a REAL item in reviewer A: the old inline capture
    # swallowed everything up to the line end -- B's prefix and prose included.
    crit_a = "Fine.\nFollow-ups: file the cache item"
    joined = "[Reviewer A] %s | [Reviewer B] %s" % (crit_a, _CRIT_B)
    assert fe["_collect_review_followups"](joined) == ["file the cache item"]


def test_structured_reviews_preferred_over_joined_string(fe):
    reviews = [{"reviewer": "r1", "critique": "Fine.\nFollow-ups: the real item"}]
    # A stale/garbage joined string must not contribute when reviews are present.
    assert fe["_collect_review_followups"](_JOINED_1129, reviews) == ["the real item"]


def test_collect_returns_empty_for_empty_inputs(fe):
    assert fe["_collect_review_followups"]("") == []
    assert fe["_collect_review_followups"](None) == []
    assert fe["_collect_review_followups"]("", []) == []
    assert fe["_collect_review_followups"]("", [None, {}]) == []