"""Ordinary panel acknowledgements retain the existing explicit HTTP contract."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import main  # noqa: F401 - initialize the application's import cycle
import app_state
import auth
import fix_engine
import local_requests
import pr_panel_receipts
import workers

REPO, NUMBER, KEY = "o/panel-api", 7, "o/panel-api#7"
URL = "/api/pr-review/acknowledge-local-hold"


@pytest.fixture
def held_panels(monkeypatch, tmp_path):
    """Create two unknown requests behind the authenticated acknowledgement API."""
    monkeypatch.setitem(app_state.state, "pr_reviews", {})
    monkeypatch.setattr(local_requests, "PATH", str(tmp_path / "requests.json"))
    monkeypatch.setattr(auth, "any_users", lambda: True)
    monkeypatch.setattr(auth, "verify_session", lambda token: "admin")
    disk = {"fail": False}
    outcome = {"state": "unknown"}

    def save(reviews):
        """Fail only when the test explicitly simulates a lost owner write."""
        if disk["fail"]:
            raise OSError("disk full")

    def request(command, payload, **kwargs):
        """Lose dispatch replies, then expose a controlled read-only status."""
        if payload.get("operation") != "status" or outcome["state"] == "unavailable":
            raise TimeoutError("response unavailable")
        return {"request_state": outcome["state"]}

    monkeypatch.setattr(app_state, "save_pr_reviews", save)
    hub = SimpleNamespace(request_sync=request)
    monkeypatch.setattr(workers, "_get_hub_agent_client", lambda: hub)
    # Each request is admitted to AB's journal before its response is lost.
    for panel in (1, 2):
        scope = pr_panel_receipts.panel_scope(REPO, NUMBER, panel)
        with pytest.raises(TimeoutError):
            local_requests.complete(hub, {"task": "review", "prompt": str(panel)}, scope, 1)
    assert pr_panel_receipts.preflight(REPO, NUMBER, "head")
    hold = app_state.state["pr_reviews"][KEY]["local_hold"]
    payload = {"repo": REPO, "number": NUMBER, "marker_id": hold["id"]}
    return TestClient(main.app), payload, outcome, disk


def test_panel_api_requires_confirmation_exact_marker_and_stopped_status(held_panels):
    """Acknowledgement never cancels work or discards the other panel's identity."""
    client, payload, outcome, _ = held_panels
    assert client.post(URL, json=payload).status_code == 400
    confirmed = {**payload, "request_stopped": True}
    assert client.post(URL, json={**confirmed, "marker_id": "old"}).status_code == 409
    for status in ("running", "unavailable"):
        outcome["state"] = status
        assert client.post(URL, json=confirmed).status_code == 409
        assert app_state.state["pr_reviews"][KEY]["local_hold"]["id"] == payload["marker_id"]

    outcome["state"] = "unknown"
    claim = pr_panel_receipts.review_claim_id(REPO, NUMBER)
    assert fix_engine._claim_issue(claim)
    try:
        assert client.post(URL, json=confirmed).status_code == 409
    finally:
        fix_engine._release_issue(claim)
    assert client.post(URL, json=confirmed).status_code == 200
    assert not local_requests.pending(pr_panel_receipts.panel_scope(REPO, NUMBER, 1))
    assert local_requests.pending(pr_panel_receipts.panel_scope(REPO, NUMBER, 2))
    assert pr_panel_receipts.preflight(REPO, NUMBER, "head")
    assert app_state.state["pr_reviews"][KEY]["local_hold"]["panel"] == 2


def test_panel_api_owner_write_failure_keeps_hold_until_explicit_retry(held_panels):
    """A crash between receipt removal and owner save cannot silently clear a hold."""
    client, payload, _, disk = held_panels
    confirmed = {**payload, "request_stopped": True}
    disk["fail"] = True
    assert client.post(URL, json=confirmed).status_code == 409
    assert app_state.state["pr_reviews"][KEY]["local_hold"]["id"] == payload["marker_id"]
    disk["fail"] = False
    assert pr_panel_receipts.preflight(REPO, NUMBER, "head")
    assert app_state.state["pr_reviews"][KEY]["local_hold"]["id"] == payload["marker_id"]
    assert client.post(URL, json=confirmed).status_code == 200
    assert local_requests.pending(pr_panel_receipts.panel_scope(REPO, NUMBER, 2))
