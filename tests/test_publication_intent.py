"""Write-ahead push/PR intent against the real processed store.

Only GitHub, git push, model calls and review are fakes. These tests exercise restart/retry
behavior in one process; cross-process locking and store transactions have separate coverage.
"""
import json
from types import SimpleNamespace as N

import pytest

import main  # noqa: F401 -- preserve production import order (circular with llm_client)
import app_state as app
import config_store as storage
import fix_engine
import local_requests
from test_issue_admission import history, fake_github  # noqa: F401 -- real store fixture
from test_issue_stop_points import _run, _record, broken_write, matching_pr

SHA = "a" * 40


def forbidden(*args, **kwargs):
    """Any call made after a refusal is a failure."""
    pytest.fail("no GitHub, model, receipt, push or PR call may run here")


def no_later_writes(ledger, issue):
    """Nothing is pulled, commented, labeled, closed or fanned out after an uncertain stop."""
    assert ledger.pulls == [] and ledger.spokes == []
    assert issue.comments == [] and issue.labels == [] and issue.edits == []


def test_failed_first_intent_write_pushes_nothing(history, monkeypatch):
    """The intent cannot be stored, so there is zero push, no marker and an explicit message."""
    def break_store(issue):
        """Break the store just before publication starts."""
        monkeypatch.setattr(storage, "_atomic_write_json", broken_write)

    result, issue, ledger, _ = _run(monkeypatch, on_followups=break_store)
    assert result[0] is False and "nothing was pushed" in result[1] and SHA in result[1]
    assert ledger.pushes == [] and "publication_evidence" not in _record()
    no_later_writes(ledger, issue)


@pytest.mark.parametrize("direct", [False, True], ids=["branch", "direct"])
def test_intent_is_persisted_before_the_push_with_exact_facts(history, monkeypatch, direct):
    """At push time the store already holds the intent: run, op, phase, branch, SHA, refspec, force."""
    seen = {}

    def observe(issue, refspec):
        """Read the marker while the push is in flight."""
        seen["marker"] = dict(_record()["publication_evidence"])

    result, issue, ledger, _ = _run(monkeypatch, direct=direct, on_push=observe)
    marker = seen["marker"]
    assert marker["phase"] == "push_intent" and marker["commit"] == SHA
    assert marker["run"] and marker["op"] and marker["force"] is False
    assert marker["refspec"] == ("HEAD:dev" if direct else "ai-fix/1")
    assert marker["branch"] == ("dev" if direct else "ai-fix/1")
    assert result[0] is True and "publication_evidence" not in _record()


def test_restart_after_intent_refuses_ordinary_entry_before_any_external_access(history, monkeypatch):
    """A run that died after the intent leaves a marker; the next ordinary entry refuses at once."""
    def die(issue, refspec):
        """Simulate the process vanishing mid-push by raising out of the push."""
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _run(monkeypatch, on_push=die)
    fix_engine._inflight_issues.clear()
    marker = _record()["publication_evidence"]
    assert marker["phase"] == "push_intent"
    before = history.read_bytes()
    monkeypatch.setattr(fix_engine, "Github", forbidden)
    monkeypatch.setattr(fix_engine, "analyze_issue", forbidden)
    monkeypatch.setattr(fix_engine, "push_or_raise", forbidden)
    monkeypatch.setattr(fix_engine, "_claim_issue", forbidden)
    monkeypatch.setattr(local_requests, "pending", forbidden)
    monkeypatch.setattr(local_requests, "status", forbidden)
    result = fix_engine.process_single_issue("o/r", 1)
    assert result[0] is False and "not reconciled" in result[1] and "push_intent" in result[1]
    assert SHA in result[1] and "ai-fix/1" in result[1]
    assert history.read_bytes() == before


def test_marker_written_between_admission_and_claim_is_refused_before_any_github_call(history, monkeypatch):
    """A worker finishing between admission and the claim is caught by the fresh recheck."""
    app.update_processed(lambda current: current.update({"o/r:1": {"status": "failed"}}))
    reads = fake_github(monkeypatch)
    real_claim = fix_engine._claim_issue
    marker = {"run": "other", "op": "o1", "phase": "pushed", "branch": "dev", "commit": SHA,
              "commit_type": "Direct Commit"}

    def racing_claim(issue_id):
        """The other worker leaves its marker just before this run takes the claim."""
        app.update_processed(lambda current: current["o/r:1"].update(publication_evidence=dict(marker)))
        return real_claim(issue_id)

    monkeypatch.setattr(fix_engine, "_claim_issue", racing_claim)
    monkeypatch.setattr(fix_engine, "ensure_issue_open", forbidden)
    monkeypatch.setattr(fix_engine, "analyze_issue", forbidden)
    monkeypatch.setattr(local_requests, "pending", forbidden)
    result = fix_engine.process_single_issue("o/r", 1)
    assert result[0] is False and "not reconciled" in result[1]
    assert reads == ["open"] and _record()["publication_evidence"] == marker
    assert not fix_engine._inflight_issues


@pytest.mark.parametrize("direct", [False, True], ids=["branch", "direct"])
def test_push_that_raises_after_remote_accepted_it_is_pushed_once_and_never_continued(history, monkeypatch, tmp_path, direct):
    """Exactly one push, intent kept, zero pull/rebase/PR/notice, receipts and record fields preserved."""
    journal = tmp_path / "persistent" / "local_requests.json"  # beside the history (the lock root)
    row = {"a" * 64: {"scope": "o/r:1", "task": "fix", "request_id": "1234567890-" + "b" * 32}}
    journal.write_text(json.dumps(row))
    monkeypatch.setattr(local_requests, "PATH", str(journal))

    def accepted_then_lost(issue, refspec):
        """The remote accepted the push, then the connection failed."""
        raise OSError("connection reset after remote accepted")

    pending = {"confidence": 0.9, "fixes": {"a.py": "x"}}
    result, issue, ledger, repo = _run(
        monkeypatch, direct=direct, on_push=accepted_then_lost,
        seed={"status": "failed", "auto_retries": 1, "pending_fix": pending})
    rec = _record()
    assert len(ledger.pushes) == 1 and result[0] is False
    assert rec["publication_evidence"]["phase"] == "push_intent" and rec["publication_evidence"]["commit"] == SHA
    assert rec["status"] == "awaiting_human" and "Human reconciliation" in rec["reason"]
    assert "Published" not in result[1] and SHA in result[1] and "push_intent" in result[1]
    assert not rec.get("commit") and not rec.get("pr_url")
    assert rec["pending_fix"] == pending and rec["auto_retries"] == 1
    assert json.loads(journal.read_text()) == row
    no_later_writes(ledger, issue)


def test_push_exception_keeps_a_concurrent_hold_and_its_reason(history, monkeypatch):
    """A hold written during the push keeps its status and reason; the marker stays."""
    def hold_then_fail(issue, refspec):
        """Another run holds the record, then the push raises."""
        app.update_processed(lambda current: current["o/r:1"].update(status="awaiting_review", reason="held"))
        raise OSError("lost")

    result, issue, ledger, _ = _run(monkeypatch, on_push=hold_then_fail)
    rec = _record()
    assert rec["status"] == "awaiting_review" and rec["reason"] == "held"
    assert rec["publication_evidence"]["phase"] == "push_intent" and len(ledger.pushes) == 1
    no_later_writes(ledger, issue)


@pytest.mark.parametrize("direct", [False, True], ids=["branch", "direct"])
def test_ack_then_failed_phase_write_retains_intent_without_retry(history, monkeypatch, direct):
    """The push was acknowledged but 'pushed' could not be stored: intent stays, one push, nothing after."""
    result, issue, ledger, _ = _run(monkeypatch, direct=direct, fail_write_after_push=True)
    rec = _record()
    assert len(ledger.pushes) == 1 and result[0] is False
    assert rec["publication_evidence"]["phase"] == "push_intent"
    assert "History persistence failed" in result[1] and SHA in result[1]
    assert "Published" not in result[1] and rec["status"] == "processing"
    no_later_writes(ledger, issue)


@pytest.mark.parametrize("change", ["closed", "unrecognised"])
@pytest.mark.parametrize("direct", [False, True], ids=["branch", "direct"])
def test_closed_or_unknown_issue_after_push_retains_the_marker(history, monkeypatch, direct, change):
    """A closed or unverifiable issue after the push never retires the marker or finalizes."""
    def move(issue, refspec):
        """The issue's state changes while the push is in flight."""
        issue.state = change

    result, issue, ledger, _ = _run(monkeypatch, direct=direct, on_push=move)
    rec = _record()
    assert result[0] is False and rec["publication_evidence"]["phase"] == "pushed"
    assert rec["status"] == "awaiting_human" and SHA in rec["reason"]
    assert not rec.get("commit") and len(ledger.pushes) == 1
    no_later_writes(ledger, issue)


@pytest.mark.parametrize("error", [RuntimeError("timeout"), fix_engine.GithubException(422, {"message": "exists"}, None)],
                         ids=["unknown", "422"])
def test_pr_creation_exception_keeps_pr_intent_with_no_lookup_or_second_create(history, monkeypatch, error):
    """Any creation error leaves pr_intent: no lookup afterwards, exactly one create, no retry."""
    def fail(issue):
        """Creation raised; a later lookup would be a failure."""
        monkeypatch.setattr(fix_engine, "find_exact_open_pull_request", forbidden)
        raise error

    result, issue, ledger, _ = _run(monkeypatch, on_pull=fail)
    rec = _record()
    assert len(ledger.pulls) == 1 and len(ledger.pushes) == 1 and result[0] is False
    assert rec["publication_evidence"]["phase"] == "pr_intent" and rec["status"] == "awaiting_human"
    assert SHA in result[1] and "pr_intent" in result[1] and "Human reconciliation" in result[1]
    assert ledger.spokes == [] and issue.comments == [] and issue.labels == [] and issue.edits == []


def test_pr_phases_advance_in_order_and_finish_with_the_final_record(history, monkeypatch):
    """pushed -> pr_intent -> pr_opened, and the marker leaves only with the final record."""
    phases = []

    def at_pull(issue):
        """Record the phase seen while the PR is being created."""
        phases.append(_record()["publication_evidence"]["phase"])

    result, issue, ledger, _ = _run(monkeypatch, on_pull=at_pull, seed={"status": "failed", "title": "kept"})
    rec = _record()
    assert phases == ["pr_intent"] and result == (True, "Fixed via Pull Request")
    assert rec["status"] == "pending_verification" and rec["pr_url"] == "https://example.invalid/pr/7"
    assert "publication_evidence" not in rec and rec["commit"] == SHA


def test_existing_pr_is_recorded_only_from_the_pushed_phase(history, monkeypatch):
    """A read-only lookup that finds a PR goes pushed -> pr_opened with no create."""
    seen = {}

    def observe(issue, refspec):
        """After the push, make the lookup find a PR."""
        monkeypatch.setattr(fix_engine, "find_exact_open_pull_request",
                            lambda *a, **k: N(number=9, html_url="https://example.invalid/pr/9"))

    result, issue, ledger, _ = _run(monkeypatch, on_push=observe)
    assert ledger.pulls == [] and result[0] is True
    assert _record()["pr_url"] == "https://example.invalid/pr/9" and "publication_evidence" not in _record()


def test_final_record_refuses_to_finalize_when_phase_or_operation_differs(history):
    """Finalizing requires this run, this operation and the expected phase; otherwise nothing changes."""
    marker = {"run": "r1", "op": "o1", "phase": "push_intent", "commit": SHA, "branch": "dev",
              "commit_type": "Direct Commit"}
    app.update_processed(lambda current: current.update(
        {"o/r:1": {"status": "processing", "publication_evidence": dict(marker), "keep": 1}}))
    publication = {"commit": SHA, "branch": "dev", "commit_type": "Direct Commit", "op": "o1"}
    assert fix_engine._record_fix_publication("o/r:1", "r1", publication, {}, False) is False
    publication["op"], marker["phase"] = "other", "pushed"
    app.update_processed(lambda current: current["o/r:1"].update(publication_evidence=dict(marker)))
    assert fix_engine._record_fix_publication("o/r:1", "r1", publication, {}, False) is False
    assert _record()["publication_evidence"] == marker and _record()["status"] == "processing"
    publication["op"] = "o1"
    assert fix_engine._record_fix_publication("o/r:1", "r1", publication, {}, False) is True
    assert "publication_evidence" not in _record() and _record()["keep"] == 1


def _paged(first, error):
    """A lazy result set: one matching PR, then a failing next page."""
    yield first
    raise error


def _pr_without_state():
    """A listed PR that GitHub returned without any state field."""
    pr = matching_pr()
    del pr.state
    return pr


# Each case makes the exact open-PR lookup unable to prove a PR: the run parks at 'pushed'.
REFUSED_LOOKUPS = [
    ("wrong_sha", dict(pulls=[matching_pr(sha="b" * 40)])),
    ("wrong_base_ref", dict(pulls=[matching_pr(base_ref="main")])),
    ("wrong_head_repo", dict(pulls=[matching_pr(repo="other/r")])),
    ("wrong_base_repo", dict(pulls=[matching_pr(base_repo="other/r")])),
    ("missing_candidate_state", dict(pulls=[_pr_without_state()])),
    ("multiple_candidates", dict(pulls=[matching_pr(), matching_pr()])),
    ("query_error", dict(pulls=TimeoutError("query timed out"))),
    ("error_after_candidate_while_paging", dict(pulls=_paged(matching_pr(), TimeoutError("page 2 timed out")))),
]


def test_exact_open_pr_is_reused_with_the_publication_identity(history, monkeypatch):
    """An exact open PR is reused: no create, the URL is recorded, and the query names the exact identity."""
    result, issue, ledger, _ = _run(monkeypatch, pulls=[matching_pr()])
    rec = _record()
    assert result[0] is True and ledger.pulls == []
    assert ledger.lookups == [{"state": "open", "head": "o:ai-fix/1", "base": "dev"}]
    assert rec["pr_url"] == "https://example.invalid/pr/7" and "publication_evidence" not in rec


def test_verified_empty_query_creates_one_pr_and_records_it_after_verification(history, monkeypatch):
    """A verified zero result creates exactly one PR; the marker reads pr_intent during the create."""
    phases = []

    def at_pull(issue):
        """Record the phase seen while the PR is being created."""
        phases.append(_record()["publication_evidence"]["phase"])

    result, issue, ledger, _ = _run(monkeypatch, pulls=[], on_pull=at_pull)
    rec = _record()
    assert result[0] is True and phases == ["pr_intent"]
    assert ledger.pulls == [{"title": "AI Fix #1", "body": "intent", "head": "ai-fix/1", "base": "dev"}]
    assert rec["pr_url"] == "https://example.invalid/pr/7" and "publication_evidence" not in rec


@pytest.mark.parametrize("label, options", REFUSED_LOOKUPS, ids=[case[0] for case in REFUSED_LOOKUPS])
def test_unproven_open_pr_lookup_parks_at_pushed_and_creates_nothing(history, monkeypatch, label, options):
    """A lookup that cannot prove the open PR parks the run at pushed: no create, no success, no retry."""
    result, issue, ledger, _ = _run(monkeypatch, **options)
    rec = _record()
    assert result[0] is False and "open PR lookup could not be proven" in result[1]
    assert "Pull Request" not in result[1] and "was verified" not in result[1]
    assert rec["publication_evidence"]["phase"] == "pushed" and rec["status"] == "awaiting_human"
    assert SHA in rec["reason"] and "pr_url" not in rec and not rec.get("commit")
    assert len(ledger.pushes) == 1 and ledger.pulls == []
    no_later_writes(ledger, issue)


CREATE_MISMATCHES = [
    ("wrong_sha", dict(sha="b" * 40)),
    ("wrong_base_ref", dict(base_ref="main")),
    ("wrong_head_repo", dict(repo="other/r")),
    ("closed", dict(state="closed")),
]


@pytest.mark.parametrize("label, identity", CREATE_MISMATCHES, ids=[case[0] for case in CREATE_MISMATCHES])
def test_created_pr_that_does_not_verify_keeps_pr_intent_and_is_never_recorded(history, monkeypatch, label, identity):
    """A create response that is not the exact publication keeps pr_intent: one create, no URL, no notice."""
    result, issue, ledger, _ = _run(monkeypatch, pr_response=matching_pr(**identity))
    rec = _record()
    assert result[0] is False and "could not be verified" in result[1]
    assert "Pull Request" not in result[1]
    assert rec["publication_evidence"]["phase"] == "pr_intent" and rec["status"] == "awaiting_human"
    assert "pr_url" not in rec and not rec.get("commit")
    assert len(ledger.pulls) == 1 and len(ledger.lookups) == 1 and len(ledger.pushes) == 1
    assert len(ledger.pulls) == 1 and len(ledger.lookups) == 1 and len(ledger.pushes) == 1
    assert ledger.spokes == [] and issue.comments == [] and issue.labels == [] and issue.edits == []


def test_create_response_without_identity_keeps_pr_intent(history, monkeypatch):
    """A create response with no identity fields cannot be verified: pr_intent kept, no URL recorded."""
    result, issue, ledger, _ = _run(monkeypatch, pr_response=N(number=7, html_url="https://example.invalid/pr/7"))
    rec = _record()
    assert result[0] is False and "could not be verified" in result[1] and "missing" in result[1]
    assert rec["publication_evidence"]["phase"] == "pr_intent" and "pr_url" not in rec
    assert len(ledger.pulls) == 1 and ledger.spokes == []
    assert issue.comments == [] and issue.labels == [] and issue.edits == []


def test_self_branch_publication_skips_the_lookup_and_creates_nothing(history, monkeypatch):
    """target == base (a direct commit to the integration branch): no PR lookup even if it would fail, no create."""
    result, issue, ledger, _ = _run(monkeypatch, direct=True, pulls=TimeoutError("must never be queried"))
    assert result[0] is True and "Direct Commit" in result[1] and "PR" not in result[1]
    assert ledger.lookups == [] and ledger.pulls == []


@pytest.mark.parametrize("seed", [
    {"status": "processing", "publication_evidence": {"run": "x", "op": "y", "phase": "pushed"}},
    {"status": "awaiting_human"}, {"status": "failed"}, None], ids=["marker", "hold", "failed", "missing"])
def test_intent_is_refused_unless_owned_processing_and_marker_free(history, seed):
    """No push happens, and the record is not changed, when ownership or a marker check fails."""
    if seed is not None:
        app.update_processed(lambda current: current.update({"o/r:1": dict(seed)}))
    before = storage.load_processed()
    with pytest.raises(fix_engine.IssueStopped, match="not attempted"):
        fix_engine._record_push_intent("o/r:1", "r1", branch="dev", commit=SHA, refspec="HEAD:dev",
                                       force=False, commit_type="Direct Commit")
    assert storage.load_processed() == before


def test_phase_advance_never_replaces_another_runs_marker_or_a_hold(history):
    """A different run, operation, phase or a hold raises uncertain and changes nothing."""
    marker = {"run": "r1", "op": "o1", "phase": "push_intent", "commit": SHA, "branch": "dev"}
    app.update_processed(lambda current: current.update(
        {"o/r:1": {"status": "processing", "publication_evidence": dict(marker)}}))
    before = storage.load_processed()
    for run, op, expected in (("r2", "o1", "push_intent"), ("r1", "o2", "push_intent"), ("r1", "o1", "pushed")):
        with pytest.raises(fix_engine.PublicationUncertain):
            fix_engine._advance_publication_phase("o/r:1", run, op, expected, "pushed", {}, "x")
        assert storage.load_processed() == before
    app.update_processed(lambda current: current["o/r:1"].update(status="awaiting_human", reason="mine"))
    with pytest.raises(fix_engine.PublicationUncertain, match="concurrent hold"):
        fix_engine._advance_publication_phase("o/r:1", "r1", "o1", "push_intent", "pushed", {}, "x")
    assert _record()["reason"] == "mine" and _record()["publication_evidence"]["phase"] == "push_intent"


def _count():
    """Today's fixed-issue counter held in process state."""
    return fix_engine.state.get("daily_fixes_count", 0)


@pytest.mark.parametrize("change", ["closed", "unrecognised"])
def test_issue_closing_during_pr_lookup_creates_no_pr_and_keeps_pushed(history, monkeypatch, change):
    """A fresh issue read after the lookup stops the create: phase stays pushed, run parked, zero create."""
    def lookup_then_close(*args, **kwargs):
        """The issue changes while the read-only lookup runs; nothing is found."""
        holder["issue"].state = change

    holder = {}
    def on_push(issue, refspec):
        """Capture the issue and make the lookup close it."""
        holder["issue"] = issue
        monkeypatch.setattr(fix_engine, "find_exact_open_pull_request", lookup_then_close)

    before = _count()
    result, issue, ledger, _ = _run(monkeypatch, on_push=on_push)
    rec = _record()
    assert ledger.pulls == [] and len(ledger.pushes) == 1 and result[0] is False
    assert rec["publication_evidence"]["phase"] == "pushed" and rec["status"] == "awaiting_human"
    assert SHA in rec["reason"] and _count() == before
    no_later_writes(ledger, issue)


def test_issue_closing_during_spoke_wait_sends_no_comment_or_close(history, monkeypatch):
    """The finalized record stays; the final notice is withheld and nothing is rewritten."""
    def wait_then_close(*args, **kwargs):
        """The user closes the issue during the spoke wait."""
        holder["issue"].state = "closed"

    holder = {}
    def on_push(issue, refspec):
        """Capture the issue and install the closing wait."""
        holder["issue"] = issue
        monkeypatch.setattr(fix_engine, "_wait_for_spokes_online", wait_then_close)

    result, issue, ledger, _ = _run(monkeypatch, direct=True, on_push=on_push)
    rec = _record()
    assert result[0] is False and "stopped" in result[1] and SHA in result[1]
    assert rec["status"] == "pending_verification" and rec["commit"] == SHA
    assert "publication_evidence" not in rec
    assert issue.comments == [] and issue.edits == [] and issue.labels == []


def test_concurrent_hold_during_spoke_wait_sends_no_notice_and_is_not_overwritten(history, monkeypatch):
    """Another holder changes the record during the wait: its state stays, no notice, marker not restored."""
    def wait_then_hold(*args, **kwargs):
        """A human hold lands on the finalized record."""
        app.update_processed(lambda current: current["o/r:1"].update(status="awaiting_human", reason="held by a person"))

    def on_push(issue, refspec):
        """Install the holding wait."""
        monkeypatch.setattr(fix_engine, "_wait_for_spokes_online", wait_then_hold)

    result, issue, ledger, _ = _run(monkeypatch, direct=True, on_push=on_push)
    rec = _record()
    assert result[0] is False and rec["status"] == "awaiting_human" and rec["reason"] == "held by a person"
    assert "publication_evidence" not in rec
    assert issue.comments == [] and issue.edits == [] and issue.labels == []


def test_held_finalization_does_not_count(history, monkeypatch):
    """A concurrent hold at finalization means no finalized fix and no count."""
    def on_push(issue, refspec):
        """A person holds the record while the push is in flight."""
        app.update_processed(lambda current: current["o/r:1"].update(status="awaiting_human", reason="held"))

    before = _count()
    result, issue, ledger, _ = _run(monkeypatch, on_push=on_push)
    assert result[0] is False and _count() == before


def test_generic_completion_error_with_parked_evidence_does_not_count(history, monkeypatch):
    """An unexpected error after the push parks the evidence and never counts a fix."""
    def on_push(issue, refspec):
        """Make the PR lookup crash after the push."""
        def boom(*args, **kwargs):
            """An unexpected completion error."""
            raise RuntimeError("boom")
        monkeypatch.setattr(fix_engine, "find_exact_open_pull_request", boom)

    before = _count()
    result, issue, ledger, _ = _run(monkeypatch, on_push=on_push)
    rec = _record()
    assert result[0] is False and rec["status"] == "awaiting_human"
    assert rec["publication_evidence"]["phase"] == "pushed" and _count() == before


@pytest.mark.parametrize("direct", [False, True], ids=["branch", "direct"])
def test_successful_finalization_counts_exactly_once(history, monkeypatch, direct):
    """An owned finalization adds exactly one to the daily counter."""
    before = _count()
    result, issue, ledger, _ = _run(monkeypatch, direct=direct)
    assert result[0] is True and _count() == before + 1
