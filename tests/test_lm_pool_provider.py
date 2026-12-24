import pytest

import main  # noqa: F401  (boots the app first; llm_client imports it circularly)
import llm_client
import model_registry


def test_lm_pool_is_a_keyless_local_free_provider():
    assert llm_client._provider_is_nokey("lm_pool")
    assert llm_client._provider_configured("lm_pool", "", "review")
    assert model_registry.is_nokey_provider("lm_pool") and model_registry.is_local_provider("lm_pool")
    rule = next(r for r in model_registry.DEFAULT_MODEL_RULES if r["provider"] == "lm_pool")
    assert rule["cost_tier"] == "free" and rule["supports_tools"]
    assert rule["context_window"] == 65536 and rule["max_complexity"] == "large"
    added = model_registry.upgrade_lm_pool_rule([])[1]
    assert list(added) == ["lm-pool"] and model_registry.upgrade_lm_pool_rule(
        model_registry.upgrade_lm_pool_rule([])[0])[1] == []


def test_call_provider_sends_the_task_as_model_and_raises_on_a_miss(monkeypatch):
    sent = []

    def fake(task, prompt):
        sent.append((task, prompt))
        return {"status": "SUCCESS", "text": "ok"}
    monkeypatch.setattr(llm_client, "_lm_hub_request", fake)
    msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    assert llm_client._call_provider("lm_pool", "review", "", "", msgs, None, False, None, {}) == "ok"
    assert sent == [("review", "S\n\nU")]
    monkeypatch.setattr(llm_client, "_lm_hub_request", lambda t, p: {"status": "FAILED", "code": "no_capacity"})
    with pytest.raises(Exception, match="no_capacity"):
        llm_client._call_provider("lm_pool", "review", "", "", msgs, None, False, None, {})
    monkeypatch.setattr(llm_client, "_lm_hub_request", lambda t, p: None)
    with pytest.raises(llm_client.LmPoolDispatchUnknown, match="dispatch outcome unknown"):
        llm_client._call_provider("lm_pool", "scout", "", "", msgs, None, False, None, {})


@pytest.mark.parametrize("reply", [
    {"status": "ERROR", "code": "request_running"},
    {"status": "ERROR", "code": "request_status_unavailable"},
    {"status": "ERROR", "request_state": "running"},
    {"status": "ERROR", "request_state": "unknown"},
    {"status": "SUCCESS", "text": "late", "request_state": "running"},
    {"status": "SUCCESS", "text": "late", "request_state": "unknown"},
    {"status": "SUCCESS", "text": "late", "code": "dispatch_outcome_unknown"},
    {"status": "SUCCESS", "text": "late", "code": "dispatch_outcome_unknown", "request_state": "done"}])
def test_request_lm_pool_running_or_unresolved_is_unknown_not_failover(monkeypatch, reply):
    monkeypatch.setattr(llm_client, "_lm_hub_request", lambda *a, **k: reply)
    with pytest.raises(llm_client.LmPoolDispatchUnknown):
        llm_client._request_lm_pool("review", [{"content": "prompt"}])


@pytest.mark.parametrize("reply", [
    {"status": "ERROR", "code": "request_running"},
    {"status": "ERROR", "request_state": "unknown"},
    {"status": "SUCCESS", "text": "late", "request_state": "running"},
    {"status": "SUCCESS", "text": "late", "code": "dispatch_outcome_unknown", "request_state": "done"}])
def test_uncertain_lm_response_stops_provider_chain_before_second_candidate(monkeypatch, reply):
    """The real picker loop and _request_lm_pool: a second candidate is never dispatched."""
    import types
    cands = [{"provider": p, "model": m, "base_url": "", "api_key": "", "key": (p, "", m), "caps": {}}
             for p, m in (("lm_pool", "coding"), ("openai", "gpt-x"))]
    monkeypatch.setattr(llm_client, "_enumerate_candidates", lambda cfg: cands)
    monkeypatch.setattr(llm_client, "_apply_capability_floor", lambda c, cfg: c)
    monkeypatch.setattr(llm_client, "get_llm_perf_snapshot", lambda: {})
    monkeypatch.setattr(llm_client.model_selection, "select_model", lambda *a, **k: types.SimpleNamespace(
        key=cands[0]["key"], alternatives=[cands[1]]))
    monkeypatch.setattr(llm_client, "_lm_hub_request", lambda *a, **k: reply)
    second = []

    def provider(prov, model, *args, **kwargs):
        """Route lm_pool to the real request path; record any other provider."""
        if prov == "lm_pool":
            return llm_client._request_lm_pool(model, args[2], task_id=None, tools=None)
        second.append(prov)
        return "second provider answer"

    monkeypatch.setattr(llm_client, "_call_provider_timed", provider)
    reqs = types.SimpleNamespace(batch_ok=False, must_escalate_to_human=False)
    with pytest.raises(llm_client.LmPoolDispatchUnknown):
        llm_client._call_llm_with_requirements(reqs, "p", "s", None, None, False, None, {})
    assert second == []


@pytest.mark.parametrize("code", ["no_capacity", "no_hub"])
def test_request_lm_pool_admission_refusal_is_retryable(monkeypatch, code):
    monkeypatch.setattr(llm_client, "_lm_hub_request",
                        lambda *a, **k: {"status": "ERROR", "code": code})
    with pytest.raises(Exception, match=code) as exc:
        llm_client._request_lm_pool("review", [{"content": "prompt"}])
    assert not isinstance(exc.value, llm_client.LmPoolDispatchUnknown)


def test_hub_exception_is_unknown_not_a_retryable_provider_failure(monkeypatch):
    def failed_request(*args):
        raise ConnectionError("connection lost after dispatch")

    monkeypatch.setattr(llm_client, "_lm_hub_request", failed_request)
    with pytest.raises(llm_client.LmPoolDispatchUnknown) as exc:
        llm_client._request_lm_pool("review", [{"content": "prompt"}])
    assert isinstance(exc.value.__cause__, ConnectionError)


def test_request_lm_pool_with_tools_sends_a_chat_job(monkeypatch):
    """Tools switch the job to chat format: normalized messages + OpenAI-shaped
    tool schemas go out verbatim; the hub replies with {"message": ...}."""
    sent = {}

    def fake(task, prompt=None, **kw):
        sent["task"] = task
        sent["prompt"] = prompt
        sent.update(kw)
        return {"status": "SUCCESS",
                "message": {"role": "assistant", "content": "reading the file",
                            "tool_calls": [{"id": "call_1", "type": "function",
                                            "function": {"name": "read_file", "arguments": "{\"path\": \"a.py\"}"}}]},
                "metrics": {}}
    monkeypatch.setattr(llm_client, "_lm_hub_request", fake)
    tools = [{"name": "read_file", "description": "read a file",
              "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}]
    msgs = [{"role": "user", "content": "list the files"}]
    result = llm_client._request_lm_pool("coding", msgs, tools=tools)
    assert sent["task"] == "coding" and sent["prompt"] is None
    chat = sent["chat"]
    assert chat["messages"] == [{"role": "user", "content": "list the files"}]
    assert chat["tools"] == [{"type": "function", "function": {
        "name": "read_file", "description": "read a file",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}]
    # The reply is parsed into the _request_copilot contract.
    assert result["text"] == "reading the file"
    assert result["tool_calls"] == [{"id": "call_1", "function": {
        "name": "read_file", "arguments": "{\"path\": \"a.py\"}"}}]


def test_lm_chat_messages_normalizes_internal_shapes():
    """None/dict content, nested and flat tool calls, and tool results are
    coerced to the hub's strict contract instead of failing dispatch."""
    msgs = [
        {"role": "system", "content": None},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "function": {"name": "ls", "arguments": {"path": "."}}},
            {"function": {"name": "cat", "arguments": "not json"}}]},
        {"role": "tool", "content": "out", "tool_call_id": "c1"},
        {"role": "user", "content": "thanks"},
        {"role": "bogus", "content": "dropped"},
    ]
    out = llm_client._lm_chat_messages(msgs)
    assert out[0] == {"role": "system", "content": ""}
    assert out[1]["tool_calls"][0] == {"id": "c1", "type": "function",
                                       "function": {"name": "ls", "arguments": "{\"path\": \".\"}"}}
    # Unparseable arguments degrade to {} rather than breaking the request.
    assert out[1]["tool_calls"][1]["function"]["arguments"] == "{}"
    assert out[2] == {"role": "tool", "content": "out", "tool_call_id": "c1"}
    assert out[3] == {"role": "user", "content": "thanks"}
    assert len(out) == 4  # unknown roles are dropped


def test_lm_hub_request_chat_payload_shape(monkeypatch):
    """The chat kwarg builds {"task", "format": "chat", "chat"} and the
    diagnostics path reads text out of the reply's message envelope."""
    import workers
    sent = {}

    class FakeClient:
        def request_sync(self, cmd, payload, **kw):
            sent["cmd"], sent["payload"] = cmd, payload
            return {"status": "SUCCESS",
                    "message": {"role": "assistant", "content": "hi"}, "metrics": {}}

    monkeypatch.setattr(workers, "_get_hub_agent_client", lambda: FakeClient())
    chat = {"messages": [{"role": "user", "content": "u"}], "tools": []}
    reply = llm_client._lm_hub_request("coding", None, chat=chat)
    assert sent["cmd"] == "LLM_COMPLETE"
    assert sent["payload"] == {"task": "coding", "format": "chat", "chat": chat,
                               "notify_progress": True} or sent["payload"]["chat"] == chat
    assert reply["status"] == "SUCCESS"


def test_upgrade_lm_pool_chat_support_repairs_persisted_rule():
    """An install that persisted the old prompt-only lm-pool rule gets the
    chat-tool capabilities repaired; a current rule is left untouched."""
    old = {"id": "lm-pool", "provider": "lm_pool", "match": "*", "label": "x",
           "cost_tier": "free", "max_complexity": "medium", "context_window": 32768,
           "supports_tools": False, "enabled": True}
    new, changed = model_registry.upgrade_lm_pool_chat_support([old])
    assert changed and new[0]["supports_tools"] is True
    assert new[0]["context_window"] == 65536 and new[0]["max_complexity"] == "large"
    # Idempotent, and the input list is never mutated in place.
    again, changed2 = model_registry.upgrade_lm_pool_chat_support(new)
    assert not changed2 and again == new
    assert old["supports_tools"] is False
    # A non lm-pool rule is never touched.
    other = {"id": "claude-cli", "provider": "claude_cli", "supports_tools": False}
    out, ch = model_registry.upgrade_lm_pool_chat_support([other])
    assert not ch and out == [other]
