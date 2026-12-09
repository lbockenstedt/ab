"""Local JSON turns use AB's guarded executor, not model-side tool execution."""
import json

import pytest

import repo_tools
from local_repo_agent import LocalAgentResponseError, PoolToolAdapter, run_pool_repo_agent


def _call(name="read_file", arguments=None):
    """Make a local protocol tool request."""
    return {"tool_calls": [{"function": {
        "name": name, "arguments": arguments if arguments is not None else {"path": "app.py"},
    }}]}


def test_local_fix_reads_hidden_source_without_mutating_checkout(tmp_path):
    """The second model turn receives a real bounded file result."""
    source = "VALUE = 'only-in-the-file'\n"
    (tmp_path / "app.py").write_text(source)
    calls = []
    final = {"edits": [{"file": "app.py", "search": source, "replace": "VALUE = 'fixed'\n"}]}

    def complete(prompt):
        """Request the hidden file, then return the task's ordinary edits JSON."""
        request = json.loads(prompt)
        calls.append(request)
        if len(calls) == 1:
            assert request["tools"] == repo_tools.REPO_TOOLS
            assert "only-in-the-file" not in prompt
            return json.dumps(_call())
        result = request["conversation"][-1]
        assert result["role"] == "tool"
        assert "only-in-the-file" in result["content"]
        return json.dumps(final)

    out = run_pool_repo_agent(complete, [{"role": "user", "content": "Fix app.py"}], str(tmp_path))
    assert json.loads(out) == final
    assert (tmp_path / "app.py").read_text() == source
    assert len(calls) == 2


def test_local_fix_edit_tools_replay_through_normal_fix_parser(tmp_path):
    """Local tool edits are restored, then applied through AB's existing guardrails."""
    from test_fix_apply import _load_funcs

    original = "VALUE = 1\n"
    (tmp_path / "app.py").write_text(original)
    replies = iter([
        _call("read_file"),
        _call("edit_file", {"path": "app.py", "search": "VALUE = 1", "replace": "VALUE = 2"}),
        _call("read_file"),
        _call("edit_file", {"path": "app.py", "search": "VALUE = 2", "replace": "VALUE = 4"}),
        _call("create_file", {"path": "tests/test_value.py", "content": "VALUE = 2\n"}),
        _call("read_file", {"path": "tests/test_value.py"}),
        _call("edit_file", {"path": "tests/test_value.py", "search": "VALUE = 2", "replace": "VALUE = 3"}),
        {"confidence": 0.95, "edits": []},
    ])
    result = run_pool_repo_agent(lambda prompt: json.dumps(next(replies)), [], str(tmp_path),
                                 profile="fix_edit", max_iterations=10)
    assert (tmp_path / "app.py").read_text() == original
    assert not (tmp_path / "tests").exists()
    parsed = json.loads(result)
    assert parsed["edits"] == [
        {"file": "app.py", "search": "VALUE = 1", "replace": "VALUE = 2"},
        {"file": "app.py", "search": "VALUE = 2", "replace": "VALUE = 4"}]
    assert parsed["fixes"] == {"tests/test_value.py": "VALUE = 3\n"}
    ok, _, confidence = _load_funcs()["parse_and_apply"](result, str(tmp_path))
    assert ok and confidence == 0.95
    assert (tmp_path / "app.py").read_text() == "VALUE = 4\n"
    assert (tmp_path / "tests/test_value.py").read_text() == "VALUE = 3\n"


@pytest.mark.parametrize("failure", ["unread", "bad_anchor", "syntax", "unfinished", "capacity"])
def test_local_fix_edit_failure_restores_checkout(tmp_path, failure):
    """Failed or interrupted tool edits never leave a partial fix behind."""
    original = "VALUE = 1\n"
    (tmp_path / "app.py").write_text(original)
    replies = [_call("read_file"), _call("edit_file", {
        "path": "app.py", "search": "VALUE = 1", "replace": "VALUE = 2"})]
    if failure == "unread":
        replies.append(_call("edit_file", {"path": "app.py", "search": "VALUE = 2", "replace": "VALUE = 3"}))
    elif failure == "bad_anchor":
        replies.extend([_call("read_file"), _call("edit_file", {
            "path": "app.py", "search": "MISSING", "replace": "VALUE = 3"})])
    elif failure == "syntax":
        replies.extend([_call("read_file"), _call("edit_file", {
            "path": "app.py", "search": "VALUE = 2", "replace": "def broken(:"})])
    if failure != "unfinished":
        replies.append({"confidence": 0.9} if failure != "capacity" else None)
    iterator = iter(replies)

    def complete(prompt):
        """Return the next local tool turn or simulate a pool interruption."""
        reply = next(iterator)
        if reply is None:
            raise RuntimeError("local capacity unavailable")
        return json.dumps(reply)

    with pytest.raises((ValueError, RuntimeError)):
        run_pool_repo_agent(complete, [], str(tmp_path), profile="fix_edit",
                            max_iterations=len(replies))
    assert (tmp_path / "app.py").read_text() == original


def test_local_fix_edit_supports_no_change(tmp_path):
    """A local model can decline an operational issue without inventing code edits."""
    result = run_pool_repo_agent(
        lambda prompt: json.dumps({"no_change": "No code change is needed", "edits": []}),
        [], str(tmp_path), profile="fix_edit")
    assert json.loads(result)["no_change"] == "No code change is needed"


def test_local_fix_edit_can_correct_a_syntax_error(tmp_path):
    """A later successful edit clears the earlier syntax failure."""
    (tmp_path / "app.py").write_text("VALUE = 1\n")
    replies = iter([
        _call("read_file"),
        _call("edit_file", {"path": "app.py", "search": "VALUE = 1", "replace": "def broken(:"}),
        _call("read_file"),
        _call("edit_file", {"path": "app.py", "search": "def broken(:", "replace": "VALUE = 2"}),
        {"confidence": 0.9},
    ])
    result = run_pool_repo_agent(lambda prompt: json.dumps(next(replies)), [], str(tmp_path),
                                 profile="fix_edit")
    assert len(json.loads(result)["edits"]) == 2
    assert (tmp_path / "app.py").read_text() == "VALUE = 1\n"


def test_local_fix_accepts_a_bare_edit_as_a_guarded_tool_call(tmp_path):
    """Some pool models respond with edit arguments rather than the tool envelope."""
    (tmp_path / "app.py").write_text("VALUE = 1\n")
    replies = iter([
        _call("read_file"),
        {"path": "app.py", "search": "VALUE = 1", "replace": "VALUE = 2"},
        {"confidence": 0.9},
    ])
    result = run_pool_repo_agent(lambda prompt: json.dumps(next(replies)), [], str(tmp_path),
                                 profile="fix_edit")
    assert json.loads(result)["edits"][0]["replace"] == "VALUE = 2"
    assert (tmp_path / "app.py").read_text() == "VALUE = 1\n"


def test_local_fix_edit_propagates_pool_deferral(tmp_path):
    """Pool admission signals survive rollback with their original type."""
    class PoolDeferred(Exception):
        """A simulated pool admission signal."""

    (tmp_path / "app.py").write_text("VALUE = 1\n")
    replies = iter([
        _call("read_file"),
        _call("edit_file", {"path": "app.py", "search": "VALUE = 1", "replace": "VALUE = 2"}),
    ])

    def complete(prompt):
        """Return two turns, then defer the pool request."""
        reply = next(replies, None)
        if reply is None:
            raise PoolDeferred("pool busy")
        return json.dumps(reply)

    with pytest.raises(PoolDeferred):
        run_pool_repo_agent(complete, [], str(tmp_path), profile="fix_edit")
    assert (tmp_path / "app.py").read_text() == "VALUE = 1\n"


def test_local_fix_edit_rollback_failure_is_not_a_retryable_reply(tmp_path, monkeypatch):
    """Failed restoration must abort instead of retrying against a dirty checkout."""
    import repo_tools

    def fail_rollback(self, *, strict=False):
        """Simulate a checkout that cannot be restored."""
        raise OSError("permission denied")

    monkeypatch.setattr(repo_tools.MutatingRepoToolExecutor, "rollback", fail_rollback)
    with pytest.raises(repo_tools.LocalFixRollbackError, match="permission denied"):
        run_pool_repo_agent(lambda prompt: '{"no_change": "nothing"}', [], str(tmp_path),
                            profile="fix_edit")


@pytest.mark.parametrize("reply,tools", [
    ("not JSON", repo_tools.REPO_TOOLS),
    ("[]", repo_tools.REPO_TOOLS),
    (json.dumps(_call("edit_file")), repo_tools.REPO_TOOLS),
    (json.dumps(_call(arguments=[])), repo_tools.REPO_TOOLS),
    (json.dumps(_call(name=[])), repo_tools.REPO_TOOLS),
    (json.dumps(_call()), None),
    (json.dumps({"tool_calls": []}), repo_tools.REPO_TOOLS),
    (json.dumps({"tool_calls": [None]}), repo_tools.REPO_TOOLS),
    (json.dumps({"tool_calls": _call()["tool_calls"] * 17}), repo_tools.REPO_TOOLS),
    (json.dumps({**_call(), "edits": []}), repo_tools.REPO_TOOLS),
])
def test_bad_tool_requests_never_reach_an_executor(reply, tools):
    """Untrusted JSON must not invent tools or combine calls with a final answer."""
    with pytest.raises(ValueError):
        PoolToolAdapter(lambda _: reply)([], tools)


def test_flat_tool_call_respects_offered_tools():
    """A model's flat function envelope must still pass the tool allowlist."""
    reply = json.dumps({"type": "function", "name": "read_file", "parameters": {"path": "app.py"}})
    result = PoolToolAdapter(lambda _: reply)([], repo_tools.REPO_TOOLS)
    assert result["tool_calls"][0]["function"] == {"name": "read_file", "arguments": {"path": "app.py"}}
    with pytest.raises(ValueError):
        PoolToolAdapter(lambda _: reply)([], None)


@pytest.mark.parametrize("reply", [
    {"type": "function", "name": "edit_file", "parameters": {"path": "app.py"}},
    {"type": "function", "name": "read_file", "parameters": []},
    {"type": "function", "name": "read_file", "parameters": {"path": "app.py"}, "edits": []},
])
def test_flat_tool_call_rejects_ambiguous_or_unavailable_requests(reply):
    """Alternate envelopes do not permit mixed answers or unoffered tools."""
    with pytest.raises(ValueError):
        PoolToolAdapter(lambda _: json.dumps(reply))([], repo_tools.REPO_TOOLS)


@pytest.mark.parametrize("arguments", [
    {"path": "app.py", "start_line": 1},
    {"path": 42},
    {},
])
def test_review_read_alias_rejects_unrepresentable_requests(arguments):
    """A review alias must not silently discard arguments or run outside review."""
    tools = [{"function": {"name": "fetch_repo_file"}}]
    reply = json.dumps(_call(arguments=arguments))
    with pytest.raises(ValueError):
        PoolToolAdapter(lambda _: reply, review_file_alias=True)([], tools)


def test_review_read_alias_is_not_enabled_by_default():
    """The read alias cannot expand the tools offered to other local agents."""
    tools = [{"function": {"name": "fetch_repo_file"}}]
    with pytest.raises(ValueError):
        PoolToolAdapter(lambda _: json.dumps(_call()))([], tools)


def test_serialized_budget_is_checked_before_dispatch():
    """Escaped JSON, not just raw message text, counts against the pool limit."""
    dispatched = []
    adapter = PoolToolAdapter(dispatched.append, max_prompt_bytes=300)
    with pytest.raises(ValueError, match="input budget"):
        adapter([{"role": "user", "content": "\u1234" * 100}], None)
    assert dispatched == []


def test_iteration_limit_disables_tools_on_final_turn(tmp_path):
    """A local model cannot request an unlimited sequence of source reads."""
    turns = []

    def complete(prompt):
        """Keep requesting tools until the host removes them."""
        request = json.loads(prompt)
        turns.append(request)
        return json.dumps(_call() if request["tools"] else {"edits": []})

    assert json.loads(run_pool_repo_agent(complete, [], str(tmp_path), max_iterations=2)) == {"edits": []}
    assert len(turns) == 3
    assert turns[-1]["tools"] == []


def test_tool_failure_and_path_escape_are_returned_as_data(tmp_path):
    """The local adapter still goes through the checkout's existing path guard."""
    outside = tmp_path / "outside.txt"
    outside.write_text("must-not-be-read")
    root = tmp_path / "repo"
    root.mkdir()
    turns = []

    def complete(prompt):
        """Ask for an outside file, then inspect the guarded error."""
        turns.append(json.loads(prompt))
        if len(turns) == 1:
            return json.dumps(_call(arguments={"path": "../outside.txt"}))
        assert "must-not-be-read" not in prompt
        assert "escapes" in turns[-1]["conversation"][-1]["content"]
        return '{"edits":[]}'

    run_pool_repo_agent(complete, [], str(root))
    assert len(turns) == 2


# ---------------------------------------------------------------------------
# New requirement: readonly fix loop must inspect source before accepting
# edits to existing files.
# ---------------------------------------------------------------------------

def test_final_edits_without_prior_read_gives_bounded_read_opportunity(tmp_path):
    """A final edits-to-existing-file response is rejected until a read_file is made."""
    source = "VALUE = 'original'\n"
    (tmp_path / "app.py").write_text(source)

    turns = []

    def complete(prompt):
        request = json.loads(prompt)
        turns.append(request)
        if len(turns) == 1:
            # First turn: model jumps straight to edits without reading.
            return json.dumps({
                "edits": [{"file": "app.py", "search": "original", "replace": "fixed"}]
            })
        if len(turns) == 2:
            # After rejection, model calls read_file.
            return json.dumps(_call())
        # Third turn: after reading, model returns final edits.
        return json.dumps({"edits": [{"file": "app.py", "search": "original", "replace": "fixed"}]})

    out = run_pool_repo_agent(complete, [], str(tmp_path))
    result = json.loads(out)
    assert "edits" in result
    # The model needed three turns: rejected edits → read_file → final edits.
    assert len(turns) == 3


def test_failed_read_file_does_not_count_as_successful_read(tmp_path):
    """A read_file that fails (missing path) does not satisfy the read requirement."""
    source = "VALUE = 'original'\n"
    (tmp_path / "app.py").write_text(source)

    turns = []

    def complete(prompt):
        request = json.loads(prompt)
        turns.append(request)
        if len(turns) == 1:
            # First turn: model tries to read a non-existent file.
            return json.dumps(_call(arguments={"path": "missing.py"}))
        if len(turns) == 2:
            assert "error" in json.loads(request["conversation"][-1]["content"])
            return json.dumps({"edits": [{"file": "app.py", "search": "original", "replace": "fixed"}]})
        if len(turns) == 3:
            return json.dumps(_call(arguments={"path": "app.py"}))
        return json.dumps({"edits": [{"file": "app.py", "search": "original", "replace": "fixed"}]})

    out = run_pool_repo_agent(complete, [], str(tmp_path))
    result = json.loads(out)
    assert "edits" in result
    assert len(turns) == 4


def test_no_change_final_edits_does_not_require_read(tmp_path):
    """An empty edits map is accepted without requiring a prior read_file."""
    source = "VALUE = 'original'\n"
    (tmp_path / "app.py").write_text(source)

    turns = []

    def complete(prompt):
        request = json.loads(prompt)
        turns.append(request)
        return json.dumps({"no_change": "operational issue", "edits": []})

    out = run_pool_repo_agent(complete, [], str(tmp_path))
    result = json.loads(out)
    assert result == {"no_change": "operational issue", "edits": []}
    assert len(turns) == 1


def test_new_file_only_fixes_map_does_not_require_read(tmp_path):
    """A fixes map with only new files (no edits to existing) does not require read_file."""
    source = "VALUE = 'original'\n"
    (tmp_path / "app.py").write_text(source)

    turns = []

    def complete(prompt):
        request = json.loads(prompt)
        turns.append(request)
        # Model returns only a new-file fix, no edits to existing files.
        return json.dumps({"fixes": {"new_file.py": "print('hello')"}})

    out = run_pool_repo_agent(complete, [], str(tmp_path))
    result = json.loads(out)
    assert "fixes" in result
    assert len(turns) == 1


def test_iteration_cap_exhausted_without_read_raises_valueerror(tmp_path):
    """When the iteration cap is exhausted without a successful read, ValueError is raised."""
    source = "VALUE = 'original'\n"
    (tmp_path / "app.py").write_text(source)

    turns = []

    def complete(prompt):
        request = json.loads(prompt)
        turns.append(request)
        # Always return a non-empty edits response without ever reading.
        return json.dumps({"edits": [{"file": "app.py", "search": "x", "replace": "y"}]})

    with pytest.raises(ValueError):
        run_pool_repo_agent(complete, [], str(tmp_path), max_iterations=3)
    # The model was given bounded attempts before the ValueError was raised.
    assert len(turns) >= 2


PREMATURE_EDITS = {"edits": [{"file": "app.py", "search": "VALUE = 1", "replace": "VALUE = 2"}]}


def test_fix_edit_invalid_final_is_a_local_fix_error(tmp_path):
    """Malformed final output is classified as a retryable local response error."""
    with pytest.raises(repo_tools.LocalFixError, match="not valid JSON"):
        repo_tools.run_local_fix_agent(lambda *_: {"text": "not JSON"}, [], str(tmp_path))


def test_fix_edit_premature_final_is_nudged_then_reads_and_finishes(tmp_path):
    """A real premature final JSON gets a read_file nudge, then the valid final is returned."""
    (tmp_path / "app.py").write_text("VALUE = 1\n")
    replies = iter([PREMATURE_EDITS, _call("read_file"), PREMATURE_EDITS])
    prompts = []

    def complete(prompt):
        """Return the scripted model turns and keep each prompt for inspection."""
        prompts.append(json.loads(prompt))
        return json.dumps(next(replies))

    out = run_pool_repo_agent(complete, [{"role": "user", "content": "Fix app.py"}],
                              str(tmp_path), profile="fix_edit", max_iterations=4)
    assert json.loads(out) == PREMATURE_EDITS
    assert (tmp_path / "app.py").read_text() == "VALUE = 1\n"
    assert len(prompts) == 3
    nudge_turn = prompts[1]["conversation"]
    assert nudge_turn[-1]["role"] == "user" and "read_file" in nudge_turn[-1]["content"]


def test_fix_edit_repeated_premature_final_stops_at_step_limit(tmp_path):
    """Repeated premature finals are bounded by max_iterations and never change the checkout."""
    (tmp_path / "app.py").write_text("VALUE = 1\n")
    calls = []

    def complete(prompt):
        """Always return the same premature final JSON without reading."""
        calls.append(prompt)
        return json.dumps(PREMATURE_EDITS)

    with pytest.raises(LocalAgentResponseError, match="tool-step limit"):
        run_pool_repo_agent(complete, [], str(tmp_path), profile="fix_edit", max_iterations=3)
    assert len(calls) == 3
    assert (tmp_path / "app.py").read_text() == "VALUE = 1\n"


def test_model_supplied_host_nudge_marker_is_not_a_protocol_envelope(tmp_path):
    """A host_nudge key in model JSON is ordinary final output, not a nudge request."""
    (tmp_path / "app.py").write_text("VALUE = 1\n")
    final = {"host_nudge": True, "no_change": "already correct", "edits": []}
    calls = []

    def complete(prompt):
        """Return the marker-bearing final answer on the first turn."""
        calls.append(prompt)
        return json.dumps(final)

    out = run_pool_repo_agent(complete, [], str(tmp_path), profile="fix_edit", max_iterations=3)
    assert json.loads(out) == final
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# New requirement: abort immediately on any failed edit_file or create_file
# (the old per-path `failures` dict is removed; syntax_errors stays).
# ---------------------------------------------------------------------------

def test_bad_anchor_aborts_before_next_unrelated_edit(tmp_path):
    """A failed edit_file aborts immediately; the model never sees a third turn.

    Turn 1: read_file succeeds (app.py added to read_paths).
    Turn 2: edit_file with bad anchor fails → LocalFixError raised immediately.
    The model never gets a chance to attempt a second edit to the same file.
    """
    source = "VALUE = 1\n"
    (tmp_path / "app.py").write_text(source)

    turns = []

    def complete(prompt):
        turns.append(len(turns))
        if len(turns) == 1:
            # First turn: read app.py (succeeds, adds to read_paths).
            return json.dumps(_call("read_file"))
        if len(turns) == 2:
            # Second turn: edit with a bad anchor that will fail.
            return json.dumps(_call("edit_file", {
                "path": "app.py", "search": "MISSING_ANCHOR", "replace": "VALUE = 2"}))
        # Third turn: model should never reach here because the bad anchor
        # caused LocalFixError to be raised immediately in turn 2.
        pytest.fail("Should not reach third turn after bad anchor abort")

    with pytest.raises(LocalAgentResponseError) as exc_info:
        run_pool_repo_agent(complete, [], str(tmp_path), profile="fix_edit", max_iterations=3)
    # The error should mention the tool failure.
    assert "edit_file" in str(exc_info.value)
    # The file must be unchanged (rollback restored it).
    assert (tmp_path / "app.py").read_text() == source
    # Only two turns: read succeeded, edit failed and aborted.
    assert len(turns) == 2


def test_failed_create_after_successful_edit_aborts_and_restores(tmp_path):
    """A failed create_file after a successful edit aborts and restores all touched files."""
    (tmp_path / "app.py").write_text("VALUE = 1\n")

    turns = []

    def complete(prompt):
        turns.append(len(turns))
        if len(turns) == 1:
            # First turn: read app.py (succeeds).
            return json.dumps(_call("read_file"))
        if len(turns) == 2:
            # Second turn: successful edit to app.py.
            return json.dumps(_call("edit_file", {
                "path": "app.py", "search": "VALUE = 1", "replace": "VALUE = 2"}))
        if len(turns) == 3:
            return json.dumps(_call("create_file", {"path": "new/created.py", "content": "VALUE = 1\n"}))
        # A create_file targeting an existing file fails.
        return json.dumps(_call("create_file", {
            "path": "app.py", "content": "VALUE = 3\n"}))

    with pytest.raises(LocalAgentResponseError) as exc_info:
        run_pool_repo_agent(complete, [], str(tmp_path), profile="fix_edit", max_iterations=4)
    # The error should mention create_file failure.
    assert "create_file" in str(exc_info.value)
    # The original file must be restored (rollback).
    assert (tmp_path / "app.py").read_text() == "VALUE = 1\n"
    assert not (tmp_path / "new").exists()


def test_invalid_tool_response_aborts_and_restores(tmp_path, monkeypatch):
    """Malformed write results are retryable local errors, not generic exceptions."""
    (tmp_path / "app.py").write_text("VALUE = 1\n")
    execute = repo_tools.MutatingRepoToolExecutor.execute

    def malformed(self, name, args):
        """Return a truncated write result after the executor mutates the file."""
        result = execute(self, name, args)
        return "invalid" if name == "edit_file" else result

    monkeypatch.setattr(repo_tools.MutatingRepoToolExecutor, "execute", malformed)
    replies = iter([_call("read_file"), _call("edit_file", {
        "path": "app.py", "search": "VALUE = 1", "replace": "VALUE = 2"})])
    with pytest.raises(LocalAgentResponseError, match="invalid tool response"):
        run_pool_repo_agent(lambda prompt: json.dumps(next(replies)), [], str(tmp_path),
                            profile="fix_edit")
    assert (tmp_path / "app.py").read_text() == "VALUE = 1\n"
