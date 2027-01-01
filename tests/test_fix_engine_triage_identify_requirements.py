#!/usr/bin/env python3
"""Self-test for fix_engine.py's triage (site #1) and identify_files (site #2)
requirements= conversions (LLM Selection Redesign, Phase 5).

Run:  python3 test_fix_engine_triage_identify_requirements.py

fix_engine.py cannot be imported directly (it transitively pulls in main.py's
circular import chain), so this extracts analyze_issue/identify_files_to_fix
via ast and execs them with stubbed dependencies — the established
convention in this repo (see test_dedup_llm_adjudication.py).

Covers:
1. analyze_issue: call_llm is invoked with requirements=LlmRequirements(
   complexity="trivial", needs_structured_output=True) instead of
   task_kind="triage"; existing actionable/non-actionable JSON parsing is
   unaffected.
2. identify_files_to_fix: call_llm is invoked with requirements=LlmRequirements(
   complexity="small", needs_structured_output=True) instead of
   task_kind="identify_files", with min_context_tokens scaling with the
   actual (file-list-inclusive) prompt size.
"""
import ast
import json
import os
import re
from pathlib import Path

from _paths import FIX_ENGINE


class _NoLog:
    def __getattr__(self, _):
        return lambda *a, **k: None


# analyze_issue's except clause references these exception classes; the stub keeps
# the fail-safe path evaluable inside the restricted exec namespace.
_LLM_CLIENT_STUB = type("Client", (), {
    "LmPoolDeferred": type("LmPoolDeferred", (Exception,), {}),
    "LmPoolDispatchUnknown": type("LmPoolDispatchUnknown", (Exception,), {})})


def _load_fix_engine_ns(want_funcs, extra_ns=None):
    src = Path(FIX_ENGINE).read_text()
    tree = ast.parse(src)
    segs = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in want_funcs:
            segs.append(ast.get_source_segment(src, node))
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) in ("_BUG_REPORT_ID_RE", "_SENTINEL_ESCALATION")
                for t in node.targets):
            segs.append(ast.get_source_segment(src, node))
    ns = {"re": re, "json": json, "os": os, "logger": _NoLog()}
    if extra_ns:
        ns.update(extra_ns)
    exec("\n\n".join(segs), ns)
    return ns


def _check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    return cond


class _FakeIssue:
    def __init__(self, title, body):
        self.title = title
        self.body = body

    def get_comments(self):
        return []


def main():
    ok = True

    # ---- 1. analyze_issue (site #1, triage) ----
    captured = {}

    def _capturing_call_llm(prompt, **kwargs):
        captured["prompt"] = prompt
        captured["kwargs"] = kwargs
        return '{"actionable": true, "request": ""}'

    ns1 = _load_fix_engine_ns(
        # analyze_issue reaches its JSON locator through the shared _extract_raw
        # helper (#1267), so the helper must be extracted alongside it; the
        # llm_client stub keeps the fail-safe except path from NameError-ing.
        {"analyze_issue", "_extract_raw"},
        {
            "call_llm": _capturing_call_llm,
            "load_config": lambda: {"TRIAGE_STRICTNESS": "Moderate"},
            "_robust_json_loads": json.loads,
            "is_llm_cooldown_error": lambda e: False,
            "llm_client": _LLM_CLIENT_STUB,
        },
    )
    actionable, request = ns1["analyze_issue"](_FakeIssue("A crash", "Stack trace: NPE at line 5"))
    kw = captured.get("kwargs", {})
    ok &= _check("analyze_issue: call_llm invoked with requirements= (not task_kind=)",
                 "requirements" in kw and "task_kind" not in kw)
    reqs1 = kw.get("requirements")
    ok &= _check("analyze_issue: requirements.complexity == 'trivial'",
                 reqs1 is not None and reqs1.complexity == "trivial")
    ok &= _check("analyze_issue: requirements.needs_structured_output is True",
                 reqs1 is not None and reqs1.needs_structured_output is True)
    ok &= _check("analyze_issue: min_context_tokens scales with the prompt",
                 reqs1 is not None and reqs1.min_context_tokens == len(captured["prompt"]) // 4 > 0)
    ok &= _check("analyze_issue: existing actionable-JSON parsing still works",
                 actionable is True and request == "")

    # A "File a Bug" report skips the LLM triage call entirely (existing behavior) —
    # confirm that path still short-circuits and never touches call_llm.
    captured2 = {}
    ns1b = _load_fix_engine_ns(
        {"analyze_issue", "_extract_raw"},
        {
            "call_llm": lambda *a, **k: captured2.setdefault("called", True) and "{}",
            "load_config": lambda: {"TRIAGE_STRICTNESS": "Moderate"},
            "_robust_json_loads": json.loads,
            "is_llm_cooldown_error": lambda e: False,
            "llm_client": _LLM_CLIENT_STUB,
        },
    )
    actionable2, _ = ns1b["analyze_issue"](
        _FakeIssue("Bug report", "<!-- bug-report-id: abc123 -->\nSome details"))
    ok &= _check("analyze_issue: a 'File a Bug' report skips the LLM call entirely",
                 actionable2 is True and "called" not in captured2)

    # ---- 2. identify_files_to_fix (site #2) ----
    captured3 = {}

    def _capturing_call_llm2(prompt, **kwargs):
        captured3["prompt"] = prompt
        captured3["kwargs"] = kwargs
        return '["src/a.py", "src/b.py"]'

    ns2 = _load_fix_engine_ns(
        # The real array extractor is pulled in rather than stubbed: it is the
        # thing that replaced the old greedy `\[.*\]` match, so stubbing it here
        # would hide a regression in exactly the code this test exercises.
        # _extract_cited_paths is the retry re-targeting helper (case 3 below).
        {"identify_files_to_fix", "_first_json_array_of_strings", "_json_string_spans",
         "_extract_cited_paths"},
        {
            "call_llm": _capturing_call_llm2,
            "_robust_json_loads": json.loads,
            "_extract_issue_identifiers": lambda body: [],
            "_grep_files_for_identifiers": lambda repo_path, all_files, identifiers: [],
            "_extract_error_symbols": lambda body: [],
            "is_llm_cooldown_error": lambda e: False,
        },
    )
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "src"), exist_ok=True)
        with open(os.path.join(tmp, "src", "a.py"), "w") as f:
            f.write("pass\n")
        with open(os.path.join(tmp, "src", "b.py"), "w") as f:
            f.write("pass\n")
        files = ns2["identify_files_to_fix"](tmp, "Something is broken in a.py")

    kw2 = captured3.get("kwargs", {})
    ok &= _check("identify_files_to_fix: call_llm invoked with requirements= (not task_kind=)",
                 "requirements" in kw2 and "task_kind" not in kw2)
    reqs2 = kw2.get("requirements")
    ok &= _check("identify_files_to_fix: requirements.complexity == 'small'",
                 reqs2 is not None and reqs2.complexity == "small")
    ok &= _check("identify_files_to_fix: requirements.needs_structured_output is True",
                 reqs2 is not None and reqs2.needs_structured_output is True)
    ok &= _check("identify_files_to_fix: min_context_tokens scales with the (file-list-inclusive) prompt",
                 reqs2 is not None and reqs2.min_context_tokens == len(captured3["prompt"]) // 4 > 0)
    ok &= _check("identify_files_to_fix: existing JSON-array parsing still returns the LLM's file list",
                 files == ["src/a.py", "src/b.py"])

    # ---- 3. identify_files_to_fix RETRY re-targeting (site #2, error_context) ----
    # On a REVIEW-REJECTION retry (retarget=True), a reviewer's "wrong file — the
    # real path is core/.../self_update.py" feedback must LEAD the candidate list
    # so the next attempt re-targets instead of re-editing the rejected decoy.
    # Reproduces the AppBuilder lm#452 failure mode. Non-review failures must NOT
    # re-target (the target file was correct), and a decoy the previous attempt
    # actually modified (avoid_paths) must never lead even when the reviewer names
    # it — this is the state-conflation fix from PR #152's review.
    ns3 = _load_fix_engine_ns(
        {"identify_files_to_fix", "_first_json_array_of_strings", "_json_string_spans",
         "_extract_cited_paths"},
        {
            # LLM still "guesses" the decoy the previous attempt already edited.
            "call_llm": lambda *a, **k: '["install_all.sh"]',
            "_robust_json_loads": json.loads,
            "_extract_issue_identifiers": lambda body: [],
            "_grep_files_for_identifiers": lambda repo_path, all_files, identifiers: [],
            "_extract_error_symbols": lambda body: [],
            "is_llm_cooldown_error": lambda e: False,
        },
    )
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "core", "src", "messaging"), exist_ok=True)
        real = os.path.join("core", "src", "messaging", "self_update.py")
        with open(os.path.join(tmp, real), "w") as f:
            f.write("pass\n")
        with open(os.path.join(tmp, "install_all.sh"), "w") as f:
            f.write("echo hi\n")
        critique = ("Reviewer rejected the fix: the patch edits install_all.sh but the real "
                    "path is core/src/messaging/self_update.py:733 — target self_update.py.")
        # (a) review rejection → re-target: cited correct file leads.
        retry_files = ns3["identify_files_to_fix"](
            tmp, "self-update git lock error", error_context=critique, retarget=True)
        # (b) non-review failure (retarget=False, the default) → do NOT re-target:
        # the target file was correct, so cited is suppressed and the LLM's same
        # guess is kept (no relocation to the reviewer-named file).
        nonreview = ns3["identify_files_to_fix"](
            tmp, "self-update git lock error",
            error_context="AI generated invalid JSON format")
        # (c) bare-name phrasing names the decoy FIRST; excluding the file the
        # previous attempt modified (avoid_paths) still makes the correct file lead.
        bare = ("Reviewer rejected the fix: install_all.sh is not where the bug is; "
                "edit self_update.py instead.")
        retarget_avoided = ns3["identify_files_to_fix"](
            tmp, "self-update git lock error", error_context=bare,
            retarget=True, avoid_paths=["install_all.sh"])

    ok &= _check("identify_files_to_fix: reviewer-cited file LEADS on a review-rejection retry",
                 bool(retry_files) and retry_files[0] == real)
    ok &= _check("identify_files_to_fix: non-review failure does NOT re-target (keeps target file)",
                 bool(nonreview) and nonreview[0] == "install_all.sh" and real not in nonreview[:1])
    ok &= _check("identify_files_to_fix: avoid_paths keeps a rejected decoy from leading",
                 bool(retarget_avoided) and retarget_avoided[0] == real)
    ok &= _check("identify_files_to_fix: no error_context anchors nothing (unchanged behavior)",
                 ns3["_extract_cited_paths"](None, [real]) == [])
    ok &= _check("_extract_cited_paths: avoid= excludes a previously-modified decoy",
                 "install_all.sh" not in ns3["_extract_cited_paths"](
                     critique, [real, "install_all.sh"], avoid=["install_all.sh"]))

    print()
    if ok:
        print("ALL CASES PASSED")
        return 0
    print("ONE OR MORE CASES FAILED")
    return 1


if __name__ == "__main__":
    print("Running fix_engine.py triage/identify_files requirements= self-test...")
    import sys
    sys.exit(main())
