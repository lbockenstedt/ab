"""CRLF files edit and replay consistently through the local tool agent."""
import json

from local_repo_agent import run_pool_repo_agent


def _call(name, arguments):
    """Make a local protocol tool request."""
    return {"tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def test_crlf_multiline_edit_replays_end_to_end(tmp_path):
    """A multiline LF anchor edits a CRLF file and replays through parse_and_apply."""
    from test_fix_apply import _load_funcs

    original = b"A = 1\r\nB = 2\r\nC = 3\r\n"
    (tmp_path / "app.py").write_bytes(original)
    replies = iter([
        _call("read_file", {"path": "app.py"}),
        _call("edit_file", {"path": "app.py", "search": "A = 1\nB = 2", "replace": "A = 1\nB = 5"}),
        {"confidence": 0.95, "edits": []},
    ])
    result = run_pool_repo_agent(lambda prompt: json.dumps(next(replies)), [], str(tmp_path),
                                 profile="fix_edit", max_iterations=5)
    assert (tmp_path / "app.py").read_bytes() == original
    parsed = json.loads(result)
    assert parsed["edits"] == [{"file": "app.py", "search": "A = 1\nB = 2", "replace": "A = 1\nB = 5"}]
    ok, _, _ = _load_funcs()["parse_and_apply"](result, str(tmp_path))
    assert ok
    assert (tmp_path / "app.py").read_text() == "A = 1\nB = 5\nC = 3\n"
