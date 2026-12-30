"""Deferred + deduplicated filing of review follow-ups.

Two filing optimizations for the review panel's non-blocking 'Follow-ups':

1. DEFER until merge: an approved review no longer files its follow-ups at
   review time — when the fix may still be rejected, never pushed, or published
   as a PR that closes unmerged. ``_defer_review_followups`` stores the items
   on the issue's record; they are filed only once the parent fix lands: a
   direct commit flushes immediately (there is no PR to wait for), a PR's
   follow-ups are filed by the merge sweep (``workers.close_merged_ai_fixes``)
   once the PR merges, and dropped when the PR closes unmerged.

2. DEDUPE before filing: ``_file_followup_items`` skips an item whose title
   matches an OPEN issue, one CLOSED within the dedup window (a person who
   just closed it does not want it refiled), or the same concern on another
   parent — and never refiles what the record already lists.

Run: pytest tests/test_review_followup_filing.py -q
"""
import main  # noqa: F401  (import order: main before fix_engine)
import fix_engine
import github_ops
import workers
from unittest import mock

CRITIQUE = ("Follow-ups\n"
            "- The retry path could double-fire on a transient failure.")
ITEM = "The retry path could double-fire on a transient failure."
IID = "o/lm:1057"
TITLE = "Review follow-up (#1057): %s" % ITEM


# ---------------------------------------------------------------------------
# Fakes.
# ---------------------------------------------------------------------------
class _FakeRepo:
    """Records every issue AB tries to create; serves one fake issue."""
    full_name = "o/lm"

    def __init__(self):
        self.created = []

    def create_issue(self, **kw):
        self.created.append(kw)
        return type("I", (), {"number": 1})()

    def get_issue(self, number):
        return type("I", (), {"number": number})()


class _FakeGH:
    """Stand-in for the GitHub client: records search queries and answers the
    open-title, recently-closed and cross-parent-concern searches
    independently so each dedup dimension can be exercised alone."""

    def __init__(self, repo, open_hits=0, closed_hits=0, concern_hits=0,
                 raise_on_search=False):
        self._repo = repo
        self.open_hits = open_hits
        self.closed_hits = closed_hits
        self.concern_hits = concern_hits
        self.raise_on_search = raise_on_search
        self.queries = []

    def get_repo(self, name):
        return self._repo

    def search_issues(self, q, **kw):
        if self.raise_on_search:
            raise RuntimeError("api down")
        self.queries.append(q)
        if '"Review follow-up" "' in q:   # cross-parent concern phrase search
            n = self.concern_hits
        elif "is:closed" in q:            # recently-closed dedup window
            n = self.closed_hits
        else:                             # exact-title open search
            n = self.open_hits
        return type("R", (), {"total_count": n})()


def _store(monkeypatch, record):
    """Patch the record layer (and the label helper) onto one in-memory
    record; return the store dict the mutators write to."""
    store = {IID: dict(record)}
    monkeypatch.setattr(fix_engine, "load_processed",
                        lambda: {k: dict(v) for k, v in store.items()})
    monkeypatch.setattr(fix_engine, "update_processed", lambda fn: fn(store))
    monkeypatch.setattr(github_ops, "_ensure_label", lambda *a, **k: None)
    return store


# ---------------------------------------------------------------------------
# Deferral — an approved review files nothing at review time.
# ---------------------------------------------------------------------------
def test_defer_stores_pending_without_filing(monkeypatch):
    """The deferred items land on the record; no issue is created and the
    record's filed list stays empty until the parent fix merges."""
    store = _store(monkeypatch, {"status": "in_progress"})
    items = fix_engine._defer_review_followups(IID, CRITIQUE)
    assert items == [ITEM]
    assert store[IID]["review_followups_pending"] == [ITEM]
    assert not store[IID].get("review_followups")


def test_defer_dedupes_repeated_reviews(monkeypatch):
    """A retry re-reviewing the same corner case does not stack duplicates."""
    store = _store(monkeypatch, {"status": "in_progress"})
    fix_engine._defer_review_followups(IID, CRITIQUE)
    fix_engine._defer_review_followups(IID, CRITIQUE)
    assert store[IID]["review_followups_pending"] == [ITEM]


def test_defer_without_followups_stores_nothing(monkeypatch):
    """An approval with no 'Follow-ups' section defers nothing."""
    store = _store(monkeypatch, {"status": "in_progress"})
    assert fix_engine._defer_review_followups(IID, "Approved. Looks correct.") == []
    assert "review_followups_pending" not in store[IID]


# ---------------------------------------------------------------------------
# Flush — the deferred items are filed once (and only once) the fix lands.
# ---------------------------------------------------------------------------
def test_flush_files_pending_items_and_clears(monkeypatch):
    """The merged-fix flush files every pending item, then clears the list."""
    store = _store(monkeypatch, {"status": "pr_opened",
                                 "review_followups_pending": [ITEM]})
    repo = _FakeRepo()
    gh = _FakeGH(repo)
    assert fix_engine._flush_pending_review_followups(gh, IID) == [TITLE]
    assert [c["title"] for c in repo.created] == [TITLE]
    assert store[IID]["review_followups_pending"] == []


def test_flush_no_pending_does_nothing(monkeypatch):
    """No deferred items: the flush is a silent no-op (no searches, no issues)."""
    store = _store(monkeypatch, {"status": "pr_opened"})
    gh = _FakeGH(_FakeRepo())
    assert fix_engine._flush_pending_review_followups(gh, IID) == []
    assert gh.queries == []


def test_flush_leaves_pending_intact_when_github_fails(monkeypatch):
    """A refused create keeps the pending list for the next attempt."""
    store = _store(monkeypatch, {"review_followups_pending": [ITEM]})

    class _BadRepo(_FakeRepo):
        def create_issue(self, **kw):
            raise RuntimeError("403")

    gh = _FakeGH(_BadRepo())
    assert fix_engine._flush_pending_review_followups(gh, IID) == []
    assert store[IID]["review_followups_pending"] == [ITEM]


# ---------------------------------------------------------------------------
# Dedup — an item already tracked is never filed twice.
# ---------------------------------------------------------------------------
def test_flush_skips_duplicate_open_issue(monkeypatch):
    """An OPEN issue with the same title: the item is not filed again."""
    store = _store(monkeypatch, {"review_followups_pending": [ITEM]})
    repo = _FakeRepo()
    gh = _FakeGH(repo, open_hits=1)
    assert fix_engine._flush_pending_review_followups(gh, IID) == []
    assert repo.created == []
    # Deduped counts as handled: the pending list is cleared either way.
    assert store[IID]["review_followups_pending"] == []


def test_flush_skips_recently_closed_duplicate(monkeypatch):
    """A person closed the same follow-up within the dedup window: do not
    refile it, and the closed search must carry the cutoff qualifier."""
    store = _store(monkeypatch, {"review_followups_pending": [ITEM]})
    repo = _FakeRepo()
    gh = _FakeGH(repo, closed_hits=1)
    assert fix_engine._flush_pending_review_followups(gh, IID) == []
    assert repo.created == []
    assert any("is:closed" in q and "closed:>=" in q for q in gh.queries)


def test_flush_skips_same_concern_on_another_parent(monkeypatch):
    """The same corner case filed under a different parent issue: the phrase
    search over 'Review follow-up' titles catches it."""
    store = _store(monkeypatch, {"review_followups_pending": [ITEM]})
    repo = _FakeRepo()
    gh = _FakeGH(repo, concern_hits=1)
    assert fix_engine._flush_pending_review_followups(gh, IID) == []
    assert repo.created == []
    assert any('"Review follow-up" "' in q for q in gh.queries)


def test_flush_files_when_all_searches_fail(monkeypatch):
    """A failed search is unknown, not a duplicate: file anyway (losing a
    follow-up is worse than a rare duplicate)."""
    store = _store(monkeypatch, {"review_followups_pending": [ITEM]})
    repo = _FakeRepo()
    gh = _FakeGH(repo, raise_on_search=True)
    assert fix_engine._flush_pending_review_followups(gh, IID) == [TITLE]
    assert [c["title"] for c in repo.created] == [TITLE]


def test_record_listed_title_is_never_refiled(monkeypatch):
    """The record-level dedup: a title the record already lists is skipped
    without even searching GitHub."""
    store = _store(monkeypatch, {"review_followups_pending": [ITEM],
                                 "review_followups": [TITLE]})
    repo = _FakeRepo()
    gh = _FakeGH(repo)
    assert fix_engine._flush_pending_review_followups(gh, IID) == []
    assert repo.created == []
    assert gh.queries == []


# ---------------------------------------------------------------------------
# Merge sweep — deferred filing happens exactly when the parent PR merges.
# ---------------------------------------------------------------------------
PR_URL = "https://github.com/o/lm/pull/974"


def _sweep(monkeypatch, record, merged, pr_state, issue_state="open"):
    """Run the real close_merged_ai_fixes on one record with the record layer
    and GitHub faked; return (result, store, repo)."""
    store = {IID: dict(record)}
    pr = mock.MagicMock(merged=merged, state=pr_state, html_url=PR_URL)
    pr.base.ref = "dev"
    repo = mock.MagicMock(default_branch="main")
    repo.get_pull.return_value = pr
    repo.get_issue.return_value = mock.MagicMock(state=issue_state, number=1057)
    repo.created = []
    repo.create_issue.side_effect = lambda **kw: repo.created.append(kw)
    gh = mock.MagicMock()
    gh.get_repo.return_value = repo
    gh.search_issues.return_value = mock.MagicMock(total_count=0)
    config = {"close_ai_fix_on_dev_merge": True, "post_deploy_branch": "main"}
    load = lambda: {k: dict(v) for k, v in store.items()}  # noqa: E731
    monkeypatch.setattr(workers, "load_processed", load)
    monkeypatch.setattr(workers, "update_processed", lambda fn: fn(store))
    monkeypatch.setattr(fix_engine, "load_processed", load)
    monkeypatch.setattr(fix_engine, "update_processed", lambda fn: fn(store))
    monkeypatch.setattr(fix_engine, "_notify_bug_fixed", lambda issue: None)
    monkeypatch.setattr(github_ops, "_ensure_label", lambda *a, **k: None)
    with mock.patch.object(workers.main, "_apply_closed_label",
                           lambda *a, **k: None, create=True):
        result = workers.close_merged_ai_fixes(gh, config, shared=None)
    return result, store, repo


def test_sweep_files_deferred_followups_when_pr_merges(monkeypatch):
    """The parent PR merged to dev: the sweep closes the issue AND files the
    follow-ups deferred while it awaited merge."""
    result, store, repo = _sweep(
        monkeypatch,
        {"status": "pr_opened", "pr_url": PR_URL,
         "review_followups_pending": [ITEM]},
        merged=True, pr_state="closed")
    assert result == [IID]
    assert [c["title"] for c in repo.created] == [TITLE]
    assert store[IID]["review_followups_pending"] == []


def test_sweep_leaves_pending_alone_while_pr_under_review(monkeypatch):
    """The PR is still open: nothing is filed and the deferred items wait."""
    result, store, repo = _sweep(
        monkeypatch,
        {"status": "pr_opened", "pr_url": PR_URL,
         "review_followups_pending": [ITEM]},
        merged=False, pr_state="open")
    assert result == []
    assert repo.created == []
    assert store[IID]["review_followups_pending"] == [ITEM]


def test_sweep_drops_deferred_followups_when_pr_closes_unmerged(monkeypatch):
    """The PR closed without merging: the record goes back to the retry lane
    and its deferred follow-ups are skipped (never filed)."""
    result, store, repo = _sweep(
        monkeypatch,
        {"status": "pr_opened", "pr_url": PR_URL,
         "timestamp": "2026-12-20T10:00:00",
         "review_followups_pending": [ITEM]},
        merged=False, pr_state="closed")
    assert result == []
    assert repo.created == []
    assert store[IID]["failure_kind"] == "pr_closed_unmerged"
    assert store[IID]["review_followups_pending"] == []


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])