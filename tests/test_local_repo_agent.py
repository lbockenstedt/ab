"""Local JSON turns use AB's guarded executor, not model-side tool execution."""
import json

import pytest

import repo_tools
from local_repo_agent import PoolToolAdapter, run_pool_repo_agent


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
