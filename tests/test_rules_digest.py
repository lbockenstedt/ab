import ast
import logging
import os
import sys
import textwrap
import types

import pytest

import main  # noqa: F401
import fix_engine
import fleet_checks


def test_rules_digest_non_empty_and_shorter():
    full = fleet_checks.rules_text()
    digest = fleet_checks.rules_digest()
    assert digest, "rules_digest() should be non-empty"
    assert len(digest) < len(full) * 0.4, (
        "digest should be < 35%% of full rules_text length: %d vs %d" % (len(digest), len(full))
    )
    assert "Fleet rules (digest; the full text is checked by CI and the reviewers):" in digest
    assert any(line.startswith("1. ") for line in digest.splitlines()), (
        "digest should contain at least one line starting with '1. '"
    )


def test_rules_digest_max_chars():
    digest = fleet_checks.rules_digest(500)
    assert len(digest) <= 500, "rules_digest(500) should be <= 500 chars"


def test_fix_body_for_coder_with_digest_true(monkeypatch):
    full = fleet_checks.rules_text()
    fix_body = "ISSUE\n\n" + full + "\n\nTAIL"
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"fix_prompt_rules_digest": True})
    result = fix_engine._fix_body_for_coder(fix_body, "ISSUE")
    assert "TAIL" in result
    assert "ISSUE" in result
    assert full not in result


def test_fix_body_for_coder_with_digest_false(monkeypatch):
    full = fleet_checks.rules_text()
    fix_body = "ISSUE\n\n" + full + "\n\nTAIL"
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"fix_prompt_rules_digest": False})
    result = fix_engine._fix_body_for_coder(fix_body, "ISSUE")
    assert result == fix_body


def test_digest_keeps_wrapped_and_bullet_wording():
    """Rules whose substance sits on later lines still carry it, and no line is empty after the title."""
    d = fleet_checks.rules_digest()
    vault = [ln for ln in d.splitlines() if "Credentials go in the vault" in ln][0]
    assert "vault" in vault.split(":", 1)[1].lower()
    tenant = [ln for ln in d.splitlines() if "Everything is tenant-scoped" in ln][0]
    assert tenant.split(":", 1)[1].strip()


def test_digest_includes_unbolded_rules():
    """The AB section's rules have no bold title; they still reach the coder."""
    d = fleet_checks.rules_digest()
    assert "0.90 confidence bar" in d and "config knob" in d


def test_digest_keeps_bullets_after_a_colon():
    """The caching rule's requirements sit in bullets after a colon; they must reach the coder."""
    d = fleet_checks.rules_digest()
    line = [ln for ln in d.splitlines() if "Caching contract" in ln][0]
    assert "in-memory cache" in line


def test_rules_quoted_in_the_issue_do_not_block_the_issue_cap(monkeypatch):
    """Rules pasted into the issue are left alone and the issue prefix is still capped."""
    full = fleet_checks.rules_text()
    issue = "X" * 500 + full
    monkeypatch.setattr(fix_engine, "load_config",
                        lambda: {"fix_prompt_rules_digest": True, "fix_prompt_issue_chars": 1000})
    out = fix_engine._fix_body_for_coder(issue + "\n\n" + full + "\n\nTAIL", issue)
    assert out.endswith("TAIL") and len(out) < len(issue) + len(full)


# ── Localization tests (ab#745) ──────────────────────────────────────────

# Filler that pushes the bug past the 6,000-char head cap used below.
_BUG_FILLER = "# filler line for padding the file\n" * 300


def _stub_fix_env(monkeypatch, identify_result):
    """Stub the network and model-ladder edges of apply_ai_fix; record what localization sees."""
    seen = {"identify": [], "identifiers": [], "window": [], "grep": [], "prompt": []}
    real_identifiers = fix_engine._issue_identifiers
    real_window = fix_engine._targeted_file_context

    def identifiers(text):
        """Record localization evidence before extracting real identifiers."""
        seen["identifiers"].append(text)
        return real_identifiers(text)

    def window(content, ids, max_chars, *args, **kwargs):
        """Record identifiers while exercising real source windowing."""
        seen["window"].append(list(ids))
        return real_window(content, ids, max_chars, *args, **kwargs)

    def grep(repo_path, ids, skip_paths=(), max_chars=6000, per_id=6):
        """Record grep identifiers without invoking external tools."""
        seen["grep"].append(list(ids))
        return "other.py:3: grep-hit"

    def identify(repo_path, body, error_context=None, retarget=False, avoid_paths=None):
        """Capture file-selection evidence and retry targeting options."""
        seen["identify"].append({"body": body, "error": error_context,
                                 "retarget": retarget, "avoid_paths": avoid_paths})
        return list(identify_result)

    def lm_complete(task, prompt, system, config, **kwargs):
        """Capture the coding prompt without dispatching inference."""
        seen["prompt"].append(prompt)
        return "{}"

    config = {"FIX_MAX_FILES": 10, "FIX_MAX_FILE_CHARS": 6000,
              "FIX_MAX_CONTEXT_CHARS": 12000, "fix_repo_grep_chars": 6000}
    monkeypatch.setattr(fix_engine, "load_config", lambda: config)
    monkeypatch.setattr(fix_engine, "identify_files_to_fix", identify)
    monkeypatch.setattr(fix_engine, "_issue_identifiers", identifiers)
    monkeypatch.setattr(fix_engine, "_targeted_file_context", window)
    monkeypatch.setattr(fix_engine, "_repo_grep_context", grep)
    monkeypatch.setattr(fix_engine.llm_client, "lm_pool_only", lambda cfg: True)
    monkeypatch.setattr(fix_engine.llm_client, "lm_complete", lm_complete)
    monkeypatch.setattr(fix_engine, "_ladder_exclusions", lambda cfg, excl: None)
    monkeypatch.setattr(fix_engine, "_fix_model_exclusions", lambda cfg, excl: ())
    return seen


@pytest.mark.parametrize("files_override", [None, ["large.py"]])
def test_localization_text_locates_files_and_windows_but_coder_keeps_policy(monkeypatch, tmp_path, files_override):
    """Only the bug evidence locates files, windows and greps; the coder prompt keeps the policy."""
    evidence = "Error: compute_total_widget returns the wrong sum"
    policy = "SKILL_POLICY_TOKEN: follow the recipe"
    bug = "def compute_total_widget(x):\n    return x - 1  # BUG_LINE\n"
    (tmp_path / "large.py").write_text(_BUG_FILLER + bug + "# tail\n")
    seen = _stub_fix_env(monkeypatch, identify_result=["large.py"])

    fix_engine.apply_ai_fix(str(tmp_path), evidence + "\n\n" + policy, files_override=files_override,
                            retarget=True, avoid_paths=["old.py"], localization_text=evidence)

    assert seen["identifiers"] == [evidence]
    if files_override is None:
        assert seen["identify"] == [{"body": evidence, "error": None,
                                     "retarget": True, "avoid_paths": ["old.py"]}]
    else:
        assert seen["identify"] == []
    assert seen["window"] and "compute_total_widget" in seen["window"][0]
    assert seen["grep"] and "compute_total_widget" in seen["grep"][0]
    prompt = seen["prompt"][0]
    assert "BUG_LINE" in prompt  # the window reached past the head cap
    assert "grep-hit" in prompt
    assert policy in prompt


@pytest.mark.parametrize("localization, expected", [(None, "BUG: body"), ("", "")])
def test_localization_none_falls_back_and_empty_stays_empty(monkeypatch, tmp_path, localization, expected):
    """None falls back to the issue body; an explicit empty string is not replaced."""
    (tmp_path / "a.py").write_text("x = 1\n")
    seen = _stub_fix_env(monkeypatch, identify_result=["a.py"])

    fix_engine.apply_ai_fix(str(tmp_path), "BUG: body", localization_text=localization)

    assert seen["identify"][0]["body"] == expected
    assert seen["identifiers"] == [expected]


def _process_single_issue_ast():
    """Parse the real fix_engine.py and return its source and the process_single_issue node."""
    src = open(os.path.join(os.path.dirname(fix_engine.__file__), "fix_engine.py"), encoding="utf-8").read()
    fn = next(n for n in ast.parse(src).body
              if isinstance(n, ast.FunctionDef) and n.name == "process_single_issue")
    return src, fn


def _is_fix_issue_assign(stmt):
    """True for the `fix_issue_text = ...` assignment."""
    return isinstance(stmt, ast.Assign) and any(getattr(t, "id", None) == "fix_issue_text" for t in stmt.targets)


def _compile_localization_slice():
    """Compile the real statements from `fix_issue_text =` up to the landed-fix precheck."""
    src, fn = _process_single_issue_ast()
    block = next(n.body for n in ast.walk(fn)
                 if isinstance(getattr(n, "body", None), list) and any(_is_fix_issue_assign(s) for s in n.body))
    start = next(i for i, s in enumerate(block) if _is_fix_issue_assign(s))
    end = next(i for i, s in enumerate(block) if "_should_precheck_landed_fix" in ast.get_source_segment(src, s))
    lines = src.splitlines()[block[start].lineno - 1:block[end].lineno - 1]
    code = ("def _slice(issue, issue_info, issue_id, was_reopened, repo_git):\n"
            + textwrap.indent(textwrap.dedent("\n".join(lines)), "    ")
            + "\n    return fix_issue_text, fix_body, localization_text\n")
    ns = {"logger": logging.getLogger("slice-test"),
          "_bug_report_fix_context": lambda body: "\nBUG_REPORT_LOG",
          "_module_log_fix_context": lambda body: "\nMODULE_LOG",
          "_regression_triage_context": lambda *args: "\nREGRESSION_TRIAGE",
          "_prior_failure_context": lambda info: "\nPRIOR_FAILURE" if info.get("failure_kind") else ""}
    exec(compile(code, "<process_single_issue slice>", "exec"), ns)
    return ns["_slice"]


@pytest.mark.parametrize("was_reopened", [False, True])
def test_process_single_issue_localization_keeps_bug_evidence_not_policy(monkeypatch, was_reopened):
    """The localization text carries title, bug logs and retry evidence, never skills or fleet rules."""
    skills = types.ModuleType("skills_loader")
    skills.skills_context = lambda: "SKILL_POLICY"
    skills.agents_context = lambda text: "AGENT_POLICY"
    fleet = types.ModuleType("fleet_checks")
    fleet.rules_text = lambda: "FLEET_RULES_POLICY"
    monkeypatch.setitem(sys.modules, "skills_loader", skills)
    monkeypatch.setitem(sys.modules, "fleet_checks", fleet)
    slice_fn = _compile_localization_slice()
    issue = types.SimpleNamespace(title="Widget sum wrong", body="Error: compute_total_widget off by one")

    _, fix_body, localization_text = slice_fn(issue, {"failure_kind": "timeout"}, "ab#745", was_reopened, None)

    for token in ("Widget sum wrong", "compute_total_widget", "BUG_REPORT_LOG", "MODULE_LOG", "PRIOR_FAILURE"):
        assert token in localization_text
    for token in ("SKILL_POLICY", "AGENT_POLICY", "FLEET_RULES_POLICY"):
        assert token not in localization_text
        assert token in fix_body
    assert ("REGRESSION_TRIAGE" in localization_text) is was_reopened


def test_process_single_issue_passes_localization_text_to_apply_ai_fix():
    """The real call to apply_ai_fix in process_single_issue passes localization_text by keyword."""
    _, fn = _process_single_issue_ast()
    calls = [n for n in ast.walk(fn)
             if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "apply_ai_fix"]
    assert any(kw.arg == "localization_text" for c in calls for kw in c.keywords)
