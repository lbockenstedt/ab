"""Review 'Follow-ups' parsing never files a marker-only junk issue (GitHub #1097, #1145, #1168, #1174).

A reviewer that Approves may list non-blocking corner cases under 'Follow-ups';
each is filed as its own tracked issue. But the parser also picked up stray
markdown-marker lines ("**", "-", "...") that carry no corner-case text, and
_file_review_followups filed each one — producing junk issues such as
"Review follow-up (#1057): **" (#1097, #1145 for the #882 review batch, and
#1168 filed by the pre-filter parser before the drop landed). An item must
carry at least one letter/digit to be filed; a formatting artifact is not a
follow-up.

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


def test_1168_stray_marker_among_real_items_never_filed(monkeypatch):
    """The #1168 regression: a stray '**' line mixed among real findings
    files only the real ones.

    #1168 ("Review follow-up (#1057): **") was filed by the pre-filter
    parser from a review of the #1057 fix whose Follow-ups section carried
    both substantive mkdtemp findings and a bare '**' line; the artifact
    became its own junk issue.  The meaningful-item filter must drop the
    artifact and file the real findings untouched."""
    critique = ("**Follow-ups**\n"
                "- The monkey-patch of `tempfile.mkdtemp` is process-global.\n"
                "- **\n"
                "- The `atexit` handler is redundant with `pytest_sessionfinish`.\n")
    repo = _run_filer(monkeypatch, critique)
    titles = [c["title"] for c in repo.created]
    assert titles == [
        "Review follow-up (#1057): The monkey-patch of `tempfile.mkdtemp` "
        "is process-global.",
        "Review follow-up (#1057): The `atexit` handler is redundant with "
        "`pytest_sessionfinish`.",
    ]
    assert not any("**" == t.split(": ", 1)[1] for t in titles)


def test_1145_review_batch_marker_among_substantive_items_never_filed(monkeypatch):
    """The #1145 regression: the #882 review batch's stray '**' is dropped.

    #1145 ("Review follow-up (#882): **") was filed alongside #1146/#1147/
    #1148 from one review of the #882 fix: the reviewer's Follow-ups section
    carried real findings (unknown-kind behavior change, uncapped rank
    growth) plus a bare '**' formatting artifact, which the pre-filter parser
    promoted to its own junk issue with no recoverable content.  The
    meaningful-item filter must drop the artifact and file the real findings
    untouched, so a batch like this can never again yield a contentless
    issue."""
    critique = ("Follow-ups\n"
                "- **Behavioral change for unknown kinds:** previously "
                "`record()` returned `False` for any kind outside the rank "
                "vocabulary; now unknown kinds are recorded and scored.\n"
                "- **\n"
                "- **No cap on `_kind_ranks` growth:** many distinct unknown "
                "kinds would grow the dict unboundedly.\n")
    repo = _run_filer(monkeypatch, critique)
    titles = [c["title"] for c in repo.created]
    assert len(titles) == 2
    assert all(not t.endswith("**") for t in titles)
    assert any("Behavioral change" in t for t in titles)
    assert any("No cap" in t for t in titles)
    bodies = [c["body"] for c in repo.created]
    assert all(b.count("> ") == 1 and len(b) > 100 for b in bodies)
