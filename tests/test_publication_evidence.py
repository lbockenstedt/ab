"""Publication evidence, concurrent holds, and fail-closed refusal against the real processed store.

Built on the stop-point harness: only GitHub, git push, model calls and review are fakes. Each
test checks the exact persisted evidence and that no later external write happened.
"""
import json
from types import SimpleNamespace as N

import pytest

import main  # noqa: F401 -- preserve production import order (circular with llm_client)
import app_state as app
import config_store as storage
import fix_engine
import local_requests
import routes
from test_issue_admission import history  # noqa: F401 -- real store fixture
from test_issue_stop_points import _run, _record, broken_write

HOLDS = ["awaiting_local", "awaiting_review", "awaiting_spend_gate", "awaiting_human"]
REASON = "held by a concurrent run"
EVIDENCE = {"branch": "ai-fix/1", "commit": "a" * 40, "commit_type": "Published branch (PR unconfirmed)",
            "run": "earlier-run", "phase": "pushed", "recorded_at": "2026-12-22T10:00:00"}


def hold(status):
    """Simulate a concurrent run writing a hold into the real store while this run is pushing."""
    app.update_processed(lambda current: current["o/r:1"].update(status=status, reason=REASON))


def no_external_writes(ledger, issue):
    """Assert that nothing published after the stop: no comment, label, close, PR or spoke update."""
    assert issue.comments == [] and issue.labels == [] and issue.edits == []
    assert ledger.spokes == []


@pytest.mark.parametrize("status", HOLDS)
@pytest.mark.parametrize("kind", ["branch", "pr_create", "direct"])
def test_concurrent_hold_during_each_push_keeps_the_hold_and_the_evidence(history, monkeypatch, status, kind):
    """A hold written while the issue is publishing keeps its status and reason; notices are withheld."""
    hooks = {"branch": {"on_push": lambda issue, refspec: hold(status)},
             "direct": {"on_push": lambda issue, refspec: hold(status)},
             "pr_create": {"on_pull": lambda issue: hold(status)}}[kind]
    result, issue, ledger, _ = _run(monkeypatch, direct=kind == "direct",
                                    seed={"status": "failed", "auto_retries": 1}, **hooks)
    rec = _record()
    assert rec["status"] == status and rec["reason"] == REASON
    assert rec["publication_evidence"]["commit"] == "a" * 40
    assert result[0] is False and "concurrent hold" in result[1]
    no_external_writes(ledger, issue)
    # A hold on the record before the PR lookup stops the PR: nothing is created after it.
    # A hold that lands during creation (pr_create) is kept too, but the PR already exists then.
    assert len(ledger.pulls) == (1 if kind == "pr_create" else 0)


@pytest.mark.parametrize("status", HOLDS)
def test_closure_after_push_keeps_a_concurrent_hold_and_its_reason(history, monkeypatch, status):
    """A closure after the push parks nothing over an existing hold: status and reason stay."""
    def hold_and_close(issue, refspec):
        """The hold and the closure both land during the branch push."""
        hold(status)
        issue.state = "closed"

    result, issue, ledger, _ = _run(monkeypatch, on_push=hold_and_close)
    rec = _record()
    assert rec["status"] == status and rec["reason"] == REASON
    assert rec["publication_evidence"]["branch"] == "ai-fix/1"
    assert ledger.pulls == [] and result[0] is False
    no_external_writes(ledger, issue)


def test_unresolved_receipts_are_unchanged_by_a_stop_after_push(history, monkeypatch, tmp_path):
    """A stop after the push neither consumes nor acknowledges a pending receipt row."""
    journal = tmp_path / "persistent" / "local_requests.json"  # beside the history (the lock root)
    row = {"a" * 64: {"scope": "o/r:1", "task": "fix", "request_id": "1234567890-" + "b" * 32}}
    journal.write_text(json.dumps(row))
    monkeypatch.setattr(local_requests, "PATH", str(journal))

    def close(issue, refspec):
        """Closure during the branch push."""
        issue.state = "closed"

    result, issue, ledger, _ = _run(monkeypatch, on_push=close)
    assert result[0] is False and ledger.pulls == []
    assert json.loads(journal.read_text()) == row


def test_branch_evidence_write_failure_reports_branch_and_sha_and_opens_no_pr(history, monkeypatch):
    """If the pushed-branch evidence cannot be stored, the outcome names the branch and SHA and nothing else runs."""
    def fail_after_push(issue, refspec):
        """Make the first durable write after the push fail."""
        monkeypatch.setattr(storage, "_atomic_write_json", broken_write)

    result, issue, ledger, _ = _run(monkeypatch, on_push=fail_after_push)
    assert result[0] is False and "History persistence failed" in result[1]
    assert "ai-fix/1" in result[1] and "a" * 40 in result[1]
    assert ledger.pushes == ["ai-fix/1"] and ledger.pulls == [] and issue.comments == []


def test_pr_evidence_write_failure_keeps_the_pr_url_and_sha_in_the_report(history, monkeypatch):
    """If the PR evidence cannot be stored after the PR exists, the report keeps its URL and SHA."""
    def fail_after_pr(issue):
        """Make the write that records the new PR fail."""
        monkeypatch.setattr(storage, "_atomic_write_json", broken_write)

    result, issue, ledger, _ = _run(monkeypatch, on_pull=fail_after_pr)
    assert len(ledger.pulls) == 1 and ledger.pushes == ["ai-fix/1"]
    assert "History persistence failed" in result[1]
    assert "https://example.invalid/pr/7" in result[1] and "a" * 40 in result[1]
    assert issue.comments == [] and issue.labels == [] and issue.edits == []


def test_later_normal_entry_refuses_an_unreconciled_publication_before_any_external_call(history, monkeypatch):
    """Fail closed: no GitHub read, analysis, claim, model call or push, and the evidence is unchanged."""
    storage.save_processed({"o/r:1": {"status": "awaiting_human", "publication_evidence": dict(EVIDENCE)}})

    def forbidden(*args, **kwargs):
        """Any external call on a refused entry is a test failure."""
        pytest.fail("no GitHub, analysis, model or push call may run for an unreconciled publication")

    monkeypatch.setattr(fix_engine, "load_config", lambda: {"GITHUB_TOKEN": "test"})
    monkeypatch.setattr(fix_engine, "Github", forbidden)
    monkeypatch.setattr(fix_engine, "analyze_issue", forbidden)
    monkeypatch.setattr(fix_engine, "apply_ai_fix", forbidden)
    monkeypatch.setattr(fix_engine, "push_or_raise", forbidden)
    monkeypatch.setattr(fix_engine, "_claim_issue", forbidden)
    result = fix_engine.process_single_issue("o/r", 1)
    assert result[0] is False and "not reconciled" in result[1]
    assert "ai-fix/1" in result[1] and "a" * 40 in result[1]
    assert _record()["publication_evidence"] == EVIDENCE


def test_manual_reopen_is_refused_with_409_before_any_github_mutation(history, monkeypatch):
    """The Reopen route refuses while evidence exists, before GitHub is touched, and keeps the evidence."""
    storage.save_processed({"o/r:1": {"status": "awaiting_human", "publication_evidence": dict(EVIDENCE)}})

    def forbidden(*args, **kwargs):
        """Reopen must not reach GitHub, the thread starter or the config for a refused publication."""
        pytest.fail("reopen must not mutate GitHub or start a fix")

    monkeypatch.setattr(routes, "Github", forbidden)
    monkeypatch.setattr(routes, "load_config", forbidden)
    monkeypatch.setattr(routes, "threading", N(Thread=forbidden))
    response = routes._reopen_issue_and_queue("o/r:1")
    assert response.status_code == 409 and b"not reconciled" in response.body
    assert _record()["publication_evidence"] == EVIDENCE


@pytest.mark.parametrize("phase", ["push_intent", "pr_intent"])
def test_manual_reopen_is_refused_while_an_intent_marker_exists(history, monkeypatch, phase):
    """An intent marker (unknown outcome) blocks the Reopen route exactly like a confirmed phase."""
    marker = {**EVIDENCE, "phase": phase}
    storage.save_processed({"o/r:1": {"status": "awaiting_human", "publication_evidence": dict(marker)}})

    def forbidden(*args, **kwargs):
        """Reopen must not reach GitHub, the thread starter or the config."""
        pytest.fail("reopen must not mutate GitHub or start a fix")

    monkeypatch.setattr(routes, "Github", forbidden)
    monkeypatch.setattr(routes, "load_config", forbidden)
    monkeypatch.setattr(routes, "threading", N(Thread=forbidden))
    response = routes._reopen_issue_and_queue("o/r:1")
    assert response.status_code == 409 and b"not reconciled" in response.body and phase.encode() in response.body
    assert _record()["publication_evidence"] == marker


def test_pr_creation_failure_parks_the_branch_and_keeps_its_pr_intent(history, monkeypatch):
    """An uncertain PR creation after a pushed branch parks the record at pr_intent with the exact branch and SHA."""
    def boom(issue):
        """The PR API fails after the branch is already on the remote."""
        raise RuntimeError("create_pull refused")

    result, issue, ledger, _ = _run(monkeypatch, on_pull=boom)
    rec = _record()
    assert result[0] is False and "PR creation raised RuntimeError" in result[1] and "pr_intent" in result[1]
    assert rec["status"] == "awaiting_human" and "ai-fix/1" in rec["reason"] and "a" * 40 in rec["reason"]
    ev = rec["publication_evidence"]
    assert ev["branch"] == "ai-fix/1" and ev["commit"] == "a" * 40 and "pr_url" not in ev
    assert ev["phase"] == "pr_intent" and ev["head"] == "ai-fix/1" and ev["base"] == "dev"
    assert ledger.pushes == ["ai-fix/1"] and len(ledger.pulls) == 1
    no_external_writes(ledger, issue)


def test_normal_pr_success_keeps_pending_fix_and_removes_only_its_own_marker(history, monkeypatch):
    """A clean PR publication keeps pending_fix and history, sets the final phase, and removes this run's marker."""
    pending = {"confidence": 0.9, "fixes": {"a.py": "x"}}
    result, issue, ledger, _ = _run(monkeypatch, seed={"status": "failed", "auto_retries": 1,
                                                       "pending_fix": pending})
    rec = _record()
    assert result == (True, "Fixed via Pull Request")
    assert rec["status"] == "pending_verification" and rec["pr_url"] == "https://example.invalid/pr/7"
    assert rec["commit"] == "a" * 40 and "publication_evidence" not in rec
    assert rec["pending_fix"] == pending and rec["auto_retries"] == 1
    assert len(issue.comments) == 1 and ledger.spokes == []


def test_normal_direct_success_fans_out_once_and_keeps_the_commit(history, monkeypatch):
    """A clean direct commit records the final phase, fans out once, and retires its evidence."""
    result, issue, ledger, _ = _run(monkeypatch, direct=True, seed={"status": "failed"})
    rec = _record()
    assert result[0] is True and rec["status"] == "pending_verification"
    assert rec["commit_type"] == "Direct Commit" and rec["commit"] == "a" * 40
    assert "publication_evidence" not in rec
    assert ledger.spokes == ["update"] and len(issue.comments) == 1
