"""GitHub state admission for process_single_issue: closed, unverifiable and open paths.

These run the real pipeline against the real processed store. Only GitHub reads, the
claim spy and the analysis step are fakes, so no network or external service is used.
"""
import copy
from pathlib import Path
from types import SimpleNamespace as N

import pytest

import main  # noqa: F401 -- preserve production import order
import app_state as app
import config_store as storage
import fix_engine
import local_requests


@pytest.fixture
def history(tmp_path, monkeypatch):
    """Use the production store under tmp_path, with a clean in-flight claim set."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "persistent").mkdir()
    monkeypatch.setattr(storage, "STATE_FILE", str(tmp_path / "persistent" / "processed_issues.json"))
    monkeypatch.setattr(storage, "FEATURE_JOURNAL_FILE", str(tmp_path / "persistent" / "feature_publications.json"))
    monkeypatch.setattr(local_requests, "PATH", str(tmp_path / "persistent" / "local_requests.json"))
    monkeypatch.setattr(app, "state", {})
    storage.save_processed({})
    app.recompute_issue_counters()
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"GITHUB_TOKEN": "test"})
    yield Path(storage.STATE_FILE)
    fix_engine._inflight_issues.clear()


def seed(data):
    """Write records through the real transaction so the store starts committed."""
    def replace(current):
        current.clear()
        current.update(copy.deepcopy(data))
    app.update_processed(replace)


def fake_github(monkeypatch, states=("open",), error=None):
    """Serve GitHub issue reads: one state per read (the last sticks), or raise `error`.

    Returns the list of states actually read, so tests can count the checks.
    """
    reads = []

    def get_issue(number):
        """Return the issue for this read, or raise the configured lookup failure."""
        if error is not None:
            raise error
        value = states[min(len(reads), len(states) - 1)]
        reads.append(value)
        return N(state=value, title="bug", body="bug", create_comment=lambda text: None,
                 add_to_labels=lambda name: None, clone_url="https://example.invalid/repo")

    repo = N(get_issue=get_issue)
    monkeypatch.setattr(fix_engine, "Github", lambda token: N(get_repo=lambda name: repo))
    return reads


def spy_claims(monkeypatch):
    """Record every claim attempt and the key taken, delegating to the real claim."""
    real = fix_engine._claim_issue
    calls = []

    def claim(issue_id):
        """Record the attempt, then take the real claim."""
        calls.append(issue_id)
        return real(issue_id)

    monkeypatch.setattr(fix_engine, "_claim_issue", claim)
    return calls


def forbid_analysis(monkeypatch):
    """Fail the test if the analysis (inference) step starts."""
    monkeypatch.setattr(fix_engine, "analyze_issue",
                        lambda issue: pytest.fail("analysis must not start for a closed or unverified issue"))


def without_markers(record):
    """A record with the closed marker keys removed, for comparing history."""
    return {k: v for k, v in record.items() if k not in ("github_issue_state", "github_checked_at")}


def stop_after_admission(issue):
    """Analysis stand-in: end the run right after admission, without any inference."""
    raise RuntimeError("stop after admission")


RECEIPT_STATE = {
    "status": "awaiting_local", "reason": "Waiting for eligible local capacity",
    "timestamp": "2026-12-22T10:00:00", "pending_fix": {"confidence": 0.9, "fixes": {"a.py": "x"}},
    "fix_progress": {"cloud_attempts": 1}, "auto_retries": 2,
}


def test_closed_at_first_fetch_is_never_claimed_or_analysed(history, monkeypatch):
    """A verified closed issue takes no claim and keeps its record, receipts included."""
    seed({"o/r:1": copy.deepcopy(RECEIPT_STATE)})
    before = copy.deepcopy(storage.load_processed()["o/r:1"])
    fake_github(monkeypatch, ["closed"])
    claims = spy_claims(monkeypatch)
    forbid_analysis(monkeypatch)
    for name in ("consume", "retire_completed", "acknowledge_stopped", "reconcile"):
        monkeypatch.setattr(local_requests, name, lambda *a, **k: pytest.fail(f"receipts touched by {name}"))

    assert fix_engine.process_single_issue("o/r", 1) == (False, "Issue is closed on GitHub; not claimed")
    assert claims == []
    assert fix_engine._inflight_issues == set()
    saved = storage.load_processed()["o/r:1"]
    assert without_markers(saved) == before
    assert saved["github_issue_state"] == "closed" and saved["github_checked_at"]


def test_closed_between_open_read_and_claim_releases_only_its_own_claim(history, monkeypatch):
    """Open at the first read, closed at the post-claim recheck: claimed, released, not triaged."""
    seed({"o/r:1": copy.deepcopy(RECEIPT_STATE)})
    reads = fake_github(monkeypatch, ["open", "closed"])
    claims = spy_claims(monkeypatch)
    forbid_analysis(monkeypatch)

    assert fix_engine.process_single_issue("o/r", 1) == (
        False, "Issue was closed on GitHub before claiming; stopped with no new work")
    assert len(claims) == 1 and reads == ["open", "closed"]
    assert fix_engine._inflight_issues == set()
    saved = storage.load_processed()["o/r:1"]
    assert saved["status"] == "awaiting_local" and saved["github_issue_state"] == "closed"


def test_closed_before_a_later_step_stops_before_analysis(history, monkeypatch):
    """Open for the claim and the recheck, closed just before analysis: no triage starts."""
    seed({"o/r:1": copy.deepcopy(RECEIPT_STATE)})
    reads = fake_github(monkeypatch, ["open", "open", "closed"])
    spy_claims(monkeypatch)
    forbid_analysis(monkeypatch)

    result = fix_engine.process_single_issue("o/r", 1)
    assert result[0] is False and "before analysis" in result[1]
    assert reads == ["open", "open", "closed"]
    assert fix_engine._inflight_issues == set()
    saved = storage.load_processed()["o/r:1"]
    assert without_markers(saved) == RECEIPT_STATE and saved["github_issue_state"] == "closed"


@pytest.mark.parametrize("error", [
    fix_engine.GithubException(404, {"message": "Not Found"}, None),
    fix_engine.GithubException(410, {"message": "This issue was deleted"}, None),
    fix_engine.GithubException(500, {"message": "Server Error"}, None),
    TimeoutError("read timed out"),
], ids=["404", "410", "500", "timeout"])
def test_inaccessible_issue_is_a_logged_failure_not_closed_and_keeps_history(history, monkeypatch, error):
    """A failed lookup of any kind is never 'closed': no claim, no analysis, history intact."""
    seed({"o/r:1": copy.deepcopy(RECEIPT_STATE)})
    before = history.read_bytes()
    fake_github(monkeypatch, error=error)
    claims = spy_claims(monkeypatch)
    forbid_analysis(monkeypatch)

    result = fix_engine.process_single_issue("o/r", 1)
    assert result[0] is False and "not verified closed" in result[1]
    assert claims == [] and fix_engine._inflight_issues == set()
    assert history.read_bytes() == before


@pytest.mark.parametrize("value", ["merged", "", None])
def test_unknown_state_is_a_failure_not_closed(history, monkeypatch, value):
    """A state other than open or closed is unverified: the issue is not claimed or analysed."""
    seed({"o/r:1": copy.deepcopy(RECEIPT_STATE)})
    before = history.read_bytes()
    fake_github(monkeypatch, [value])
    claims = spy_claims(monkeypatch)
    forbid_analysis(monkeypatch)

    result = fix_engine.process_single_issue("o/r", 1)
    assert result[0] is False and "unrecognised issue state" in result[1]
    assert claims == [] and history.read_bytes() == before


def test_open_issue_clears_only_the_closed_marker_and_keeps_both_timestamps(history, monkeypatch):
    """Verified open removes github_issue_state; checked_at and attempted_at stay as they were."""
    record = {**RECEIPT_STATE, "github_issue_state": "closed",
              "github_checked_at": "2026-12-21T09:00:00", "github_attempted_at": "2026-12-21T08:00:00"}
    seed({"o/r:1": record})
    fake_github(monkeypatch, ["open"])
    spy_claims(monkeypatch)
    monkeypatch.setattr(fix_engine, "analyze_issue", stop_after_admission)

    fix_engine.process_single_issue("o/r", 1)
    saved = storage.load_processed()["o/r:1"]
    assert "github_issue_state" not in saved
    assert saved["github_checked_at"] == "2026-12-21T09:00:00"
    assert saved["github_attempted_at"] == "2026-12-21T08:00:00"
    assert fix_engine._inflight_issues == set()


def test_open_check_writes_nothing_without_a_marker_and_never_creates_a_record(history, monkeypatch):
    """note_issue_state('open') is a disk no-op without a marker; a closed check never invents a record."""
    seed({"o/r:1": copy.deepcopy(RECEIPT_STATE)})
    writes = []
    real_write = storage._atomic_write_json

    def counting_write(path, data, **kwargs):
        """Record every disk write the helper causes."""
        writes.append(path)
        return real_write(path, data, **kwargs)

    monkeypatch.setattr(storage, "_atomic_write_json", counting_write)
    fix_engine.note_issue_state("o/r:1", "open")
    assert writes == []
    fix_engine.note_issue_state("o/r:404", "closed")
    assert "o/r:404" not in storage.load_processed() and writes == []


def test_duplicate_claim_is_refused_without_releasing_the_other_workers_claim(history, monkeypatch):
    """A second invocation for an in-flight issue returns without touching the first claim."""
    seed({"o/r:1": copy.deepcopy(RECEIPT_STATE)})
    key = fix_engine._issue_claim_key("o/r:1")
    fix_engine._inflight_issues.add(key)
    fake_github(monkeypatch, ["open"])
    forbid_analysis(monkeypatch)

    assert fix_engine.process_single_issue("o/r", 1) == (False, "Already being processed")
    assert fix_engine._inflight_issues == {key}


def test_closed_marker_store_failure_is_reported_not_success(history, monkeypatch):
    """A failed closed-marker write is a failure with the store error, never a success-shaped stop."""
    seed({"o/r:1": copy.deepcopy(RECEIPT_STATE)})
    fake_github(monkeypatch, ["closed"])
    forbid_analysis(monkeypatch)

    def broken_write(path, data, **kwargs):
        """Simulate a disk failure on the primary history file."""
        raise OSError("history disk full")

    monkeypatch.setattr(storage, "_atomic_write_json", broken_write)
    result = fix_engine.process_single_issue("o/r", 1)
    assert result[0] is False and "History persistence failed" in result[1]
    assert fix_engine._inflight_issues == set()


def test_read_helper_contract_and_ensure_stop(history, monkeypatch):
    """The shared helpers: open returns (gh, repo, issue, 'open'); closed raises IssueStopped."""
    fake_github(monkeypatch, ["open"])
    gh, repo, issue, state = fix_engine.read_github_issue_state("o/r", 1, "test")
    assert state == "open" and issue.state == "open" and gh is not None and repo is not None
    assert fix_engine.ensure_issue_open("o/r", 1, "o/r:1", "test", "review")[2].state == "open"

    fake_github(monkeypatch, ["closed"])
    with pytest.raises(fix_engine.IssueStopped, match="before review"):
        fix_engine.ensure_issue_open("o/r", 1, "o/r:1", "test", "review")
