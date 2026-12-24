"""A PR record holding spent remediation budget survives the bounded pr_reviews trim."""
# ruff: noqa: I001 -- main initializes shared state before sibling imports.
import main  # noqa: F401
import app_state
import pytest


@pytest.fixture(autouse=True)
def isolated_store(monkeypatch):
    """Cap the store at one record and keep saves in memory."""
    monkeypatch.setattr(app_state, "_PR_REVIEWS_MAX", 1)
    monkeypatch.setattr(app_state, "save_pr_reviews", lambda *args, **kwargs: None)


PROTECTED_FIELDS = [
    ("remediation_attempts", 1),
    ("local_remediation_attempts", 1),
    ("premium_attempts", 1),
    ("remediation_reworks", 1),
    ("remediation_barren", 1),
    ("remediation_fail_streak", 1),
    ("remediation_stalls", 1),
    ("desc_fixes", {"old": 1}),
    ("excluded_models", ["model-a"]),
    ("auto_remediate_status", "exhausted_human_review"),
    ("local_hold", {"id": "held"}),
    ("local_in_flight", {"id": "running"}),
    ("auto_remediate_blocked", True),
]


@pytest.mark.parametrize(("field", "value"), PROTECTED_FIELDS)
def test_protected_terminal_record_survives_trim(monkeypatch, caplog, field, value):
    """Keep terminal records carrying a budget, latch, hold or in-flight marker."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {
        "o/r#1": {"head": "old", "denied": True, field: value},
        "o/r#2": {"head": "other", "merged": True},
    })
    # Recording a third PR trims only the terminal record; the spent one and the new open one stay.
    app_state.record_pr_review("o/r", 3, "new review", "url", [], "new", strict=True)
    reviews = app_state.state["pr_reviews"]
    assert set(reviews) == {"o/r#1", "o/r#3"}
    assert "protected records retained" in caplog.text and "none evicted" not in caplog.text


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


def test_normal_scored_review_keeps_best_but_is_evictable(monkeypatch):
    """A first ordinary Approve sets remediation_best with zero spend; once merged it can be evicted."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {})
    approve = {"confidence": 0.95, "verdict": "Approve", "critique": "ok"}
    app_state.record_pr_review("o/r", 1, "normal", "url", [], "A", review=approve, strict=True)
    rec = app_state.state["pr_reviews"]["o/r#1"]
    assert rec["remediation_best"]
    assert rec["remediation_attempts"] == 0
    rec["merged"] = True
    app_state.record_pr_review("o/r", 2, "next", "url", [], "B", strict=True)
    assert set(app_state.state["pr_reviews"]) == {"o/r#2"}


def test_spent_scored_record_keeps_best_and_survives_trim(monkeypatch):
    """A merged record with spend keeps both its best score and the whole record."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {})
    approve = {"confidence": 0.95, "verdict": "Approve", "critique": "ok"}
    app_state.record_pr_review("o/r", 1, "spent", "url", [], "A", review=approve, strict=True)
    rec = app_state.state["pr_reviews"]["o/r#1"]
    rec["remediation_attempts"] = 1
    rec["merged"] = True
    best = rec["remediation_best"]
    app_state.record_pr_review("o/r", 2, "next", "url", [], "B", strict=True)
    reviews = app_state.state["pr_reviews"]
    assert set(reviews) == {"o/r#1", "o/r#2"}
    assert reviews["o/r#1"]["remediation_best"] == best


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
