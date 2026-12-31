#!/usr/bin/env python3
"""Self-test for fix_engine.py's truncated-response salvage (fallback 4).

Run:  python3 test_truncated_fix_fence.py

fix_engine.py cannot be imported directly (it transitively pulls in main.py's
circular import chain), so the functions under test are extracted with ast and
exec'd -- the established convention in this repo (see
test_fix_engine_retry_triggers.py, test_fix_engine_reviewer_panel.py).

Background -- the defect this pins
---------------------------------
parse_and_apply() first locates the JSON object inside the LLM response and
binds it to `raw`, which strips any surrounding ```json code fence. Fallbacks
1, 1b, 1c, 2 and 3 all repair `raw`. Fallback 4 -- _close_truncated_json, the
salvage for a response that simply STOPPED early -- was handed `content`, the
undstripped response, instead.

_close_truncated_json re-parses whatever it builds before returning it, so a
leading "```json\n" made BOTH of its passes fail json.loads and the whole
repair return None. The complete edits the response did contain were discarded
and the failure was reported as "truncated_json", asking the model for smaller
edits it had already produced. Observed in production on 2026-09-26 as two
"Error parsing or applying JSON fix: response truncated mid-object" errors
whose raw content began with '```json' and carried one fully-formed edit.

Every provider that wraps JSON in a markdown fence hit this; the salvage only
ever worked for unfenced responses, which is why it appeared to work at all.
"""
import ast
import json
import re
import sys
from pathlib import Path

_WANTED = {
    "_close_truncated_json",
    "_extract_raw",
    "_json_string_spans",
    "_robust_json_loads",
    "_looks_truncated_json",
    "_sanitize_json_string_newlines",
}


def _load():
    src = (Path(__file__).parent.parent / "fix_engine.py").read_text()
    ns = {"json": json, "re": re, "_re": re, "sys": sys}
    found = set()
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name in _WANTED:
            exec(compile(ast.Module([node], []), "<extract>", "exec"), ns)
            found.add(node.name)
    missing = _WANTED - found
    assert not missing, f"could not extract {sorted(missing)} from fix_engine.py"
    return ns


NS = _load()

# The raw-binding helper itself, extracted from fix_engine.py like the other
# functions above. It used to be reproduced here verbatim; the production
# helper now exists (#1257 follow-up), so the tests exercise the real thing.
_extract_raw = NS["_extract_raw"]


def _fixture(fence=True, indent=2):
    """One COMPLETE edit followed by a second cut mid-"search" string.

    The strings carry shell process substitution and escaped newlines, matching
    the real promote.sh/promote.yml payloads that triggered this.
    """
    complete = {
        "file": ".github/scripts/promote.sh",
        "search": (
            '    unit_files="$(git diff --name-only "${units[$j]}^...${units[$j]}")"\n'
            '    if [ -n "$unit_files" ] && [ -n "$changed" ] \\\n'
            "       && printf '%s\\n' \"$unit_files\" \\\n"
            "          | comm -12 - <(printf '%s\\n' \"$changed\") | grep -q .; then\n"
            '      ext_idx="$j"\n    fi'
        ),
        "replace": (
            '    unit_files="$(git diff --name-only "${units[$j]}^...${units[$j]}")"\n'
            "    overlap=\"$(comm -12 <(printf '%s\\n' \"$a\") <(printf '%s\\n' \"$b\"))\"\n"
            '    if [ -n "$overlap" ]; then\n      ext_idx="$j"\n    fi'
        ),
    }
    partial = {
        "file": ".github/workflows/promote.yml",
        "search": '          intent=""\n          intent_state="no-unit"\n          unit_body="',
        "replace": "unreachable",
    }
    body = json.dumps({"confidence": 0.98, "edits": [complete, partial]},
                      indent=indent)
    full = f"```json\n{body}\n```" if fence else body
    marker = "unit_body="
    return full[: full.index(marker) + len(marker)], complete


def _salvaged_edits(text):
    repaired = NS["_close_truncated_json"](text)
    if repaired is None:
        return None
    return json.loads(repaired).get("edits") or []


def test_fenced_truncation_is_salvaged_via_raw():
    """The regression: a FENCED truncated response must still salvage."""
    content, complete = _fixture(fence=True)
    assert NS["_looks_truncated_json"](content), "fixture is not truncated"

    # The old call site passed `content`; the fence defeated both repair passes.
    assert _salvaged_edits(content) is None, (
        "fixture no longer reproduces the defect -- _close_truncated_json now "
        "tolerates a fence, so this test would pass for the wrong reason"
    )

    raw = _extract_raw(content)
    assert raw is not None and raw.startswith("{"), "raw extraction failed"
    edits = _salvaged_edits(raw)
    assert edits is not None, "fenced+truncated response was not salvaged"
    assert len(edits) == 1, f"expected the 1 complete edit, got {len(edits)}"
    assert edits[0] == complete, "salvaged edit is not byte-identical to the original"


def test_unfenced_truncation_still_salvaged():
    """The path that already worked must keep working (no regression)."""
    content, complete = _fixture(fence=False)
    edits = _salvaged_edits(_extract_raw(content))
    assert edits is not None and edits == [complete]


def test_salvage_survives_fence_with_any_indent():
    """Indentation is a formatting choice; salvage must not depend on it."""
    for indent in (None, 0, 2, 4):
        content, complete = _fixture(fence=True, indent=indent)
        edits = _salvaged_edits(_extract_raw(content))
        assert edits == [complete], f"indent={indent!r} failed to salvage"


def test_partial_edit_is_never_applied():
    """A half-written edit must be dropped, not closed into a deletion."""
    content, _ = _fixture(fence=True)
    edits = _salvaged_edits(_extract_raw(content))
    files = [e["file"] for e in edits]
    assert ".github/workflows/promote.yml" not in files, (
        "the truncated edit was salvaged; applying it would replace its search "
        "anchor with nothing"
    )
    for e in edits:
        assert e.get("file") and e.get("search") is not None and e.get("replace") is not None


def test_nothing_complete_yields_none():
    """Cut before the FIRST edit closes -- there is nothing to salvage."""
    content, _ = _fixture(fence=True)
    cut = content[: content.index("comm -12")]
    assert _salvaged_edits(_extract_raw(cut) or cut) is None


def test_complete_response_is_left_alone():
    """Not truncated -- a different repair applies; must return None."""
    body = json.dumps({"confidence": 0.9,
                       "edits": [{"file": "a", "search": "s", "replace": "r"}]})
    assert NS["_close_truncated_json"](body) is None


def test_call_site_passes_raw_not_content():
    """Pin the call site itself, so the bug cannot be reintroduced."""
    src = (Path(__file__).parent.parent / "fix_engine.py").read_text()
    calls = re.findall(r"(?<!def )_close_truncated_json\((\w+)\)", src)
    assert calls, "call site not found -- did _close_truncated_json get renamed?"
    assert set(calls) == {"raw"}, (
        f"_close_truncated_json must be given the fence-stripped object; "
        f"found call(s) with {sorted(set(calls))}"
    )


def test_extract_raw_locates_outermost_object():
    """The helper's three branches: closed object, truncated span, no JSON."""
    assert _extract_raw('prose {"a": 1} tail') == '{"a": 1}'
    assert _extract_raw('prose {"a": 1') == '{"a": 1'  # stopped mid-object
    assert _extract_raw('no json here') is None         # prose / refusal


def test_converted_sites_reach_locator_via_extract_raw():
    """Pin the class fix (#1257 follow-up, #1267): the sites the raw-JSON
    locator was extracted from must reach it through _extract_raw --
    re-inlining the regex at any of them fails this test."""
    src = (Path(__file__).parent.parent / "fix_engine.py").read_text()
    tree = ast.parse(src)
    targets = {"parse_and_apply", "verify_already_resolved", "analyze_issue"}
    wired, inlined = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in targets:
            for sub in ast.walk(node):
                if not isinstance(sub, ast.Call):
                    continue
                func = sub.func
                callee = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
                if callee == "_extract_raw":
                    wired.add(node.name)
                elif (callee == "search" and sub.args
                        and isinstance(sub.args[0], ast.Constant)
                        and r"\{.*\}" in str(sub.args[0].value)):
                    inlined.add(node.name)
    assert wired == targets, f"sites not wired to _extract_raw: {sorted(targets - wired)}"
    assert not inlined, f"locator regex re-inlined at: {sorted(inlined)}"


def test_locator_regex_lives_only_in_helper():
    """Class-wide pin (#1267): the brace-span locator regex may exist ONLY
    inside _extract_raw -- a fourth inlined copy anywhere else in fix_engine.py
    re-opens the #1257 duplication class this helper was extracted to close."""
    src = (Path(__file__).parent.parent / "fix_engine.py").read_text()
    offenders = set()
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, ast.FunctionDef) or node.name == "_extract_raw":
            continue
        for sub in ast.walk(node):
            if (isinstance(sub, ast.Call)
                    and getattr(sub.func, "attr", "") == "search"
                    and sub.args
                    and isinstance(sub.args[0], ast.Constant)
                    and r"\{.*\}" in str(sub.args[0].value)):
                offenders.add(node.name)
    assert not offenders, (
        f"locator regex inlined outside _extract_raw at: {sorted(offenders)} -- "
        "migrate the site to _extract_raw instead"
    )


def test_repair_never_raises():
    """Contract: a repair failure degrades, it does not raise."""
    for junk in ("", "{", "```json\n{", '{"edits": [', "not json at all", "[]", "{}"):
        NS["_close_truncated_json"](junk)


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as exc:
                failures += 1
                print(f"FAIL {name}: {exc}")
    print("OK" if not failures else f"{failures} FAILURE(S)")
    sys.exit(1 if failures else 0)
