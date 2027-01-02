#!/usr/bin/env python3
"""Self-test for call_llm's new requirements= path (Phase 4 of the LLM
Selection Redesign): candidate enumeration, the identity-keyed circuit
breakers, and _call_llm_with_requirements' selection + failover + safety-
floor logic.

Run:  python3 ab/test_llm_client_requirements_path.py

llm_client.py imports `main` (app-init side effects — see
test_skills_loader.py's docstring), so this extracts the relevant pieces by
source via ast and execs them with stubbed dependencies, following
test_llm_concurrency.py's established pattern for extracting call_llm's
supporting machinery as one linked segment.
"""
import ast
import sys
import threading
import time

import pytest

import model_registry
import model_selection
from pathlib import Path

from _paths import repo_path


def _load_ns():
    src = Path(repo_path("llm_client.py")).read_text()
    tree = ast.parse(src)
    want_funcs = {
        "_endpoint_key", "_cb_trip", "_cb_remaining", "_model_lock",
        "_iter_configured_endpoints", "_enumerate_candidates", "_configured_entries",
        "_try_candidate", "_call_llm_with_requirements", "_is_tool_unsupported_400",
        "_model_key", "get_llm_perf_snapshot", "_get_llm_perf_store",
        "_provider_configured", "_provider_is_nokey", "_is_ollama", "_is_ollama_cloud", "_is_lmstudio", "_is_lm_pool",
        "_is_openrouter_free_model", "_openrouter_free_cooldown_s", "openrouter_free_first_enabled",
        "_openrouter_free_max_attempts", "_is_openrouter_account_402",
        # call_llm/_call_llm_with_requirements consult the provider priority
        # order; the real normalizer is injected below (ast-extracted from
        # config_store.py, since importing it imports main).
        "provider_priority_order",
        "_routed_model_dead", "_get_category_semaphore",
        # per-entry health (lm#452/#469/#444: a hard-failing entry must be
        # EXCLUDED from the picker's pool, not just visible in Settings —
        # see _entry_is_unhealthy's docstring in llm_client.py)
        "_record_llm_failure", "_record_llm_success", "_entry_is_unhealthy",
        "_is_unsupported_model_error", "_min_capability_rank", "_apply_capability_floor",
        "_diag_reqs", "llm_diag", "is_llm_cooldown_error",
    }
    want_assign = {
        "_ALL_SLOTS", "_CODE_SLOTS", "_LOG_SLOTS", "_REVIEW_SLOTS", "_TOOL_400_MARKERS",
        "_UNSUPPORTED_MODEL_MARKERS", "_ENTRY_UNSUPPORTED_RETRY_SECONDS",
        "_MIN_CAPABILITY_RANK_DEFAULT", "_DIAG_PRESETS", "TIMED_UNAVAILABLE",
        "_ENDPOINT_CB_LOCK", "_ENDPOINT_CREDIT_CB", "_MODEL_RATE_CB",
        "_MODEL_LOCKS_LOCK", "_MODEL_LOCKS",
        "_LLM_PERF_STORE", "_LLM_PERF_LOCK",
        "_CATEGORY_SEMAPHORES", "_CATEGORY_SEM_LOCK",
        "_CREDIT_COOLDOWN_SECONDS", "_RATELIMIT_COOLDOWN_SECONDS",
        "_OPENROUTER_FREE_COOLDOWN_SECONDS", "_OPENROUTER_FREE_MIN_COOLDOWN_SECONDS",
        "_OPENROUTER_FREE_MAX_COOLDOWN_SECONDS", "_OPENROUTER_FREE_MAX_ATTEMPTS",
        "_ROUTED_404", "_ROUTED_404_LOCK",
        "OLLAMA_CLOUD_PROVIDER", "OLLAMA_CLOUD_BASE_URL",
        "_ENTRY_HEALTH_LOCK", "_ENTRY_HEALTH", "_ENTRY_UNHEALTHY_THRESHOLD",
        "_ENTRY_UNHEALTHY_RETRY_SECONDS",
    }
    segs = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in want_funcs:
            segs.append(ast.get_source_segment(src, node))
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if getattr(t, "id", "") in want_assign:
                    segs.append(ast.get_source_segment(src, node))
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") in want_assign:
            segs.append(ast.get_source_segment(src, node))

    class _NoLog:
        def __getattr__(self, _):
            return lambda *a, **k: None

    class LLMCreditExhausted(Exception):
        pass

    class LlmHumanEscalationNeeded(Exception):
        pass

    class _FakeSpendGate:
        """ai_spend stand-in (importing it imports main): open unless a test sets is_closed."""
        GateClosed = type("GateClosed", (Exception,), {})
        is_closed = False

        def closed(self, _config):
            """Whether the test closed the gate."""
            return self.is_closed

        @staticmethod
        def metered(provider, model, config):
            """ai_spend.metered: paid unless self-hosted or cost tier "free"."""
            return (not model_registry.is_local_provider(provider)
                    and model_registry.resolve(provider, model, config).get("cost_tier") != "free")

    calls = {"provider_calls": [], "raise_exc": None, "usage": {}}

    def _call_provider_timed(provider, model, api_key, base_url, messages, tools, effective_stream, task_id,
                             config, **kwargs):
        calls["provider_calls"].append((provider, model, base_url))
        exc = calls["raise_exc"]
        if callable(exc):
            exc = exc(provider, model)
        if exc is not None:
            raise exc
        return f"ok from {provider}/{model}"

    import os as _os
    import dataclasses as _dataclasses

    # The REAL provider-priority normalizer, ast-extracted from config_store.py
    # (importing config_store imports main, which this harness avoids). The
    # function only needs PROVIDER_PRIORITY_GROUPS, extracted alongside it.
    _cs_src = Path("config_store.py").read_text(encoding="utf-8")
    _cs_ns = {}
    for _node in ast.parse(_cs_src).body:
        if (isinstance(_node, ast.FunctionDef)
                and _node.name == "normalize_provider_priority_order") or (
                isinstance(_node, ast.Assign)
                and any(getattr(_t, "id", "") == "PROVIDER_PRIORITY_GROUPS"
                        for _t in _node.targets)):
            exec(ast.get_source_segment(_cs_src, _node), _cs_ns)
    assert "normalize_provider_priority_order" in _cs_ns, "config_store.py normalizer not found"

    ns = {
        "threading": threading, "time": time, "os": _os, "re": __import__("re"),
        "contextlib": __import__("contextlib"), "dataclasses": _dataclasses,
        "logger": _NoLog(), "datetime": __import__("datetime").datetime,
        "model_registry": model_registry, "model_selection": model_selection,
        "main": type("M", (), {"state": {}})(),
        "LLMCreditExhausted": LLMCreditExhausted,
        "LmPoolDispatchUnknown": type("LmPoolDispatchUnknown", (Exception,), {}),
        # Busy is deliberately NOT an LmPoolUnavailable: _try_candidate trips a
        # short cooldown and lets the chain overflow to the next seat.
        "LmPoolBusy": type("LmPoolBusy", (Exception,), {}),
        "LM_POOL_BUSY_COOLDOWN_S": 300,
        "LlmHumanEscalationNeeded": LlmHumanEscalationNeeded,
        "_call_provider_timed": _call_provider_timed,
        "llm_perf": type("FakeLlmPerf", (), {
            "snapshot": staticmethod(lambda store: {}),
            "load": staticmethod(lambda path: {}),
        })(),
        "config_store": type("FakeConfigStore", (), {
            "LLM_PERF_FILE": "/dev/null",
            "normalize_provider_priority_order": staticmethod(
                _cs_ns["normalize_provider_priority_order"]),
        })(),
        "load_config": lambda: {},
        "ai_spend": _FakeSpendGate(),
    }
    exec("\n\n".join(segs), ns)
    ns["_test_calls"] = calls
    return ns


def _check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    return cond


def _entry(id_, provider, model, api_key="k", base_url="", rpm=0, enabled=True):
    return {"id": id_, "provider": provider, "model": model, "api_key": api_key,
           "base_url": base_url, "rpm": rpm, "enabled": enabled}


@pytest.mark.parametrize("field,value,provider,expected", [
    ("explicit_local_keys", [["ollama", "", "qwen"]], "ollama", "qwen"),
    ("explicit_local_keys", ["ollama||qwen"], "ollama", "qwen"),
    ("explicit_local_keys", [], "ollama", None),
    ("pin_key", "ollama||qwen", "ollama", "qwen"),
    ("pin_key", None, "anthropic", "claude-sonnet-5"),
    ("exclude_models", ["claude-sonnet-5"], "anthropic", None),
    ("exclude_models", [["anthropic", "", "claude-sonnet-5"]], "anthropic", None),
])
def test_diagnostics_preserve_nonboolean_routing_overrides(field, value, provider, expected):
    """Dry-run diagnostics apply the same pins, exclusions and local opt-ins as routing."""
    ns = _load_ns()
    model = "qwen" if provider == "ollama" else "claude-sonnet-5"
    config = {"llm_entries": [_entry("endpoint", provider, model)]}
    report = ns["llm_diag"]("triage", {field: value}, config)
    result = report["presets"][0]
    assert "error" not in result, result
    assert (result["selected"]["model"] if result["selected"] else None) == expected
    assert not ns["_test_calls"]["provider_calls"]


@pytest.mark.parametrize("field", ["explicit_local_keys", "exclude_models", "pin_key"])
@pytest.mark.parametrize("value", [True, 123, {"unexpected": "mapping"}])
def test_diagnostics_report_malformed_routing_override(field, value):
    """Invalid override types produce a named diagnostic error, not a coerced routing flag."""
    ns = _load_ns()
    config = {"llm_entries": [_entry("endpoint", "ollama", "qwen")]}
    report = ns["llm_diag"]("triage", {field: value}, config)
    assert field in report["presets"][0]["error"]
    assert not ns["_test_calls"]["provider_calls"]


def test_safety_floor_does_not_route_local_when_cloud_unavailable():
    """Unavailable cloud capacity never causes automatic GPU fallback."""
    ns = _load_ns()
    cfg = {"llm_entries": [_entry("gpu", "ollama", "qwen", api_key=""),
                           _entry("cloud", "anthropic", "claude-sonnet-5")]}
    candidates = ns["_enumerate_candidates"](cfg)
    candidates[1].update(available=False, unavailable_reason="rate_limited")
    ns["_enumerate_candidates"] = lambda _config: candidates
    with pytest.raises(Exception, match="No matching LLM model.*cooling down"):
        ns["_call_llm_with_requirements"](model_selection.LlmRequirements(),
                                         "hi", "sys", None, None, None, None, cfg)
    assert ns["_test_calls"]["provider_calls"] == []


@pytest.mark.parametrize("provider", ["claude_cli", "ollama_cloud"])
def test_safety_floor_uses_available_cloud_only(provider):
    """Fallback keeps cloud session and hosted Ollama providers eligible."""
    ns = _load_ns()
    cfg = {"llm_entries": [_entry("gpu", "lmstudio", "local-model", api_key=""),
                           _entry("cloud", provider, "cloud-model")]}
    reqs = model_selection.LlmRequirements(min_context_tokens=10_000_000)
    result = ns["_call_llm_with_requirements"](reqs, "hi", "sys", None, None, None, None, cfg)
    assert result == f"ok from {provider}/cloud-model"
    assert [c[0] for c in ns["_test_calls"]["provider_calls"]] == [provider]


def test_call_fails_without_local_opt_in_and_respects_unavailable_pin():
    """Local inference requires opt-in and an unavailable pin cannot be bypassed."""
    ns = _load_ns()
    cfg = {"llm_entries": [_entry("gpu", "ollama", "qwen", api_key="")]}
    call = ns["_call_llm_with_requirements"]
    reqs = model_selection.LlmRequirements
    with pytest.raises(Exception, match="No matching LLM model"):
        call(reqs(), "hi", "sys", None, None, None, None, cfg)
    assert not ns["_test_calls"]["provider_calls"]
    local = ns["_enumerate_candidates"](cfg)[0]
    pin = reqs(pin_key=local["key"])
    assert call(pin, "hi", "sys", None, None, None, None, cfg) == "ok from ollama/qwen"
    local["available"] = False
    cloud_cfg = {"llm_entries": [_entry("cloud", "anthropic", "claude-sonnet-5")]}
    cloud = ns["_enumerate_candidates"](cloud_cfg)[0]
    ns["_enumerate_candidates"] = lambda _config: [local, cloud]
    with pytest.raises(Exception, match="No matching LLM model"):
        call(pin, "hi", "sys", None, None, None, None, cfg)
    assert [c[0] for c in ns["_test_calls"]["provider_calls"]] == ["ollama"]


def test_failed_cloud_attempt_does_not_retry_on_local():
    """A failed cloud call cannot add a local retry candidate."""
    ns = _load_ns()
    cfg = {"llm_entries": [_entry("cloud", "anthropic", "claude-haiku-4.5"),
                           _entry("gpu", "ollama", "qwen2.5-coder:14b", api_key="")]}
    ns["_test_calls"]["raise_exc"] = lambda p, _m: ConnectionError("cloud unavailable") if p == "anthropic" else None
    with pytest.raises(Exception, match="All LLM candidates failed.*cloud unavailable"):
        ns["_call_llm_with_requirements"](model_selection.LlmRequirements(complexity="trivial"),
                                         "hi", "sys", None, None, None, None, cfg)
    assert [c[0] for c in ns["_test_calls"]["provider_calls"]] == ["anthropic"]


PAID = ("anthropic", "claude-sonnet-5")
FREE = ("openrouter", "qwen/qwen3-coder:free")


def test_closed_spend_gate_parks_paid_models_and_keeps_free_ones():
    """Fleet rule 1.10: a closed AI spend gate parks paid models only, and the call uses the free one."""
    ns = _load_ns()
    ns["ai_spend"].is_closed = True
    cfg = {"llm_entries": [_entry("paid", *PAID), _entry("free", *FREE)]}
    reasons = {c["model"]: c["unavailable_reason"] for c in ns["_enumerate_candidates"](cfg)}
    assert reasons == {PAID[1]: "spend_gate", FREE[1]: None}
    ns["_call_llm_with_requirements"](model_selection.LlmRequirements(), "hi", "sys", None, None, None, None, cfg)
    assert [c[0] for c in ns["_test_calls"]["provider_calls"]] == ["openrouter"]


def test_closed_spend_gate_with_only_paid_models_waits_like_a_cooldown():
    """With only paid models behind a closed gate nothing is sent, and callers see a cooldown and defer."""
    ns = _load_ns()
    ns["ai_spend"].is_closed = True
    cfg = {"llm_entries": [_entry("paid", *PAID)]}
    with pytest.raises(Exception, match="providers cooling down") as exc:
        ns["_call_llm_with_requirements"](model_selection.LlmRequirements(), "hi", "sys", None, None, None, None, cfg)
    assert ns["is_llm_cooldown_error"](exc.value)
    assert not ns["_test_calls"]["provider_calls"]


def test_gate_closing_mid_chain_fails_over_without_tripping_a_breaker():
    """A call refused by a gate that closed after selection fails over, and no breaker trips,
    so a person's Continue takes effect at once."""
    ns = _load_ns()
    cfg = {"llm_entries": [_entry("paid", *PAID), _entry("free", *FREE)]}
    gate_closed = ns["ai_spend"].GateClosed
    ns["_test_calls"]["raise_exc"] = lambda p, _m: gate_closed("spend_gate: closed") if p == PAID[0] else None
    paid = next(c for c in ns["_enumerate_candidates"](cfg) if c["provider"] == PAID[0])
    assert ns["_try_candidate"](paid, [{"role": "user", "content": "hi"}], None, False, None, cfg) == (None, "spend_gate")
    assert not ns["_ENDPOINT_CREDIT_CB"] and not ns["_MODEL_RATE_CB"]
    assert all(c["available"] for c in ns["_enumerate_candidates"](cfg))


def main():
    print("Running ab call_llm requirements= path self-test...")
    ok = True

    # --- _enumerate_candidates -------------------------------------------------

    ns = _load_ns()
    config = {"llm_entries": [_entry("e1", "ollama", "qwen2.5-coder:14b", api_key=""),
                              _entry("e2", "anthropic", "claude-sonnet-5")]}
    candidates = ns["_enumerate_candidates"](config)
    ok &= _check("enumerate_candidates returns one candidate per configured entry",
                len(candidates) == 2)
    ok &= _check("a no-key local provider (ollama) with no api_key is still configured",
                any(c["provider"] == "ollama" and c["available"] for c in candidates))
    ok &= _check("each candidate carries resolved capability data from model_registry",
                all("cost_tier" in c["caps"] for c in candidates))

    disabled_cfg = {"llm_entries": [_entry("e1", "ollama", "m", api_key="", enabled=False)]}
    ok &= _check("an entry with enabled=False is excluded from candidates",
                ns["_enumerate_candidates"](disabled_cfg) == [])

    unconfigured_cfg = {"llm_entries": [_entry("e1", "anthropic", "", api_key="")]}
    ok &= _check("an entry missing a model is excluded (not configured)",
                ns["_enumerate_candidates"](unconfigured_cfg) == [])

    dup_cfg = {"llm_entries": [_entry("e1", "openai", "gpt-9", api_key="k", base_url="https://x"),
                               _entry("e2", "openai", "gpt-9", api_key="k2", base_url="https://x")]}
    ok &= _check("two entries resolving to the same ModelKey collapse into one candidate",
                len(ns["_enumerate_candidates"](dup_cfg)) == 1)

    # --- frontier capability floor (_min_capability_rank/_apply_capability_floor) ---

    floor_cfg = {"llm_entries": [_entry("e1", "ollama", "qwen2.5-coder:14b", api_key=""),
                                 _entry("e2", "anthropic", "claude-opus-5")]}
    floor_candidates = ns["_enumerate_candidates"](floor_cfg)
    ok &= _check("_enumerate_candidates itself is capability-agnostic — both entries present",
                len(floor_candidates) == 2)
    floored = ns["_apply_capability_floor"](floor_candidates, {"min_capability_rank": 85, **floor_cfg})
    ok &= _check("an explicit floor of 85 admits an Opus-class model",
                any(c["provider"] == "anthropic" for c in floored))
    ok &= _check("an explicit floor of 85 excludes a weak/uncatalogued local model",
                not any(c["provider"] == "ollama" for c in floored))
    ok &= _check("_min_capability_rank defaults to 0 (floor disabled) when unset",
                ns["_min_capability_rank"]({}) == 0)
    ok &= _check("min_capability_rank is operator-overridable via config",
                ns["_min_capability_rank"]({"min_capability_rank": 85}) == 85)
    ok &= _check("a malformed min_capability_rank falls back to the disabled default, not a raise",
                ns["_min_capability_rank"]({"min_capability_rank": "eighty"}) == 0)
    lowered = ns["_apply_capability_floor"](floor_candidates, {"min_capability_rank": 0})
    ok &= _check("a floor of 0 disables filtering entirely (also today's default)",
                len(lowered) == 2)

    # --- legacy env-var slots (live-read) --------------------------------------

    env_cfg = {"LLM_PROVIDER_1": "ollama", "LLM_MODEL_1": "llama3.1:8b"}
    env_candidates = ns["_enumerate_candidates"](env_cfg)
    ok &= _check("a legacy LLM_PROVIDER_N/LLM_MODEL_N pair (no llm_entries at all) still yields a candidate",
                any(c["provider"] == "ollama" and c["model"] == "llama3.1:8b" for c in env_candidates))

    # --- identity-keyed credit cooldown marks a candidate unavailable ----------

    cb_cfg = {"llm_entries": [_entry("e1", "anthropic", "claude-sonnet-5", base_url="https://api.anthropic.com")]}
    ns["_cb_trip"](ns["_ENDPOINT_CREDIT_CB"], ns["_endpoint_key"]("anthropic", "https://api.anthropic.com"),
                  "test trip", 3600, "credit", "anthropic")
    cb_candidates = ns["_enumerate_candidates"](cb_cfg)
    ok &= _check("a credit-tripped endpoint's candidate is present but marked unavailable",
                len(cb_candidates) == 1 and cb_candidates[0]["available"] is False
                and cb_candidates[0]["unavailable_reason"] == "credit_cooldown")

    # A no-key local provider's credit trip is IGNORED (mirrors the slot-based
    # behavior — a local server has no billing to exhaust).
    ns["_cb_trip"](ns["_ENDPOINT_CREDIT_CB"], ns["_endpoint_key"]("ollama", ""), "bogus", 3600, "credit", "ollama")
    ok &= _check("a credit trip against a no-key local provider is ignored, not recorded",
                ns["_endpoint_key"]("ollama", "") not in ns["_ENDPOINT_CREDIT_CB"])

    # --- a hard-failing entry (lm#452/#469/#444's actual regression) is -------
    # --- EXCLUDED from the picker's pool, not just flagged in Settings -------

    hard_cfg = {"llm_entries": [_entry("e1", "copilot", "grok-4.6", base_url="")]}
    hard_key = ns["_model_key"]("copilot", "", "grok-4.6")
    hard_candidates_before = ns["_enumerate_candidates"](hard_cfg)
    ok &= _check("before any failure, the entry is a normal available candidate",
                len(hard_candidates_before) == 1 and hard_candidates_before[0]["available"] is True)

    # Generic error on purpose: blip tolerance applies to failures we cannot
    # attribute to a permanent cause. A model the endpoint REFUSES to serve is
    # asserted separately below and excludes on the first failure.
    ns["_record_llm_failure"](hard_key, Exception('503 Service Unavailable'))
    ok &= _check("one failure alone does not exclude the candidate (avoids a one-off blip)",
                ns["_enumerate_candidates"](hard_cfg)[0]["available"] is True)

    ns["_record_llm_failure"](hard_key, Exception('503 Service Unavailable (again)'))
    hard_candidates_after = ns["_enumerate_candidates"](hard_cfg)
    ok &= _check("after 2 consecutive failures, the SAME entry that keeps 400ing is excluded "
                "from the pool — the actual fix for lm#452/#469/#444 (a broken reviewer no "
                "longer burns both panel slots every retry)",
                len(hard_candidates_after) == 1 and hard_candidates_after[0]["available"] is False
                and hard_candidates_after[0]["unavailable_reason"] == "hard_failing")

    ns["_record_llm_success"](hard_key)
    ok &= _check("a success (e.g. after an operator fixes the model name) clears the exclusion "
                "immediately — no need to wait out the hourly retry window",
                ns["_enumerate_candidates"](hard_cfg)[0]["available"] is True)

    # --- a model the endpoint refuses to serve: excluded on the FIRST failure
    # Retrying it hourly cannot succeed and re-breaks the reviewer panel every
    # cycle (ab#119/#121/#125/#135 are the same fact, filed four times).
    unsup_cfg = {"llm_entries": [_entry("e2", "copilot", "grok-4.5", base_url="")]}
    unsup_key = ns["_model_key"]("copilot", "", "grok-4.5")
    ns["_record_llm_failure"](unsup_key, Exception(
        '400 unsupported_api_for_model: model "grok-4.5" is not accessible '
        'via the /chat/completions endpoint'))
    unsup_after = ns["_enumerate_candidates"](unsup_cfg)
    ok &= _check("a model-rejection 400 excludes the candidate immediately, with no "
                "second failure and no hourly re-pick",
                len(unsup_after) == 1 and unsup_after[0]["available"] is False
                and unsup_after[0]["unavailable_reason"] == "hard_failing")

    # Timed recovery: re-trip it, then simulate the retry window elapsing —
    # this is what lets the picker try it again on its own even if nobody
    # fixes it (see _entry_is_unhealthy's docstring: a one-shot exclusion
    # would be permanent, since an excluded entry can never be called again
    # to record the success that would clear it).
    ns["_record_llm_failure"](hard_key, Exception("boom"))
    ns["_record_llm_failure"](hard_key, Exception("boom again"))
    ok &= _check("re-tripped: excluded again", ns["_enumerate_candidates"](hard_cfg)[0]["available"] is False)
    with ns["_ENTRY_HEALTH_LOCK"]:
        ns["_ENTRY_HEALTH"][hard_key]["retry_after"] = ns["time"].time() - 1  # already elapsed
    ok &= _check("once retry_after has elapsed, the picker allows one fresh attempt again",
                ns["_enumerate_candidates"](hard_cfg)[0]["available"] is True)

    # A distinct model at the same provider is unaffected by the broken one
    # (a fresh key — not grok-4.6, which already carries state from above).
    unrelated_cfg = {"llm_entries": [_entry("e1", "copilot", "gpt-5.5"),
                                     _entry("e2", "copilot", "gpt-4o-2024-08-06")]}
    ns["_record_llm_failure"](ns["_model_key"]("copilot", "", "gpt-5.5"), Exception("x"))
    ns["_record_llm_failure"](ns["_model_key"]("copilot", "", "gpt-5.5"), Exception("x"))
    unrelated_candidates = {c["model"]: c["available"] for c in ns["_enumerate_candidates"](unrelated_cfg)}
    ok &= _check("a broken model does not drag down an unrelated model on the same provider",
                unrelated_candidates == {"gpt-5.5": False, "gpt-4o-2024-08-06": True})

    # --- _configured_entries remains unfiltered for status ---------------------

    floor_cfg = {"llm_entries": [_entry("e1", "anthropic", "claude-sonnet-5"),
                                 _entry("e2", "ollama", "qwen", api_key="")]}
    entries = ns["_configured_entries"](floor_cfg)
    ok &= _check("configured entries include local and cloud endpoints",
                [e["id"] for e in entries if e["_configured"]] == ["e1", "e2"])

    # --- _try_candidate: success records nothing extra, returns the result -----

    ns["_test_calls"]["raise_exc"] = None
    candidate = {"key": ("anthropic", "", "claude-sonnet-5"), "provider": "anthropic",
                "model": "claude-sonnet-5", "base_url": "", "api_key": "k"}
    result, err = ns["_try_candidate"](candidate, [], None, True, None, {})
    ok &= _check("_try_candidate returns the wrapped call's result on success", result == "ok from anthropic/claude-sonnet-5")
    ok &= _check("_try_candidate returns err=None on success", err is None)

    # --- _try_candidate: credit exhaustion trips the ENDPOINT cooldown ----------

    ns["_test_calls"]["raise_exc"] = lambda p, m: ns["LLMCreditExhausted"]()
    result, err = ns["_try_candidate"](candidate, [], None, True, None, {})
    ok &= _check("_try_candidate reports credit_exhausted and returns no result", result is None and err == "credit_exhausted")
    ok &= _check("the endpoint-level credit CB is now tripped for (anthropic, '')",
                ns["_cb_remaining"](ns["_ENDPOINT_CREDIT_CB"], ns["_endpoint_key"]("anthropic", "")) > 0)

    # --- _try_candidate: a 429 trips the MODEL-level rate CB, not the endpoint one

    ns["_ENDPOINT_CREDIT_CB"].clear()
    ns["_MODEL_RATE_CB"].clear()
    ns["_test_calls"]["raise_exc"] = lambda p, m: Exception("429 Too Many Requests")
    result, err = ns["_try_candidate"](candidate, [], None, True, None, {})
    ok &= _check("a 429 is reported as rate_limited", err == "rate_limited")
    ok &= _check("a 429 trips the per-MODEL rate CB (not the endpoint credit CB)",
                ns["_cb_remaining"](ns["_MODEL_RATE_CB"], candidate["key"]) > 0
                and ns["_cb_remaining"](ns["_ENDPOINT_CREDIT_CB"], ns["_endpoint_key"]("anthropic", "")) == 0)

    # --- _try_candidate: tool-calling 400 retries once WITHOUT tools -----------
    # This net was deleted with the old slot path, leaving every provider
    # exposed; it matters more now that Copilot advertises tool support.
    ns["_ENDPOINT_CREDIT_CB"].clear()
    ns["_MODEL_RATE_CB"].clear()
    _tools = [{"type": "function", "function": {"name": "read_file"}}]

    ok &= _check("a tools-shaped 400 is recognised",
                ns["_is_tool_unsupported_400"](
                    "400 Client Error: Bad Request for url: x - model does not support tools")
                is True)
    ok &= _check("an unrelated 400 is NOT treated as a tools problem "
                "(must fail loudly, not silently downgrade)",
                ns["_is_tool_unsupported_400"](
                    "400 Client Error: Bad Request - context length exceeded") is False)
    ok &= _check("a non-400 tools error is not swallowed by the tools branch",
                ns["_is_tool_unsupported_400"]("500 tool explosion") is False)

    _seen = {"n": 0}
    def _fail_first_with_tools(p, m):
        _seen["n"] += 1
        return Exception("400 Bad Request - unsupported_parameter: tools") if _seen["n"] == 1 else None
    ns["_test_calls"]["raise_exc"] = _fail_first_with_tools
    ns["_test_calls"]["provider_calls"].clear()
    result, err = ns["_try_candidate"](candidate, [], _tools, True, None, {})
    ok &= _check("a tool-calling 400 retries the SAME endpoint instead of failing",
                err is None and len(ns["_test_calls"]["provider_calls"]) == 2)
    ok &= _check("the degraded retry preserves the tools-call return CONTRACT "
                "({text, tool_calls}), not a bare string",
                isinstance(result, dict) and result.get("tool_calls") is None
                and "ok from" in result.get("text", ""))
    ok &= _check("a tool-calling 400 does NOT trip a circuit breaker "
                "(the endpoint is healthy, it just refused the payload)",
                ns["_cb_remaining"](ns["_MODEL_RATE_CB"], candidate["key"]) == 0
                and ns["_cb_remaining"](ns["_ENDPOINT_CREDIT_CB"],
                                        ns["_endpoint_key"]("anthropic", "")) == 0)

    # No tools sent -> nothing to drop, so the 400 must propagate as a failure.
    _seen["n"] = 0
    ns["_test_calls"]["provider_calls"].clear()
    result, err = ns["_try_candidate"](candidate, [], None, True, None, {})
    ok &= _check("without tools, a 400 is NOT retried and is reported as an error",
                result is None and err is not None
                and len(ns["_test_calls"]["provider_calls"]) == 1)

    # If the retry ALSO fails, surface that error rather than looping.
    ns["_test_calls"]["raise_exc"] = lambda p, m: Exception(
        "400 Bad Request - unsupported_parameter: tools")
    ns["_test_calls"]["provider_calls"].clear()
    result, err = ns["_try_candidate"](candidate, [], _tools, True, None, {})
    ok &= _check("a retry that also fails is reported, and is attempted only once",
                result is None and err is not None
                and len(ns["_test_calls"]["provider_calls"]) == 2)

    # --- _call_llm_with_requirements: end-to-end selection + success -----------

    ns["_ENDPOINT_CREDIT_CB"].clear()
    ns["_MODEL_RATE_CB"].clear()
    ns["_test_calls"]["raise_exc"] = None
    ns["_test_calls"]["provider_calls"].clear()
    reqs = model_selection.LlmRequirements(complexity="trivial", restrict="local")
    e2e_cfg = {"min_capability_rank": 0,
               "llm_entries": [_entry("e1", "ollama", "llama3.1:8b", api_key="")]}
    result = ns["_call_llm_with_requirements"](reqs, "hi", "sys", None, None, None, None, e2e_cfg)
    ok &= _check("end-to-end: a single configured candidate is selected and called",
                result == "ok from ollama/llama3.1:8b")

    # --- _call_llm_with_requirements: failover to the next alternative ----------

    ns["_ENDPOINT_CREDIT_CB"].clear()
    ns["_MODEL_RATE_CB"].clear()
    fail_first = {"n": 0}

    def _fail_first_provider(p, m):
        fail_first["n"] += 1
        return Exception("boom") if fail_first["n"] == 1 else None
    ns["_test_calls"]["raise_exc"] = _fail_first_provider
    two_cfg = {"min_capability_rank": 0,
               "llm_entries": [_entry("e1", "ollama", "llama3.1:8b", api_key=""),
                               _entry("e2", "lmstudio", "some-model", api_key="")]}
    result = ns["_call_llm_with_requirements"](reqs, "hi", "sys", None, None, None, None, two_cfg)
    ok &= _check("failover: the first candidate's failure doesn't sink the whole call "
                "when an alternative exists", "ok from" in (result or ""))

    # --- _call_llm_with_requirements: nothing satisfies -> safety floor --------

    ns["_test_calls"]["raise_exc"] = None
    strict_reqs = model_selection.LlmRequirements(complexity="large", min_context_tokens=10_000_000)
    floor_only_cfg = {"llm_entries": [_entry("e1", "ollama", "tiny-model", api_key=""),
                                    _entry("e2", "anthropic", "claude-sonnet-5")]}
    result = ns["_call_llm_with_requirements"](strict_reqs, "hi", "sys", None, None, None, None, floor_only_cfg)
    ok &= _check("when no candidate satisfies the requirements, the safety floor still resolves something",
                result == "ok from anthropic/claude-sonnet-5")

    # --- _call_llm_with_requirements: nothing configured at all -> raises ------

    threw = False
    try:
        ns["_call_llm_with_requirements"](reqs, "hi", "sys", None, None, None, None, {})
    except Exception as e:
        threw = "No LLM providers configured" in str(e)
    ok &= _check("a fully empty config raises a clear 'No LLM providers configured' error", threw)

    # --- must_escalate_to_human: nothing satisfies -> raises LlmHumanEscalationNeeded,
    # NOT a silent safety-floor fallback (only opted into by must_escalate_to_human=True) --

    ns["_test_calls"]["raise_exc"] = None
    human_reqs = model_selection.LlmRequirements(complexity="large", min_context_tokens=10_000_000,
                                                 must_escalate_to_human=True)
    threw_human = False
    try:
        ns["_call_llm_with_requirements"](human_reqs, "hi", "sys", None, None, None, None, floor_only_cfg)
    except ns["LlmHumanEscalationNeeded"]:
        threw_human = True
    except Exception:
        threw_human = False
    ok &= _check("must_escalate_to_human=True + nothing satisfies -> raises "
                "LlmHumanEscalationNeeded instead of falling to the safety floor", threw_human)

    # A satisfiable requirement with must_escalate_to_human=True still resolves
    # normally -- the flag only changes behavior on the "nothing satisfies" path.
    ns["_test_calls"]["raise_exc"] = None
    result = ns["_call_llm_with_requirements"](
        model_selection.LlmRequirements(complexity="trivial", must_escalate_to_human=True, restrict="local"),
        "hi", "sys", None, None, None, None, e2e_cfg)
    ok &= _check("must_escalate_to_human=True with a satisfiable requirement resolves normally",
                result == "ok from ollama/llama3.1:8b")

    # When a capability floor excludes candidates that would otherwise satisfy
    # requirements, an operator opting into must_escalate_to_human=True must be
    # escalated to instead of silently dropping to the weak safety floor.
    ns["_test_calls"]["raise_exc"] = None
    floor_policy_cfg = {"min_capability_rank": 85,
                        "llm_entries": [_entry("e1", "ollama", "qwen2.5-coder:14b", api_key="")]}
    policy_human_reqs = model_selection.LlmRequirements(complexity="trivial", must_escalate_to_human=True,
                                                        restrict="local")
    threw_floor_human = False
    exc_floor_human_msg = ""
    try:
        ns["_call_llm_with_requirements"](policy_human_reqs, "hi", "sys", None, None, None, None,
                                           floor_policy_cfg)
    except ns["LlmHumanEscalationNeeded"] as ex:
        threw_floor_human = True
        exc_floor_human_msg = str(ex)
    except Exception:
        threw_floor_human = False
    ok &= _check("a capability-floor exclusion honors must_escalate_to_human=True by raising "
                "LlmHumanEscalationNeeded instead of falling to the safety floor",
                threw_floor_human)
    ok &= _check("the capability-floor escalation message explains the floor exclusion and rank",
                "configured capability floor" in exc_floor_human_msg and "min_capability_rank=85" in exc_floor_human_msg)

    # When must_escalate_to_human=False, a floor exclusion falls through to the safety floor as expected:
    result_fallback = ns["_call_llm_with_requirements"](
        model_selection.LlmRequirements(complexity="trivial", must_escalate_to_human=False, restrict="local"),
        "hi", "sys", None, None, None, None, floor_policy_cfg)
    ok &= _check("when must_escalate_to_human=False, capability-floor exclusion falls to safety floor",
                result_fallback == "ok from ollama/qwen2.5-coder:14b")

    # --- used_model_out: populated with the winning candidate's identity -------

    ns["_test_calls"]["raise_exc"] = None
    used = {}
    result = ns["_call_llm_with_requirements"](reqs, "hi", "sys", None, None, None, None, e2e_cfg,
                                               used_model_out=used)
    ok &= _check("used_model_out is populated with the winning candidate's provider/model",
                used.get("provider") == "ollama" and used.get("model") == "llama3.1:8b"
                and used.get("key") is not None)

    # --- llm_diag: surfaces what the capability floor excluded -----------------

    diag_floor_cfg = {"min_capability_rank": 85,
                      "llm_entries": [_entry("e1", "ollama", "qwen2.5-coder:14b", api_key=""),
                                      _entry("e2", "anthropic", "claude-opus-5")]}
    diag_report = ns["llm_diag"](config=diag_floor_cfg)
    excluded_models = {
        exc.get("model")
        for entry in diag_report["presets"]
        for exc in (entry.get("capability_floor") or {}).get("excluded", [])
    }
    ok &= _check("llm_diag reports the floor-excluded candidate on a floored config",
                "qwen2.5-coder:14b" in excluded_models)
    ok &= _check("llm_diag's floor entries carry the effective min_rank",
                all(entry["capability_floor"]["min_rank"] == 85
                    for entry in diag_report["presets"] if "capability_floor" in entry))

    # llm_diag: preserves capability_floor even if explain_selection raises an exception
    orig_explain = model_selection.explain_selection
    try:
        def _failing_explain(*a, **kw):
            raise RuntimeError("simulated explain_selection failure")
        model_selection.explain_selection = _failing_explain
        diag_err_report = ns["llm_diag"](config=diag_floor_cfg)
        ok &= _check("llm_diag reports error when explain_selection fails",
                    all(entry.get("error") and "simulated explain_selection failure" in entry["error"]
                        for entry in diag_err_report["presets"]))
        ok &= _check("llm_diag attaches capability_floor even when explain_selection raises an exception",
                    all("capability_floor" in entry and entry["capability_floor"]["min_rank"] == 85
                        for entry in diag_err_report["presets"]))
    finally:
        model_selection.explain_selection = orig_explain

    diag_no_floor_cfg = {"llm_entries": [_entry("e1", "ollama", "qwen2.5-coder:14b", api_key=""),
                                         _entry("e2", "anthropic", "claude-opus-5")]}
    diag_report_no_floor = ns["llm_diag"](config=diag_no_floor_cfg)
    ok &= _check("llm_diag omits capability_floor entirely when the floor is disabled (default)",
                not any("capability_floor" in entry for entry in diag_report_no_floor["presets"]))

    print()
    if ok:
        print("ALL CASES PASSED")
        return 0
    print("ONE OR MORE CASES FAILED")
    return 1


if __name__ == "__main__":
    sys.exit(main())
