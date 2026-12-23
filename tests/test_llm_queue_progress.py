"""Tests for LabManager LLM HUB_PROGRESS queue notifications in AppBuilder."""

import asyncio
import json
import types
from unittest.mock import patch

import pytest

import main  # noqa: F401  (ab modules expect main imported first)
import app_state
import hub_agent
import llm_client
import local_requests
import request_activity
import worker_activity

def _make_agent_client():
    """Construct a minimal HubAgentClient ready to send/receive framed messages."""
    client = hub_agent.HubAgentClient("wss://hub.example.test:443/ws/spoke", "ab", secret="s3cr3t")
    client._approved = True
    sent = []

    class _FakeWS:
        """Capture outbound signed frames for inspection."""

        async def send(self, raw):
            """Record the decoded outer message dict."""
            _, body = hub_agent.split_frame(raw)
            sent.append(json.loads(body))

    client._ws = _FakeWS()
    return client, sent


def test_hub_agent_progress_refreshes_idle_timeout_and_enforces_hard_cap():
    """HUB_PROGRESS frames keep a queued request alive past its idle timeout up to max_total_timeout."""

    async def _run():
        client, sent = _make_agent_client()
        seen = []

        async def _drive_hub():
            # Wait until request() transmits the signed HUB_REQUEST.
            while not sent:
                await asyncio.sleep(0.005)
            msg_id = sent[0]["header"]["message_id"]
            # Send 3 progress heartbeats spaced 0.06s apart (total 0.18s > idle timeout 0.14s, >2x gap per tick).
            for pos in (3, 2, 1):
                await asyncio.sleep(0.06)
                await client._handle_message({
                    "header": {"message_id": f"p-{pos}"},
                    "payload": {
                        "type": "HUB_PROGRESS",
                        "data": {"correlation_id": msg_id, "state": "queued", "position": pos, "queued": 3},
                    },
                })
            await asyncio.sleep(0.04)
            await client._handle_message({
                "header": {"message_id": "r-1"},
                "payload": {
                    "type": "HUB_RESPONSE",
                    "data": {"correlation_id": msg_id, "result": {"status": "SUCCESS", "text": "OK"}},
                },
            })

        driver = asyncio.create_task(_drive_hub())
        reply = await client.request(
            "LLM_COMPLETE", {"task": "coding", "prompt": "hi", "notify_progress": True},
            timeout=0.14, on_progress=seen.append, max_total_timeout=1.0,
        )
        await driver
        assert reply == {"status": "SUCCESS", "text": "OK"}
        assert [item["position"] for item in seen] == [3, 2, 1]
        assert not client._pending and not client._progress_callbacks and not client._progress_events

        # A silent hub (no HUB_PROGRESS) still times out at the idle timeout.
        with pytest.raises(asyncio.TimeoutError):
            await client.request(
                "LLM_COMPLETE", {"task": "coding", "prompt": "silent"},
                timeout=0.05, on_progress=lambda _d: None, max_total_timeout=0.5,
            )

        # Even continuous heartbeats cannot exceed max_total_timeout.
        sent.clear()

        async def _spam_heartbeats():
            while not sent:
                await asyncio.sleep(0.005)
            msg_id = sent[0]["header"]["message_id"]
            for i in range(10):
                await asyncio.sleep(0.025)
                if msg_id not in client._pending:
                    break
                await client._handle_message({
                    "header": {"message_id": f"s-{i}"},
                    "payload": {"type": "HUB_PROGRESS", "data": {"correlation_id": msg_id, "state": "queued"}},
                })

        spammer = asyncio.create_task(_spam_heartbeats())
        with pytest.raises(asyncio.TimeoutError):
            await client.request(
                "LLM_COMPLETE", {"task": "coding", "prompt": "forever"},
                timeout=0.08, on_progress=lambda _d: None, max_total_timeout=0.14,
            )
        await spammer
        assert not client._pending

    asyncio.run(_run())


def test_hub_progress_callback_error_and_unknown_id_do_not_break_receive_loop():
    """Faulty progress callbacks and unknown correlation IDs are safely ignored."""

    async def _run():
        client, sent = _make_agent_client()

        def _bad_cb(_info):
            raise RuntimeError("boom")

        async def _drive():
            while not sent:
                await asyncio.sleep(0.005)
            msg_id = sent[0]["header"]["message_id"]
            await client._handle_message({
                "header": {"message_id": "u-1"},
                "payload": {"type": "HUB_PROGRESS", "data": {"correlation_id": "unknown-id", "state": "queued"}},
            })
            await client._handle_message({
                "header": {"message_id": "p-1"},
                "payload": {"type": "HUB_PROGRESS", "data": {"correlation_id": msg_id, "state": "queued"}},
            })
            await client._handle_message({
                "header": {"message_id": "r-1"},
                "payload": {"type": "HUB_RESPONSE", "data": {"correlation_id": msg_id, "result": {"status": "SUCCESS"}}},
            })

        driver = asyncio.create_task(_drive())
        reply = await client.request(
            "LLM_COMPLETE", {"task": "coding", "prompt": "hi"},
            timeout=0.5, on_progress=_bad_cb, max_total_timeout=1.0,
        )
        await driver
        assert reply == {"status": "SUCCESS"}

    asyncio.run(_run())


def test_lm_hub_request_opts_in_and_updates_mission_control_step(monkeypatch):
    """_lm_hub_request sends notify_progress=True on capable clients and updates app_state.set_task_step."""
    steps = []
    sent = []

    class _ProgressClient:
        """Fake HubAgentClient supporting on_progress + max_total_timeout."""

        def request_sync(self, req_type, data, timeout=20.0, report_failure=False, *,
                         on_progress=None, max_total_timeout=None):
            sent.append((req_type, dict(data), timeout, max_total_timeout))
            if callable(on_progress):
                on_progress({"state": "queued", "position": 2, "queued": 4, "waited_s": 0.0})
                on_progress({"state": "running", "model": "qwen3.6-coder", "waited_s": 12.0})
            return {"status": "SUCCESS", "text": "DONE"}

    workers_mod = types.ModuleType("workers")
    workers_mod._get_hub_agent_client = lambda: _ProgressClient()
    monkeypatch.setattr(app_state, "set_task_step", lambda tid, step=None, **kw: steps.append((tid, step)))

    with patch.dict("sys.modules", {"workers": workers_mod}):
        reply = llm_client._lm_hub_request("coding", "fix bug", task_id="PRReview")

    assert reply["status"] == "SUCCESS"
    assert sent[0][0] == "LLM_COMPLETE"
    assert sent[0][1]["notify_progress"] is True
    assert sent[0][3] == llm_client.LM_COMPLETE_TIMEOUT_S + 3600
    assert steps == [
        ("PRReview", "Waiting on LabManager LLM (coding); queue rank unconfirmed"),
        ("PRReview", "Assigned on LabManager LLM (coding); execution unconfirmed"),
    ]


@pytest.mark.parametrize("extra", [
    {"queue_scope": "tenant", "queue_age_s": 32.5},
    {"worker_state": "executing", "worker_name": "GPU North", "model": "qwen",
     "worker_age_s": 48.0},
])
def test_local_requests_keeps_receipt_key_stable_and_forwards_status_queue_progress(monkeypatch, tmp_path, extra):
    """local_requests.complete adds notify_progress only on the wire and forwards status queue_state."""
    monkeypatch.setattr(local_requests, "PATH", str(tmp_path / "local_requests.json"))
    events = []
    sent_wire = []

    class _Hub:
        """First call times out (unknown outcome), second call answers status with live queue_state."""

        def __init__(self):
            self.calls = 0

        def request_sync(self, req_type, data, timeout=20.0, report_failure=False, *,
                         on_progress=None, max_total_timeout=None):
            self.calls += 1
            sent_wire.append((dict(data), on_progress is not None, max_total_timeout))
            if self.calls == 1:
                return {"status": "ERROR", "code": "dispatch_outcome_unknown"}
            return {
                "status": "ERROR", "code": "request_running", "request_state": "running",
                "queue_state": "running" if "worker_state" in extra else "queued",
                "position": 1, "queued": 2, "waited_s": 10.0,
                **extra,
            }

    hub = _Hub()
    payload = {"task": "coding", "prompt": "hello"}
    r1 = local_requests.complete(hub, payload, "issue-42", 30, on_progress=events.append, max_total_timeout=90)
    assert r1["code"] == "dispatch_outcome_unknown"
    assert sent_wire[0][0]["notify_progress"] is True
    assert sent_wire[0][1] is True and sent_wire[0][2] == 90

    # Second call with the same logical payload hits the existing receipt and queries status (no replay).
    r2 = local_requests.complete(hub, payload, "issue-42", 30, on_progress=events.append, max_total_timeout=90)
    assert r2["code"] == "request_running"
    assert sent_wire[1][0]["operation"] == "status"
    assert events == [{
        "state": "running" if "worker_state" in extra else "queued",
        "task": "coding", "request_id": sent_wire[0][0]["request_id"],
        "queued": 2, "waited_s": 10.0,
        **extra,
    }]


def test_lm_hub_request_keeps_cached_proof_for_a_client_without_progress_support(monkeypatch, tmp_path):
    """A client that cannot stream progress still hands status proof to the pool; request_running keeps it."""
    monkeypatch.setattr(local_requests, "PATH", str(tmp_path / "local_requests.json"))
    monkeypatch.setattr(request_activity.config_store, "load_config", dict)
    monkeypatch.setattr(worker_activity, "_ROWS", {})
    monkeypatch.setattr(worker_activity, "_TOKENS", {})

    class _PlainClient:
        """Old client without on_progress: the first wire call is unknown, the next is a status reply."""

        def __init__(self):
            self.calls = 0

        def request_sync(self, req_type, data, timeout=20.0, report_failure=False):
            """Answer as the hub would; the status reply carries a live executing age."""
            self.calls += 1
            if self.calls == 1:
                return {"status": "ERROR", "code": "dispatch_outcome_unknown"}
            return {"status": "ERROR", "code": "request_running", "request_state": "running",
                    "queue_state": "running", "worker_state": "executing", "worker_name": "GPU North",
                    "model": "qwen", "worker_age_s": 4.0}

    client = _PlainClient()
    workers_mod = types.ModuleType("workers")
    workers_mod._get_hub_agent_client = lambda: client
    with patch.dict("sys.modules", {"workers": workers_mod}):
        llm_client._lm_hub_request("coding", "fix bug", request_scope="o/r#7")
        reply = llm_client._lm_hub_request("coding", "fix bug", request_scope="o/r#7")

    assert reply == {"status": "ERROR", "code": "request_running"}
    summary = worker_activity.summary(worker_activity.snapshot(), {"o/r#7"})
    assert summary["executing"] == 1 and summary["entries"][0]["worker_name"] == "GPU North"
