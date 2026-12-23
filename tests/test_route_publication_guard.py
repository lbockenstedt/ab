"""Route guards against unreconciled publication evidence, on the real processed store.

Every guarded route is driven through its real handler. The refusal must be a 409 (or, for a
store error, a 500), must write nothing, must touch no GitHub, receipt, thread or model path,
and must release every claim it took.
"""
import asyncio
import json
from types import SimpleNamespace as N

import pytest

import main  # noqa: F401 -- preserve production import order (circular with llm_client)
import config_store as storage
import fix_engine
import local_requests
import routes
from test_issue_admission import history  # noqa: F401 -- real store fixture

EVIDENCE = {"branch": "ai-fix/1", "commit": "a" * 40, "commit_type": "Published branch (PR unconfirmed)",
            "run": "earlier-run", "phase": "pushed", "recorded_at": "2026-12-22T10:00:00"}


class Req:
    """The smallest request object the route handlers read: an async json() body."""

    def __init__(self, body):
        self._body = body

    async def json(self):
        """Return the JSON body."""
        return self._body


ROUTES = {
    "clear_history": lambda: routes.clear_history(),
    "delete_all_issues": lambda: routes.delete_all_issues(Req({})),
    "delete_issue": lambda: routes.delete_issue(Req({"issue_id": "o/r:1"})),
    "reevaluate_feature": lambda: routes.reevaluate_feature(Req({"issue_id": "o/r:1"})),
    "retry_issue": lambda: routes.retry_issue(Req({"issue_id": "o/r:1"})),
    "resolve_issue": lambda: routes.resolve_issue(Req({"issue_id": "o/r:1"})),
    "reopen_issue": lambda: routes.reopen_issue(Req({"issue_id": "o/r:1"})),
    "retry_all_failed": lambda: routes.retry_all_failed(Req({"llm_preference": None})),
}


def forbid_external(monkeypatch):
    """Make every external path fail the test: GitHub, settings, threads, receipts, pipeline and push."""
    def forbidden(*args, **kwargs):
        """Any external effect on a refused route is a test failure."""
        pytest.fail("a refused route must not reach GitHub, a thread, a receipt, the pipeline or a push")

    monkeypatch.setattr(routes, "Github", forbidden)
    monkeypatch.setattr(routes, "load_config", forbidden)
    monkeypatch.setattr(routes, "threading", N(Thread=forbidden))
    monkeypatch.setattr(routes, "process_single_issue", forbidden)
    monkeypatch.setattr(routes, "_close_issue_on_github", forbidden)
    monkeypatch.setattr(fix_engine, "Github", forbidden)
    monkeypatch.setattr(fix_engine, "push_or_raise", forbidden)
    monkeypatch.setattr(fix_engine, "analyze_issue", forbidden)
    for name in ("status", "acknowledge_stopped", "pending", "consume", "reconcile", "retire_completed"):
        monkeypatch.setattr(local_requests, name, forbidden)


def seed_blocked(history, ordinary=True):
    """A row holding unreconciled publication evidence, optionally with an ordinary failed row too."""
    rows = {"o/r:1": {"status": "awaiting_human", "reason": "held", "publication_evidence": dict(EVIDENCE)}}
    if ordinary:
        rows["o/r:2"] = {"status": "failed", "error": "ordinary failure", "auto_retries": 1}
    storage.save_processed(rows)
    return json.loads(history.read_text())


@pytest.mark.parametrize("name", sorted(ROUTES))
def test_route_refuses_unreconciled_evidence_with_no_external_effect(history, monkeypatch, name):
    """Each guarded route returns 409, writes nothing, and releases every claim it took."""
    # The bulk retry route retries ordinary failed rows, so its held-only case has no ordinary row.
    before = seed_blocked(history, ordinary=name != "retry_all_failed")
    forbid_external(monkeypatch)
    response = asyncio.run(ROUTES[name]())
    assert response.status_code == 409, (name, response.body)
    assert b"reconcile" in response.body or b"not reconciled" in response.body
    assert json.loads(history.read_text()) == before
    assert fix_engine._claim_issue("o/r:1") and fix_engine._claim_issue("o/r:2")
    fix_engine._release_issue("o/r:1")
    fix_engine._release_issue("o/r:2")


@pytest.mark.parametrize("name", sorted(ROUTES))
def test_route_store_failure_fails_closed_before_any_external_effect(history, monkeypatch, name):
    """An unreadable store is reported as a history failure, never as 'no evidence', and nothing external runs."""
    history.write_text("{")
    forbid_external(monkeypatch)
    response = asyncio.run(ROUTES[name]())
    assert response.status_code == 500, (name, response.body)
    assert b"History persistence failed" in response.body
    assert history.read_text() == "{"
    assert fix_engine._claim_issue("o/r:1") and fix_engine._claim_issue("o/r:2")
    fix_engine._release_issue("o/r:1")
    fix_engine._release_issue("o/r:2")


def test_refused_bulk_clear_removes_no_row_at_all(history, monkeypatch):
    """A single held row stops the whole clear: the ordinary row is not removed either."""
    before = seed_blocked(history)
    forbid_external(monkeypatch)
    response = asyncio.run(routes.clear_history())
    assert response.status_code == 409 and b"o/r:1" in response.body
    assert json.loads(history.read_text()) == before
    assert set(json.loads(history.read_text())) == {"o/r:1", "o/r:2"}


def test_ordinary_rows_still_clear_when_no_evidence_is_recorded(history, monkeypatch):
    """Without evidence the clear behaves as before: rows are removed and counters reset."""
    storage.save_processed({"o/r:2": {"status": "failed", "error": "ordinary failure"}})
    response = asyncio.run(routes.clear_history())
    assert response["status"] == "success"
    assert storage.load_processed() == {}


def test_manual_retry_refuses_before_local_status_or_acknowledgement(history, monkeypatch):
    """An explicit stopped acknowledgement cannot discard evidence: refused before any receipt call."""
    seed_blocked(history)
    forbid_external(monkeypatch)
    response = asyncio.run(routes.retry_issue(Req({"issue_id": "o/r:1", "local_stopped_confirmed": True})))
    assert response.status_code == 409 and b"not reconciled" in response.body
    assert storage.load_processed()["o/r:1"]["publication_evidence"] == EVIDENCE


def test_bulk_retry_reports_held_rows_and_retries_nothing(history, monkeypatch):
    """A held row is never retried by the bulk route; when it is the only candidate the route refuses."""
    storage.save_processed({"o/r:1": {"status": "failed", "publication_evidence": dict(EVIDENCE)}})
    forbid_external(monkeypatch)
    response = asyncio.run(routes.retry_all_failed(Req({"llm_preference": None})))
    assert response.status_code == 409 and b"o/r:1" in response.body
    assert storage.load_processed()["o/r:1"]["publication_evidence"] == EVIDENCE
