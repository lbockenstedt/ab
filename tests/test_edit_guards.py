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


def test_code_fixable_findings_are_performance_findings():
    """Call-rate and slow-page titles are performance findings, so perf_reject_to_ops covers them."""
    import log_scan
    for t in ("🤖 Log Alert: Hub log alert (hypervisor): Health check: PXMX_LIST_VMS is called very often on x",
              "🤖 Log Alert: Hub log alert (hub): Health check: slow page GET /api/search"):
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


def test_o_r_placeholder_runs_never_write_fix_failures_beside_the_checkout(tmp_path, monkeypatch):
    """The conftest points LOG_FILE_PATH at a session temp dir, so a fix-failure record for the
    o/r placeholder test repo lands there -- never in the working directory pytest runs from
    (the repo root), which is how 883 placeholder lines once got committed here."""
    import json
    import os
    repo_cwd = os.getcwd()
    root_log = os.path.join(repo_cwd, "fix_failures.jsonl")
    root_before = open(root_log, encoding="utf-8").read() if os.path.exists(root_log) else None
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    fix_engine._log_fix_failure({}, "o/r:1", 1, 3, "edit_anchor_miss", "m", {}, {}, "", {})
    # Nothing beside the checkout or in the test's own working dir...
    assert not (work / "fix_failures.jsonl").exists()
    root_after = open(root_log, encoding="utf-8").read() if os.path.exists(root_log) else None
    assert root_after == root_before
    # ...the record went to the session log dir conftest chose.
    log_dir = os.path.dirname(main.get_log_path())
    rows = [json.loads(ln) for ln in open(os.path.join(log_dir, "fix_failures.jsonl"),
                                          encoding="utf-8").read().splitlines() if ln.startswith("{")]
    assert rows and rows[-1]["issue"] == "o/r:1" and rows[-1]["kind"] == "edit_anchor_miss"


def test_json_failure_log_records_only_safe_parser_metadata(tmp_path, monkeypatch):
    """The failure record contains the parser location, never the malformed response."""
    import json
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOG_FILE_PATH", str(tmp_path / "ab.log"))
    feedback = {}
    raw = '{"note":"private_generated_text","broken": }'
    fix_engine.parse_and_apply(raw, str(tmp_path), feedback_out=feedback)
    fix_engine._log_fix_failure({}, "o/r:1", 1, 3, "invalid_json", "test",
                                feedback, {}, "", {})
    record = json.loads((tmp_path / "fix_failures.jsonl").read_text())
    assert record["json_error"] == feedback["last_json_error"]
    assert record["json_error"]["category"] == "expecting_value"
    assert "private_generated_text" not in json.dumps(record)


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


def test_fleet_synced_files_are_skipped_outside_lm_only():
    """Files lm syncs in are not editable in another repo; lm itself, the repo's own agent and AGENTS.md are."""
    f = fix_engine._fleet_synced_path
    assert f("o/pxmx", ".claude/skills/add-webui-view/SKILL.md") and f("o/pxmx", ".github/fleet-rules.md")
    assert f("o/pxmx", ".github/hooks/x.py") and f("o/pxmx", "./.github/agents/a.agent.md")
    assert not f("o/lm", ".claude/skills/add-webui-view/SKILL.md")
    assert not f("o/pxmx", ".github/agents/pxmx-owner.agent.md") and not f("o/pxmx", "AGENTS.md")
    assert not f("o/pxmx", "src/app.py") and not f(None, ".github/fleet-rules.md")


def test_edit_to_a_synced_file_is_skipped_and_reported_as_fleet_owned(tmp_path):
    """A fix touching only a synced file applies nothing and reports fleet_owned_file; a real edit beside it still applies."""
    import json
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "fleet-rules.md").write_text("a\nEdit ONLY lm/.github/fleet-rules.md\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    synced = {"file": ".github/fleet-rules.md", "search": "a\n", "replace": "b\n"}
    fb = {}
    ok, applied, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "edits": [synced]}), str(tmp_path),
                                                feedback_out=fb, repo_full_name="o/pxmx")
    assert not ok and fb["last_reason"] == "fleet_owned_file" and (tmp_path / ".github" / "fleet-rules.md").read_text().startswith("a\n")
    fb = {}
    ok, applied, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "edits": [
        synced, {"file": "app.py", "search": "x = 1", "replace": "x = 2"}]}), str(tmp_path),
        feedback_out=fb, repo_full_name="o/pxmx")
    assert ok and set(applied) == {"app.py"} and fb["last_failures"]
    fb = {}
    ok, _, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "edits": [synced]}), str(tmp_path),
                                          feedback_out=fb, repo_full_name="o/lm")
    assert ok


def test_guard_does_not_apply_to_a_non_fleet_checkout(tmp_path):
    """A repo whose .github/fleet-rules.md lacks lm's marker (or has none) is not synced, so its own agent files stay editable."""
    import json
    (tmp_path / ".github" / "agents").mkdir(parents=True)
    (tmp_path / ".github" / "agents" / "a.agent.md").write_text("old\n")
    edit = {"file": ".github/agents/a.agent.md", "search": "old", "replace": "new"}
    ok, applied, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "edits": [edit]}), str(tmp_path),
                                                repo_full_name="o/other")
    assert ok and set(applied) == {".github/agents/a.agent.md"}


def test_empty_anchor_on_a_synced_file_does_not_block_the_repos_own_edit(tmp_path):
    """An empty-search edit to a synced file is skipped as fleet-owned, so the valid edit beside it still applies."""
    import json
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "fleet-rules.md").write_text("Edit ONLY lm/.github/fleet-rules.md\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    edits = [{"file": ".github/fleet-rules.md", "search": "", "replace": "b"},
             {"file": "app.py", "search": "x = 1", "replace": "x = 2"}]
    ok, applied, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "edits": edits}), str(tmp_path),
                                                repo_full_name="o/pxmx")
    assert ok and set(applied) == {"app.py"}


def test_fleet_owned_reason_needs_every_edit_skipped_and_covers_absent_files(tmp_path):
    """A synced file absent from the checkout still reports fleet_owned_file; a missed repo-own edit beside it does not."""
    import json
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "fleet-rules.md").write_text("Edit ONLY lm/.github/fleet-rules.md\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    gone = {"file": ".claude/skills/s/SKILL.md", "search": "a", "replace": "b"}
    fb = {}
    ok, _, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "edits": [gone]}), str(tmp_path),
                                          feedback_out=fb, repo_full_name="o/pxmx")
    assert not ok and fb["last_reason"] == "fleet_owned_file"
    miss = {"file": "app.py", "search": "nope", "replace": "b"}
    fb = {}
    ok, _, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "edits": [gone, miss]}), str(tmp_path),
                                          feedback_out=fb, repo_full_name="o/pxmx")
    assert not ok and fb["last_reason"] == "edit_anchor_miss"


def _fleet_repo(tmp_path):
    """Make a fleet checkout (lm's marker in fleet-rules.md) holding one own file, app.py."""
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "fleet-rules.md").write_text("Edit ONLY lm/.github/fleet-rules.md\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    return tmp_path


def test_stub_edit_beside_a_fleet_owned_fixes_entry_reports_fleet_owned(tmp_path):
    """An edit stub for a file also listed in fixes is one target, so a skipped synced fixes entry gives fleet_owned_file."""
    import json
    _fleet_repo(tmp_path)
    path = ".claude/skills/s/SKILL.md"
    data = {"confidence": 0.9, "edits": [{"file": path}], "fixes": {path: "new\n"}}
    fb = {}
    ok, _, _ = fix_engine.parse_and_apply(json.dumps(data), str(tmp_path), feedback_out=fb, repo_full_name="o/pxmx")
    assert not ok and fb["last_reason"] == "fleet_owned_file"


def test_repo_prefixed_absent_synced_path_with_empty_search_is_skipped(tmp_path):
    """A repo-prefixed new synced path with an empty search is skipped as fleet-owned; the repo's own edit still applies."""
    import json
    _fleet_repo(tmp_path)
    edits = [{"file": "pxmx/.claude/skills/new/SKILL.md", "search": "", "replace": "b"},
             {"file": "app.py", "search": "x = 1", "replace": "x = 2"}]
    ok, applied, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "edits": edits}), str(tmp_path),
                                                repo_full_name="o/pxmx")
    assert ok and set(applied) == {"app.py"}
    assert not (tmp_path / ".claude").exists() and not (tmp_path / "pxmx").exists()


def test_whole_file_fix_of_a_synced_file_is_refused(tmp_path):
    """A fixes-only whole-file rewrite of a synced file applies nothing, reports fleet_owned_file and leaves the file."""
    import json
    _fleet_repo(tmp_path)
    fb = {}
    ok, _, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "fixes": {".github/fleet-rules.md": "x\n"}}),
                                          str(tmp_path), feedback_out=fb, repo_full_name="o/pxmx")
    assert not ok and fb["last_reason"] == "fleet_owned_file"
    assert (tmp_path / ".github" / "fleet-rules.md").read_text().startswith("Edit ONLY")


def test_whole_file_fix_applies_the_own_file_beside_a_synced_one(tmp_path):
    """In one fixes dict the synced file is skipped and the repo's own file is written."""
    import json
    _fleet_repo(tmp_path)
    fixes = {".github/fleet-rules.md": "x\n", "app.py": "x = 2\n"}
    ok, applied, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "fixes": fixes}), str(tmp_path),
                                                repo_full_name="o/pxmx")
    assert ok and set(applied) == {"app.py"} and (tmp_path / "app.py").read_text().strip() == "x = 2"
    assert (tmp_path / ".github" / "fleet-rules.md").read_text().startswith("Edit ONLY")


def test_extra_prefix_cannot_reach_a_synced_file_that_exists(tmp_path):
    """'pxmx/sub/.github/fleet-rules.md' resolves to the existing synced file, so the guard refuses it."""
    import json
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "fleet-rules.md").write_text("a\nEdit ONLY lm/.github/fleet-rules.md\n")
    edit = {"file": "pxmx/sub/.github/fleet-rules.md", "search": "a\n", "replace": "b\n"}
    fb = {}
    ok, _, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "edits": [edit]}), str(tmp_path),
                                          feedback_out=fb, repo_full_name="o/pxmx")
    assert not ok and fb["last_reason"] == "fleet_owned_file"
    assert (tmp_path / ".github" / "fleet-rules.md").read_text().startswith("a\n")


def test_full_file_fix_is_checked_on_the_path_it_writes(tmp_path):
    """A whole-file fix whose odd prefix resolves to the repo's own agent but writes inside synced agents/ is refused."""
    import json
    d = tmp_path / ".github" / "agents"
    d.mkdir(parents=True)
    (tmp_path / ".github" / "fleet-rules.md").write_text("Edit ONLY lm/.github/fleet-rules.md\n")
    (d / "pxmx-owner.agent.md").write_text("own\n")
    path = ".github/agents/sub/.github/agents/pxmx-owner.agent.md"
    fb = {}
    ok, _, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "fixes": {path: "x\n"}}), str(tmp_path),
                                          feedback_out=fb, repo_full_name="o/pxmx")
    assert not ok and not (d / "sub").exists()


def test_in_repo_symlink_cannot_reach_a_synced_file(tmp_path):
    """An alias symlinked to the repo root must not let an edit or whole-file fix write a synced file."""
    import json
    import os
    (tmp_path / ".github").mkdir()
    rules = tmp_path / ".github" / "fleet-rules.md"
    rules.write_text("a\nEdit ONLY lm/.github/fleet-rules.md\n")
    os.symlink(".", tmp_path / "alias")
    for body in ({"edits": [{"file": "pxmx/alias/.github/fleet-rules.md", "search": "a\n", "replace": "b\n"}]},
                 {"edits": [{"file": "alias/.github/fleet-rules.md", "search": "a\n", "replace": "b\n"}]},
                 {"fixes": {"alias/.github/fleet-rules.md": "zzz\n"}}):
        ok, _, _ = fix_engine.parse_and_apply(json.dumps(dict(body, confidence=0.9)), str(tmp_path),
                                              repo_full_name="o/pxmx")
        assert not ok and rules.read_text().startswith("a\n")


def test_malformed_file_value_beside_a_synced_fix_still_reports_fleet_owned(tmp_path):
    """A list-valued file in an edit is ignored; it must not crash the reason selection."""
    import json
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "fleet-rules.md").write_text("Edit ONLY lm/.github/fleet-rules.md\n")
    body = {"confidence": 0.9, "edits": [{"file": ["x"], "search": "a", "replace": "b"}],
            "fixes": {".github/fleet-rules.md": "zzz\n"}}
    fb = {}
    ok, _, _ = fix_engine.parse_and_apply(json.dumps(body), str(tmp_path), feedback_out=fb, repo_full_name="o/pxmx")
    assert not ok and fb["last_reason"] == "fleet_owned_file"
