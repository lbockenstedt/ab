"""Tests for OpenRouter/Nemotron :free-first routing with LM-worker fallback."""
import ast
import json
import os
import types

import pytest

import model_registry
from pathlib import Path


def _extract_funcs(path, func_names, assign_names=()):
    """AST-extract selected top-level functions and assignments from a module."""
    src = Path(path).read_text(encoding="utf-8")
    segs = []
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name in func_names:
            segs.append(ast.get_source_segment(src, node))
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) in assign_names for t in node.targets):
            segs.append(ast.get_source_segment(src, node))
    return "\n\n".join(segs)


class _NoLog:
    """Silent logger stub."""
    def __getattr__(self, _):
        return lambda *a, **k: None


def test_nemotron_free_registry_rules_and_idempotent_upgrade():
    """OpenRouter Nemotron :free models resolve to free tier with large/128k caps."""
    cfg = {"model_registry": list(model_registry.DEFAULT_MODEL_RULES)}
    ultra = model_registry.resolve("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free", cfg)
    assert ultra["cost_tier"] == "free"
    assert ultra["max_complexity"] == "large"
    assert ultra["context_window"] == 131072
    assert ultra["capability_rank"] == 88

    lightning = model_registry.resolve("openrouter", "nvidia/nemotron-3.5-lightning:free", cfg)
    assert lightning["cost_tier"] == "free"
    assert lightning["max_complexity"] == "large"
    assert lightning["capability_rank"] == 82

    super_vl = model_registry.resolve("openrouter", "nvidia/nemotron-3.5-super-vl:free", cfg)
    assert super_vl["cost_tier"] == "free"
    assert super_vl["max_complexity"] == "large"

    nano = model_registry.resolve("openrouter", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", cfg)
    assert nano["cost_tier"] == "free"
    assert nano["max_complexity"] == "medium"
    assert nano["context_window"] == 131072

    # Paid OpenRouter Nemotron without :free still resolves to openrouter-paid (cheap).
    paid = model_registry.resolve("openrouter", "nvidia/nemotron-3-ultra-550b-a55b", cfg)
    assert paid["cost_tier"] == "cheap"

    # Upgrade migration appends all 4 rules once and is idempotent on re-run.
    legacy = [r for r in model_registry.DEFAULT_MODEL_RULES
              if r.get("id") not in model_registry._OPENROUTER_NEMOTRON_FREE_RULE_IDS]
    upgraded, added = model_registry.upgrade_openrouter_nemotron_free_rules(legacy)
    assert set(added) == set(model_registry._OPENROUTER_NEMOTRON_FREE_RULE_IDS)
    upgraded2, added2 = model_registry.upgrade_openrouter_nemotron_free_rules(upgraded)
    assert added2 == []
    assert len(upgraded2) == len(upgraded)


def _load_llm_free_helpers(candidates, try_fn, lm_fn=None):
    """Extract OpenRouter :free routing helpers and call_llm from llm_client.py."""
    code = _extract_funcs(
        "llm_client.py",
        {"openrouter_free_first_enabled", "_is_openrouter_free_model",
         "_openrouter_free_cooldown_s", "_openrouter_free_sort_key",
         "_openrouter_free_max_attempts", "_is_openrouter_account_402",
         "openrouter_free_candidates", "try_openrouter_free", "call_llm",
         # call_llm's free-first shortcut now consults the provider priority
         # order; the real normalizer keeps the extracted path honest.
         "provider_priority_order",
         # try_openrouter_free's rotation loop was extracted into a shared
         # helper (also used by try_free_cloud) — it must come along.
         "_rotate_free_candidates"},
        {"_OPENROUTER_FREE_COOLDOWN_SECONDS",
         "_OPENROUTER_FREE_MIN_COOLDOWN_SECONDS",
         "_OPENROUTER_FREE_MAX_COOLDOWN_SECONDS",
         "_OPENROUTER_FREE_MAX_ATTEMPTS"},
    )
    import model_selection
    # The REAL provider-priority normalizer, ast-extracted from config_store.py
    # (importing config_store imports main — a circular import this file
    # deliberately avoids; the function only needs PROVIDER_PRIORITY_GROUPS).
    _cs_src = Path("config_store.py").read_text(encoding="utf-8")
    _cs_ns = {}
    for _node in ast.parse(_cs_src).body:
        if (isinstance(_node, ast.FunctionDef)
                and _node.name == "normalize_provider_priority_order") or (
                isinstance(_node, ast.Assign)
                and any(getattr(_t, "id", "") == "PROVIDER_PRIORITY_GROUPS"
                        for _t in _node.targets)):
            exec(ast.get_source_segment(_cs_src, _node), _cs_ns)
    ns = {
        "re": __import__("re"),
        "logger": _NoLog(),
        "model_registry": model_registry,
        "model_selection": model_selection,
        "config_store": types.SimpleNamespace(
            normalize_provider_priority_order=_cs_ns["normalize_provider_priority_order"]),
        "_enumerate_candidates": lambda cfg: list(candidates),
        "_try_candidate": try_fn,
        "lm_complete": lm_fn or (lambda *a, **k: None),
        "load_config": lambda: {},
        "_call_llm_with_requirements": lambda *a, **k: "CLOUD_FALLBACK",
    }
    exec(code, ns)
    return ns


def test_openrouter_free_cooldown_bounds():
    """OpenRouter :free cooldown defaults to 5m and clamps Retry-After to 1m..15m."""
    ns = _load_llm_free_helpers([], lambda *a, **k: (None, "err"))
    fn = ns["_openrouter_free_cooldown_s"]
    assert fn("") == 300
    assert fn("HTTP 429 Retry-After: 120") == 120
    assert fn("HTTP 429 retry-after=10") == 60
    assert fn("HTTP 429 retry-after=7200") == 900


def test_openrouter_free_ordering_rotation_and_lm_fallback():
    """Nemotron :free runs first, rotates on 429/exhaustion, then falls back to LM workers."""
    cands = [
        {"provider": "openrouter", "model": "openrouter/free", "key": ("openrouter", "", "openrouter/free"),
         "available": True, "caps": {"cost_tier": "free", "capability_rank": 50}},
        {"provider": "openrouter", "model": "other/model:free", "key": ("openrouter", "", "other/model:free"),
         "available": True, "caps": {"cost_tier": "free", "capability_rank": 70}},
        {"provider": "openrouter", "model": "nvidia/nemotron-3.5-lightning:free",
         "key": ("openrouter", "", "nvidia/nemotron-3.5-lightning:free"),
         "available": True, "caps": {"cost_tier": "free", "capability_rank": 82}},
        {"provider": "openrouter", "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
         "key": ("openrouter", "", "nvidia/nemotron-3-ultra-550b-a55b:free"),
         "available": True, "caps": {"cost_tier": "free", "capability_rank": 88}},
        {"provider": "openrouter", "model": "anthropic/claude-opus-5.5",
         "key": ("openrouter", "", "anthropic/claude-opus-5.5"),
         "available": True, "caps": {"cost_tier": "frontier", "capability_rank": 95}},
        {"provider": "openrouter", "model": "nvidia/nemotron-3-nano:free",
         "key": ("openrouter", "", "nvidia/nemotron-3-nano:free"),
         "available": False, "caps": {"cost_tier": "free", "capability_rank": 65}},
    ]
    tried = []

    def try_rotate(cand, *a, **k):
        tried.append(cand["model"])
        if cand["model"].startswith("nvidia/nemotron-3-ultra"):
            return None, "rate_limited"
        return "LIGHTNING_REPLY", None

    lm_calls = []
    ns = _load_llm_free_helpers(cands, try_rotate, lm_fn=lambda *a, **k: (lm_calls.append(a), "LM_REPLY")[1])
    ordered = [c["model"] for c in ns["openrouter_free_candidates"]({})]
    assert ordered == [
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "nvidia/nemotron-3.5-lightning:free",
        "other/model:free",
        "openrouter/free",
    ]
    used = {}
    out = ns["call_llm"]("scout prompt", lm_task="scout", config={}, used_model_out=used)
    assert out == "LIGHTNING_REPLY"
    assert tried == ["nvidia/nemotron-3-ultra-550b-a55b:free", "nvidia/nemotron-3.5-lightning:free"]
    assert used["provider"] == "openrouter" and used["cost_tier"] == "free"
    assert lm_calls == []

    # When ALL OpenRouter :free candidates fail/exhaust, call_llm falls back to LM workers.
    tried.clear()
    ns_exhaust = _load_llm_free_helpers(
        cands, lambda cand, *a, **k: (tried.append(cand["model"]), (None, "rate_limited"))[1],
        lm_fn=lambda *a, **k: (lm_calls.append(a[0]), "LM_WORKER_REPLY")[1],
    )
    used2 = {}
    out2 = ns_exhaust["call_llm"]("scout prompt", lm_task="scout", config={}, used_model_out=used2)
    assert out2 == "LM_WORKER_REPLY"
    assert len(tried) == 4
    assert lm_calls == ["scout"]
    assert used2["provider"] == "lm"


def _load_review_ladder(cands, policy_path):
    """Extract review ladder helpers from fix_engine.py."""
    code = _extract_funcs(
        "fix_engine.py",
        {"_model_allowed", "_review_policy", "_csv_models", "_resolve_builder",
         "_review_ladder", "_lm_review_filters", "_is_openrouter_candidate",
         "_build_critique_reviews", "_ladder_result", "_run_review_filters",
         "_run_review_ladder", "_frontier_rework_local"},
        {"MODEL_POLICY_FILE", "_REVIEW_PASS_FLOOR", "_LM_REVIEW_PASSES"},
    )
    llm_code = _extract_funcs(
        "llm_client.py",
        {"openrouter_free_first_enabled", "_is_openrouter_free_model",
         "_openrouter_free_sort_key", "_openrouter_free_max_attempts"},
        {"_OPENROUTER_FREE_MAX_ATTEMPTS"},
    )
    llm_ns = {"model_registry": model_registry}
    exec(llm_code, llm_ns)
    ns = {
        "json": json, "os": os, "re": __import__("re"), "fnmatch": __import__("fnmatch"),
        "logger": _NoLog(),
        "llm_client": types.SimpleNamespace(
            _enumerate_candidates=lambda cfg: list(cands),
            openrouter_free_first_enabled=llm_ns["openrouter_free_first_enabled"],
            _is_openrouter_free_model=llm_ns["_is_openrouter_free_model"],
            _openrouter_free_sort_key=llm_ns["_openrouter_free_sort_key"],
            _openrouter_free_max_attempts=llm_ns["_openrouter_free_max_attempts"],
        ),
        "__file__": os.path.abspath("fix_engine.py"),
    }
    exec(code, ns)
    ns["MODEL_POLICY_FILE"] = str(policy_path)
    return ns


def test_review_ladder_filters_are_lm_only_and_openrouter_never_reviews(tmp_path):
    """OpenRouter :free models are not reviewers: the LM passes run, then the frontier gives the verdict."""
    policy = tmp_path / "model-policy.json"
    policy.write_text(json.dumps({
        "review": {
            "ladder": [],
            "pass_confidence": 0.9,
            "frontier": {"anthropic_author": "gpt-5.6-sol", "other_author": "claude-opus-5.5"},
        }
    }), encoding="utf-8")
    cands = [
        {"provider": "openrouter", "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
         "key": ("openrouter", "", "nvidia/nemotron-3-ultra-550b-a55b:free"),
         "available": True, "caps": {"cost_tier": "free", "capability_rank": 88}},
        {"provider": "openrouter", "model": "gpt-5.6-sol",
         "key": ("openrouter", "", "gpt-5.6-sol"), "available": True},
        {"provider": "copilot", "model": "claude-opus-5.5",
         "key": ("copilot", "", "claude-opus-5.5"), "available": True},
        {"provider": "copilot", "model": "gpt-5.6-sol",
         "key": ("copilot", "", "gpt-5.6-sol"), "available": True},
    ]
    ns = _load_review_ladder(cands, policy)
    # The free-first knob (default on) no longer adds review seats.
    for cfg in ({}, {"openrouter_free_first": False}):
        ladder = ns["_review_ladder"](cfg)
        assert [c["model"] for c in ladder["filters"]] == ["lm:review", "lm:review_deep"]
        assert ladder["frontier"]["provider"] == "copilot"
    seats = [{"name": c["model"], "candidate": c} for c in ladder["filters"] + [ladder["frontier"]]]

    # LM workers approve -> frontier approves; nothing else is asked.
    called = []
    def review_ok(r):
        called.append(r["name"])
        return {"reviewer": r["name"], "verdict": "Approve", "confidence": 0.95, "critique": "ok"}, None

    res = ns["_run_review_ladder"](seats, review_ok, 0.9)
    assert res["verdict"] == "Approve"
    assert called == ["lm:review", "lm:review_deep", "gpt-5.6-sol"]

    # An LM seat without a verdict queues for retry before the frontier.
    called.clear()
    def review_lm_fail(r):
        called.append(r["name"])
        return None, r["name"]

    res2 = ns["_run_review_ladder"](seats, review_lm_fail, 0.9)
    assert res2["status"] == "queue_for_retry"
    assert "local_reviewer_failed" in res2["reason"]
    assert called == ["lm:review"]

    # An LM Reject stops before DeepSeek and the frontier.
    called.clear()
    def review_lm_reject(r):
        called.append(r["name"])
        return {"reviewer": r["name"], "verdict": "Reject", "confidence": 0.91, "critique": "bug"}, None

    res3 = ns["_run_review_ladder"](seats, review_lm_reject, 0.9)
    assert res3["verdict"] == "Reject" and called == ["lm:review"]

    # _frontier_rework_local still treats OpenRouter :free as already free (coding path).
    assert not ns["_frontier_rework_local"](
        {"kind": "review_rejected", "stage": "frontier"},
        {"provider": "openrouter", "model": "nvidia/nemotron-3-ultra-550b-a55b:free"},
    )
    assert ns["_frontier_rework_local"](
        {"kind": "review_rejected", "stage": "frontier"},
        {"provider": "anthropic", "model": "claude-sonnet-5.5"},
    )


def test_openrouter_free_first_knob_and_requirements_forwarding():
    """openrouter_free_first=False opts out cleanly; call_llm honors LlmRequirements."""
    import model_selection

    cands = [
        {"provider": "openrouter", "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
         "key": ("openrouter", "", "nvidia/nemotron-3-ultra-550b-a55b:free"),
         "available": True,
         "caps": {"cost_tier": "free", "capability_rank": 88, "max_complexity": "large",
                  "context_window": 131072, "supports_tools": True}},
        {"provider": "openrouter", "model": "nvidia/nemotron-3.5-lightning:free",
         "key": ("openrouter", "", "nvidia/nemotron-3.5-lightning:free"),
         "available": True,
         "caps": {"cost_tier": "free", "capability_rank": 82, "max_complexity": "large",
                  "context_window": 131072, "supports_tools": True}},
        {"provider": "openrouter", "model": "openrouter/free",
         "key": ("openrouter", "", "openrouter/free"),
         "available": True,
         "caps": {"cost_tier": "free", "capability_rank": 50, "max_complexity": "medium",
                  "context_window": 32768, "supports_tools": True}},
    ]
    tried = []
    lm_calls = []

    def try_ok(cand, *a, **k):
        tried.append(cand["model"])
        return "REPLY:" + cand["model"], None

    ns = _load_llm_free_helpers(
        cands, try_ok, lm_fn=lambda task, *a, **k: (lm_calls.append(task), "LM:" + task)[1],
    )

    # 1. openrouter_free_first=False skips OpenRouter completely and uses LM directly.
    assert ns["openrouter_free_candidates"]({"openrouter_free_first": False}) == []
    out = ns["call_llm"]("log prompt", lm_task="log_review", config={"openrouter_free_first": False})
    assert out == "LM:log_review"
    assert tried == [] and lm_calls == ["log_review"]

    # 2. exclude_models skips the excluded Nemotron Ultra and selects Lightning.
    lm_calls.clear()
    reqs_excl = model_selection.LlmRequirements(
        complexity="large", exclude_models=("nvidia/nemotron-3-ultra-550b-a55b:free",),
    )
    out2 = ns["call_llm"]("review prompt", lm_task="review", config={}, requirements=reqs_excl)
    assert out2 == "REPLY:nvidia/nemotron-3.5-lightning:free"
    assert tried == ["nvidia/nemotron-3.5-lightning:free"]

    # 3. Large complexity + 60k context skips openrouter/free (medium, 32k) and keeps 128k large models.
    filtered = [c["model"] for c in ns["openrouter_free_candidates"](
        {}, requirements=model_selection.LlmRequirements(complexity="large", min_context_tokens=60000),
    )]
    assert filtered == [
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "nvidia/nemotron-3.5-lightning:free",
    ]

    # 4. restrict="local" excludes OpenRouter (cloud) and falls through to LM workers.
    tried.clear()
    out3 = ns["call_llm"](
        "local prompt", lm_task="scout", config={},
        requirements=model_selection.LlmRequirements(restrict="local"),
    )
    assert out3 == "LM:scout"
    assert tried == [] and lm_calls == ["scout"]


def test_try_candidate_openrouter_free_credit_and_429_cool_model_only():
    """OpenRouter :free quota/429 trips per-model rate CB (5-15m), never the 1h endpoint credit CB."""
    import tests.test_llm_client_requirements_path as req_tests

    ns = req_tests._load_ns()
    free_cand = {
        "key": ("openrouter", "", "nvidia/nemotron-3-ultra-550b-a55b:free"),
        "provider": "openrouter",
        "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
        "base_url": "",
        "api_key": "k",
        "caps": {"cost_tier": "free"},
    }
    ns["_test_calls"]["raise_exc"] = lambda p, m: ns["LLMCreditExhausted"]("free quota Retry-After: 180")
    res, err = ns["_try_candidate"](free_cand, [], None, False, None, {})
    assert res is None and err == "rate_limited"
    assert 170 <= ns["_cb_remaining"](ns["_MODEL_RATE_CB"], free_cand["key"]) <= 185
    assert ns["_cb_remaining"](ns["_ENDPOINT_CREDIT_CB"], ns["_endpoint_key"]("openrouter", "")) == 0

    ns["_MODEL_RATE_CB"].clear()
    ns["_test_calls"]["raise_exc"] = lambda p, m: Exception("429 Too Many Requests")
    res2, err2 = ns["_try_candidate"](free_cand, [], None, False, None, {})
    assert res2 is None and err2 == "rate_limited"
    assert 290 <= ns["_cb_remaining"](ns["_MODEL_RATE_CB"], free_cand["key"]) <= 305
    assert ns["_cb_remaining"](ns["_ENDPOINT_CREDIT_CB"], ns["_endpoint_key"]("openrouter", "")) == 0

    # Account-wide HTTP 402 trips a short endpoint credit CB instead of cooling only one model.
    ns["_MODEL_RATE_CB"].clear()
    ns["_ENDPOINT_CREDIT_CB"].clear()
    ns["_test_calls"]["raise_exc"] = lambda p, m: ns["LLMCreditExhausted"]("HTTP 402 Insufficient credits")
    res3, err3 = ns["_try_candidate"](free_cand, [], None, False, None, {})
    assert res3 is None and err3 == "credit_exhausted"
    assert 290 <= ns["_cb_remaining"](ns["_ENDPOINT_CREDIT_CB"], ns["_endpoint_key"]("openrouter", "")) <= 305
    assert ns["_cb_remaining"](ns["_MODEL_RATE_CB"], free_cand["key"]) == 0

    # A bare '402' inside an unrelated request ID does NOT trip the endpoint credit CB.
    ns["_MODEL_RATE_CB"].clear()
    ns["_ENDPOINT_CREDIT_CB"].clear()
    ns["_test_calls"]["raise_exc"] = lambda p, m: ns["LLMCreditExhausted"]("free quota exceeded (req-40299)")
    res4, err4 = ns["_try_candidate"](free_cand, [], None, False, None, {})
    assert res4 is None and err4 == "rate_limited"
    assert ns["_cb_remaining"](ns["_ENDPOINT_CREDIT_CB"], ns["_endpoint_key"]("openrouter", "")) == 0
    assert ns["_cb_remaining"](ns["_MODEL_RATE_CB"], free_cand["key"]) > 0


def test_openrouter_free_rotation_cap_and_402_short_circuit():
    """Rotation stops at openrouter_free_max_attempts and short-circuits immediately on account 402."""
    cands = [
        {"provider": "openrouter", "model": f"vendor/model-{i}:free",
         "key": ("openrouter", "", f"vendor/model-{i}:free"),
         "available": True, "caps": {"cost_tier": "free", "capability_rank": 80 - i}}
        for i in range(8)
    ]
    tried = []
    lm_calls = []

    ns = _load_llm_free_helpers(
        cands,
        lambda cand, *a, **k: (tried.append(cand["model"]), (None, "rate_limited"))[1],
        lm_fn=lambda task, *a, **k: (lm_calls.append(task), "LM_OK")[1],
    )
    out = ns["call_llm"]("prompt", lm_task="scout", config={"openrouter_free_max_attempts": 3})
    assert out == "LM_OK"
    assert len(tried) == 3
    assert lm_calls == ["scout"]

    # Account-wide credit_exhausted (HTTP 402) breaks on the very first candidate.
    tried.clear()
    lm_calls.clear()
    ns_402 = _load_llm_free_helpers(
        cands,
        lambda cand, *a, **k: (tried.append(cand["model"]), (None, "credit_exhausted"))[1],
        lm_fn=lambda task, *a, **k: (lm_calls.append(task), "LM_OK")[1],
    )
    out2 = ns_402["call_llm"]("prompt", lm_task="scout", config={})
    assert out2 == "LM_OK"
    assert len(tried) == 1
    assert lm_calls == ["scout"]


def test_coding_route_still_tries_openrouter_free_first():
    """Review exclusion leaves the OpenRouter :free route for non-review tasks (coding) untouched."""
    cands = [{"provider": "openrouter", "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
              "key": ("openrouter", "", "nvidia/nemotron-3-ultra-550b-a55b:free"), "available": True,
              "caps": {"cost_tier": "free", "capability_rank": 88, "max_complexity": "large",
                       "context_window": 131072, "supports_tools": True}}]
    tried = []

    def try_ok(cand, *a, **k):
        tried.append(cand["model"])
        return "REPLY:" + cand["model"], None

    ns = _load_llm_free_helpers(cands, try_ok, lm_fn=lambda task, *a, **k: "LM:" + task)
    assert ns["call_llm"]("fix it", lm_task="coding", config={}) == "REPLY:nvidia/nemotron-3-ultra-550b-a55b:free"
    assert tried == ["nvidia/nemotron-3-ultra-550b-a55b:free"]


def test_try_openrouter_free_receives_fix_schema_in_local_first_path(tmp_path):
    """apply_ai_fix's local_first branch passes json_schema=_FIX_GENERATION_JSON_SCHEMA
    to _try_or_free (the extracted try_openrouter_free).

    This is a regression guard: the _try_or_free call was added to fix_engine.py's
    local_first branch but must forward the same json_schema that the ordinary
    call_llm path sends (ab#263). The test exercises apply_ai_fix directly via
    the shared extraction harness from test_apply_ai_fix_escalation_passthrough,
    intercepts the llm_client.try_openrouter_free call, and asserts the exact
    _FIX_GENERATION_JSON_SCHEMA object is passed.
    """
    import test_apply_ai_fix_escalation_passthrough as harness

    # Arbitrary unique sentinel: we only assert identity with what apply_ai_fix
    # forwards, never a copied schema.
    _FIX_GENERATION_JSON_SCHEMA = object()

    captured = []

    class _FreeFirstStub(harness._LlmClientStub):
        DEFAULT_LM_TASKS = {"fix": "fix"}

        @staticmethod
        def openrouter_free_first_enabled(_config):
            return True

        @staticmethod
        def try_openrouter_free(*a, json_schema=None, **k):
            captured.append(json_schema)
            return None  # fall through to call_llm

        @staticmethod
        def _model_key(provider, url, model):
            return (provider, url, model)

    def _call_llm_stub(*a, **k):
        return "LM_REPLY"

    # Extract apply_ai_fix via the shared harness and inject the sentinel schema.
    apply_ai_fix = harness._load_apply_ai_fix(_call_llm_stub, _FreeFirstStub)
    apply_ai_fix.__globals__["_FIX_GENERATION_JSON_SCHEMA"] = _FIX_GENERATION_JSON_SCHEMA

    # Call apply_ai_fix with local_first=True to trigger the local_first branch.
    apply_ai_fix(str(tmp_path), "fix the bug", local_first=True, cloud_ok=True)

    # The _try_or_free call must have received the fix-generation schema.
    assert len(captured) >= 1, "try_openrouter_free was not called in local_first branch"
    assert captured[0] is _FIX_GENERATION_JSON_SCHEMA, (
        f"Expected _FIX_GENERATION_JSON_SCHEMA but got {captured[0]}"
    )
