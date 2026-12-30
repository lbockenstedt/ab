"""Routing bounds for the LLM router (/v1/messages) — the claude-CLI-on-the-LM-pool
wiring. Three behaviours are pinned here:

1. Normal mode honours the operator knobs: llm_proxy_restrict / llm_proxy_pin
   land on the LlmRequirements, and the claude_cli provider is STRUCTURALLY
   excluded (selecting it would respawn the CLI that called the proxy — an
   infinite loop).
2. The context requirement is clamped to the largest window the configured
   fleet can actually offer: a Claude Code conversation whose est_tokens +
   max_tokens exceeds the pool's 64k would otherwise HARD-filter every
   candidate (select_model requires context_window >= min_ctx * 1.25) and turn
   each proxied turn into a 502.
3. The agentic loop's tool/final requirements carry the same structural
   claude_cli exclusion.

llm_proxy.py cannot be imported directly (main.py's circular import chain), so —
per this repo's convention (see test_llm_proxy_agentic.py /
test_llm_proxy_api_key.py) — the functions under test are extracted with ``ast``
and exec'd against stubs. model_registry / model_selection are real: they have
no app dependencies.
"""
import ast
import json
import os
import sys
import types
import uuid

import pytest
from pathlib import Path

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(names, extra_ns=None):
    """Exec the named llm_proxy functions with a capturing LlmRequirements stub."""
    src = Path(os.path.join(HERE, "llm_proxy.py")).read_text()
    tree = ast.parse(src)
    wanted = set(names)
    segs = [ast.get_source_segment(src, n) for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name in wanted]
    missing = wanted - {n.name for n in tree.body
                        if isinstance(n, ast.FunctionDef) and n.name in wanted}
    assert not missing, f"llm_proxy.py no longer defines {missing}"
    captured = {}

    class FakeReqs:
        def __init__(self, **kw):
            captured.update(kw)
            for k, v in kw.items():
                setattr(self, k, v)

    import typing
    ns = {"Any": typing.Any, "Dict": dict, "List": list, "Tuple": tuple,
          "Optional": typing.Optional, "os": os, "json": json, "uuid": uuid,
          "logger": type("L", (), {"__getattr__": lambda s, n: (lambda *a, **k: None)})(),
          "LlmRequirements": FakeReqs, "captured": captured}
    ns.update(extra_ns or {})
    exec("\n\n".join(segs), ns)
    return ns, captured


# ── normal mode ─────────────────────────────────────────────────────────────

def test_build_requirements_applies_routing_knobs_and_excludes_claude_cli():
    ns, captured = _load({"_estimate_tokens", "_system_text", "_clamp_min_ctx", "_build_requirements"})
    cfg = {"llm_proxy_restrict": "LOCAL", "llm_proxy_pin": "lm_pool||coding",
           "llm_entries": [{"provider": "lm_pool", "model": "coding", "enabled": True}]}
    ns["_build_requirements"]("S", [{"role": "user", "content": "u"}], True, 1024, cfg=cfg)
    assert captured["restrict"] == "local"
    assert captured["pin_key"] == "lm_pool||coding"
    assert captured["exclude_providers"] == ("claude_cli",)
    assert captured["needs_tools"] is True


def test_build_requirements_defaults_when_knobs_absent():
    ns, captured = _load({"_estimate_tokens", "_system_text", "_clamp_min_ctx", "_build_requirements"})
    ns["_build_requirements"]("S", [{"role": "user", "content": "u"}], False, 512)
    assert captured["restrict"] is None
    assert captured["pin_key"] is None
    # The exclusion is structural — it is always on, knob or no knob.
    assert captured["exclude_providers"] == ("claude_cli",)


def test_clamp_caps_min_ctx_at_the_fleets_largest_window():
    ns, captured = _load({"_estimate_tokens", "_system_text", "_clamp_min_ctx", "_build_requirements"})
    # A huge max_tokens on a tiny conversation: unclamped this would exceed the
    # pool's 65536 window and hard-filter the only candidate.
    cfg = {"llm_entries": [{"provider": "lm_pool", "model": "coding", "enabled": True}]}
    ns["_build_requirements"]("S", [{"role": "user", "content": "u"}], False, 100000, cfg=cfg)
    # Real registry: lm_pool resolves to 65536; the requirement is clamped to it.
    assert captured["min_context_tokens"] == 65536


def test_clamp_ignores_disabled_and_non_local_entries_under_restrict():
    ns, captured = _load({"_estimate_tokens", "_system_text", "_clamp_min_ctx", "_build_requirements"})
    cfg = {"llm_entries": [
        {"provider": "anthropic", "model": "claude-sonnet", "enabled": True},
        {"provider": "lm_pool", "model": "coding", "enabled": False}]}
    # restrict=local + everything local disabled -> no candidate window -> no
    # clamp (the requirement stands; selection will simply find nothing).
    assert ns["_clamp_min_ctx"](99999, cfg, "local", None) == 99999
    # Enable the pool entry: now restrict=local clamps to its 65536 window.
    cfg["llm_entries"][1]["enabled"] = True
    assert ns["_clamp_min_ctx"](99999, cfg, "local", None) == 65536


def test_clamp_pin_selects_only_the_pinned_entry():
    ns, captured = _load({"_estimate_tokens", "_system_text", "_clamp_min_ctx", "_build_requirements"})
    cfg = {"llm_entries": [
        {"provider": "lm_pool", "model": "scout", "enabled": True},
        {"provider": "lm_pool", "model": "coding", "enabled": True}]}
    # Pin to the coding entry; the clamp must use ITS window (same 65536 here,
    # so pin correctness is shown by the restrict/pin mismatch case below).
    assert ns["_clamp_min_ctx"](99999, cfg, None, "lm_pool||coding") == 65536
    # A pin that matches nothing must not clamp to some other entry's window.
    assert ns["_clamp_min_ctx"](99999, cfg, None, "lm_pool||nonexistent") == 99999


# ── agentic mode ────────────────────────────────────────────────────────────

def _stub_chat_and_github(monkeypatch, seen):
    chat_mod = types.ModuleType("chat")
    chat_mod.build_chat_context_index = lambda cfg, gh=None: ""

    def run_agent_loop(messages, cfg, gh, **kw):
        seen.update(kw)
        return "final"
    chat_mod.run_agent_loop = run_agent_loop
    gh_mod = types.ModuleType("github")
    gh_mod.Github = lambda token: None
    monkeypatch.setitem(sys.modules, "chat", chat_mod)
    monkeypatch.setitem(sys.modules, "github", gh_mod)


def test_run_agentic_requirements_exclude_claude_cli(monkeypatch):
    seen = {}
    _stub_chat_and_github(monkeypatch, seen)
    ns, captured = _load({"_system_text", "_to_internal_messages", "_stringify_content",
                          "_run_agentic"})
    cfg = {"GITHUB_TOKEN": ""}
    text, task_id = ns["_run_agentic"]("S", [{"role": "user", "content": "u"}], cfg)
    assert text == "final" and task_id.startswith("proxy-agent-")
    # Both the tool turns and the final answer turn bar claude_cli structurally.
    assert seen["tool_requirements"].exclude_providers == ("claude_cli",)
    assert seen["final_requirements"].exclude_providers == ("claude_cli",)