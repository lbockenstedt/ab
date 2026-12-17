#!/usr/bin/env python3
"""Stage 2 CLI-Parity tests."""
import json
import pytest
import main  # noqa: F401


class TestRunTestsTool:
    def test_run_tests_pass_and_fail(self, tmp_path):
        from repo_tools import MutatingRepoToolExecutor
        tests_dir = tmp_path / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_pass.py").write_text("def test_pass():\n    assert True\n")
        (tests_dir / "test_fail.py").write_text("def test_fail():\n    assert False\n")
        executor = MutatingRepoToolExecutor(str(tmp_path))
        ok_res = json.loads(executor.execute("run_tests", {"paths": ["tests/test_pass.py"]}))
        assert ok_res.get("ok") is True and ok_res.get("returncode") == 0
        assert executor._last_tests_passed is True
        fail_res = json.loads(executor.execute("run_tests", {"paths": ["tests/test_fail.py"]}))
        assert fail_res.get("ok") is False and fail_res.get("returncode") != 0
        assert executor._last_tests_passed is False

    def test_run_tests_rejects_traversal(self, tmp_path):
        from repo_tools import MutatingRepoToolExecutor
        executor = MutatingRepoToolExecutor(str(tmp_path))
        result = executor.execute("run_tests", {"paths": ["../secret.py"]})
        result_json = json.loads(result)
        assert "error" in result_json

    def test_run_tests_rejects_bad_keyword(self, tmp_path):
        from repo_tools import MutatingRepoToolExecutor
        executor = MutatingRepoToolExecutor(str(tmp_path))
        result = executor.execute("run_tests", {"keyword": "foo; rm -rf /"})
        result_json = json.loads(result)
        assert "error" in result_json or result_json.get("ok") is False


class TestRunChecksTool:
    def test_run_checks_catches_syntax_error(self, tmp_path):
        from repo_tools import MutatingRepoToolExecutor
        executor = MutatingRepoToolExecutor(str(tmp_path))
        valid_file = tmp_path / "valid.py"
        valid_file.write_text("def valid_func():\n    return 42\n")
        invalid_file = tmp_path / "invalid.py"
        invalid_file.write_text("def broken_func(:\n    return\n")
        executor._originals[str(valid_file)] = None
        executor._originals[str(invalid_file)] = None
        result = executor.execute("run_checks", {"paths": [str(valid_file), str(invalid_file)]})
        result_json = json.loads(result)
        assert result_json.get("checked") >= 1
        errors = result_json.get("errors", [])
        assert any("invalid.py" in err for err in errors)
        assert result_json.get("ok") is False


class TestRunLocalFixAgentProseFinal:
    def test_run_local_fix_agent_cli_loop_preserves_edits(self, tmp_path):
        from repo_tools import LocalFixError, run_local_fix_agent
        repo_dir = tmp_path / "repo"
        repo_dir.mkdir()
        (repo_dir / "app.py").write_text("def val():\n    return 'old'\n")
        tests_dir = repo_dir / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_app.py").write_text("import app\n\ndef test_val():\n    assert app.val() == 'perfect'\n")
        turn_idx = [0]

        def call_llm_fn(messages, tools):
            turn_idx[0] += 1
            turn = turn_idx[0]
            if turn == 1:
                return {"tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": {"path": "app.py"}}}]}
            if turn == 2:
                return {"tool_calls": [{"id": "c2", "function": {"name": "edit_file", "arguments": {"path": "app.py", "search": "return 'old'", "replace": "return 'fixed'"}}}]}
            if turn == 3:
                return {"tool_calls": [{"id": "c3", "function": {"name": "run_tests", "arguments": {"paths": ["tests"]}}}]}
            if turn == 4:
                return {"tool_calls": [{"id": "c4", "function": {"name": "read_file", "arguments": {"path": "app.py"}}}]}
            if turn == 5:
                return {"tool_calls": [{"id": "c5", "function": {"name": "edit_file", "arguments": {"path": "app.py", "search": "return 'fixed'", "replace": "return 'perfect'"}}}]}
            if turn == 6:
                return {"tool_calls": [{"id": "c6", "function": {"name": "run_tests", "arguments": {"paths": ["tests"]}}}]}
            return {"text": "I have fixed the issue and verified tests pass."}

        result = run_local_fix_agent(call_llm_fn, [{"role": "user", "content": "Fix app.py"}], str(repo_dir), max_iterations=10)
        result_json = json.loads(result)
        assert "edits" in result_json
        assert len(result_json["edits"]) > 0
        confidence = result_json.get("confidence", 0)
        assert confidence >= 0.85

    def test_run_local_fix_agent_rejects_syntax_errors(self, tmp_path):
        from repo_tools import LocalFixError, run_local_fix_agent
        repo_dir = tmp_path / "repo"
        repo_dir.mkdir()
        test_file = repo_dir / "app_bad.py"
        test_file.write_text("def old_func():\n    return 'old'\n")
        turn_idx = [0]

        def call_llm_fn(messages, tools):
            turn_idx[0] += 1
            turn = turn_idx[0]
            if turn == 1:
                return {"tool_calls": [{"id": "s1", "function": {"name": "read_file", "arguments": {"path": "app_bad.py"}}}]}
            if turn == 2:
                return {"tool_calls": [{"id": "s2", "function": {"name": "edit_file", "arguments": {"path": "app_bad.py", "search": "return 'old'", "replace": "def broken(:\n    return"}}}]}
            return {"text": "Done."}

        with pytest.raises(LocalFixError, match="unresolved syntax errors"):
            run_local_fix_agent(call_llm_fn, [], str(repo_dir), max_iterations=5)


class TestRunTestsDefaultPaths:
    def test_run_tests_defaults_to_tests_dir(self, tmp_path):
        from repo_tools import MutatingRepoToolExecutor
        repo_dir = tmp_path / "repo"
        repo_dir.mkdir()
        tests_dir = repo_dir / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_default.py").write_text("def test_default():\n    assert True\n")
        executor = MutatingRepoToolExecutor(str(repo_dir))
        result = executor.execute("run_tests", {})
        result_json = json.loads(result)
        assert "returncode" in result_json


class TestRunChecksModifiedFiles:
    def test_run_checks_defaults_to_modified_files(self, tmp_path):
        from repo_tools import MutatingRepoToolExecutor
        repo_dir = tmp_path / "repo"
        repo_dir.mkdir()
        valid_file = repo_dir / "valid.py"
        valid_file.write_text("def valid():\n    pass\n")
        executor = MutatingRepoToolExecutor(str(repo_dir))
        executor._originals[str(valid_file)] = None
        result = executor.execute("run_checks", {})
        result_json = json.loads(result)
        assert result_json.get("checked", 0) >= 1
        assert result_json.get("ok") is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
