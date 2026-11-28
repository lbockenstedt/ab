"""Guards on pool-written edits: a closest-line hint for a missed anchor, and refusing an edit that
only adds names the file already holds."""
import main  # noqa: F401 - import first: fix_engine has a circular import without it
import fix_engine

SRC = 'KEEP = {\n    "GET_SYSTEM_STATS", "GET_AGENTS", "RUN_COMMAND",\n}\n\ndef handler(cmd_type, data):\n    return cmd_type\n'


def test_closest_line_hint_names_a_real_line():
    """A near-miss anchor gets the file's real line number and text; nothing close gives no hint."""
    hint = fix_engine._closest_line_hint(SRC, "def handler(cmd, data):\n    pass", "x.py")
    assert "closest line in the file is 5" in hint and "def handler(cmd_type, data):" in hint
    assert fix_engine._closest_line_hint(SRC, "zzzzzzzzzzzzzzzz unrelated", "x.py") == ""
    assert fix_engine._closest_line_hint(SRC, "x", "x.py") == ""


def test_set_duplicate_noop_only_when_nothing_changes():
    """Repeating an item a set already holds is a no-op; adding to a different set or a new item is not."""
    two = 'A = {"GET_AGENTS"}\nB = {"OTHER"}\n'
    assert fix_engine._set_duplicate_noop(two, 'A = {"GET_AGENTS", "GET_AGENTS"}\nB = {"OTHER"}\n')
    assert not fix_engine._set_duplicate_noop(two, 'A = {"GET_AGENTS"}\nB = {"OTHER", "GET_AGENTS"}\n')
    assert not fix_engine._set_duplicate_noop(two, 'A = {"GET_AGENTS", "GET_AGENTS", "NEW"}\nB = {"OTHER"}\n')
    assert not fix_engine._set_duplicate_noop(two, two + "# note\n")
    assert not fix_engine._set_duplicate_noop("A = {f()}\n", "A = {f(), f()}\n")
    assert not fix_engine._set_duplicate_noop(two, "A = {")


def test_closest_line_hint_never_echoes_a_secret():
    """No hint for config files or credential-named lines, so a value never reaches a log."""
    cfg = 'JWT_SIGNING_KEY = "hunter2hunter2"\nother = 1\n'
    assert fix_engine._closest_line_hint(cfg, 'JWT_SIGNING_KEY = "hunter3"', "a.py") == ""
    assert fix_engine._closest_line_hint("password: hunter2\n", "password: hunter3", "a.yml") == ""


def test_timeout_findings_are_performance_findings():
    """The four live timeout titles are performance findings, so perf_reject_to_ops covers them."""
    import log_scan
    for t in ("🤖 Log Alert: Hub log alert (hypervisor): Health check: PXMX_LIST_VMS keeps timing out on x",
              "🤖 Log Alert: Hub log alert (hub): Health check: slow command AGENT_OS_UPDATE_CHECK on x"):
        assert log_scan.is_performance_finding(t.split("Log Alert: ")[-1].split("): ", 1)[-1])


def test_repo_grep_context_finds_symbols_in_other_files(tmp_path):
    """Code-like symbols are grepped across the checkout, skipping prompt files, plain words and config files."""
    import subprocess
    (tmp_path / "a.py").write_text('KEEP = {"GET_AGENTS"}\n')
    (tmp_path / "b.py").write_text("def use():\n    return 'GET_AGENTS'\n")
    (tmp_path / "c.json").write_text('{"GET_AGENTS": "secret"}\n')
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    out = fix_engine._repo_grep_context(str(tmp_path), ["GET_AGENTS", "timeout"], skip_paths={"a.py"})
    assert "b.py:2" in out and "a.py" not in out and "c.json" not in out
    assert fix_engine._repo_grep_context(str(tmp_path), ["timeout"]) == ""


def test_mask_line_values_hides_url_userinfo_and_backtick_values():
    scheme = "post" + "gres"
    out = fix_engine._mask_line_values('GET_AGENTS = "' + scheme + '://alice:' + 'hunter2@db/"; u = `https://a:b@h/`')
    assert "hunter2" not in out and "a:b@" not in out


def test_fix_failure_log_records_model_repeat_and_drops_secret_lines(tmp_path, monkeypatch):
    """A failed attempt writes one JSON line: model from provider/model, repeat flag, reply text never kept."""
    import json
    monkeypatch.setenv("LOG_FILE_PATH", str(tmp_path / "ab.log"))
    monkeypatch.setenv("LOG_FILE_PATH", str(tmp_path / "missing" / "ab.log"))  # unwritable: falls back to ./
    monkeypatch.chdir(tmp_path)
    assert fix_engine._fix_model_label(None, {"provider": "lm", "model": "lm:coding"}) == "lm/lm:coding"
    assert fix_engine._fix_model_label(None, {}) == "unknown"
    fb = {"last_edits_shape": fix_engine._edits_shape([{"file": "a.py", "search": "# 1. Serial\nx = 1"}]),
          "last_edits_total": 1, "last_raw_sha": "aaa", "last_raw_len": 5000}
    assert fix_engine._edits_shape(42) == []
    shape = fix_engine._edits_shape([{"file": "x y=hunter2", "search": "x = hunter2"}])
    assert shape[0]["file"] == "(unusual name)" and "hunter2" not in json.dumps(shape)
    state = {}
    for attempt in (1, 2):
        state["prev"], state["cur"] = state.get("cur"), "aaa"  # what the attempt loop records
        fix_engine._log_fix_failure({}, "o/r:1", attempt, 3, "edit_anchor_miss", "lm/lm:coding",
                                    fb, {"prompt_chars": 900}, "search snippet not found (starts with: 'API_KEY = hunter2') closest line in the file is 2041: 'x'", state)
    rows = [json.loads(ln) for ln in (tmp_path / "fix_failures.jsonl").read_text().splitlines()]
    assert [r["same_as_previous"] for r in rows] == [False, True]
    assert rows[0]["prompt_chars"] == 900 and rows[0]["edits"][0]["file"] == "a.py" and rows[0]["edits"][0]["search_lines"] == 2
    assert "Serial" not in json.dumps(rows[0]["edits"]) and "hunter2" not in json.dumps(rows[0])
    assert rows[0]["reply_chars"] == 5000 and rows[0]["edits_total"] == 1 and rows[0]["closest_lines"] == [2041] and rows[0]["anchor_misses"] == 1
    assert fix_engine._edits_shape([{"path": "b.py", "search": "x"}])[0]["file"] == "b.py"
    assert oct((tmp_path / "fix_failures.jsonl").stat().st_mode & 0o777) == "0o600"
    fix_engine._log_fix_failure({"fix_failure_log": False}, "o/r:1", 3, 3, "x", "m", fb, {}, "", state)
    assert len((tmp_path / "fix_failures.jsonl").read_text().splitlines()) == 2


def test_fix_failure_log_concurrent_writes_across_rotation_keep_every_record(tmp_path, monkeypatch):
    """Threads writing around the 2 MB rotation point lose no record."""
    import json
    import threading
    monkeypatch.setenv("LOG_FILE_PATH", str(tmp_path / "ab.log"))
    (tmp_path / "fix_failures.jsonl").write_text("x" * 1_999_900 + "\n")
    (tmp_path / "fix_failures.jsonl").chmod(0o644)
    threads = [threading.Thread(target=fix_engine._log_fix_failure,
                                args=({}, "o/r:%d" % i, 1, 3, "k", "m", {"last_raw_sha": "s%d" % i}, {}, "", {}))
               for i in range(40)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    rows = []
    for name in ("fix_failures.jsonl", "fix_failures.jsonl.1"):
        for ln in (tmp_path / name).read_text().splitlines():
            if ln.startswith("{"):
                rows.append(json.loads(ln))
    assert len(rows) == 40
    assert oct((tmp_path / "fix_failures.jsonl.1").stat().st_mode & 0o777) == "0o600"
    assert oct((tmp_path / "fix_failures.jsonl").stat().st_mode & 0o777) == "0o600"
    assert fix_engine._edits_shape([{"file": "src/my-mod.py", "search": "x"}])[0]["file"] == "src/my-mod.py"


def test_fix_prompt_text_is_capped_and_a_zero_knob_turns_it_off():
    """A long issue body and retry error are cut to their knobs (head kept); short text and 0 pass unchanged."""
    issue, err = "I" * 20000, "E" * 9000
    got_i, got_e = fix_engine._cap_fix_prompt_text({}, issue, err)
    assert len(got_i) < 12100 and got_i.startswith("I" * 12000) and "truncated" in got_i
    assert len(got_e) < 6100 and "truncated" in got_e
    assert fix_engine._cap_fix_prompt_text({}, "short", None) == ("short", None)
    assert fix_engine._cap_fix_prompt_text({"fix_prompt_issue_chars": 0, "fix_prompt_error_chars": 0}, issue, err) == (issue, err)


def test_coder_gets_a_capped_issue_but_rules_after_it_stay_whole(monkeypatch):
    """Only the leading issue text is cut for the coder; text after it is kept, and a body not starting with it is untouched."""
    monkeypatch.setattr(fix_engine, "load_config", lambda: {})
    issue = "I" * 20000
    body = issue + "\n\nRULES-TAIL"
    got = fix_engine._fix_body_for_coder(body, issue)
    assert got.endswith("\n\nRULES-TAIL") and len(got) < 12200 and got.startswith("I" * 12000)
    assert fix_engine._fix_body_for_coder("other", issue) == "other"
    assert fix_engine._fix_body_for_coder("short\n\nTAIL", "short") == "short\n\nTAIL"
