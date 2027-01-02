"""Tests for the LM-pool busy-overflow path: a busy/queued LM pool must raise
LmPoolBusy (NOT an LmPoolUnavailable) so the picker chain overflows to the free
cloud seats (NVIDIA NIM / OpenRouter :free) instead of waiting in the hub queue.

Covers: the exception taxonomy, _lm_hub_request's queue budget, _request_lm_pool's
busy classification, _lm_try/lm_complete's overflow signals, _try_candidate's
cooldown trip, and the end-to-end picker chain overflow.
"""

import sys
import time
import types
from unittest.mock import patch

import pytest

import main  # noqa: F401  (ab modules expect main imported first)
import llm_client
import model_selection


def _fake_workers(client):
    """A sys.modules stand-in for workers exposing the fake hub client."""
    mod = types.ModuleType("workers")
    mod._get_hub_agent_client = lambda: client
    return mod


class _BusyClient:
    """Fake hub client that reports a queued heartbeat then blocks past any budget."""

    def __init__(self, hold_s=3.0, then_running=False):
        self.hold_s = hold_s
        self.then_running = then_running

    def request_sync(self, req_type, data, timeout=20.0, report_failure=False, *,
                     on_progress=None, max_total_timeout=None):
        if callable(on_progress):
            on_progress({"state": "queued", "position": 1, "queued": 1, "waited_s": 0.0})
            if self.then_running:
                on_progress({"state": "running", "model": "qwen", "waited_s": 0.4})
                time.sleep(max(0.0, self.hold_s - 0.4))
                return {"status": "SUCCESS", "text": "DONE"}
        time.sleep(self.hold_s)
        return {"status": "SUCCESS", "text": "DONE"}


def test_lm_pool_busy_is_not_pool_unavailable():
    """LmPoolBusy must NOT be an LmPoolUnavailable: pool-only guards must not
    swallow it, and the picker must be free to overflow past it."""
    assert issubclass(llm_client.LmPoolBusy, Exception)
    assert not issubclass(llm_client.LmPoolBusy, llm_client.LmPoolUnavailable)
    assert not issubclass(llm_client.LmPoolBusy, (llm_client.LmPoolDeferred,
                                                  llm_client.LmPoolDispatchUnknown))


@pytest.mark.parametrize("code", ["no_capacity", "pool_busy", "request_running",
                                  "429 too many requests", "503 pool overloaded"])
def test_request_lm_pool_raises_busy_on_busy_reply(code, monkeypatch):
    """Busy admission refusals / throttles classify as LmPoolBusy, not generic misses."""
    client = _ReplyClient({"status": "ERROR", "code": code})
    monkeypatch.setitem(sys.modules, "workers", _fake_workers(client))
    with pytest.raises(llm_client.LmPoolBusy):
        llm_client._request_lm_pool("coding", [{"role": "user", "content": "hi"}])


class _ReplyClient:
    """Fake hub client answering one canned reply."""

    def __init__(self, reply):
        self.reply = reply

    def request_sync(self, req_type, data, timeout=20.0, report_failure=False, *,
                     on_progress=None, max_total_timeout=None):
        return self.reply


def test_request_lm_pool_keeps_generic_miss_for_other_codes(monkeypatch):
    """A non-busy error code (e.g. not_configured) stays a plain unavailable miss."""
    client = _ReplyClient({"status": "ERROR", "code": "not_configured"})
    monkeypatch.setitem(sys.modules, "workers", _fake_workers(client))
    with pytest.raises(Exception) as exc_info:
        llm_client._request_lm_pool("coding", [{"role": "user", "content": "hi"}])
    assert not isinstance(exc_info.value, (llm_client.LmPoolBusy,
                                           llm_client.LmPoolUnavailable))


def test_request_lm_pool_propagates_busy_and_wraps_other_errors(monkeypatch):
    """LmPoolBusy from the dispatch wait propagates typed; other errors stay unknown."""

    class _RaisingClient:
        def __init__(self, exc):
            self.exc = exc

        def request_sync(self, req_type, data, timeout=20.0, report_failure=False, **kw):
            raise self.exc

    busy = _RaisingClient(llm_client.LmPoolBusy("queued past budget"))
    monkeypatch.setitem(sys.modules, "workers", _fake_workers(busy))
    with pytest.raises(llm_client.LmPoolBusy):
        llm_client._request_lm_pool("coding", [{"role": "user", "content": "hi"}])

    other = _RaisingClient(RuntimeError("transport blew up"))
    monkeypatch.setitem(sys.modules, "workers", _fake_workers(other))
    with pytest.raises(llm_client.LmPoolDispatchUnknown):
        llm_client._request_lm_pool("coding", [{"role": "user", "content": "hi"}])


def test_lm_hub_request_queue_budget_overflows_to_busy(monkeypatch):
    """A job still queued past LM_POOL_QUEUE_WAIT_S raises LmPoolBusy instead of
    idling on the hub wait."""
    monkeypatch.setattr(llm_client, "_lm_pool_queue_wait_s", lambda: 0.2)
    client = _BusyClient(hold_s=5.0)
    monkeypatch.setitem(sys.modules, "workers", _fake_workers(client))
    started = time.monotonic()
    with pytest.raises(llm_client.LmPoolBusy):
        llm_client._lm_hub_request("coding", "fix bug")
    # The budget (0.2s) plus one poll slice fired well before the 5s hold.
    assert time.monotonic() - started < 3.0


def test_lm_hub_request_running_state_ends_queue_budget(monkeypatch):
    """Once the hub reports the job RUNNING, the queue budget no longer applies."""
    monkeypatch.setattr(llm_client, "_lm_pool_queue_wait_s", lambda: 0.2)
    client = _BusyClient(hold_s=1.0, then_running=True)
    monkeypatch.setitem(sys.modules, "workers", _fake_workers(client))
    reply = llm_client._lm_hub_request("coding", "fix bug")
    assert reply == {"status": "SUCCESS", "text": "DONE"}


def test_lm_hub_request_without_progress_support_is_unchanged(monkeypatch):
    """A client without on_progress support never reports queued, so the wait
    runs to the reply exactly as before (no budget fires)."""
    monkeypatch.setattr(llm_client, "_lm_pool_queue_wait_s", lambda: 0.2)

    class _PlainClient:
        def request_sync(self, req_type, data, timeout=20.0, report_failure=False):
            time.sleep(0.3)
            return {"status": "SUCCESS", "text": "OK"}

    monkeypatch.setitem(sys.modules, "workers", _fake_workers(_PlainClient()))
    reply = llm_client._lm_hub_request("coding", "fix bug")
    assert reply == {"status": "SUCCESS", "text": "OK"}


def test_lm_try_reports_pool_busy_typed(monkeypatch):
    """_lm_try maps an LmPoolBusy dispatch to (None, "pool_busy"), not unknown."""
    def _busy(*a, **kw):
        raise llm_client.LmPoolBusy("queued past budget")

    monkeypatch.setattr(llm_client, "_lm_hub_request", _busy)
    assert llm_client._lm_try("coding", "hi") == (None, "pool_busy")


def test_lm_complete_overflows_on_busy_and_defer_local_raises(monkeypatch):
    """lm_complete returns None on a busy pool (picker overflow); a defer_local
    caller gets the typed LmPoolBusy signal instead."""
    monkeypatch.setattr(llm_client, "_lm_try",
                        lambda *a, **kw: (None, "pool_busy"))
    assert llm_client.lm_complete("fix", "prompt", "sys", {}, defer_local=False) is None
    with pytest.raises(llm_client.LmPoolBusy):
        llm_client.lm_complete("fix", "prompt", "sys", {}, defer_local=True)


def _lm_candidate():
    return {"key": "lm_pool||coding", "provider": "lm_pool", "model": "coding",
            "base_url": "", "api_key": "", "caps": {}, "rpm": None}


def _nvidia_candidate():
    return {"key": "nvidia||nim-model", "provider": "nvidia", "model": "nim-model",
            "base_url": "https://integrate.api.nvidia.com/v1", "api_key": "k",
            "caps": {"supports_tools": True}, "rpm": 40}


def test_try_candidate_busy_trips_cooldown_and_overflows(monkeypatch):
    """A busy LM-pool candidate returns (None, LmPoolBusy) so the chain walks on,
    and trips a short cooldown so the picker does not re-queue behind it."""
    def _raise_busy(*a, **kw):
        raise llm_client.LmPoolBusy("queued past budget")

    monkeypatch.setattr(llm_client, "_call_provider_timed", _raise_busy)
    cand = _lm_candidate()
    result, err = llm_client._try_candidate(cand, [{"role": "user", "content": "hi"}],
                                            None, False, None, {})
    assert result is None
    assert isinstance(err, llm_client.LmPoolBusy)
    assert llm_client._cb_remaining(llm_client._MODEL_RATE_CB, cand["key"]) > 0


def test_picker_chain_overflows_busy_pool_to_nvidia(monkeypatch):
    """End-to-end: with lm_pool ranked first, a busy pool overflows the chain to
    the NVIDIA candidate instead of failing the call."""
    lm_cand, nvidia_cand = _lm_candidate(), _nvidia_candidate()

    def _raise_busy(provider, *a, **kw):
        if provider == "lm_pool":
            raise llm_client.LmPoolBusy("queued past budget")
        return "hello from nvidia"

    monkeypatch.setattr(llm_client, "_enumerate_candidates", lambda config: [lm_cand, nvidia_cand])
    monkeypatch.setattr(llm_client, "get_llm_perf_snapshot", lambda: {})
    monkeypatch.setattr(llm_client, "_call_provider_timed", _raise_busy)
    monkeypatch.setattr(
        model_selection, "select_model",
        lambda *a, **kw: types.SimpleNamespace(key=lm_cand["key"],
                                               alternatives=[nvidia_cand]))
    used = {}
    result = llm_client.call_llm(
        "hi", requirements=model_selection.LlmRequirements(), config={},
        used_model_out=used)
    assert result == "hello from nvidia"
    assert used.get("provider") == "nvidia"


def test_lm_busy_signal_classification():
    """The busy-code classifier covers admission refusals and 429/503 markers
    but not unrelated codes."""
    assert llm_client._lm_busy_signal("no_capacity")
    assert llm_client._lm_busy_signal("request_running")
    assert llm_client._lm_busy_signal("hub 429 throttled")
    assert llm_client._lm_busy_signal("503")
    assert not llm_client._lm_busy_signal("not_configured")
    assert not llm_client._lm_busy_signal("invalid_request")
    assert not llm_client._lm_busy_signal(None)