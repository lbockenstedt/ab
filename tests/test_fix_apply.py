#!/usr/bin/env python3
"""Self-test for fix_engine's targeted-edit apply path (search/replace) and the
large-file windowing that feeds the model the buggy region.

Run:  python3 ab/test_fix_apply.py

fix_engine.py cannot be imported directly (its ``from main import …`` runs
FastAPI/logging init), so we extract the SOURCE of the pure helpers via ast and
exec them with a stub logger. This exercises the real code text.

Regression guard for the failure that made AppBuilder unable to fix a one-char
typo in a 22k-line file: the model was asked to reproduce the WHOLE file (it
truncated → the truncated-rewrite guard aborted every attempt) and the buggy
line lived past the head-truncation cutoff so the model never saw it. The fix:
window the file around issue identifiers, and accept targeted search/replace
edits that scale to any file size.
"""
import ast
import atexit
import base64
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path

from _paths import FIX_ENGINE


def _scratch_dir():
    """A mkdtemp scratch dir that is removed when the process exits (ab#1285)."""
    d = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, d, True)
    return d


def _load_funcs():
    src = Path(FIX_ENGINE).read_text()
    tree = ast.parse(src)
    want = {"_safe_repo_target", "_issue_identifiers", "_targeted_file_context",
            "parse_and_apply", "_claim_issue", "_release_issue", "_issue_claim_key",
            "_claim_issues", "_release_issues",
            "_robust_json_loads", "_sanitize_json_string_newlines", "_extract_raw",
            "_relax_json_fix_strings", "_repair_missing_object_keys",
            "_json_string_spans", "_looks_truncated_json", "_close_truncated_json",
            "_fetch_repo_file_for_review", "_repo_file_text",
            "_snippet_language_mismatch_hint", "_syntax_regressed", "_closest_line_hint", "_set_duplicate_noop", "_repo_grep_context", "_mask_line_values", "_GREP_EXTS",
            "_relaxed_edit_span", "_strip_repo_prefix", "_edits_shape", "_resolve_target_path",
            "_is_synced_target", "_fleet_synced_path", "_is_fleet_checkout",
            "_function_edit_span", "_apply_function_edit"}
    want_assign = {"_ISSUE_STOP_TOKENS", "_inflight_lock", "_inflight_issues",
                    "_JSON_BAD_ESCAPE_RE", "_JS_ONLY_TOKENS_RE", "_PY_ONLY_TOKENS_RE",
                    "_JS_EXTS", "_PY_EXTS", "_EDIT_OBJECT_KEYS",
                    "_FIX_JSON_KEYS", "_JSON_NEXT_MEMBER_RE", "_FIX_CODE_KEY_RE"}
    segs = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in want:
            segs.append(ast.get_source_segment(src, node))
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if getattr(t, "id", "") in want_assign:
                    segs.append(ast.get_source_segment(src, node))

    captured_errors = []

    class _L:
        def error(self, msg, *a, **k):
            captured_errors.append(msg)

        def __getattr__(self, _):
            return lambda *a, **k: None

    ns = {"os": os, "json": json, "re": re, "threading": threading,
          "base64": base64, "hashlib": hashlib, "logger": _L()}
    exec("\n\n".join(segs), ns)
    ns["_captured_errors"] = captured_errors
    return ns


def _check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    return cond


def test_unclosed_json_logs_thread_and_length_not_generated_code(tmp_path, caplog):
    """Malformed model output can be correlated with completion metadata without echoing it."""
    from test_self_scan_noise import _load_filter

    ns = _load_funcs()
    ns["logger"] = logging.getLogger("test.fix.diagnostics")
    ns["_close_truncated_json"] = lambda raw: None
    content = '{"edits":[{"search":"private generated code'
    feedback = {}
    with caplog.at_level(logging.ERROR, logger="test.fix.diagnostics"):
        result = ns["parse_and_apply"](content, str(tmp_path), feedback_out=feedback)
    assert not result[0] and feedback["last_reason"] == "truncated_json"
    assert f"{len(content)} chars" in caplog.text
    assert f"thread={threading.get_ident()}" in caplog.text
    assert "private generated code" not in caplog.text
    assert _load_filter()([{"module": "ab-core", "log": caplog.text}]) == []


def test_invalid_json_diagnostics_are_safe_and_reset(tmp_path):
    """A failed parse records only the first decoder category and position."""
    ns = _load_funcs()
    feedback = {}
    content = '{"note":"private_generated_text",\n"broken": }'
    assert not ns["parse_and_apply"](content, str(tmp_path), feedback_out=feedback)[0]
    assert feedback["last_reason"] == "invalid_json"
    assert feedback["last_json_error"] == {
        "category": "expecting_value", "line": 2, "column": 11,
        "offset": content.index("}"),
    }
    assert "private_generated_text" not in json.dumps(feedback["last_json_error"])
    ns["parse_and_apply"]('{"edits":[]}', str(tmp_path), feedback_out=feedback)
    assert feedback["last_json_error"] is None


def test_pure_truncation_only_unclosed_containers_reports_truncated_json(tmp_path):
    """The pure-truncation path: a response cut off with containers still open
    but no unterminated string -- "only unclosed containers", so the JSON was
    well-formed as far as it got.

    It must be classified ``truncated_json`` (the retry feedback "cut off,
    return FEWER and SMALLER edits"), NOT ``invalid_json`` (which would tell the
    model to re-check syntax that was never wrong) and NOT ``no_json`` (which
    would claim it said nothing at all).

    The gap flagged in issue #820: the heuristic ``_looks_truncated_json`` and
    the salvage helper ``_close_truncated_json`` are covered in isolation in
    test_builder_json_repair, and the salvages-into-shape case is covered in
    main(), but nothing pinned the mapping to ``last_reason`` at the
    parse_and_apply level for the case the repair CANNOT salvage -- the only edit
    is half-written, so ``_close_truncated_json`` has no complete element to
    close and returns None, and classification then falls back to the
    container-depth signal. (The existing test_unclosed_json... test exercises
    the complementary unterminated-STRING signal with the repair monkeypatched to
    None; this one exercises the container-only signal through the REAL repair.)
    """
    ns = _load_funcs()
    # Cut after a COMPLETE value: the last string ("s1") is closed, so the ONLY
    # signal _looks_truncated_json can see is the still-open { and [ containers.
    trunc = '{"confidence": 0.5, "edits": [{"file": "WebUI/main.js", "search": "s1"'
    feedback = {}
    ok, applied, _ = ns["parse_and_apply"](trunc, str(tmp_path), feedback_out=feedback)
    assert not ok and not applied
    assert feedback["last_reason"] == "truncated_json"
    # And -- the whole point of the reason split -- it is not mislabeled either
    # of the two adjacent failure kinds that need different retry advice.
    assert feedback["last_reason"] not in ("invalid_json", "no_json")


def test_pure_truncation_salvages_complete_edit_and_drops_half_written(tmp_path):
    """The salvage half of the pure-truncation path: a complete edit that landed
    before the cut is kept, while the half-written edit after it is dropped
    rather than closed into an accidental deletion. The "mixed" case -- but
    pinned at the parse_and_apply level through the REAL repair, not just the
    isolated helper."""
    ns = _load_funcs()
    (tmp_path / "a.js").write_text("x\n")
    # The second edit is cut off after "search": "z2" with no "replace".
    trunc = ('{"confidence": 0.4, "edits": '
             '[{"file": "a.js", "search": "x", "replace": "y"}, '
             '{"file": "b.js", "search": "z2"')
    feedback = {}
    ok, applied, _ = ns["parse_and_apply"](trunc, str(tmp_path), feedback_out=feedback)
    assert ok                              # the complete edit still applied
    assert "a.js" in applied               # ... the one that was whole
    assert "b.js" not in applied           # ... the half-written one was dropped
    assert feedback["last_reason"] is None  # success: no failure reason recorded


def test_mixed_case_top_level_keys_are_not_tolerated(tmp_path):
    """Case-sensitivity contract for the top-level fix object (#1241 follow-up of
    #1233), pinned as a deterministic assertion rather than a conditional one.

    ``parse_and_apply`` reads its top-level keys with case-SENSITIVE ``.get()`` --
    ``data.get("fixes")``, ``data.get("edits")``, ``data.get("confidence")``
    (fix_engine.py, the "Read the fixes, edits and confidence" block). A reply that
    names them mixed-case -- ``{"Confidence": ..., "Edits": ...}`` -- is therefore
    indistinguishable from an empty reply: the parsed object holds none of the
    lowercase keys, so nothing is applied, nothing is recorded as a shape, and the
    failure is classified ``no_edits``. It is NOT ``no_json`` (the object parsed
    cleanly) and NOT a crash, and -- by design -- it is not silently tolerated as a
    valid fix.

    This was the review follow-up that asked for the mixed-case check to stop
    gating its verdict on ``if not ok`` and instead assert the contract outright, so
    it fails deterministically if a later change makes the top-level keys
    case-insensitive or reclassifies the empty-object result. The assertion is pure
    (no filesystem-dependent branch), so its signal is identical on every FS.
    """
    ns = _load_funcs()
    for content in (
        '{"Confidence": 0.5, "Edits": []}',
        '{"Confidence": 0.9, "Fixes": {"a.js": "x\\n"}}',
        '{"Confidence": 0.9, "No_change": "nothing to do"}',
    ):
        feedback = {}
        ok, applied, conf = ns["parse_and_apply"](content, str(tmp_path), feedback_out=feedback)
        assert not ok
        assert applied == {}
        assert conf == 0.0
        assert feedback["last_reason"] == "no_edits"
        assert feedback["last_edits_shape"] == []


def main():
    ns = _load_funcs()
    feedback = {}
    ok = True

    # A 22k-line file with the typo at line 20357 and the real fn at 20307 —
    # both far past a 12k-char head-truncation. The top 2000 lines are FLOODED
    # with the common identifier "ldap" (also an issue identifier): a naive
    # file-order window would exhaust its budget on this noise and never reach the
    # buggy region — which is exactly how AppBuilder once "fixed" the crash with a
    # no-op stub instead of the typo. The rare-identifier-first ranking must still
    # surface the buggy call AND its correctly-spelled twin.
    lines = [f"// filler line {i}" for i in range(1, 22823)]
    for j in range(0, 2000):
        lines[j] = f"// ldap helper reference {j}"
    lines[20306] = "async function ensureLDAPTenants(force) {"
    lines[20356] = "    await ensureLDAPTennants();"
    big = "\n".join(lines)
    d = _scratch_dir()
    os.makedirs(os.path.join(d, "WebUI"))
    main_js = os.path.join(d, "WebUI", "main.js")
    Path(main_js).write_text(big)

    issue = "**Error:** Can't find variable: ensureLDAPTennants\nView: ldap / Users"

    ids = ns["_issue_identifiers"](issue)
    ok &= _check("identifiers include the mistyped symbol", "ensureLDAPTennants" in ids)

    win = ns["_targeted_file_context"](big, ids, max_chars=12000, window=60)
    ok &= _check("windowing returns a region (not head-truncation)", win is not None)
    ok &= _check("window contains the buggy line", "await ensureLDAPTennants();" in (win or ""))
    ok &= _check("window contains the real function", "async function ensureLDAPTenants(force)" in (win or ""))
    ok &= _check("window is tiny vs the whole file", win is not None and len(win) < 20000)

    edit_resp = json.dumps({"confidence": 0.97, "edits": [
        {"file": "WebUI/main.js",
         "search": "    await ensureLDAPTennants();",
         "replace": "    await ensureLDAPTenants();"}]})
    applied_ok, applied, conf = ns["parse_and_apply"](edit_resp, d)
    result = Path(main_js).read_text()
    ok &= _check("targeted edit applied", applied_ok and "WebUI/main.js" in applied)
    ok &= _check("typo removed", "ensureLDAPTennants" not in result)
    ok &= _check("file size preserved (no truncation)", result.count("\n") + 1 == 22822)

    bad = json.dumps({"confidence": 0.9, "edits": [
        {"file": "WebUI/main.js", "search": "nonexistent snippet zzz", "replace": "x"}]})
    bad_ok, bad_applied, _ = ns["parse_and_apply"](bad, d)
    ok &= _check("non-matching edit does NOT report success", bad_ok is False and not bad_applied)

    # A matched edit that only repeats a set item is refused with its own reason, not "anchor miss".
    with open(os.path.join(d, "kc.py"), "w") as kf:
        kf.write('KEEP = {"GET_AGENTS", "RUN"}\n')
    noop = json.dumps({"confidence": 0.9, "edits": [
        {"file": "kc.py", "search": 'KEEP = {"GET_AGENTS", "RUN"}',
         "replace": 'KEEP = {"GET_AGENTS", "RUN", "GET_AGENTS"}'}]})
    fb_noop = {}
    noop_ok, noop_applied, _ = ns["parse_and_apply"](noop, d, feedback_out=fb_noop)
    ok &= _check("set-duplicate edit is refused with reason noop_edit",
                 noop_ok is False and fb_noop.get("last_reason") == "noop_edit"
                 and fb_noop.get("noop_edits") == ["kc.py"])

    # ab#206: a response that stops so early it never emits a closing '}'
    # anywhere used to be reported as "no_json" (the LLM-said-nothing case) —
    # the top-level `{.*}` locator required a closing brace to even try, so
    # the truncation-repair fallback (_close_truncated_json) was unreachable
    # for the exact case it exists to rescue. It must now be recognized as
    # truncated_json and its complete edit salvaged.
    ns["parse_and_apply"]("ignored", d, feedback_out=feedback)
    trunc = ('{"confidence": 0.9, "edits": [{"file": "WebUI/main.js", '
             '"search": "    await ensureLDAPTenants();", '
             '"replace": "    await ensureLDAPTenants(); // patched"')
    trunc_ok, trunc_applied, _ = ns["parse_and_apply"](trunc, d, feedback_out=feedback)
    ok &= _check("a response with no closing brace at all is still salvaged",
                 trunc_ok and "WebUI/main.js" in trunc_applied)
    ok &= _check("... and is reported as truncated_json, not no_json",
                 feedback["last_reason"] != "no_json")

    # Regression guard for GitHub issue #755 ("Edit search snippet not found in
    # '...'; skipping this edit" — non-actionable, no context): the failing
    # snippet was computed (for the retry loop's last_failures) but never
    # logged, so the self-scanner's single-line capture had nothing to go on.
    # It must now appear directly in the logged ERROR line itself.
    ok &= _check("missing-snippet ERROR line embeds the actual failing snippet",
                 any("nonexistent snippet zzz" in m for m in ns["_captured_errors"]))

    esc = json.dumps({"confidence": 0.9, "edits": [
        {"file": "../escape.txt", "search": "a", "replace": "b"}]})
    esc_ok, esc_applied, _ = ns["parse_and_apply"](esc, d)
    ok &= _check("path traversal in an edit is rejected", esc_ok is False and not esc_applied)

    # lm#1071: a barren reply is the only failure that carries no structured
    # signal, so the raw text is the sole evidence of why it happened. It used
    # to live exclusively on a logger.debug() line, which production never
    # emits — lm#1071 retried barren every scan for hours with nothing in the
    # log but the canned "No JSON object was found in the response", which made
    # a model replying in prose look identical to a model never being called.
    # parse_and_apply must record the prefix for the caller's WARNING line.
    prose = ("I've reviewed the findings and I don't believe any code change "
             "is warranted here, so I am not proposing edits.")
    prose_ok, _pa, _pc = ns["parse_and_apply"](prose, d, feedback_out=feedback)
    ok &= _check("a prose reply does NOT report success", prose_ok is False)
    ok &= _check("... and is classified no_json",
                 feedback["last_reason"] == "no_json")
    ok &= _check("... and the raw reply prefix is captured for the log",
                 prose[:60] in feedback["last_raw_prefix"])
    ok &= _check("... bounded so untrusted model output cannot flood the log",
                 len(feedback["last_raw_prefix"]) <= 240)
    ns["parse_and_apply"]("x" * 5000, d, feedback_out=feedback)
    ok &= _check("a huge barren reply is truncated to the cap",
                 len(feedback["last_raw_prefix"]) == 240)
    ns["parse_and_apply"]("", d, feedback_out=feedback)
    ok &= _check("an EMPTY reply records an empty prefix, not a stale one",
                 feedback["last_raw_prefix"] == ""
                 and feedback["last_reason"] == "empty")

    # Regression guard for GitHub issue #760 ("No fixes could be applied
    # (core/src/simulations/routes.py: search snippet not found (starts with:
    # 'await r.json().catch(() => ({}))')))" — non-actionable): the search
    # snippet is JAVASCRIPT, applied against a .py file — it can never match,
    # because the model crossed the file/search pairing between a JS edit and
    # a Python edit in the same response. A plain "not found" gives no signal
    # toward THAT diagnosis; the language-mismatch hint should.
    routes_py = os.path.join(d, "routes.py")
    Path(routes_py).write_text("def handler(request):\n    return {}\n")
    js_in_py = json.dumps({"confidence": 0.9, "edits": [
        {"file": "routes.py", "search": "await r.json().catch(() => ({}))", "replace": "x"}]})
    ns["_captured_errors"].clear()
    mismatch_ok, mismatch_applied, _ = ns["parse_and_apply"](js_in_py, d)
    ok &= _check("JS-in-.py mismatched edit does NOT report success",
                 mismatch_ok is False and not mismatch_applied)
    ok &= _check("cross-language hint appears in the ERROR line",
                 any("looks like JavaScript, not Python" in m for m in ns["_captured_errors"]))

    # Regression guard for GitHub issue #735 (recurring "unterminated string
    # literal" / "invalid syntax" self-diagnosis failures): an LLM response with
    # a multi-line code snippet that has a LITERAL (unescaped) newline inside a
    # JSON string value — json.dumps() never produces this, so build the raw
    # string by hand the way a model's free-text output does.
    raw_newline_resp = (
        '{"confidence": 0.95, "edits": [{"file": "WebUI/main.js", '
        # search targets the ALREADY-FIXED line ("targeted edit applied" above
        # already replaced the typo in main_js) — a distinct sibling edit, not
        # a re-application of the first one.
        '"search": "    await ensureLDAPTenants();", '
        '"replace": "    await ensureLDAPTenants();\n    logAudit();"}]}'
    )
    nl_ok, nl_applied, _ = ns["parse_and_apply"](raw_newline_resp, d)
    nl_result = Path(main_js).read_text()
    ok &= _check("literal-newline-in-string response still parses and applies",
                 nl_ok and "WebUI/main.js" in nl_applied)
    ok &= _check("literal-newline replacement landed correctly",
                 "logAudit();" in nl_result and "ensureLDAPTennants" not in nl_result)

    # Regression guard for the recurring "invalid character '—' (U+2014)" /
    # "Expecting ',' delimiter" fix failures (blocked lm#210): the model's
    # search/replace CODE contains its OWN string literals with UNESCAPED
    # double-quotes (logger.error("…")), so json.loads reads the first inner
    # quote as the end of the value and everything after it (an em-dash, a
    # paren) as broken structure — the newline-repair and ast.literal_eval
    # fallbacks then choke. json.dumps can never produce this, so build the raw
    # response by hand the way a model's free-text output does: literal newlines
    # AND unescaped inner quotes AND a non-ASCII em-dash, all inside the value.
    code_old = ('        logger.error("TLS cert load failed: %s" — e)\n'
                '        raise')
    code_new = ('        logger.error("TLS cert load failed")\n'
                '        _ctx.verify_mode = ssl.CERT_REQUIRED\n'
                '        raise')
    srv_src = "def start(self):\n    if self.tls_enabled:\n" + code_old + "\n"
    srv_file = os.path.join(d, "core", "srv.py")
    os.makedirs(os.path.dirname(srv_file), exist_ok=True)
    Path(srv_file).write_text(srv_src)
    unescaped_quotes_resp = (
        '{"confidence": 0.95, "edits": [{"file": "core/srv.py", '
        '"search": "' + code_old + '", '
        '"replace": "' + code_new + '"}]}'
    )
    # It must not parse under strict JSON — otherwise the test proves nothing.
    strict_failed = False
    try:
        json.loads(unescaped_quotes_resp)
    except json.JSONDecodeError:
        strict_failed = True
    ok &= _check("malformed (unescaped-quote) response is NOT valid strict JSON",
                 strict_failed)
    uq_ok, uq_applied, _ = ns["parse_and_apply"](unescaped_quotes_resp, d)
    uq_result = Path(srv_file).read_text()
    ok &= _check("unescaped-inner-quote+em-dash response parses and applies",
                 uq_ok and "core/srv.py" in uq_applied)
    ok &= _check("unescaped-quote replacement landed (code preserved verbatim)",
                 "_ctx.verify_mode = ssl.CERT_REQUIRED" in uq_result
                 and '"TLS cert load failed"' in uq_result)

    # The repair must be a NO-OP on already-valid JSON — it must never corrupt a
    # well-formed response (other keys, arrays of short strings, escaped quotes).
    relax = ns["_relax_json_fix_strings"]
    valid_json = '{"a": "b", "c": ["d","e"], "search": "x", "f": {"g":"h"}}'
    ok &= _check("relax is a no-op on already-valid JSON",
                 relax(valid_json) == valid_json)
    already_escaped = '{"search": "a \\"q\\" b", "replace": "c"}'
    ok &= _check("relax preserves an already-escaped code value",
                 json.loads(relax(already_escaped))["search"] == 'a "q" b')

    # Regression guard for GitHub issue #753 ("Reviewer N (copilot) failed:
    # unsupported encoding: none"): PyGithub's ContentFile.decoded_content
    # raises AssertionError("unsupported encoding: none") when GitHub's
    # Contents API doesn't inline a file's content (e.g. >1MB), and that
    # escaped getattr(c, "decoded_content", None) — which only catches
    # AttributeError — breaking this function's documented "never raises"
    # contract and crashing the whole reviewer turn.
    class _OversizedContentFile:
        path = "big.bin"

        @property
        def decoded_content(self):
            assert False, "unsupported encoding: none"

    class _FakeRepo:
        def get_contents(self, path, ref=None):
            return _OversizedContentFile()

    oversized_out = ns["_fetch_repo_file_for_review"](_FakeRepo(), "deadbeef", "big.bin")
    ok &= _check("oversized-file AssertionError degrades to an error dict, not a raise",
                 isinstance(oversized_out, dict) and "error" in oversized_out)

    # In-flight claim: two workers can't process the same issue concurrently
    # (the reopen re-queue + a scan both grabbing an issue → duplicate commits).
    claim, release = ns["_claim_issue"], ns["_release_issue"]
    ok &= _check("first claim of an issue succeeds", claim("lm:102") is True)
    ok &= _check("second concurrent claim is rejected", claim("lm:102") is False)
    ok &= _check("a different issue is unaffected", claim("lm:103") is True)
    release("lm:102")
    ok &= _check("claim succeeds again after release (re-trigger)", claim("lm:102") is True)
    release("lm:999")  # releasing a non-held id must not raise
    ok &= _check("releasing a non-held id is a safe no-op", True)

    print()
    if ok:
        print("ALL CASES PASSED")
        return 0
    print("ONE OR MORE CASES FAILED")
    return 1


def test_an_edit_stub_for_a_file_written_by_fixes_is_not_an_error():
    """ab#539: the model listed a new test file as an edit with search/replace
    None while writing it whole under "fixes". Only a stub that "fixes" does
    not cover is logged as malformed."""
    ns = _load_funcs()
    apply, errors = ns["parse_and_apply"], ns["_captured_errors"]
    d = _scratch_dir()
    Path(os.path.join(d, "app.py")).write_text("x = 1\n")
    stub = {"file": "tests/test_new.py", "search": None, "replace": None}

    ok, applied, _ = apply(json.dumps({"confidence": 0.9, "edits": [
        stub, {"file": "app.py", "search": "x = 1", "replace": "x = 2"}],
        "fixes": {"tests/test_new.py": "def test_x():\n    assert True\n"}}), d)
    assert ok and set(applied) == {"app.py", "tests/test_new.py"}
    assert not [e for e in errors if "malformed edit" in e]

    apply(json.dumps({"confidence": 0.9, "edits": [stub]}), d)
    assert [e for e in errors if "malformed edit" in e]


def test_edit_path_with_repo_name_prefix_is_resolved(tmp_path):
    """Local models write "lm/core/src/x.py" for "core/src/x.py"; only leading
    directories are dropped (or a wrong directory with a unique file name), and a path
    that matches nothing is still skipped."""
    ns = _load_funcs()
    apply, errors = ns["parse_and_apply"], ns["_captured_errors"]
    (tmp_path / "core/src").mkdir(parents=True)
    (tmp_path / "core/src/x.py").write_text("a = 1\n")
    edit = {"search": "a = 1", "replace": "a = 2"}
    ok, applied, _ = apply(json.dumps({"confidence": 0.9, "edits": [
        dict(edit, file="lm/core/src/x.py")]}), str(tmp_path))
    assert ok and list(applied) == ["core/src/x.py"]
    assert (tmp_path / "core/src/x.py").read_text() == "a = 2\n"
    errors.clear()
    ok, _, _ = apply(json.dumps({"confidence": 0.9, "edits": [
        dict(edit, file="lm/other/y.py")]}), str(tmp_path))
    assert not ok and [e for e in errors if "does not exist" in e]
    assert ns["_strip_repo_prefix"](str(tmp_path), "../core/src/x.py") is None


def test_unsafe_repo_targets_remain_rejected(tmp_path):
    """Log filtering must never turn an absolute or escaping path into a write."""
    target = _load_funcs()["_safe_repo_target"]
    root = str(tmp_path)
    for path in ("/.github/workflows/promote-reusable.yml", "/etc/passwd",
                 "../escape.txt", ".github/../escape.txt", r"..\escape.txt", None):
        assert target(root, path) is None
    assert target(root, ".github/workflows/promote-reusable.yml") == str(
        tmp_path / ".github/workflows/promote-reusable.yml")


def test_symlinks_escaping_repo_are_rejected(tmp_path):
    """A symlinked parent directory or a relative final symlink must not escape."""
    target = _load_funcs()["_safe_repo_target"]
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("x\n")
    # Parent-directory symlink: the leaf is a plain (not yet existing) file.
    (repo / "linked-dir").symlink_to(outside, target_is_directory=True)
    assert target(str(repo), "linked-dir/file.py") is None
    assert target(str(repo), "linked-dir/secret.txt") is None
    # Relative final symlink: resolved against its own directory, not the cwd.
    (repo / "sub").mkdir()
    (repo / "sub" / "rel.txt").symlink_to("../../outside/secret.txt")
    assert target(str(repo), "sub/rel.txt") is None
    # Symlinks that stay inside the repo are still allowed.
    (repo / "inner").mkdir()
    (repo / "inner" / "ok.txt").write_text("y\n")
    (repo / "sub" / "ok.txt").symlink_to("../inner/ok.txt")
    (repo / "inner-link").symlink_to(repo / "inner", target_is_directory=True)
    assert target(str(repo), "sub/ok.txt") == str(repo / "sub" / "ok.txt")
    assert target(str(repo), "inner-link/new.py") == str(repo / "inner-link" / "new.py")


def test_empty_search_rejects_batch_before_any_writes(tmp_path):
    """Empty anchors surface retry feedback without partially applying a batch."""
    apply = _load_funcs()["parse_and_apply"]
    feedback = {}
    source = tmp_path / "app.py"
    source.write_text("x = 1\n")
    valid = {"file": "app.py", "search": "x = 1", "replace": "x = 2"}

    # Reject both existing-file edits and mistaken new-file creation requests.
    for target in ("app.py", "tests/test_new.py"):
        invalid = {"file": target, "search": "", "replace": "x = 3\n"}
        for edits in ([invalid], [valid, invalid], [invalid, valid]):
            result = apply(json.dumps({
                "confidence": 0.97, "edits": edits,
                "fixes": {"other.py": "y = 1\n"},
            }), str(tmp_path), feedback_out=feedback)
            assert result == (False, {}, 0.0)
            assert feedback["last_reason"] == "edit_anchor_miss"
            assert len(feedback["last_failures"]) == 1
            assert target in feedback["last_failures"][0]
            assert "search must be non-empty" in feedback["last_failures"][0]
            assert "'fixes'" in feedback["last_failures"][0]
            assert source.read_text() == "x = 1\n"
            assert not (tmp_path / "tests").exists()
            assert not (tmp_path / "other.py").exists()

    # A corrected retry clears the rejection; empty replacement still deletes.
    valid["replace"] = ""
    ok, applied, confidence = apply(json.dumps({
        "confidence": 0.97, "edits": [valid],
    }), str(tmp_path), feedback_out=feedback)
    assert ok and "app.py" in applied and confidence == 0.97
    assert source.read_text() == "\n"
    assert feedback["last_reason"] is None
    assert feedback["last_failures"] == []


def test_fix_apply():
    """pytest entry point. CI runs `pytest -q .`, which collects nothing from a
    script whose only entry point is main() under __main__ -- so every case in
    this file was written but never actually executed by CI. Expose the run so
    the apply/windowing/barren guards genuinely gate."""
    assert main() == 0


if __name__ == "__main__":
    print("Running fix_engine apply/windowing self-test...")
    sys.exit(main())


def test_no_change_reply_is_reported_not_retried_as_no_edits():
    """A coder that finds no code cause answers {"no_change": why, "edits": []}; the
    retry loop stops on it instead of asking for edits again (lm#1984, ab#647)."""
    apply = _load_funcs()["parse_and_apply"]
    d = _scratch_dir()
    fb = {}
    ok, applied, _ = apply(json.dumps({"no_change": "only a slow device", "edits": []}), d, feedback_out=fb)
    assert not ok and not applied
    assert fb["last_reason"] == "no_change_needed" and fb["no_change"] == "only a slow device"
    fb = {}
    apply(json.dumps({"confidence": 0.9, "edits": []}), d, feedback_out=fb)
    assert fb["last_reason"] == "no_edits"
