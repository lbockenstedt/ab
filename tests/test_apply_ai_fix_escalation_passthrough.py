#!/usr/bin/env python3
"""Regression test for apply_ai_fix's exception handling.

fix_engine.py imports `main` (heavy app-init side effects — see
test_llm_client_requirements_path.py's docstring), so this extracts just
apply_ai_fix by source via ast and execs it with stubbed dependencies,
following the established extraction pattern used across the AB test suite.

The bug: apply_ai_fix's tail wrapped EVERY exception from the picker in a
bare `Exception(f"Fix generation failed: {e}")`. That erased the type of
llm_client.LlmHumanEscalationNeeded — the typed signal the fix loop raises
when NO configured model meets a fix's requirements — so the loop's dedicated
`except LlmHumanEscalationNeeded` handler (post a clean "held for human
review" note and stop) never fired. The escalation was mis-handled as a
generic per-attempt provider error, retried up to max_attempts, and finally
dumped onto the issue as a raw, truncated
"No candidate satisfies requirements (reqs=LlmRequirements(complexity='large'…"
repr. This test pins the fix: the typed control exceptions propagate
unchanged, while ordinary errors are still wrapped.

Run:  pytest tests/test_apply_ai_fix_escalation_passthrough.py
  or  python3 tests/test_apply_ai_fix_escalation_passthrough.py
"""
import ast
import os
import sys
import tempfile
from pathlib import Path

# The exec'd apply_ai_fix source imports sibling modules (repo_tools, ...), so
# the repo root must be importable whether this runs under pytest (pythonpath
# = . in pytest.ini) or standalone (sys.path[0] is tests/ then).
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _check(label, cond):
    print(("PASS" if cond else "FAIL") + f": {label}")
    return bool(cond)


def _load_apply_ai_fix(call_llm_stub, llm_client_stub):
    src = (_REPO_ROOT / "fix_engine.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    seg = None
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "apply_ai_fix":
            seg = ast.get_source_segment(src, node)
            break
    if seg is None:
        raise AssertionError("apply_ai_fix not found in fix_engine.py")

    class _NoLog:
        def __getattr__(self, _):
            return lambda *a, **k: None

    ns = {
        "load_config": lambda: {},
        "CHAT_CONFIG_DEFAULTS": {
            "FIX_MAX_FILES": 10,
            "FIX_MAX_FILE_CHARS": 10000,
            "FIX_MAX_CONTEXT_CHARS": 50000,
        },
        "identify_files_to_fix": lambda *a, **k: [],
        "_issue_identifiers": lambda *a, **k: [],
        "_cap_fix_prompt_text": lambda config, issue, err: (issue, err),
        "_mask_line_values": lambda l: l,
        "_repo_grep_context": lambda *a, **k: "",
        "os": os,
        "logger": _NoLog(),
        "call_llm": call_llm_stub,
        "llm_client": llm_client_stub,
        "ProcessedStoreError": type("ProcessedStoreError", (Exception,), {}),
        # The fix-model floor (only allowlisted models may WRITE code) is applied
        # inside apply_ai_fix. This harness is about escalation passthrough, not
        # model policy, so it stays a no-op here -- test_fix_model_floor owns the
        # real behaviour.
        "_fix_model_exclusions": lambda config, existing=(): tuple(existing),
        # The coding ladder is off here too (None = use the floor above);
        # test_fix_model_ladder owns its behaviour.
        "_ladder_exclusions": lambda config, existing=(): None,
        "_FIX_GENERATION_JSON_SCHEMA": {},
    }
    exec(compile(seg, "fix_engine.py:apply_ai_fix", "exec"), ns)
    return ns["apply_ai_fix"]


class _LlmClientStub:
    class LmPoolUnavailable(Exception):
        pass

    # Mirrors llm_client: deferred and unknown-dispatch are LmPoolUnavailable subclasses.
    class LmPoolDeferred(LmPoolUnavailable):
        pass

    class LmPoolDispatchUnknown(LmPoolUnavailable):
        pass

    class LlmHumanEscalationNeeded(Exception):
        pass

    class LLMCreditExhausted(Exception):
        pass

    @staticmethod
    def lm_complete(*a, **k):
        return None

    @staticmethod
    def provider_priority_order(_config):
        # Legacy default: the provider_priority_order setting is absent, so
        # apply_ai_fix's local_first branch keeps the openrouter_free_first
        # knob's OpenRouter-only shortcut.
        return ()

    @staticmethod
    def openrouter_free_first_enabled(_config):
        # The legacy knob's real default is ON.
        return True

    @staticmethod
    def try_openrouter_free(*a, **k):
        # Nothing configured in these tests: no free reply, fall through.
        return None


def main():
    with tempfile.TemporaryDirectory() as tmp:
        return _run_checks(tmp)


def _run_checks(tmp):
    ok = True

    # A typed human-escalation signal must propagate UNCHANGED (not re-wrapped).
    def _raise_escalation(*a, **k):
        raise _LlmClientStub.LlmHumanEscalationNeeded(
            "No candidate satisfies requirements (reqs=LlmRequirements(...))")

    fn = _load_apply_ai_fix(_raise_escalation, _LlmClientStub)
    try:
        fn(tmp, "some issue", files_override=["nope.py"])
        ok &= _check("LlmHumanEscalationNeeded propagates (raised something)", False)
    except _LlmClientStub.LlmHumanEscalationNeeded:
        ok &= _check("LlmHumanEscalationNeeded propagates with type intact", True)
    except Exception as e:  # noqa: BLE001
        ok &= _check(f"LlmHumanEscalationNeeded NOT re-wrapped (got {type(e).__name__}: {e})", False)

    # A credit-exhausted signal must likewise propagate unchanged.
    def _raise_credit(*a, **k):
        raise _LlmClientStub.LLMCreditExhausted("out of credit")

    fn = _load_apply_ai_fix(_raise_credit, _LlmClientStub)
    try:
        fn(tmp, "some issue", files_override=["nope.py"])
        ok &= _check("LLMCreditExhausted propagates (raised something)", False)
    except _LlmClientStub.LLMCreditExhausted:
        ok &= _check("LLMCreditExhausted propagates with type intact", True)
    except Exception as e:  # noqa: BLE001
        ok &= _check(f"LLMCreditExhausted NOT re-wrapped (got {type(e).__name__})", False)

    # An ORDINARY error is still wrapped as "Fix generation failed: …".
    def _raise_value(*a, **k):
        raise ValueError("boom")

    fn = _load_apply_ai_fix(_raise_value, _LlmClientStub)
    try:
        fn(tmp, "some issue", files_override=["nope.py"])
        ok &= _check("ordinary error wrapped (raised something)", False)
    except _LlmClientStub.LlmHumanEscalationNeeded:
        ok &= _check("ordinary error NOT mistaken for escalation", False)
    except Exception as e:  # noqa: BLE001
        ok &= _check("ordinary error wrapped as 'Fix generation failed: …'",
                     str(e).startswith("Fix generation failed:") and "boom" in str(e))

    # Known capacity waits and uncertain dispatches keep their type.
    for exc_name in ("LmPoolDeferred", "LmPoolDispatchUnknown"):
        def _raise_pool(*a, _n=exc_name, **k):
            raise getattr(_LlmClientStub, _n)("pool signal")

        fn = _load_apply_ai_fix(_raise_pool, _LlmClientStub)
        try:
            fn(tmp, "some issue", files_override=["nope.py"])
            ok &= _check(f"{exc_name} propagates (raised something)", False)
        except getattr(_LlmClientStub, exc_name):
            ok &= _check(f"{exc_name} propagates with type intact", True)
        except Exception as e:  # noqa: BLE001
            ok &= _check(f"{exc_name} NOT re-wrapped (got {type(e).__name__})", False)

    # A plain pool failure (not_configured, error, empty) is an ordinary attempt
    # failure: wrapped, so the fix loop's generic retry path handles it.
    def _raise_plain_pool(*a, **k):
        raise _LlmClientStub.LmPoolUnavailable("LM pool x unavailable: not_configured")

    fn = _load_apply_ai_fix(_raise_plain_pool, _LlmClientStub)
    try:
        fn(tmp, "some issue", files_override=["nope.py"])
        ok &= _check("plain LmPoolUnavailable wrapped (raised something)", False)
    except _LlmClientStub.LmPoolUnavailable:
        ok &= _check("plain LmPoolUnavailable no longer escapes apply_ai_fix", False)
    except Exception as e:  # noqa: BLE001
        ok &= _check("plain LmPoolUnavailable wrapped as 'Fix generation failed: …'",
                     str(e).startswith("Fix generation failed:") and "not_configured" in str(e))

    print("\nALL PASS" if ok else "\nSOME FAILED")
    return 0 if ok else 1


def test_escalation_propagates(tmp_path):
    """LlmHumanEscalationNeeded propagates with type intact, not re-wrapped."""
    def _raise_escalation(*a, **k):
        raise _LlmClientStub.LlmHumanEscalationNeeded(
            "No candidate satisfies requirements (reqs=LlmRequirements(...))")

    fn = _load_apply_ai_fix(_raise_escalation, _LlmClientStub)
    try:
        fn(str(tmp_path), "some issue", files_override=["nope.py"])
        assert False, "expected LlmHumanEscalationNeeded to propagate"
    except _LlmClientStub.LlmHumanEscalationNeeded:
        pass


def test_credit_exhausted_propagates(tmp_path):
    """LLMCreditExhausted propagates with type intact."""
    def _raise_credit(*a, **k):
        raise _LlmClientStub.LLMCreditExhausted("out of credit")

    fn = _load_apply_ai_fix(_raise_credit, _LlmClientStub)
    try:
        fn(str(tmp_path), "some issue", files_override=["nope.py"])
        assert False, "expected LLMCreditExhausted to propagate"
    except _LlmClientStub.LLMCreditExhausted:
        pass


def test_ordinary_error_is_wrapped(tmp_path):
    """An ordinary exception is wrapped as 'Fix generation failed: …'."""
    def _raise_value(*a, **k):
        raise ValueError("boom")

    fn = _load_apply_ai_fix(_raise_value, _LlmClientStub)
    try:
        fn(str(tmp_path), "some issue", files_override=["nope.py"])
        assert False, "expected an exception"
    except _LlmClientStub.LlmHumanEscalationNeeded:
        assert False, "ordinary error must not be mistaken for escalation"
    except Exception as e:
        assert str(e).startswith("Fix generation failed:")
        assert "boom" in str(e)


def test_pool_signals_propagate(tmp_path):
    """LmPoolDeferred and LmPoolDispatchUnknown keep their type."""
    for exc_name in ("LmPoolDeferred", "LmPoolDispatchUnknown"):
        def _raise_pool(*a, _n=exc_name, **k):
            raise getattr(_LlmClientStub, _n)("pool signal")

        fn = _load_apply_ai_fix(_raise_pool, _LlmClientStub)
        try:
            fn(str(tmp_path), "some issue", files_override=["nope.py"])
            assert False, f"expected {exc_name} to propagate"
        except getattr(_LlmClientStub, exc_name):
            pass


def test_plain_pool_unavailable_is_wrapped(tmp_path):
    """A plain LmPoolUnavailable is wrapped as an ordinary attempt failure."""
    def _raise_plain_pool(*a, **k):
        raise _LlmClientStub.LmPoolUnavailable("LM pool x unavailable: not_configured")

    fn = _load_apply_ai_fix(_raise_plain_pool, _LlmClientStub)
    try:
        fn(str(tmp_path), "some issue", files_override=["nope.py"])
        assert False, "expected an exception"
    except _LlmClientStub.LmPoolUnavailable:
        assert False, "plain LmPoolUnavailable should be wrapped, not escape"
    except Exception as e:
        assert str(e).startswith("Fix generation failed:")
        assert "not_configured" in str(e)


# ---------------------------------------------------------------------------
# #1058: the pytest tests above were added assuming `_load_apply_ai_fix` and
# `_LlmClientStub` already exist in this file (they do — they predate the
# pytest-style tests). That assumption was implicit; these tests pin it so a
# later rename/removal fails loudly here instead of as a confusing NameError
# inside every test below, and so the stub cannot drift from llm_client.py.
# ---------------------------------------------------------------------------

_STUB_EXCEPTION_NAMES = (
    "LmPoolUnavailable",
    "LmPoolDeferred",
    "LmPoolDispatchUnknown",
    "LlmHumanEscalationNeeded",
    "LLMCreditExhausted",
)


def test_helpers_exist():
    """The extraction helper and client stub the tests above rely on exist."""
    assert callable(_load_apply_ai_fix), (
        "_load_apply_ai_fix must remain a module-level helper: every pytest "
        "test in this file extracts apply_ai_fix through it")
    for name in _STUB_EXCEPTION_NAMES:
        assert hasattr(_LlmClientStub, name), f"_LlmClientStub must define {name}"
    assert hasattr(_LlmClientStub, "lm_complete"), "_LlmClientStub must define lm_complete"


def test_stub_mirrors_llm_client_exceptions():
    """_LlmClientStub's exception surface matches llm_client.py exactly.

    llm_client cannot be imported here (it circularly imports main, which has
    heavy app-init side effects), so the real class names and bases are read
    from source with ast -- the same extraction pattern as the rest of the
    suite. If llm_client.py renames, removes, or re-parents any of these
    exceptions, this test fails and forces the stub (and the passthrough
    contract it pins) to be updated in the same change.
    """
    src = (_REPO_ROOT / "llm_client.py").read_text(encoding="utf-8")
    wanted = set(_STUB_EXCEPTION_NAMES)
    real = {}
    for node in ast.parse(src).body:
        if isinstance(node, ast.ClassDef) and node.name in wanted:
            real[node.name] = {b.id for b in node.bases if isinstance(b, ast.Name)}
    assert set(real) == wanted, (
        f"llm_client.py exception surface changed: found {sorted(real)}, "
        f"expected {sorted(wanted)} — update _LlmClientStub and _STUB_EXCEPTION_NAMES")
    for name in wanted:
        stub_cls = getattr(_LlmClientStub, name)
        stub_bases = {b.__name__ for b in stub_cls.__bases__}
        assert stub_bases == real[name], (
            f"{name} hierarchy drift: stub bases {stub_bases}, "
            f"llm_client bases {real[name]}")


if __name__ == "__main__":
    sys.exit(main())
