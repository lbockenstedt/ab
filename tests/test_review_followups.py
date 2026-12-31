"""Review 'Follow-ups' parsing never files a formatting-artifact junk issue.

A reviewer that Approves may list non-blocking corner cases under 'Follow-ups';
each is filed as its own tracked issue. But the parser also picked up stray
markdown-marker lines ("**", "-", "...") that carry no corner-case text, and
_file_review_followups filed each one — producing junk issues such as
"Review follow-up (#1057): **", "Review follow-up (#883): **" (#1174) and
"Review follow-up (#1066): **" (#1130, filed alongside the substantive
#1131/#1132/#1133 from the same review). An item must carry at least one
letter/digit to be filed; a formatting artifact is not a follow-up.

The artifact class grew a second shape: a 'Follow-ups' section header echoed
as the item ("Review follow-up (#1256): **Follow-ups:**"), and a third: the
review's own category header echoed as the item ("Review follow-up (#1256):
**Code quality issues (non-blocking):**"). Both carry letters, so the
marker-only filter kept them and the junk detector missed them too.
``_is_meaningful_followup`` now drops all three shapes in the parser AND
recognises all three in the already-filed junk detector, so the engine
closes them instead of churning.

Run: pytest tests/test_review_followups.py -q
"""
import main  # noqa: F401  (import order: main before fix_engine)
import fix_engine
import github_ops


# ---------------------------------------------------------------------------
# _parse_review_followups — the pure parser.
# ---------------------------------------------------------------------------
def test_marker_only_item_is_dropped():
    """A '**' bullet alongside a real item is dropped; the real item survives."""
    critique = ("**Follow-ups**\n"
                "- **\n"
                "- The retry path could double-fire on a transient failure.")
    assert fix_engine._parse_review_followups(critique) == [
        "The retry path could double-fire on a transient failure."]


def test_inline_marker_only_item_is_dropped():
    """'Follow-ups: **' captures '**' inline; it is not a follow-up."""
    assert fix_engine._parse_review_followups("Follow-ups: **") == []


def test_all_marker_only_files_nothing():
    """A critique whose every follow-up is a marker yields no items at all."""
    critique = "**Follow-ups**\n- **\n- *\n- ..."
    assert fix_engine._parse_review_followups(critique) == []


def test_substantive_items_are_kept():
    """Real items — including bold-labelled ones — are never over-filtered."""
    critique = ("Follow-ups\n"
                "- **Low risk**: double-fire on a transient failure.\n"
                "- Use pytest's tmpdir fixture instead of mkdtemp().")
    assert fix_engine._parse_review_followups(critique) == [
        "**Low risk**: double-fire on a transient failure.",
        "Use pytest's tmpdir fixture instead of mkdtemp()."]


def test_no_followups_section_returns_empty():
    """A critique with no 'Follow-ups' section yields nothing."""
    assert fix_engine._parse_review_followups("Approved. The fix looks correct.") == []


def test_issue_1130_shape_is_dropped():
    """The #1130 regression: the #1066 review's Follow-ups section led with a
    bare '**' bullet, which the pre-filter parser filed as
    "Review follow-up (#1066): **". The meaningful-item filter must drop that
    artifact while keeping the substantive items filed alongside it
    (#1131/#1132/#1133)."""
    critique = ("**Follow-ups**\n"
                "- **\n"
                "- `tests/conftest.py` is missing a trailing newline.\n"
                "- The restore only covers `tempfile.mkdtemp`.\n"
                "- The `_orig_mkdtemp` capture assumes no prior patch exists.")
    assert fix_engine._parse_review_followups(critique) == [
        "`tests/conftest.py` is missing a trailing newline.",
        "The restore only covers `tempfile.mkdtemp`.",
        "The `_orig_mkdtemp` capture assumes no prior patch exists."]


def test_header_echo_item_is_dropped():
    """The #1256 regression: the review's Follow-ups list led with the section
    header echoed as an item ("1. **Follow-ups:**"), which the pre-fix parser
    filed as "Review follow-up (#1256): **Follow-ups:**" — the word
    'Follow-ups' carries letters, so the marker-only filter kept it. The
    meaningful-item filter must drop the header echo while keeping the
    substantive items filed alongside it."""
    critique = ("Follow-ups\n"
                "1. **Follow-ups:**\n"
                "- The retry path could double-fire on a transient failure.")
    assert fix_engine._parse_review_followups(critique) == [
        "The retry path could double-fire on a transient failure."]


def test_header_with_content_is_not_an_echo():
    """A line that merely starts with the header but carries real content is
    NOT over-filtered: 'Follow-ups: X' captures X, and a numbered item whose
    text is 'Follow-ups: X' stays meaningful — the echo drop needs nothing
    behind the header."""
    assert fix_engine._parse_review_followups("Follow-ups: use tmp_path") == [
        "use tmp_path"]
    critique = "Follow-ups\n1. Follow-ups: serialize the ranks dict.\n"
    assert fix_engine._parse_review_followups(critique) == [
        "Follow-ups: serialize the ranks dict."]


def test_category_header_echo_item_is_dropped():
    """The #1256 regression (second shape): the review's Follow-ups list led
    with the review's own category header echoed as an item ("1. **Code
    quality issues (non-blocking):**"). It carries letters and is not a
    'Follow-ups' header, so the pre-fix filter kept it and filed it as the
    corner case. The meaningful-item filter must drop the category-header
    echo while keeping the substantive items filed alongside it."""
    critique = ("Follow-ups\n"
                "1. **Code quality issues (non-blocking):**\n"
                "- The retry path could double-fire on a transient failure.")
    assert fix_engine._parse_review_followups(critique) == [
        "The retry path could double-fire on a transient failure."]


def test_category_header_with_content_is_not_an_echo():
    """A category label WITH content behind the colon is a real item, not an
    echo: '**Code quality**: use tmp_path' stays meaningful — the category
    drop needs the line to END at the colon."""
    critique = ("Follow-ups\n"
                "- **Code quality**: use tmp_path instead of mkdtemp().\n")
    assert fix_engine._parse_review_followups(critique) == [
        "**Code quality**: use tmp_path instead of mkdtemp()."]


# ---------------------------------------------------------------------------
# _file_review_followups — the filer must not create a junk issue.
# ---------------------------------------------------------------------------
class _FakeRepo:
    """Records every issue AB tries to create."""
    full_name = "o/lm"

    def __init__(self):
        self.created = []

    def create_issue(self, **kw):
        self.created.append(kw)
        return type("I", (), {"number": 1})()


class _FakeIssue:
    number = 1057


def _run_filer(monkeypatch, critique):
    """Run _file_review_followups with the GitHub/record layer stubbed; return
    the fake repo so the caller can inspect what (if anything) was filed."""
    monkeypatch.setattr(fix_engine, "load_processed", lambda: {})
    monkeypatch.setattr(fix_engine, "_followup_title_exists", lambda *a, **k: False)
    monkeypatch.setattr(fix_engine, "_followup_duplicate_exists", lambda *a, **k: False)
    monkeypatch.setattr(github_ops, "_ensure_label", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "update_processed", lambda *a, **k: None)
    repo = _FakeRepo()
    fix_engine._file_review_followups(None, "o/lm", repo, _FakeIssue(), "o/lm:1057", critique)
    return repo


def test_filer_does_not_create_junk_issue(monkeypatch):
    """The #1097 regression: a '**' follow-up must not become an issue."""
    repo = _run_filer(monkeypatch, "**Follow-ups**\n- **\n- The retry path could double-fire.")
    titles = [c["title"] for c in repo.created]
    assert titles == ["Review follow-up (#1057): The retry path could double-fire."]
    assert not any(t.strip().endswith("**") for t in titles)


def test_filer_files_only_legit_items(monkeypatch):
    """With a junk marker mixed in, only the substantive item is filed."""
    repo = _run_filer(monkeypatch, "Follow-ups\n- **\n- Use pytest's tmpdir fixture.")
    assert [c["title"] for c in repo.created] == [
        "Review follow-up (#1057): Use pytest's tmpdir fixture."]


def test_filer_files_nothing_for_marker_only(monkeypatch):
    """A marker-only critique files no issue at all."""
    repo = _run_filer(monkeypatch, "**Follow-ups**\n- **")
    assert repo.created == []


def test_filer_does_not_create_header_echo_issue(monkeypatch):
    """The #1256 regression end-to-end: the review's items lead with a
    '**Follow-ups:**' header echo; the filer files the substantive follow-up
    and NOT the echo (which would become "Review follow-up (#1256):
    **Follow-ups:**")."""
    repo = _run_filer(monkeypatch, "Follow-ups\n"
                                   "1. **Follow-ups:**\n"
                                   "- Use pytest's tmpdir fixture instead of mkdtemp().")
    assert [c["title"] for c in repo.created] == [
        "Review follow-up (#1057): Use pytest's tmpdir fixture instead of mkdtemp()."]


def test_filer_does_not_create_category_header_issue(monkeypatch):
    """The #1256 regression (second shape) end-to-end: the review's items
    lead with the review's own category header echoed ('**Code quality
    issues (non-blocking):**'); the filer files the substantive follow-up
    and NOT the echo (which would become "Review follow-up (#1256):
    **Code quality issues (non-blocking):**")."""
    repo = _run_filer(monkeypatch, "Follow-ups\n"
                                   "1. **Code quality issues (non-blocking):**\n"
                                   "- Use pytest's tmpdir fixture instead of mkdtemp().")
    assert [c["title"] for c in repo.created] == [
        "Review follow-up (#1057): Use pytest's tmpdir fixture instead of mkdtemp()."]


# ---------------------------------------------------------------------------
# _is_junk_review_followup — already-filed junk must be recognisable so the
# engine closes it instead of churning on it forever (the #1174 lesson).
# ---------------------------------------------------------------------------
def _filed_followup_body(item):
    """The exact body _file_followup_items stamps on a filed follow-up."""
    return ("🤖 " + fix_engine._FOLLOWUP_BODY_MARK + "\n\n"
            "The reviewers approved the fix but flagged this corner case as "
            "non-blocking. It is tracked here so it is worked separately and "
            "never holds up a fix again.\n\n"
            "> %s\n" % item
            + "\nSource: https://github.com/o/lm/issues/1057")


class _FiledIssue:
    """A filed follow-up issue as the triage sweep sees it: body only."""

    def __init__(self, body):
        self.body = body


def test_filed_header_echo_followup_is_junk():
    """The #1256 regression: the filed issue "Review follow-up (#1256):
    **Follow-ups:**" carries the section header where the corner case should
    be — a formatting artifact with nothing to fix, so the junk detector must
    recognise it and the engine can close it."""
    issue = _FiledIssue(_filed_followup_body("**Follow-ups:**"))
    assert fix_engine._is_junk_review_followup(issue) is True


def test_filed_category_header_followup_is_junk():
    """The #1256 regression (second shape): the filed issue "Review follow-up
    (#1256): **Code quality issues (non-blocking):**" carries the review's
    category header where the corner case should be — a formatting artifact
    with nothing to fix, so the junk detector must recognise it and the
    engine can close it."""
    issue = _FiledIssue(
        _filed_followup_body("**Code quality issues (non-blocking):**"))
    assert fix_engine._is_junk_review_followup(issue) is True


def test_filed_marker_only_followup_is_junk():
    """The pre-existing #1084 class stays junk: a bare '**' corner case."""
    issue = _FiledIssue(_filed_followup_body("**"))
    assert fix_engine._is_junk_review_followup(issue) is True


def test_filed_substantive_followup_is_not_junk():
    """A real corner case is never over-filtered into junk."""
    issue = _FiledIssue(_filed_followup_body(
        "The ranks dict should be serialized alongside the events data."))
    assert fix_engine._is_junk_review_followup(issue) is False