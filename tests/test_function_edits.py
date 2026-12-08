"""Function-replacement edits: {"file","function","replace"} located by ast, no verbatim anchor."""
import json

import pytest

import main  # noqa: F401 - import first: fix_engine has a circular import without it
import fix_engine

SRC = '''import os


def top(a):
    return a


class Svc:
    @staticmethod
    def run(x):
        return x

    def stop(self):
        return 0


def outer():
    def inner():
        return 1
    return inner


def run(y):
    return y
'''


def _apply(tmp_path, edit, src=SRC, name="m.py", **kw):
    """Write src, apply one edit through parse_and_apply; return (ok, new text, feedback)."""
    (tmp_path / name).write_text(src)
    fb = {}
    ok, _, _ = fix_engine.parse_and_apply(
        json.dumps({"confidence": 0.9, "edits": [edit]}), str(tmp_path), feedback_out=fb, **kw)
    return ok, (tmp_path / name).read_text(), fb


def _fe(function, replace, file="m.py"):
    """Build a function edit."""
    return {"file": file, "function": function, "replace": replace}


def test_module_function_replaced(tmp_path):
    """A module-level function is replaced whole."""
    ok, out, _ = _apply(tmp_path, _fe("top", "def top(a):\n    return a + 1"))
    assert ok and "return a + 1" in out and "return a\n" not in out.split("class")[0]


def test_method_via_class_name_and_indent_reapplied(tmp_path):
    """Class.name picks the method; an unindented replacement is re-indented, decorators span replaced."""
    ok, out, _ = _apply(tmp_path, _fe("Svc.run", "    @staticmethod\n    def run(x):\n        return x * 2"))
    assert ok
    assert "    @staticmethod\n    def run(x):\n        return x * 2\n\n    def stop" in out
    assert out.count("@staticmethod") == 1
    ok, out, _ = _apply(tmp_path, _fe("Svc.stop", "def stop(self):\n    return 5"))
    assert ok and "    def stop(self):\n        return 5\n" in out


def test_nested_function_found(tmp_path):
    """A nested function is found by its bare name."""
    ok, out, _ = _apply(tmp_path, _fe("inner", "def inner():\n    return 2"))
    assert ok and "        return 2\n    return inner" in out


def test_ambiguous_bare_name_is_a_miss(tmp_path):
    """'run' is a module function and a method: ambiguous, so a miss naming the function."""
    ok, out, fb = _apply(tmp_path, _fe("run", "def run(y):\n    return 0"))
    assert not ok and out == SRC
    assert "'run'" in fb["last_failures"][0] and fb["last_reason"] == "edit_anchor_miss"


def test_unknown_name_is_a_miss(tmp_path):
    """A function that does not exist is a miss."""
    ok, out, fb = _apply(tmp_path, _fe("nope", "def nope():\n    pass"))
    assert not ok and out == SRC and "not found" in fb["last_failures"][0]


def test_rename_is_a_miss(tmp_path):
    """A replacement that renames the function is rejected."""
    ok, out, _ = _apply(tmp_path, _fe("top", "def other(a):\n    return a"))
    assert not ok and out == SRC


def test_syntax_error_is_a_miss(tmp_path):
    """A replacement that does not parse is rejected."""
    ok, out, _ = _apply(tmp_path, _fe("top", "def top(a:\n    return a"))
    assert not ok and out == SRC


def test_knob_off_is_a_miss(tmp_path):
    """With function_edits off the edit is refused with a clear message."""
    ok, out, fb = _apply(tmp_path, _fe("top", "def top(a):\n    return 1"), function_edits=False)
    assert not ok and out == SRC and "disabled" in fb["last_failures"][0]


def test_non_py_file_is_not_a_function_edit(tmp_path):
    """A non-.py file with a 'function' key is a malformed edit, never applied."""
    ok, out, _ = _apply(tmp_path, _fe("top", "def top(a):\n    return 1", file="m.txt"), name="m.txt")
    assert not ok and out == SRC


def test_span_helper_edges():
    """Unparseable source and a missing name give None."""
    assert fix_engine._function_edit_span("def (:", "x") is None
    assert fix_engine._function_edit_span(SRC, "Svc.nothing") is None


def test_extra_statement_after_function_is_a_miss(tmp_path):
    """A replacement with a second function or statement is not a single-function replace."""
    ok, out, _ = _apply(tmp_path, _fe("top", "def top(a):\n    return a\n\ndef extra():\n    pass"))
    assert not ok and out == SRC


def test_function_not_shown_in_full_is_a_miss(tmp_path):
    """A function edit is refused unless the old def appears whole in the code the model was shown."""
    edit = _fe("top", "def top(a):\n    return 1")
    ok, out, fb = _apply(tmp_path, edit, shown_text={})
    assert not ok and out == SRC and "not shown in full" in fb["last_failures"][0]
    half = {"m.py": "... (showing lines 1-5) ...\ndef top(a):\n"}
    ok, out, _ = _apply(tmp_path, edit, shown_text=half)
    assert not ok and out == SRC
    ok, out, _ = _apply(tmp_path, edit, shown_text={"m.py": "x\n" + SRC.split("\n\n\n")[1] + "\n...\n"})
    assert ok and "return 1" in out


def test_generation_schema_allows_function_edits():
    """The structured-output schema must not require 'search', or providers cannot emit the function form."""
    item = fix_engine._FIX_GENERATION_JSON_SCHEMA["properties"]["edits"]["items"]
    assert "function" in item["properties"] and "search" not in item["required"]


def test_shown_in_prompt_keeps_the_part_before_the_cap():
    """A file cut by the total-context cap keeps its leading part; a file the cap removed is dropped."""
    ctx = "\n--- FILE: a.py ---\nAAAA\nBBBB\n--- FILE: b.py ---\nCC"
    out = fix_engine._shown_in_prompt(ctx, {"a.py": (ctx.index("AAAA"), "AAAA\nBBBB"),
                                            "b.py": (ctx.index("CC"), "CCCCCC"), "c.py": (len(ctx), "D")})
    assert out == {"a.py": "AAAA\nBBBB", "b.py": "CC"}


def test_identical_copy_shown_does_not_stand_in(tmp_path):
    """Two identical defs but only one shown: an edit naming the unseen one is refused."""
    src = "class A:\n    def run(self):\n        return 0\n\n\nclass B:\n    def run(self):\n        return 0\n"
    one = "    def run(self):\n        return 0"
    edit = _fe("B.run", "def run(self):\n    return 1")
    ok, out, _ = _apply(tmp_path, edit, src=src, shown_text={"m.py": one})
    assert not ok and out == src
    ok, out, _ = _apply(tmp_path, edit, src=src, shown_text={"m.py": one + "\n" + one})
    assert ok and "return 1" in out


def test_earlier_edit_cannot_hide_an_identical_unseen_copy(tmp_path):
    """Editing the shown copy first must not make the unseen identical copy look shown."""
    src = "class A:\n    def run(self):\n        return 0\n\n\nclass B:\n    def run(self):\n        return 0\n"
    (tmp_path / "m.py").write_text(src)
    one = "    def run(self):\n        return 0"
    edits = [_fe("A.run", "def run(self):\n    return 5"), _fe("B.run", "def run(self):\n    return 1")]
    ok, _, _ = fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "edits": edits}), str(tmp_path),
                                          feedback_out={}, shown_text={"m.py": one})
    assert "return 1" not in (tmp_path / "m.py").read_text()


def test_search_edit_cannot_make_unseen_function_look_shown(tmp_path):
    """A search/replace that rewrites an unseen def must not let a function edit replace it."""
    src = "def a():\n    return 0\n\n\ndef b():\n    return 0\n"
    (tmp_path / "m.py").write_text(src)
    edits = [{"file": "m.py", "search": "def b():\n    return 0", "replace": "def b():\n    return 9"},
             _fe("b", "def b():\n    return 1")]
    fix_engine.parse_and_apply(json.dumps({"confidence": 0.9, "edits": edits}), str(tmp_path),
                               feedback_out={}, shown_text={"m.py": "def a():\n    return 0"})
    assert "return 1" not in (tmp_path / "m.py").read_text()


def test_shown_in_prompt_uses_recorded_offsets_not_quoted_headers():
    """A file block quoted inside a.py, with b's code after it, must not count for b when the
    real b block was cut by the cap."""
    body = "x = 1\ndef f():\n    return 0\n"
    a = "s = 1\n# --- FILE: b.py ---\n" + body
    ctx = "\n--- FILE: a.py ---\n" + a
    out = fix_engine._shown_in_prompt(ctx, {"a.py": (ctx.index(a), a), "b.py": (len(ctx) + 40, body)})
    assert "b.py" not in out and out["a.py"] == a


def test_invented_file_is_reported_as_a_miss_not_no_edits(tmp_path):
    """An edit to a file the repo lacks tells the retry which file was invented (ab#712)."""
    ok, _, fb = _apply(tmp_path, {"file": "ab/ops_alerts.py", "search": "a", "replace": "b"})
    assert not ok and fb["last_reason"] == "edit_anchor_miss"
    assert "ab/ops_alerts.py" in fb["last_failures"][0] and "does not exist" in fb["last_failures"][0]


def test_wrong_directory_resolves_only_a_unique_basename(tmp_path):
    """A wrong directory maps to the one file with that name; duplicates and misses stay unresolved."""
    (tmp_path / "WebUI" / "js").mkdir(parents=True)
    (tmp_path / "WebUI" / "js" / "table-filter.js").write_text("x")
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "dup.py").write_text("x")
    (tmp_path / "b" / "dup.py").write_text("x")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "junk.py").write_text("x")
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "WebUI", "a", "b"], cwd=tmp_path, check=True)
    assert fix_engine._strip_repo_prefix(str(tmp_path), "lm/x/junk.py") is None
    assert fix_engine._strip_repo_prefix(str(tmp_path), "lm/js/table-filter.js") == "WebUI/js/table-filter.js"
    assert fix_engine._strip_repo_prefix(str(tmp_path), "lm/x/dup.py") is None
    assert fix_engine._strip_repo_prefix(str(tmp_path), "lm/js/missing.js") is None


def _capture_fix_prompt(monkeypatch, tmp_path, error_context):
    """Run apply_ai_fix with a stubbed lm_complete and return the coding prompt it sent."""
    seen = []
    (tmp_path / "m.py").write_text(SRC)
    cfg = {"FIX_MAX_FILES": 10, "FIX_MAX_FILE_CHARS": 6000,
           "FIX_MAX_CONTEXT_CHARS": 12000, "fix_repo_grep_chars": 6000}

    def lm_complete(task, prompt, system, config, **kwargs):
        """Record the coding prompt and answer with an empty fix."""
        seen.append(prompt)
        return '{"confidence": 0.9, "edits": []}'

    monkeypatch.setattr(fix_engine, "load_config", lambda: cfg)
    monkeypatch.setattr(fix_engine.llm_client, "lm_pool_only", lambda c: True)
    monkeypatch.setattr(fix_engine.llm_client, "lm_complete", lm_complete)
    monkeypatch.setattr(fix_engine, "_ladder_exclusions", lambda c, excl: None)
    monkeypatch.setattr(fix_engine, "_fix_model_exclusions", lambda c, excl: ())
    fix_engine.apply_ai_fix(str(tmp_path), "BUG: top returns a", files_override=["m.py"],
                            error_context=error_context)
    return seen[0]


@pytest.mark.parametrize("error_context", [None, "Previous attempt returned no edits."])
def test_fix_prompt_advertises_new_file_fixes(monkeypatch, tmp_path, error_context):
    """Initial and retry prompts both offer the optional new-file fixes map and drop the two-keys rule."""
    prompt = _capture_fix_prompt(monkeypatch, tmp_path, error_context)
    assert '"fixes"' in prompt and "NEW file" in prompt
    assert "two keys" not in prompt
    assert "Never use an empty" in prompt


@pytest.mark.parametrize("error_context", [None, "Previous attempt returned no edits."])
def test_fix_prompt_allows_function_replace_only_for_whole_shown_function(monkeypatch, tmp_path, error_context):
    """Initial and retry prompts allow a function replacement only when the whole original function
    is shown contiguously, and otherwise require search/replace from a single shown region."""
    prompt = _capture_fix_prompt(monkeypatch, tmp_path, error_context)
    assert "is allowed ONLY if the ENTIRE original function" in prompt
    assert "contiguously in Current Relevant Code" in prompt
    assert "search/replace edits taken from a single shown region" in prompt


def test_mixed_targeted_edit_and_new_file_fix_apply(tmp_path):
    """One response edits an existing file and creates a new one; both land through parse_and_apply."""
    (tmp_path / "m.py").write_text(SRC)
    new_text = "def test_ok():\n    assert True\n"
    resp = {"confidence": 0.95,
            "edits": [{"file": "m.py", "search": "def top(a):\n    return a",
                       "replace": "def top(a):\n    return a + 1"}],
            "fixes": {"tests/test_new.py": new_text}}
    fb = {}
    ok, _, _ = fix_engine.parse_and_apply(json.dumps(resp), str(tmp_path), feedback_out=fb)
    assert ok, fb
    assert "return a + 1" in (tmp_path / "m.py").read_text()
    assert (tmp_path / "tests" / "test_new.py").read_text().strip() == new_text.strip()


def test_new_file_only_fixes_with_empty_edits(tmp_path):
    """A response that only creates a new file, with edits as [], is accepted."""
    new_text = "def test_ok():\n    assert True\n"
    resp = {"confidence": 0.95, "edits": [], "fixes": {"tests/test_new.py": new_text}}
    fb = {}
    ok, _, _ = fix_engine.parse_and_apply(json.dumps(resp), str(tmp_path), feedback_out=fb)
    assert ok, fb
    assert (tmp_path / "tests" / "test_new.py").read_text().strip() == new_text.strip()


def test_generation_schema_fixes_is_optional_string_map():
    """'fixes' is an optional object of path -> string; confidence and edits stay required."""
    schema = fix_engine._FIX_GENERATION_JSON_SCHEMA
    fixes = schema["properties"]["fixes"]
    assert fixes["type"] == "object" and fixes["additionalProperties"] == {"type": "string"}
    assert "fixes" not in schema["required"]
    assert schema["required"] == ["confidence", "edits"]
