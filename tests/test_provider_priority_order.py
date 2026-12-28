#!/usr/bin/env python3
"""provider_priority_order — the Settings -> Models & Ladders free-pool ordering.

Covers the whole wiring, the way the fleet rules require:

  1. config_store.normalize_provider_priority_order — the accepted forms and
     the backward-compatible () (absent/legacy) state.
  2. model_registry.provider_group — which endpoints belong to the two named
     groups (NVIDIA NIM + OpenRouter :free = free_cloud; lm_pool = lm_pool).
  3. model_selection — the picker's band ordering under BOTH orderings, the
     legacy performance order when the setting is absent, and the
     free-cloud -> LM-pool spillover through alternatives.
  4. llm_client — the config passthrough, free_cloud_candidates' ordering and
     lm-pool-first gating, and call_llm's lm_task shortcut honoring the order.
  5. The UI save path — the real save_settings (ast-extracted, same harness as
     test_branch_policy_settings) round-tripping the form field into the
     config, including "Default" removing the key again.
"""
import asyncio
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import main  # noqa: F401  # first: resolves the main <-> config_store/llm_client cycle
import config_store
import llm_client
import model_registry
import model_selection as sel


# --- 1. normalization ---------------------------------------------------------

def test_normalize_accepts_both_orderings():
    assert config_store.normalize_provider_priority_order(
        ["free_cloud", "lm_pool"]) == ("free_cloud", "lm_pool")
    assert config_store.normalize_provider_priority_order(
        ("lm_pool", "free_cloud")) == ("lm_pool", "free_cloud")
    assert config_store.normalize_provider_priority_order(
        "free_cloud,lm_pool") == ("free_cloud", "lm_pool")
    assert config_store.normalize_provider_priority_order(
        " Free_Cloud , LM_Pool ") == ("free_cloud", "lm_pool")


def test_normalize_accepts_ui_form_strings():
    assert config_store.normalize_provider_priority_order(
        "free_cloud_first") == ("free_cloud", "lm_pool")
    assert config_store.normalize_provider_priority_order(
        "lm_pool_first") == ("lm_pool", "free_cloud")


def test_normalize_absent_or_invalid_is_legacy_empty():
    for bad in (None, "", "garbage", 123, ["free_cloud"], ["lm_pool"],
                ["free_cloud", "free_cloud"], ["free_cloud", "lm_pool", "nvidia"],
                [], {}):
        assert config_store.normalize_provider_priority_order(bad) == (), bad


# --- 2. group classification ---------------------------------------------------

def test_provider_group_classification():
    assert model_registry.provider_group("lm_pool", "coding") == "lm_pool"
    assert model_registry.provider_group("nvidia", "poolside/laguna-xs-2.1") == "free_cloud"
    assert model_registry.provider_group("openrouter", "nvidia/nemotron-3.5-super-vl:free") == "free_cloud"
    assert model_registry.provider_group("openrouter", "openrouter/free") == "free_cloud"
    # A PAID OpenRouter model is not free cloud, and neither group claims the
    # rest — those endpoints keep their legacy position.
    assert model_registry.provider_group("openrouter", "anthropic/claude-sonnet-4.5") is None
    assert model_registry.provider_group("ollama", "qwen4:35b-a3b") is None
    assert model_registry.provider_group("claude_cli", "sonnet") is None
    assert model_registry.provider_group("", "") is None


# --- 3. picker band ordering ---------------------------------------------------

def _cand(key, provider, model, **caps_overrides):
    caps = {"cost_tier": "free", "max_complexity": "medium", "context_window": 32768,
            "supports_tools": False, "native_agentic_tools": False,
            "supports_mutating_agent": False, "supports_structured_output": False,
            "supports_streaming": False}
    caps.update(caps_overrides)
    return {"key": key, "provider": provider, "model": model, "base_url": "",
            "api_key": "", "rpm": 0, "available": True, "caps": caps}


LM_POOL = ("lm_pool", "", "coding")
NVIDIA = ("nvidia", "", "poolside/laguna-xs-2.1")
OR_FREE = ("openrouter", "", "nvidia/nemotron-3.5-super-vl:free")
OLLAMA = ("ollama", "", "qwen4:35b-a3b")

# The LM pool is measurably the FASTEST seat; free cloud is slower but not
# relatively-exhausted (well under the 4x slow factor).
_PERF = {
    LM_POOL: {"n": 3, "tps": 10.0, "latency_ms": 500.0},
    NVIDIA: {"n": 3, "tps": 5.0, "latency_ms": 600.0},
    OR_FREE: {"n": 3, "tps": 2.0, "latency_ms": 700.0},
    OLLAMA: {"n": 3, "tps": 4.0, "latency_ms": 650.0},
}
_LOCAL_KEYS = (LM_POOL, OLLAMA)  # self-hosted seats need explicit eligibility


def _reqs(**overrides):
    kwargs = dict(complexity="small", explicit_local_keys=_LOCAL_KEYS)
    kwargs.update(overrides)
    return sel.LlmRequirements(**kwargs)


def _pool_and_free():
    return [_cand(LM_POOL, "lm_pool", "coding"),
            _cand(NVIDIA, "nvidia", "poolside/laguna-xs-2.1"),
            _cand(OR_FREE, "openrouter", "nvidia/nemotron-3.5-super-vl:free")]


def test_legacy_order_is_performance_based():
    """Absent setting: the fastest seat (LM pool) wins, exactly as before."""
    result = sel.select_model(_reqs(), _pool_and_free(), _PERF)
    assert result is not None and result.key == LM_POOL


def test_free_cloud_first_outranks_faster_lm_pool():
    result = sel.select_model(
        _reqs(provider_order=("free_cloud", "lm_pool")), _pool_and_free(), _PERF)
    assert result is not None and result.key == NVIDIA
    # Spillover: the other free seat first, then the LM pool as the fallback.
    alt_keys = [a.get("key") for a in result.alternatives]
    assert alt_keys == [OR_FREE, LM_POOL]


def test_lm_pool_first_outranks_slower_free_cloud():
    result = sel.select_model(
        _reqs(provider_order=("lm_pool", "free_cloud")), _pool_and_free(), _PERF)
    assert result is not None and result.key == LM_POOL
    alt_keys = [a.get("key") for a in result.alternatives]
    assert NVIDIA in alt_keys and OR_FREE in alt_keys


def test_ungrouped_provider_keeps_middle_band():
    """Providers in NEITHER named group sit in a middle band: they rank behind
    the preferred group but never behind the fallback group — and the fallback
    group only wins when it is the one ordered first."""
    cands = [_cand(OLLAMA, "ollama", "qwen4:35b-a3b"), _cand(LM_POOL, "lm_pool", "coding")]
    result = sel.select_model(_reqs(provider_order=("free_cloud", "lm_pool")), cands, _PERF)
    assert result is not None and result.key == OLLAMA
    result = sel.select_model(_reqs(provider_order=("lm_pool", "free_cloud")), cands, _PERF)
    assert result is not None and result.key == LM_POOL


def test_unavailable_free_cloud_falls_back_to_lm_pool():
    """The fallback rule: free cloud throttled/offline -> the LM pool wins."""
    cands = _pool_and_free()
    for c in cands:
        if c["key"] != LM_POOL:
            c["available"], c["unavailable_reason"] = False, "rate_limited"
    result = sel.select_model(_reqs(provider_order=("free_cloud", "lm_pool")), cands, _PERF)
    assert result is not None and result.key == LM_POOL


# --- 4. llm_client wiring ------------------------------------------------------

def test_provider_priority_order_passthrough():
    assert llm_client.provider_priority_order({}) == ()
    assert llm_client.provider_priority_order(None) == ()
    assert llm_client.provider_priority_order(
        {"provider_priority_order": ["free_cloud", "lm_pool"]}) == ("free_cloud", "lm_pool")
    assert llm_client.provider_priority_order(
        {"provider_priority_order": "lm_pool_first"}) == ("lm_pool", "free_cloud")
    assert llm_client.provider_priority_order(
        {"provider_priority_order": "nonsense"}) == ()


def test_free_cloud_candidates_order_and_gating(monkeypatch):
    cands = _pool_and_free() + [_cand(OLLAMA, "ollama", "qwen4:35b-a3b")]
    monkeypatch.setattr(llm_client, "_enumerate_candidates", lambda config: cands)
    # LM-pool-first: the free-cloud shortcut list is empty by design.
    assert llm_client.free_cloud_candidates(
        {"provider_priority_order": ["lm_pool", "free_cloud"]}) == []
    # Free-cloud-first: NIM before OpenRouter Nemotron :free; the LM pool and
    # plain ollama seats are not free cloud.
    out = llm_client.free_cloud_candidates({"provider_priority_order": ["free_cloud", "lm_pool"]})
    assert [c["key"] for c in out] == [NVIDIA, OR_FREE]


def test_call_llm_lm_task_honors_priority_order(monkeypatch):
    """The lm_task shortcut: free-first tries the free-cloud seats, pool-first
    skips them entirely, and an absent setting keeps the legacy OpenRouter-only
    behavior."""
    calls = []
    monkeypatch.setattr(llm_client, "try_free_cloud",
                        lambda *a, **k: calls.append("free_cloud") or "FREE")
    monkeypatch.setattr(llm_client, "try_openrouter_free",
                        lambda *a, **k: calls.append("openrouter") or "OR")
    monkeypatch.setattr(llm_client, "lm_complete",
                        lambda *a, **k: calls.append("lm") or "LM")
    run = lambda cfg: llm_client.call_llm("p", "s", config=cfg, lm_task="fix")

    calls.clear()
    run({"provider_priority_order": ["free_cloud", "lm_pool"]})
    assert calls == ["free_cloud"]

    calls.clear()
    run({"provider_priority_order": ["lm_pool", "free_cloud"]})
    assert calls == ["lm"]

    calls.clear()
    run({})  # legacy: the openrouter_free_first knob (default on) governs
    assert calls == ["openrouter"]

    calls.clear()
    run({"openrouter_free_first": False})
    assert calls == ["lm"]


# --- 5. UI save path (real save_settings, ast-extracted) ----------------------

def _save(existing=None, **overrides):
    """Submit the settings form and return the config that was persisted."""
    from test_feature_settings_roundtrip import _load_ns, _base_pairs, _FakeRequest

    cwd = os.getcwd()
    os.chdir(HERE)
    try:
        ns = _load_ns()
    finally:
        os.chdir(cwd)
    # The harness stubs the module namespace; give the real normalizer so the
    # round-trip is tested against the shipped implementation.
    ns["normalize_provider_priority_order"] = config_store.normalize_provider_priority_order
    if existing is not None:
        ns["_config_holder"]["config"] = dict(existing)

    pairs = _base_pairs()
    for key, value in overrides.items():
        pairs = [(k, v) for k, v in pairs if k != key]
        if value is not None:
            pairs.append((key, value))
    asyncio.new_event_loop().run_until_complete(
        ns["save_settings"](_FakeRequest(pairs)))
    return ns["_config_holder"]["config"]


def test_ui_saves_free_cloud_first():
    cfg = _save(provider_priority_order="free_cloud_first")
    assert cfg["provider_priority_order"] == ["free_cloud", "lm_pool"]


def test_ui_saves_lm_pool_first():
    cfg = _save(provider_priority_order="lm_pool_first")
    assert cfg["provider_priority_order"] == ["lm_pool", "free_cloud"]


def test_ui_default_option_removes_the_key():
    """Choosing 'Default' (blank) must restore the legacy state by REMOVING the
    key — an already-saved ordering cannot linger."""
    cfg = _save(existing={"provider_priority_order": ["free_cloud", "lm_pool"]},
                provider_priority_order="")
    assert "provider_priority_order" not in cfg


def test_ui_absent_field_never_touches_an_existing_ordering():
    """A save from a form that omits the field (older cached page) keeps the
    stored ordering untouched."""
    cfg = _save(existing={"provider_priority_order": ["lm_pool", "free_cloud"]})
    assert cfg["provider_priority_order"] == ["lm_pool", "free_cloud"]