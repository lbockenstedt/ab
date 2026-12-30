"""Unit tests for the NVIDIA NIM LLM provider integration in AppBuilder."""
import ast
import json
import os

import llm_migrate
import model_registry
from pathlib import Path


def _extract_from_file(rel_path, func_names=(), assign_names=()):
    """Extract top-level functions and assignments by AST from a repo module."""
    # Parse the target source file and extract requested AST nodes cleanly.
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = Path(os.path.join(root, rel_path)).read_text(encoding="utf-8")
    tree = ast.parse(src)
    segs = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in func_names:
            segs.append(ast.get_source_segment(src, node))
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if getattr(tgt, "id", "") in assign_names:
                    segs.append(ast.get_source_segment(src, node))
                    break
    return "\n\n".join(segs)


def _load_llm_client_helpers():
    """Load NVIDIA-relevant helpers from llm_client.py without importing FastAPI."""
    # Extract dispatch, credit-exhaustion, and nokey helpers plus constants.
    code = _extract_from_file(
        "llm_client.py",
        func_names={
            "_call_provider",
            "_is_credit_exhaustion",
            "_provider_is_nokey",
            "_is_copilot",
            "_is_ollama",
            "_is_lm_pool",
            "_is_lmstudio",
        },
        assign_names={
            "NVIDIA_BASE_URL",
            "OPENROUTER_BASE_URL",
            "OPENROUTER_HEADERS",
            "_CREDIT_MSG_KEYWORDS",
        },
    )
    calls = []

    def _fake_request_openai(model, api_key, base_url, messages, tools, effective_stream,
                             task_id, config, provider_name="openai", extra_headers=None,
                             usage_out=None, json_schema=None):
        calls.append({
            "model": model,
            "api_key": api_key,
            "base_url": base_url,
            "messages": messages,
            "tools": tools,
            "effective_stream": effective_stream,
            "task_id": task_id,
            "config": config,
            "provider_name": provider_name,
            "extra_headers": extra_headers,
            "usage_out": usage_out,
            "json_schema": json_schema,
        })
        if isinstance(usage_out, dict):
            usage_out.update({"input_tokens": 10, "output_tokens": 5, "source": "api"})
        return "ok"

    ns = {
        "json": json,
        "_request_openai": _fake_request_openai,
        "_request_copilot": lambda *a, **k: "copilot",
        "_request_anthropic": lambda *a, **k: "anthropic",
        "_request_google": lambda *a, **k: "google",
        "_request_ollama": lambda *a, **k: "ollama",
        "_request_lm_pool": lambda *a, **k: "lm_pool",
        "_request_claude_cli": lambda *a, **k: "claude_cli",
        "_normalize_lmstudio_url": lambda u: u or "http://localhost:1234/v1",
    }
    exec(code, ns)
    return ns, calls


def _load_workers_helpers(fake_requests):
    """Load _probe_endpoint_online and _fetch_models_for_provider from workers.py."""
    # Stub logger and imported URL constants so workers.py functions run standalone.
    code = _extract_from_file(
        "workers.py",
        func_names={
            "_status_probe",
            "_probe_endpoint_online",
            "_fetch_models_for_provider",
            "_model_fetch_reason",
        },
    )

    class _NoLog:
        def __getattr__(self, _):
            return lambda *a, **k: None

    ns = {
        "requests": fake_requests,
        "logger": _NoLog(),
        "NVIDIA_BASE_URL": "https://integrate.api.nvidia.com/v1",
        "OPENROUTER_BASE_URL": "https://openrouter.ai/api/v1",
        "OPENAI_BASE_URL": "https://api.openai.com/v1",
        "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
        "ANTHROPIC_API_VERSION": "2023-06-01",
        "GOOGLE_BASE_URL": "https://generativelanguage.googleapis.com",
        "LM_POOL_TASKS": [],
        "_is_lm_pool": lambda p: p == "lm_pool",
        "_is_lmstudio": lambda p: p.startswith("lmstudio"),
        "_is_ollama": lambda p: p.startswith("ollama"),
        "_ollama_base_url": lambda p, u: u or "http://localhost:11434",
        "_ollama_model_present": lambda r, m: True,
        "_normalize_lmstudio_url": lambda u: u or "http://localhost:1234/v1",
        "_get_hub_agent_client": lambda: None,
    }
    exec(code, ns)
    return ns


def test_call_provider_nvidia_uses_isolated_breaker_and_forwards_args():
    """_call_provider('nvidia', ...) uses NVIDIA_BASE_URL and isolated breaker key."""
    # 1. Verify default NVIDIA_BASE_URL, provider_name='nvidia', and forwarded params.
    ns, calls = _load_llm_client_helpers()
    usage = {}
    tools = [{"type": "function", "function": {"name": "ping"}}]
    schema = {"type": "object"}
    res = ns["_call_provider"](
        "nvidia", "nvidia/nemotron-3-ultra-550b-a55b", "nvapi-secret", None,
        [{"role": "user", "content": "hi"}], tools, False, "t1", {},
        json_schema=schema, usage_out=usage,
    )
    assert res == "ok"
    assert len(calls) == 1
    assert calls[0]["base_url"] == "https://integrate.api.nvidia.com/v1"
    assert calls[0]["provider_name"] == "nvidia"
    assert calls[0]["tools"] == tools
    assert calls[0]["json_schema"] == schema
    assert usage["output_tokens"] == 5

    # 2. Verify custom base_url override is honored while keeping provider_name='nvidia'.
    ns["_call_provider"](
        "nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b", "nvapi-secret",
        "https://nim.internal/v1", [{"role": "user", "content": "hi"}], None, False, "t2", {},
    )
    assert calls[1]["base_url"] == "https://nim.internal/v1"
    assert calls[1]["provider_name"] == "nvidia"


def test_credit_exhaustion_and_nokey_parity():
    """NVIDIA credit-exhaustion signals and nokey parity match expectations."""
    # 1. Verify HTTP 402 and quota error codes return True, while plain 429 returns False.
    ns, _ = _load_llm_client_helpers()
    is_credit = ns["_is_credit_exhaustion"]
    assert is_credit(402, "", "nvidia") is True
    assert is_credit(400, json.dumps({"error": {"code": "insufficient_quota"}}), "nvidia") is True
    assert is_credit(403, json.dumps({"error": {"code": "billing_hard_limit_reached"}}), "nvidia") is True
    assert is_credit(429, json.dumps({"error": {"message": "rate limit exceeded"}}), "nvidia") is False

    # 2. Verify llm_client and model_registry agree that nvidia requires an API key.
    assert ns["_provider_is_nokey"]("nvidia") is False
    assert model_registry.is_nokey_provider("nvidia") is False


def test_workers_probe_online_and_fetch_models_nvidia():
    """workers.py probes NVIDIA /models and lists vendor-prefixed model IDs."""
    # 1. Build a fake requests module handling auth checks, 429s, and model listings.
    seen = []

    class FakeResp:
        def __init__(self, status_code, data=None):
            self.status_code = status_code
            self._data = data or {}

        def json(self):
            return self._data

        def raise_for_status(self):
            if self.status_code >= 400:
                import requests as real_requests
                err = real_requests.HTTPError(f"HTTP {self.status_code}")
                err.response = self
                raise err

    class FakeRequests:
        @staticmethod
        def get(url, headers=None, timeout=10):
            seen.append((url, headers))
            auth = (headers or {}).get("Authorization", "")
            if auth == "Bearer bad":
                return FakeResp(401)
            if auth == "Bearer throttled":
                return FakeResp(429)
            return FakeResp(200, {
                "data": [
                    {"id": "nvidia/nemotron-3-ultra-550b-a55b", "owned_by": "nvidia"},
                    {"id": "mistralai/mistral-large-4-1t-a52b", "owned_by": "mistralai"},
                ]
            })

    ns = _load_workers_helpers(FakeRequests)
    probe = ns["_probe_endpoint_online"]
    fetch = ns["_fetch_models_for_provider"]

    # 2. Verify online checks cover missing key/model, 401, 429, and 200.
    assert probe("nvidia", "", "nvidia/nemotron-3-ultra-550b-a55b", None) is False
    assert probe("nvidia", "nvapi-ok", "", None) is False
    assert probe("nvidia", "bad", "nvidia/nemotron-3-ultra-550b-a55b", None) is False
    assert probe("nvidia", "throttled", "nvidia/nemotron-3-ultra-550b-a55b", None) is None
    assert probe("nvidia", "nvapi-ok", "nvidia/nemotron-3-ultra-550b-a55b", None) is True
    assert seen[-1][0] == "https://integrate.api.nvidia.com/v1/models"
    assert seen[-1][1]["Authorization"] == "Bearer nvapi-ok"

    # 3. Verify model listing preserves vendor-prefixed ids and reports HTTP errors cleanly.
    out = fetch("nvidia", "nvapi-ok", None)
    assert out["error"] == ""
    assert [m["name"] for m in out["models"]] == [
        "nvidia/nemotron-3-ultra-550b-a55b",
        "mistralai/mistral-large-4-1t-a52b",
    ]
    err_out = fetch("nvidia", "bad", "https://nim.example/v1")
    assert err_out["models"] == []
    assert "https://nim.example/v1/models" in err_out["error"]


def test_model_registry_and_migration_nvidia():
    """model_registry resolves NVIDIA NIM models and upgrade_nvidia_model_rules migrates safely."""
    # 1. Verify default rule resolution across Nemotron tiers and generic fallback.
    ultra = model_registry.resolve("nvidia", "nvidia/nemotron-3-ultra-550b-a55b", {})
    assert ultra["cost_tier"] == "cheap"
    assert ultra["max_complexity"] == "large"
    assert ultra["context_window"] == 131072
    assert ultra["capability_rank"] == 88

    lightning = model_registry.resolve("nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b", {})
    assert lightning["cost_tier"] == "cheap"
    assert lightning["max_complexity"] == "large"
    assert lightning["capability_rank"] == 82

    super_vl = model_registry.resolve("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b", {})
    assert super_vl["cost_tier"] == "cheap"
    assert super_vl["capability_rank"] == 80

    nano = model_registry.resolve("nvidia", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", {})
    assert nano["cost_tier"] == "cheap"
    assert nano["max_complexity"] == "medium"
    assert nano["capability_rank"] == 65

    other = model_registry.resolve("nvidia", "mistralai/mistral-large-4-1t-a52b", {})
    assert other["_matched_rule_id"] == "nvidia-default"
    assert other["cost_tier"] == "cheap"

    # 2. Verify upgrade_nvidia_model_rules is append-only, idempotent, and preserves operator rules.
    op_rule = {
        "id": "custom-nv-ultra", "provider": "nvidia", "match": "*nemotron*ultra*",
        "cost_tier": "free", "max_complexity": "large", "context_window": 65536,
    }
    upgraded, added = model_registry.upgrade_nvidia_model_rules([op_rule])
    assert "nvidia-nemotron-ultra" not in added
    assert "nvidia-default" in added
    assert upgraded[0]["cost_tier"] == "free"
    _, added_again = model_registry.upgrade_nvidia_model_rules(upgraded)
    assert added_again == []

    # 3. Verify llm_migrate.upgrade_registry appends missing NVIDIA rules.
    cfg = {"model_registry": []}
    cfg, changed = llm_migrate.upgrade_registry(cfg)
    assert changed is True
    assert any(r.get("id") == "nvidia-nemotron-ultra" for r in cfg["model_registry"])
    assert any(r.get("id") == "nvidia-default" for r in cfg["model_registry"])


def test_settings_template_registers_nvidia():
    """templates/index.html includes nvidia in all provider lists, dropdowns, and RPM map."""
    # Read the settings template and verify every required provider hook is present.
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    html = Path(os.path.join(root, "templates", "index.html")).read_text(encoding="utf-8")
    assert '<option value="nvidia">NVIDIA NIM</option>' in html
    assert "'nvidia'" in html
    assert "pname == 'nvidia'" in html
    assert "entry.provider == 'nvidia'" in html
    assert '<option value="nvidia"></option>' in html
    assert "nvidia: 40" in html
