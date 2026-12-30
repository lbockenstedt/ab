"""Review 'Follow-ups' parsing never files a marker-only junk issue (#1097, #1130).

A reviewer that Approves may list non-blocking corner cases under 'Follow-ups';
each is filed as its own tracked issue. But the parser also picked up stray
markdown-marker lines ("**", "-", "...") that carry no corner-case text, and
_file_review_followups filed each one — producing junk issues such as
"Review follow-up (#1057): **", "Review follow-up (#883): **" (#1174) and
"Review follow-up (#1066): **" (#1130, filed alongside the substantive
#1131/#1132/#1133 from the same review). An item must carry at least one
letter/digit to be filed; a formatting artifact is not a follow-up.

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