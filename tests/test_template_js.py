"""Self-tests for the _template_js extraction helpers (issues #1034 / #1051).

The helpers replace the suite's old ``html.split(marker)`` JS-extraction
idiom.  These tests pin the robustness claims on synthetic HTML (a marker
outside a ``<script>`` block must never match; a missing marker must fail
loudly instead of shifting the slice) and check the real template still yields
the regions and function bodies the migrated call sites consume.
"""

from pathlib import Path

import pytest

from _template_js import function_body, inline_scripts, script_region

TEMPLATE = (Path(__file__).resolve().parents[1] / "templates" / "index.html").read_text()

SUBMISSION_START = "// Manage restricted submission keys and display quarantined patches as text.\n"


def test_marker_outside_a_script_block_never_matches():
    """The core claim: HTML comments and attributes cannot shift the slice."""
    html = (
        "<!-- // manage keys: decoy -->\n"
        '<div data-note="// manage keys: decoy"></div>\n'
        "<script>\n"
        "// manage keys: real\n"
        "const a = 1;\n"
        "</script>\n"
    )
    assert script_region(html, "// manage keys: real", "const a = 1;") == "\n"
    with pytest.raises(ValueError, match="start marker"):
        script_region(html, "// manage keys: decoy", "const a = 1;")


def test_external_and_self_closing_script_tags_carry_no_inline_code():
    html = (
        '<script src="app.js"></script>\n'
        "<script/>\n"
        "<script>const real = 1;</script>\n"
    )
    assert inline_scripts(html) == ["const real = 1;"]


def test_function_body_skips_comments_strings_and_regexes():
    html = (
        "<script>\n"
        "        function tricky(d) {\n"
        "            // a } brace inside a comment\n"
        "            const re = /Let's Encrypt/i;\n"
        "            const s = 'it\\'s } fine';\n"
        "            const t = `tpl ${ {nested: '}'} } done`;\n"
        "            if (d) { return s + t + re.source; }\n"
        "        }\n"
        "        function next() { return 2; }\n"
        "</script>"
    )
    body = function_body(html, "        function tricky(d) {")
    assert "return s + t + re.source;" in body
    assert "next" not in body


def test_missing_markers_fail_loudly_instead_of_shifting_the_slice():
    html = "<script>const a = 1;</script>"
    with pytest.raises(ValueError, match="start marker"):
        script_region(html, "// nope", "const a")
    with pytest.raises(ValueError, match="end marker"):
        script_region(html, "const a", "// nope")
    with pytest.raises(ValueError, match="not found"):
        function_body(html, "function nope() {")
    with pytest.raises(ValueError, match="opening brace"):
        function_body(html, "function noBrace() (")


def test_submission_region_and_function_extractions_hold_on_the_real_template():
    """The migrated call sites' inputs are intact in the shipped template."""
    script = script_region(TEMPLATE, SUBMISSION_START, "async function runLlmDiag()")
    assert "refreshKeys" in script and "runLlmDiag" not in script
    spend = function_body(TEMPLATE, "        function renderAiSpend(d) {")
    assert "hdr-ai-spend" in spend and "hdr-pill-warn" in spend
    diag = function_body(TEMPLATE, "        async function refreshDiagnostics() {")
    assert "diag-stale-banner" in diag and "pubRe" in diag