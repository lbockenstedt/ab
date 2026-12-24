"""A PR record holding spent remediation budget survives the bounded pr_reviews trim."""
# ruff: noqa: I001 -- main initializes shared state before sibling imports.
import main  # noqa: F401
import app_state
import pr_state_owner
import pytest


@pytest.fixture(autouse=True)
def isolated_store(monkeypatch):
    """Cap the store at one record and keep saves in memory."""
    monkeypatch.setattr(app_state, "_PR_REVIEWS_MAX", 1)
    monkeypatch.setattr(pr_state_owner, "require_owner", lambda: None)
    monkeypatch.setattr(app_state, "save_pr_reviews", lambda *args, **kwargs: None)


SPENT_FIELDS = [
    ("remediation_attempts", 1),
    ("local_remediation_attempts", 1),
    ("premium_attempts", 1),
    ("remediation_reworks", 1),
    ("remediation_barren", 1),
    ("remediation_fail_streak", 1),
    ("remediation_stalls", 1),
    ("remediation_best", 0.5),
    ("desc_fixes", {"old": 1}),
    ("excluded_models", ["model-a"]),
    ("auto_remediate_status", "exhausted_human_review"),
]


@pytest.mark.parametrize(("field", "value"), SPENT_FIELDS)
def test_spent_record_survives_trim(monkeypatch, field, value):
    """Keep terminal records carrying each kind of budget or latch."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {
        "o/r#1": {"head": "old", "denied": True, field: value},
        "o/r#2": {"head": "other", "merged": True},
    })
    # Recording a third PR trims only the terminal record; the spent one and the new open one stay.
    app_state.record_pr_review("o/r", 3, "new review", "url", [], "new", strict=True)
    reviews = app_state.state["pr_reviews"]
    assert set(reviews) == {"o/r#1", "o/r#3"}


def test_new_open_record_stays_above_cap_beside_a_protected_record(monkeypatch):
    """A new open PR is not dropped just because protected records fill the cap."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {
        "o/r#1": {"head": "old", "remediation_attempts": 1},
    })
    app_state.record_pr_review("o/r", 2, "new review", "url", [], "new", strict=True)
    assert set(app_state.state["pr_reviews"]) == {"o/r#1", "o/r#2"}


def test_open_zero_spend_record_survives_later_trims(monkeypatch):
    """Keep open records even before they accrue spend."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {"o/r#1": {"head": "old"}})
    app_state.record_pr_review("o/r", 2, "review", "url", [], "h2", strict=True)
    app_state.record_pr_review("o/r", 3, "review", "url", [], "h3", strict=True)
    assert set(app_state.state["pr_reviews"]) == {"o/r#1", "o/r#2", "o/r#3"}


def test_only_terminal_unspent_records_are_evicted(monkeypatch):
    """Trim eligible terminal records without dropping open reviews."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {
        "o/r#1": {"head": "a", "merged": True},
        "o/r#2": {"head": "b", "closed": True},
        "o/r#3": {"head": "c", "denied": True},
        "o/r#4": {"head": "d", "auto_merged": True},
        "o/r#5": {"head": "e"},
    })
    app_state.record_pr_review("o/r", 6, "new review", "url", [], "f", strict=True)
    assert set(app_state.state["pr_reviews"]) == {"o/r#5", "o/r#6"}


def test_reopened_record_retains_its_counters(monkeypatch):
    """Reopening clears the deny flag but keeps the spent budget."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {"o/r#1": {
        "head": "old", "denied": True, "remediation_attempts": 3,
        "premium_attempts": 1, "excluded_models": ["model-a"],
    }})
    app_state.record_pr_review("o/r", 1, "reopened", "url", [], "old", strict=True)
    rec = app_state.state["pr_reviews"]["o/r#1"]
    assert rec["denied"] is False
    assert (rec["remediation_attempts"], rec["premium_attempts"]) == (3, 1)
    assert rec["excluded_models"] == ["model-a"]


def test_rescan_preserves_spent_budget(monkeypatch):
    """A rescan that moves the head rebuilds the record but keeps the spent budget."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {"o/r#1": {
        "head": "old", "remediation_attempts": 2, "premium_attempts": 1,
        "local_remediation_attempts": 1, "remediation_reworks": 1,
        "excluded_models": ["model-a"], "auto_remediate_status": "exhausted_human_review",
    }})
    app_state.record_pr_review("o/r", 1, "rescan", "url", [], "new", strict=True)
    rec = app_state.state["pr_reviews"]["o/r#1"]
    assert rec["head"] == "new"
    assert (rec["remediation_attempts"], rec["premium_attempts"],
            rec["local_remediation_attempts"], rec["remediation_reworks"]) == (2, 1, 1, 1)
    assert rec["excluded_models"] == ["model-a"]
    assert rec["auto_remediate_status"] == "exhausted_human_review"


def _approve_with_dissent():
    """An Approve panel whose second seat dissented and whose third seat was unrated."""
    return {"verdict": "Approve", "confidence": 0.99, "reviews": [
        {"verdict": "Approve", "confidence": 0.99},
        {"verdict": "Deny", "confidence": 0.3},
        {}]}


def test_cached_rescan_keeps_dissent_stats_so_remediation_still_sees_them(monkeypatch):
    """A cached scan rebuilds `review` with no reviewer list; the stored stats must survive."""
    import pr_remediate
    monkeypatch.setitem(app_state.state, "pr_reviews", {})
    app_state.record_pr_review("o/r", 1, "t", "url", [], "h1", review=_approve_with_dissent(),
                               review2=_approve_with_dissent(), review_identity="id1", strict=True)
    fresh = dict(app_state.state["pr_reviews"]["o/r#1"])
    assert fresh["panel_dissents"] == 1 and fresh["panel_unrated"] == 1
    # What pr_review._review_one rebuilds on an already_current scan: no reviewer list.
    cached = {"verdict": "Approve", "confidence": 0.99, "critique": "", "attested": False}
    app_state.record_pr_review("o/r", 1, "t", "url", [], "h1", review=cached, review2=dict(cached),
                               review_identity="id1", strict=True, reuse_dissent_stats=True)
    rec = app_state.state["pr_reviews"]["o/r#1"]
    for key in ("panel_dissents", "panel_rated", "panel_unrated", "panel_min_reviewer_confidence",
                "panel2_dissents", "panel2_rated", "panel2_unrated", "panel2_min_reviewer_confidence"):
        assert rec[key] == fresh[key], key
    should, reason, _deficit = pr_remediate.should_remediate(rec, {})
    assert should, reason


def test_changed_review_never_inherits_old_dissent_stats(monkeypatch):
    """A new head, a changed identity or a non-cached call computes its own stats."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {})
    app_state.record_pr_review("o/r", 1, "t", "url", [], "h1", review=_approve_with_dissent(),
                               review_identity="id1", strict=True)
    clean = {"verdict": "Approve", "confidence": 0.99,
             "reviews": [{"verdict": "Approve", "confidence": 0.99}]}
    for head, ident, reuse in (("h2", "id1", True), ("h1", "id2", True), ("h1", "id1", False)):
        app_state.record_pr_review("o/r", 1, "t", "url", [], head, review=clean,
                                   review_identity=ident, strict=True, reuse_dissent_stats=reuse)
        rec = app_state.state["pr_reviews"]["o/r#1"]
        assert (rec["panel_dissents"], rec["panel_unrated"], rec["panel_rated"]) == (0, 0, 1)
        # Restore the dissenting record for the next variant.
        app_state.record_pr_review("o/r", 1, "t", "url", [], head, review=_approve_with_dissent(),
                                   review_identity=ident, strict=True)
