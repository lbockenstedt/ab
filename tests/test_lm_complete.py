"""lm_complete tries the LM hub only for mapped, prompt-only work and falls through on any miss."""
import ast
import sys
import threading
import time as _time
import types
from pathlib import Path
from unittest.mock import patch

import json

import pytest

def _load(client):
    """Exec lm_complete and its map from llm_client.py with a fake hub client."""
    src = Path(__file__).resolve().parents[1].joinpath("llm_client.py").read_text(encoding="utf-8")
    segs = [ast.get_source_segment(src, n) for n in ast.parse(src).body
            if (isinstance(n, ast.FunctionDef) and n.name in ("lm_complete", "_lm_hub_request", "_lm_try", "lm_pool_only", "_fit_lm_prompt", "_lm_receipt_miss"))
            or (isinstance(n, ast.ClassDef) and n.name in ("LmPoolUnavailable", "LmPoolDeferred", "LmPoolDispatchUnknown"))
            or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in
                ("LM_COMPLETE_TIMEOUT_S", "DEFAULT_LM_TASKS", "LM_PROMPT_MAX_BYTES"))]
    workers = types.ModuleType("workers")
    workers._get_hub_agent_client = lambda: client
    ns = {"logger": types.SimpleNamespace(info=lambda *a, **k: None),
          "config_store": types.SimpleNamespace(ProcessedStoreError=type("ProcessedStoreError", (Exception,), {})),
          "threading": threading,
          "time": types.SimpleNamespace(monotonic=_time.monotonic, sleep=lambda s: None)}
    exec("\n".join(segs), ns)

    def run(*args, **kwargs):
        with patch.dict(sys.modules, {"workers": workers}):
            return ns["lm_complete"](*args, **kwargs)

    return run, ns


class _Client:
    """Records requests and returns a canned reply."""
    def __init__(self, reply):
        self.reply, self.sent = reply, []

    def request_sync(self, kind, data, timeout, report_failure=False):
        """Return the canned reply."""
        self.sent.append((kind, data))
        return self.reply


def test_success_uses_mapped_task_and_joins_system_prompt():
    client = _Client({"status": "SUCCESS", "text": " [] "})
    assert _load(client)[0]("identify_files", "p", "sys", {}) == " [] "
    assert client.sent == [("LLM_COMPLETE", {"task": "scout", "prompt": "sys\n\np"})]


def test_json_format_is_forwarded_without_trimming_structured_input():
    """Plain callers keep their payload; tool conversations explicitly request JSON."""
    client = _Client({"status": "SUCCESS", "text": '{"edits":[]}'})
    run, _ = _load(client)
    assert run("fix", '{"conversation":[]}', "sys", {}, response_format="json") == '{"edits":[]}'
    assert client.sent == [("LLM_COMPLETE", {
        "task": "coding", "prompt": 'sys\n\n{"conversation":[]}', "format": "json",
    })]
    with pytest.raises(ValueError, match="prompt budget"):
        run("fix", "x" * 160001, "sys", {}, response_format="json")
    assert len(client.sent) == 1


def test_fix_checkout_drives_local_tools_and_no_shell(tmp_path):
    """Production lm_complete, not just the adapter, completes a two-turn read."""
    (tmp_path / "app.py").write_text("VALUE = 42\n")

    class Client(_Client):
        """Feed one read call, then inspect its result before replying."""

        def request_sync(self, kind, data, **kwargs):
            """Record each JSON-only local inference turn."""
            self.sent.append((kind, data))
            assert data["format"] == "json"
            assert data["task"] == "coding"
            assert "repository agent" in data["prompt"]
            if len(self.sent) == 1:
                return {"status": "SUCCESS", "text": json.dumps({"tool_calls": [{
                    "function": {"name": "read_file", "arguments": {"path": "app.py"}},
                }]})}
            assert "VALUE = 42" in data["prompt"]
            return {"status": "SUCCESS", "text": '{"edits":[]}'}

    client = Client(None)
    run, _ = _load(client)
    assert json.loads(run("fix", "inspect the value", "sys", {},
                          repo_checkout_path=str(tmp_path))) == {"edits": []}
    assert len(client.sent) == 2


def test_fix_edit_profile_executes_pool_tool_turns_and_restores_checkout(tmp_path):
    """Pool requests carry each tool result and the final fix is not left applied."""
    (tmp_path / "app.py").write_text("VALUE = 1\n")
    replies = iter([
        {"tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "app.py"}}}]},
        {"path": "app.py", "search": "VALUE = 1", "replace": "VALUE = 2"},
        {"confidence": 0.9},
    ])

    class Client(_Client):
        """Return one local model reply per request."""
        def request_sync(self, kind, data, **kwargs):
            """Record the task and JSON format for every turn."""
            self.sent.append((kind, data))
            assert kind == "LLM_COMPLETE" and data["task"] == "coding" and data["format"] == "json"
            return {"status": "SUCCESS", "text": json.dumps(next(replies))}

    client = Client(None)
    run, _ = _load(client)
    result = json.loads(run("fix", "change the value", "sys", {},
                            repo_checkout_path=str(tmp_path), profile="fix_edit"))
    assert result["edits"] == [{"file": "app.py", "search": "VALUE = 1", "replace": "VALUE = 2"}]
    assert (tmp_path / "app.py").read_text() == "VALUE = 1\n"
    assert len(client.sent) == 3


def test_local_fix_full_rewrite_requires_source_read(tmp_path):
    """The legacy fixes map cannot bypass source inspection for existing files."""
    (tmp_path / "app.py").write_text("VALUE = 42\n")
    final = {"fixes": {"app.py": "VALUE = 43\n"}, "edits": []}

    class Client(_Client):
        """Return a premature rewrite, then read the file and retry."""

        def request_sync(self, kind, data, **kwargs):
            self.sent.append((kind, data))
            if len(self.sent) == 1:
                return {"status": "SUCCESS", "text": json.dumps(final)}
            if len(self.sent) == 2:
                return {"status": "SUCCESS", "text": json.dumps({"tool_calls": [{
                    "function": {"name": "read_file", "arguments": {"path": "app.py"}},
                }]})}
            return {"status": "SUCCESS", "text": json.dumps(final)}

    client = Client(None)
    run, _ = _load(client)
    assert json.loads(run("fix", "inspect", "", {}, repo_checkout_path=str(tmp_path))) == final
    assert len(client.sent) == 3


def test_long_tool_read_counts_as_source_inspection(tmp_path):
    """An executor-truncated read still supplies source, despite its incomplete JSON."""
    (tmp_path / "app.py").write_text("VALUE = 42\n" * 2000)
    final = {"edits": [{"file": "app.py", "search": "VALUE = 42", "replace": "VALUE = 43"}]}

    class Client(_Client):
        """Read a large file before returning the final edit."""

        def request_sync(self, kind, data, **kwargs):
            self.sent.append((kind, data))
            if len(self.sent) == 1:
                return {"status": "SUCCESS", "text": json.dumps({"tool_calls": [{
                    "function": {"name": "read_file", "arguments": {"path": "app.py"}},
                }]})}
            return {"status": "SUCCESS", "text": json.dumps(final)}

    client = Client(None)
    run, _ = _load(client)
    assert json.loads(run("fix", "inspect", "", {}, repo_checkout_path=str(tmp_path))) == final
    assert len(client.sent) == 2


@pytest.mark.parametrize("code", [
    "no_capacity", "no_hub", "request_running", "request_status_unavailable",
    "dispatch_outcome_unknown", "invalid_response"])
@pytest.mark.parametrize("after_read", [False, True])
def test_failed_tool_turn_never_replays_or_falls_through(tmp_path, code, after_read):
    """Queue capacity and preserve uncertain dispatch even when ordinary fallback is on."""
    class Client(_Client):
        """Optionally fail after a completed repository read."""

        def request_sync(self, kind, data, **kwargs):
            """Record turns without running any unknown work again."""
            if after_read and not self.sent:
                self.sent.append((kind, data))
                return {"status": "SUCCESS", "text": json.dumps({"tool_calls": [{
                    "function": {"name": "list_dir", "arguments": {"path": "."}},
                }]})}
            return super().request_sync(kind, data, **kwargs)

    client = Client({"status": "ERROR", "code": code})
    run, ns = _load(client)
    sleeps = []
    ns["time"].sleep = sleeps.append
    expected = (ns["LmPoolDeferred"] if code in (
                    "no_capacity", "no_hub", "request_running", "request_status_unavailable")
                else ns["LmPoolDispatchUnknown"] if code == "dispatch_outcome_unknown"
                else ns["LmPoolUnavailable"])
    with pytest.raises(expected):
        run("fix", "inspect", "", {"lm_pool_only": False}, repo_checkout_path=str(tmp_path))
    assert len(client.sent) == (2 if after_read else 1)
    assert sleeps == []


def test_local_tools_can_be_disabled_and_task_mapping_still_applies(tmp_path):
    """The rollback switch preserves prompt-only behavior, not cloud fallback."""
    client = _Client({"status": "SUCCESS", "text": "ordinary reply"})
    run, _ = _load(client)
    assert run("fix", "p", "s", {"LM_REPO_TOOLS": False},
               repo_checkout_path=str(tmp_path)) == "ordinary reply"
    assert client.sent == [("LLM_COMPLETE", {"task": "coding", "prompt": "s\n\np"})]
    assert run("fix", "p", "s", {"lm_llm_tasks": {}}, repo_checkout_path=str(tmp_path)) is None
    assert len(client.sent) == 1


def test_completion_diagnostics_are_safe_and_handle_old_peers():
    """Log stop, length and unknown without echoing untrusted output or metadata."""
    for reply, expected in (
        ({"status": "SUCCESS", "text": "private output",
          "metrics": {"done_reason": "stop", "eval_count": 12, "num_predict": 512}},
         ("outcome=success", "done_reason=stop", "'eval_count': 12")),
        ({"status": "ERROR", "code": "truncated_response",
          "metrics": {"done_reason": "length", "eval_count": 512, "num_predict": 512}},
         ("outcome=truncated_response", "done_reason=length", "'eval_count': 512")),
        ({"status": "SUCCESS", "text": "private output",
          "metrics": {"done_reason": "private secret", "eval_count": True, "extra": "private secret"}},
         ("done_reason=unknown", "metrics={}")),
        ({"status": "SUCCESS", "text": "private output"}, ("done_reason=unknown", "metrics={}")),
    ):
        client = _Client(reply)
        run, ns = _load(client)
        logs = []
        ns["logger"].info = lambda fmt, *args, logs=logs: logs.append(fmt % args)
        run("fix", "private prompt", "", {"lm_pool_only": False})
        line = next(line for line in logs if line.startswith("LM completion diagnostics"))
        assert all(value in line for value in expected)
        assert "private" not in line


def test_unmapped_disabled_and_failed_calls_fall_through_when_pool_only_is_off():
    client = _Client({"status": "ERROR", "code": "no_capacity"})
    fn = _load(client)[0]
    off = {"lm_pool_only": False}
    assert fn("identify_files", "p", "", off) is None
    assert fn("chat", "p", "", off) is None and len(client.sent) == 1
    assert fn("identify_files", "p", "", {"lm_llm_tasks": {}}) is None and len(client.sent) == 1
    assert _load(None)[0]("identify_files", "p", "", off) is None


def test_pool_only_waits_then_raises_and_never_returns_none():
    import pytest
    client = _Client({"status": "ERROR", "code": "no_capacity"})
    fn, ns = _load(client)
    with pytest.raises(ns["LmPoolUnavailable"]):
        fn("identify_files", "p", "", {"lm_pool_wait_s": 0})
    fn_none, ns_none = _load(None)
    with pytest.raises(ns_none["LmPoolUnavailable"]):
        fn_none("identify_files", "p", "", {"lm_pool_wait_s": 0})
    # A misconfigured hub raises at once instead of waiting.
    cfg = _Client({"status": "ERROR", "code": "not_configured"})
    fn_cfg, ns_cfg = _load(cfg)
    with pytest.raises(ns_cfg["LmPoolUnavailable"]):
        fn_cfg("identify_files", "p", "", {})
    assert len(cfg.sent) == 1


def test_oversized_prompt_is_trimmed_to_the_hub_limit():
    client = _Client({"status": "SUCCESS", "text": "ok"})
    _load(client)[0]("identify_files", "H" + "x" * 400000 + "T", None, {})
    sent = client.sent[0][1]["prompt"]
    assert len(sent.encode()) < 192 * 1024 and sent.startswith("H") and sent.endswith("T")


def test_busy_pool_is_retried_on_the_poll_interval_until_a_worker_frees():
    """A busy pool is polled every lm_pool_poll_s (default 15s), not every minute, and the job
    runs as soon as a worker answers."""
    replies = [{"status": "ERROR", "code": "no_capacity"}] * 2 + [{"status": "SUCCESS", "text": "done"}]

    class _Seq(_Client):
        def request_sync(self, kind, data, timeout, report_failure=False):
            self.sent.append((kind, data))
            return replies[len(self.sent) - 1]

    for cfg, wait in (({}, 15.0), ({"lm_pool_poll_s": 5}, 5.0)):
        client = _Seq(None)
        fn, ns = _load(client)
        sleeps = []
        ns["time"].sleep = sleeps.append
        assert fn("log_review", "p", "", cfg) == "done"
        assert sleeps == [wait, wait] and len(client.sent) == 3


def test_dispatch_outcome_unknown_raises_immediately_no_retry():
    """The direct call raises on an ambiguous dispatch without retrying or falling through."""
    import pytest
    replies = [{"status": "ERROR", "code": "dispatch_outcome_unknown"},
                {"status": "ERROR", "code": "dispatch_outcome_unknown"},
                {"status": "SUCCESS", "text": "should_not_reach"}]

    class _Seq(_Client):
        def request_sync(self, kind, data, timeout, report_failure=False):
            self.sent.append((kind, data))
            return replies[len(self.sent) - 1]

    for pool_only in (True, False):
        client = _Seq(None)
        fn, ns = _load(client)
        sleeps = []
        ns["time"].sleep = sleeps.append
        cfg = {"lm_pool_wait_s": 3600, "lm_pool_poll_s": 15, "lm_pool_only": pool_only}
        with pytest.raises(ns["LmPoolDispatchUnknown"]):
            fn("identify_files", "p", "", cfg)
        # Exactly one request: the initial attempt that raised.
        assert len(client.sent) == 1, f"pool_only={pool_only} should make exactly 1 request"
        assert len(sleeps) == 0, f"pool_only={pool_only} should not sleep"


def test_capacity_wait_can_be_deferred_without_sleeping_or_falling_back():
    import pytest
    for reply in ({"status": "ERROR", "code": "no_capacity"},
                  {"status": "ERROR", "code": "no_hub"}):
        client = _Client(reply)
        fn, ns = _load(client)
        with pytest.raises(ns["LmPoolDeferred"]):
            fn("fix", "p", "", {}, defer_local=True)
        assert len(client.sent) == 1


def test_empty_and_error_responses_retry_before_succeeding():
    replies = [{"status": "SUCCESS", "text": ""}, {"status": "ERROR", "code": "error"},
               {"status": "SUCCESS", "text": "fixed"}]

    class _Seq(_Client):
        def request_sync(self, kind, data, timeout, report_failure=False):
            self.sent.append((kind, data))
            return replies[len(self.sent) - 1]

    client = _Seq(None)
    fn, ns = _load(client)
    sleeps = []
    ns["time"].sleep = sleeps.append
    assert fn("fix", "p", "", {}, defer_local=True) == "fixed"
    assert len(client.sent) == 3
    assert sleeps == [15.0, 15.0]


def test_unresolved_local_request_with_pool_only_off_raises_after_one_request():
    """running/unavailable may mean a dispatched request, so there is no fallback or replay."""
    import pytest
    for code in ("request_running", "request_status_unavailable"):
        client = _Client({"status": "ERROR", "code": code})
        fn, ns = _load(client)
        sleeps = []
        ns["time"].sleep = sleeps.append
        with pytest.raises(ns["LmPoolDispatchUnknown"]):
            fn("fix", "p", "", {"lm_pool_only": False})
        assert len(client.sent) == 1, code
        assert sleeps == []


@pytest.mark.parametrize("code", ["request_running", "request_status_unavailable"])
def test_unresolved_request_without_receipt_scope_is_not_retried(code):
    """Without a durable scope, the same request cannot be safely polled or resent."""
    import pytest
    client = _Client({"status": "ERROR", "code": code})
    fn, ns = _load(client)
    sleeps = []
    ns["time"].sleep = sleeps.append
    with pytest.raises(ns["LmPoolDispatchUnknown"]):
        fn("fix", "p", "", {"lm_pool_wait_s": 3600})
    assert len(client.sent) == 1
    assert sleeps == []


def test_known_pre_dispatch_miss_still_falls_through_with_pool_only_off():
    """A confirmed no_hub dispatched nothing, so the normal chain may run."""
    client = _Client({"status": "ERROR", "code": "no_hub"})
    fn, _ = _load(client)
    assert fn("fix", "p", "", {"lm_pool_only": False}) is None
    assert len(client.sent) == 1


def test_missing_reply_is_unknown_not_replayed():
    import pytest
    client = _Client(None)
    fn, ns = _load(client)
    with pytest.raises(ns["LmPoolDispatchUnknown"]):
        fn("fix", "p", "", {"lm_pool_only": False})
    assert len(client.sent) == 1


@pytest.mark.parametrize("reply, code", [
    ({"status": "SUCCESS", "text": "stale", "request_state": "running"}, "request_running"),
    ({"status": "SUCCESS", "text": "stale", "request_state": "unavailable"}, "request_status_unavailable"),
    ({"status": "SUCCESS", "text": "stale", "request_state": "unknown"}, "dispatch_outcome_unknown"),
    ({"status": "SUCCESS", "text": "stale", "request_state": "accepted"}, "dispatch_outcome_unknown"),
    ({"status": "SUCCESS", "text": "stale", "request_state": None}, "dispatch_outcome_unknown"),
    ({"status": "SUCCESS", "text": "stale", "request_state": "done", "code": "dispatch_outcome_unknown"},
     "dispatch_outcome_unknown"),
    ({"status": "SUCCESS", "text": "stale", "code": "dispatch_outcome_unknown"}, "dispatch_outcome_unknown"),
    ({"status": "SUCCESS", "text": "stale", "code": "no_hub"}, "dispatch_outcome_unknown"),
    ({"status": "SUCCESS", "text": "stale", "code": "request_running"}, "request_running"),
    ({"status": "SUCCESS", "text": "stale", "code": "request_status_unavailable"},
     "request_status_unavailable"),
    ({"status": "ERROR", "code": "no_hub", "request_state": "running"}, "request_running"),
    ({"status": "ERROR", "code": "no_hub", "request_state": "unavailable"},
     "request_status_unavailable"),
])
def test_success_receipt_that_is_not_settled_is_never_accepted(reply, code):
    """A SUCCESS reply counts as a result only with a terminal done state, or none from a legacy peer."""
    _, ns = _load(None)
    ns["_lm_hub_request"] = lambda *args, **kwargs: reply
    assert ns["_lm_try"]("scout", "p") == (None, code)


def test_success_receipt_accepts_terminal_done_and_legacy_no_state():
    """Done and an absent request_state both keep the existing text result."""
    _, ns = _load(None)
    for reply in ({"status": "SUCCESS", "text": "ok", "request_state": "done"},
                  {"status": "SUCCESS", "text": "ok"}):
        ns["_lm_hub_request"] = lambda *args, _reply=reply, **kwargs: _reply
        assert ns["_lm_try"]("scout", "p") == ("ok", None)


def test_running_success_receipt_is_deferred_not_returned_as_text():
    """A running receipt with stale text is not the result: a deferrable local job waits."""
    import pytest
    client = _Client({"status": "SUCCESS", "text": "stale", "request_state": "running"})
    fn, ns = _load(client)
    with pytest.raises(ns["LmPoolDeferred"]):
        fn("fix", "p", "", {}, defer_local=True)
    assert len(client.sent) == 1


def test_contradictory_success_receipt_is_unknown_and_never_replayed():
    """SUCCESS with dispatch_outcome_unknown is unknown even with fallback on: no replay, no cloud."""
    import pytest
    client = _Client({"status": "SUCCESS", "text": "stale", "code": "dispatch_outcome_unknown"})
    fn, ns = _load(client)
    with pytest.raises(ns["LmPoolDispatchUnknown"]):
        fn("identify_files", "p", "", {"lm_pool_only": False})
    assert len(client.sent) == 1


def test_hub_client_distinguishes_not_ready_from_uncertain_dispatch(monkeypatch):
    import hub_agent

    client = hub_agent.HubAgentClient.__new__(hub_agent.HubAgentClient)
    client.loop, client._approved = None, False
    assert client.request_sync("LLM_COMPLETE", report_failure=True)["code"] == "no_hub"
    assert client.request_sync("LLM_COMPLETE") is None
    client.loop, client._approved = object(), True

    def fail(coro, loop):
        coro.close()
        raise TimeoutError("no response")

    monkeypatch.setattr(hub_agent.asyncio, "run_coroutine_threadsafe", fail)
    assert client.request_sync("LLM_COMPLETE", report_failure=True)["code"] == "dispatch_outcome_unknown"
    assert client.request_sync("LLM_COMPLETE") is None


def test_hub_request_classifies_presend_failures_and_ambiguous_dispatch(monkeypatch):
    import asyncio
    import hub_agent

    client = hub_agent.HubAgentClient.__new__(hub_agent.HubAgentClient)
    client.loop, client._approved, client.spoke_id, client._pending = object(), True, "ab", {}

    class _Future:
        def __init__(self, coro):
            self.coro = coro

        def result(self, timeout):
            return asyncio.run(self.coro)

    monkeypatch.setattr(hub_agent.asyncio, "run_coroutine_threadsafe", lambda coro, loop: _Future(coro))
    monkeypatch.setattr(hub_agent, "encode_frame", lambda signer, msg: b"frame")
    for signer, socket in ((None, object()), (object(), None)):
        client.signer, client._ws = signer, socket
        assert client.request_sync("LLM_COMPLETE", report_failure=True)["code"] == "no_hub"
        assert client.request_sync("LLM_COMPLETE") is None

    class _Socket:
        def __init__(self, outcome):
            self.outcome = outcome

        async def send(self, frame):
            if self.outcome == "send_error":
                raise OSError("connection lost during send")
            if self.outcome == "reply":
                next(iter(client._pending.values())).set_result({"status": "SUCCESS", "text": "ok"})

    client.signer = object()
    for outcome in ("send_error", "timeout"):
        client._ws = _Socket(outcome)
        assert client.request_sync("LLM_COMPLETE", timeout=0.001, report_failure=True)["code"] == \
            "dispatch_outcome_unknown"
        assert not client._pending
    client._ws = _Socket("reply")
    assert client.request_sync("LLM_COMPLETE", timeout=1, report_failure=True) == \
        {"status": "SUCCESS", "text": "ok"}


@pytest.mark.parametrize("disconnect_kind", ["closed", "error"])
def test_hub_disconnect_releases_pending_requests_without_losing_completed_replies(monkeypatch, disconnect_kind):
    """A dropped connection fails dispatched requests rather than waiting for the long timeout."""
    import asyncio

    import hub_agent

    async def exercise():
        """Serve a completed request and an outstanding request on a lost connection."""
        client = hub_agent.HubAgentClient.__new__(hub_agent.HubAgentClient)
        client._stop, client._pending = threading.Event(), {}
        client.spoke_id, client.hub_ws_url, client.secret = "ab", "ws://hub", ""
        client._present_cert, client._cert_rejected, client._presented_cert = False, False, False
        client.signer, client._approved = object(), True
        client.on_status = lambda *args: None
        client.on_connection = lambda connected: client._stop.set() if not connected else None
        ready, sent, disconnect = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Socket:
            """Complete one request and leave two awaiting replies."""

            def __init__(self):
                """Count unresolved sends before closing the connection."""
                self.waiting = 0

            async def send(self, message):
                """Resolve the completed request; signal the in-flight request."""
                if message["payload"]["data"]["kind"] == "completed":
                    client._pending[message["header"]["message_id"]].set_result({"status": "SUCCESS"})
                else:
                    self.waiting += 1
                    if self.waiting == 2:
                        sent.set()

        async def serve():
            """Simulate a connection that drops with requests in flight."""
            client._ws = Socket()
            ready.set()
            await disconnect.wait()
            if disconnect_kind == "error":
                raise OSError("socket closed")

        client._connect_and_serve = serve
        monkeypatch.setattr(hub_agent, "encode_frame", lambda signer, message: message)
        runner = asyncio.create_task(client._run())
        await ready.wait()
        assert await client.request("TEST", {"kind": "completed"}, timeout=60) == {"status": "SUCCESS"}
        pending = [asyncio.create_task(client.request("TEST", {"kind": "pending"}, timeout=60))
                   for _ in range(2)]
        await sent.wait()
        disconnect.set()
        await asyncio.wait_for(runner, timeout=5)
        for request in pending:
            with pytest.raises(RuntimeError, match="hub connection lost"):
                await asyncio.wait_for(request, timeout=5)
        assert client._ws is None
        assert not client._pending

    asyncio.run(exercise())


def test_unknown_pool_dispatch_cannot_fall_through_picker(monkeypatch):
    import pytest
    import main  # noqa: F401
    import llm_client

    calls = []

    def dispatch(*args, **kwargs):
        calls.append(True)
        raise llm_client.LmPoolDispatchUnknown("unknown")

    monkeypatch.setattr(llm_client, "_call_provider_timed", dispatch)
    candidate = {"provider": "lm_pool", "model": "coding", "base_url": "", "api_key": "",
                 "key": ("lm_pool", "", "coding")}
    with pytest.raises(llm_client.LmPoolDispatchUnknown):
        llm_client._try_candidate(candidate, [], None, False, None, {})
    assert len(calls) == 1
