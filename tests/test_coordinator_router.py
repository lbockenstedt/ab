"""Unit tests for the host-agnostic coordinator model router."""

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parents[1]
_ROUTER_PATH = _REPO_ROOT / "setup" / "coordinator_env" / "router.py"


def _load_router():
    """Load setup/coordinator_env/router.py dynamically for isolated testing."""
    # Load by file path because setup/coordinator_env is not a Python package.
    spec = importlib.util.spec_from_file_location("coordinator_router", _ROUTER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _probe(models=None, online=None, offline=None):
    """Build a synthetic probe_ollama_hosts() result dict for unit tests."""
    # Convert a set/list of model names into a discovered map on the first online host.
    online_list = ["http://localhost:11434"] if online is None else list(online)
    offline_list = [] if offline is None else list(offline)
    discovered = {}
    if models and online_list:
        for m in models:
            discovered[m] = online_list[0]
    return {"discovered": discovered, "online_hosts": online_list, "offline_hosts": offline_list}


class TestCoordinatorRouter(unittest.TestCase):
    """Verify multi-host Ollama discovery, state visibility, cost ranking, and thinking-off dispatch."""

    def setUp(self):
        """Point router state at a temporary directory so ~/.gemini/config is never touched."""
        # Redirect DB, config, and active-job paths into an isolated tempdir.
        self.router = _load_router()
        self.td = tempfile.TemporaryDirectory()
        self.patchers = [
            mock.patch.object(self.router, "DB_PATH", os.path.join(self.td.name, "rel.db")),
            mock.patch.object(self.router, "CONFIG_DIR", self.td.name),
            mock.patch.object(self.router, "PROVIDERS_PATH", os.path.join(self.td.name, "providers.json")),
            mock.patch.object(self.router, "ACTIVE_JOB_PATH", os.path.join(self.td.name, "active.json")),
            mock.patch.object(self.router, "COORDINATOR_STATE_PATH", os.path.join(self.td.name, "state.json")),
        ]
        for p in self.patchers:
            p.start()
        self.router.seed_baseline_data()

    def tearDown(self):
        """Restore patched globals and remove the temporary directory."""
        # Stop patches in reverse order before deleting the tempdir.
        for p in reversed(self.patchers):
            p.stop()
        self.td.cleanup()

    def test_select_filters_to_installed_ollama_models(self):
        """select_best_worker chooses only among models installed on reachable hosts."""
        # Simulate a reachable host with three local models across tiers 1, 2, and 3.
        probe = _probe(["gemma4-12b-64k:latest", "qwen3.6-35b-coding-64k:latest", "flint:40b"])
        with mock.patch.object(self.router, "probe_ollama_hosts", return_value=probe):
            scout = self.router.select_best_worker("scout")
            coder = self.router.select_best_worker("code_generation")
            escalated = self.router.select_best_worker(
                "code_generation", escalate_from="qwen3.6-35b-coding-64k:latest"
            )
            self.assertEqual(scout["model_name"], "gemma4-12b-64k:latest")
            self.assertEqual(coder["model_name"], "qwen3.6-35b-coding-64k:latest")
            self.assertEqual(escalated["model_name"], "flint:40b")

    def test_select_fails_open_when_ollama_unreachable(self):
        """select_best_worker still returns a valid worker when all Ollama hosts are unreachable."""
        # Empty online_hosts indicates no Ollama host answered.
        probe = _probe([], online=[], offline=["http://localhost:11434"])
        with mock.patch.object(self.router, "probe_ollama_hosts", return_value=probe):
            worker = self.router.select_best_worker("code_generation")
            self.assertIsInstance(worker, dict)
            self.assertEqual(worker["provider"], "ollama")
            self.assertTrue(worker["model_name"])

    def test_select_and_dispatch_when_ollama_has_zero_models(self):
        """Reachable Ollama with zero models returns UNAVAILABLE rather than a hardcoded tag."""
        # Clear non-Ollama rows so only the empty Ollama host fallback is exercised.
        conn = self.router.get_db()
        with conn:
            conn.execute("DELETE FROM model_stats WHERE provider != 'ollama'")
        conn.close()
        with mock.patch.object(self.router, "probe_ollama_hosts", return_value=_probe([])):
            worker = self.router.select_best_worker("code_generation")
            self.assertIsNone(worker["model_name"])
            self.assertEqual(worker.get("status"), "UNAVAILABLE")
            res = self.router.dispatch_task("hi", task_type="code_generation")
            self.assertEqual(res["status"], "FAILED")
            self.assertIn("No Ollama models installed", res["error"])

    def test_ollama_dispatch_disables_thinking(self):
        """dispatch_task sends think=False to Ollama so local coding does not stall."""
        # Capture the outgoing JSON body and return a mocked Ollama chat response.
        captured = {}

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps({"message": {"content": "OK"}}).encode("utf-8")

        def _fake_urlopen(req, timeout=None):
            captured.update(json.loads(req.data.decode("utf-8")))
            return _FakeResp()

        with mock.patch.object(self.router, "discover_ollama_models", return_value={"qwen3.6-35b-coding-64k:latest": "http://localhost:11434"}), \
                mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            res = self.router.dispatch_task(
                "hi", model_name="qwen3.6-35b-coding-64k:latest", provider="ollama"
            )
        self.assertEqual(res["status"], "SUCCESS")
        self.assertIs(captured.get("think"), False)

    def test_status_alias_accepted(self):
        """CLI accepts 'status' as an alias for 'stats'."""
        # Run main() with argv=['router.py', 'status'] and capture stdout.
        buf = io.StringIO()
        with mock.patch.object(self.router, "probe_ollama_hosts", return_value=_probe([])), \
                mock.patch.object(sys, "argv", ["router.py", "status"]), \
                mock.patch("sys.stdout", buf):
            self.router.main()
        self.assertIn("MODEL", buf.getvalue())

    def test_multi_host_ollama_discovery_and_dispatch_routing(self):
        """router reads ollama.hosts + openrouter settings from providers.json and routes to the owning host."""
        # Write a single machine-local providers.json with local + remote GPU hosts (RFC 5737 doc IP).
        providers_file = Path(self.td.name) / "providers.json"
        providers_file.write_text(json.dumps({
            "ollama": {
                "hosts": [
                    {"name": "local", "url": "http://localhost:11434", "priority": 1},
                    {"name": "remote-gpu", "url": "http://192.0.2.10:11434", "priority": 2},
                ]
            },
            "providers": {
                "openrouter": {
                    "api_key": "YOUR_OPENROUTER_API_KEY",
                    "base_url": "https://openrouter.ai/api/v1",
                }
            },
        }), encoding="utf-8")

        dispatched_urls = []

        class _FakeResp:
            def __init__(self, body):
                self._body = body

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps(self._body).encode("utf-8")

        def _fake_urlopen(req, timeout=None):
            url = req if isinstance(req, str) else req.full_url
            if url == "http://localhost:11434/api/tags":
                return _FakeResp({"models": [{"name": "gemma4-12b-64k:latest"}]})
            if url == "http://192.0.2.10:11434/api/tags":
                return _FakeResp({"models": [{"name": "gemma4-12b-64k:latest"}, {"name": "flint:40b"}]})
            dispatched_urls.append(url)
            return _FakeResp({"message": {"content": "OK"}})

        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}, clear=False):
            os.environ.pop("OLLAMA_HOSTS", None)
            # Placeholder YOUR_* in providers.json is ignored when env var is unset.
            self.assertEqual(self.router.get_openrouter_credentials()["api_key"], "")
            with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                discovered = self.router.discover_ollama_models()
                self.assertEqual(discovered["gemma4-12b-64k:latest"], "http://localhost:11434")
                self.assertEqual(discovered["flint:40b"], "http://192.0.2.10:11434")
                res = self.router.dispatch_task("hi", model_name="flint:40b", provider="ollama")
                self.assertEqual(res["status"], "SUCCESS")
                self.assertEqual(dispatched_urls, ["http://192.0.2.10:11434/api/chat"])

    def test_paid_models_are_selected_last_and_unconfigured_openrouter_skipped(self):
        """Configured free OpenRouter outranks paid cloud, while unconfigured OpenRouter is skipped."""
        # With an OpenRouter key set and zero Ollama models, free OpenRouter wins over paid cloud.
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key-value"}, clear=False), \
                mock.patch.object(self.router, "probe_ollama_hosts", return_value=_probe([])):
            worker = self.router.select_best_worker("code_generation")
            self.assertEqual(worker["provider"], "openrouter")
            self.assertIn(":free", worker["model_name"])
            # Explicit paid provider request still works when caller asks for it.
            paid = self.router.select_best_worker("code_generation", preferred_provider="anthropic")
            self.assertEqual(paid["provider"], "anthropic")

        # Without an OpenRouter key, OpenRouter models are skipped instead of failing later in dispatch.
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}, clear=False), \
                mock.patch.object(self.router, "probe_ollama_hosts", return_value=_probe([])):
            worker = self.router.select_best_worker("code_generation")
            self.assertNotEqual(worker["provider"], "openrouter")

    def test_print_stats_distinguishes_offline_partial_offline_and_not_installed(self):
        """print_stats renders OFFLINE, UNKNOWN_OFFLINE_HOST, and NOT_INSTALLED distinctly."""
        # All hosts offline -> OFFLINE.
        buf = io.StringIO()
        all_off = _probe([], online=[], offline=["http://localhost:11434"])
        with mock.patch.object(self.router, "probe_ollama_hosts", return_value=all_off), \
                mock.patch("sys.stdout", buf):
            self.router.print_stats(provider="ollama")
        self.assertIn("OFFLINE", buf.getvalue())
        self.assertNotIn("READY", buf.getvalue())

        # Mixed online + offline host -> absent models show UNKNOWN_OFFLINE_HOST, not NOT_INSTALLED.
        buf2 = io.StringIO()
        partial = _probe(["gemma4-12b-64k:latest"], online=["http://localhost:11434"], offline=["http://192.0.2.10:11434"])
        with mock.patch.object(self.router, "probe_ollama_hosts", return_value=partial), \
                mock.patch("sys.stdout", buf2):
            self.router.print_stats(provider="ollama")
        self.assertIn("UNKNOWN_OFFLINE_HOST", buf2.getvalue())
        self.assertNotIn("NOT_INSTALLED", buf2.getvalue())

    def test_select_does_not_bypass_exclude_or_tier_when_no_candidates_match(self):
        """Empty filtered candidate set returns UNAVAILABLE instead of returning an excluded model."""
        # Remove non-Ollama rows and exclude the only installed Ollama model.
        conn = self.router.get_db()
        with conn:
            conn.execute("DELETE FROM model_stats WHERE provider != 'ollama'")
        conn.close()
        with mock.patch.object(self.router, "probe_ollama_hosts", return_value=_probe(["gemma4-12b-64k:latest"])):
            res = self.router.select_best_worker("scout", exclude_model="gemma4-12b-64k:latest")
            self.assertIsNone(res["model_name"])
            self.assertEqual(res.get("status"), "UNAVAILABLE")
            res_tier = self.router.select_best_worker("code_generation", target_tier=3)
            self.assertIsNone(res_tier["model_name"])
            self.assertEqual(res_tier.get("status"), "UNAVAILABLE")

    def test_placeholder_env_key_rejected_and_cooling_unreachable_returns_unavailable(self):
        """YOUR_* placeholders in env vars are rejected, and all-cooling unreachable rows return UNAVAILABLE."""
        # Verify YOUR_* in OPENROUTER_API_KEY env var is ignored just like providers.json placeholders.
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "YOUR_OPENROUTER_API_KEY"}, clear=False):
            self.assertEqual(self.router.get_openrouter_credentials()["api_key"], "")

        # Put every model into active cooldown and simulate unreachable Ollama hosts.
        conn = self.router.get_db()
        with conn:
            conn.execute("UPDATE model_stats SET cooldown_until = '2099-01-01T00:00:00'")
        conn.close()
        all_off = _probe([], online=[], offline=["http://localhost:11434"])
        with mock.patch.object(self.router, "probe_ollama_hosts", return_value=all_off):
            res = self.router.select_best_worker("code_generation")
            self.assertIsNone(res["model_name"])
            self.assertEqual(res.get("status"), "UNAVAILABLE")

    def test_llm_timeout_defaults_to_30_minutes_and_honors_overrides(self):
        """LLM dispatch defaults to 1800s (30m) and lm_gateway honors valid env/file overrides."""
        # Default timeout is 1800s when neither env nor providers.json sets one.
        with mock.patch.dict(os.environ, {"LM_LLM_TIMEOUT_S": ""}, clear=False):
            self.assertEqual(self.router.get_lm_gateway_credentials()["timeout_s"], 1800)

        # providers.json timeout_s is used when env is unset or invalid (non-numeric/nan/bool).
        providers_file = self.router.PROVIDERS_PATH
        with open(providers_file, "w", encoding="utf-8") as fh:
            json.dump({
                "providers": {
                    "lm_gateway": {
                        "base_url": "https://hub.example.com/api/llm/openai/acme/v1",
                        "api_key": "test-lm-key",
                        "timeout_s": 2400,
                    }
                }
            }, fh)
        with mock.patch.dict(os.environ, {"LM_LLM_TIMEOUT_S": "nan"}, clear=False):
            self.assertEqual(self.router.get_lm_gateway_credentials()["timeout_s"], 2400)
        self.assertIsNone(self.router._parse_timeout_s(True))
        self.assertIsNone(self.router._parse_timeout_s("inf"))

        # Valid env override wins and clamps values below 30s up to 30s.
        with mock.patch.dict(os.environ, {"LM_LLM_TIMEOUT_S": "5"}, clear=False):
            self.assertEqual(self.router.get_lm_gateway_credentials()["timeout_s"], 30)

        # dispatch_task forwards the resolved timeout to urlopen for lm_gateway.
        seen_timeouts = []

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode("utf-8")

        def fake_urlopen(req, timeout=None, context=None):
            seen_timeouts.append(timeout)
            return _Resp()

        with mock.patch.dict(os.environ, {"LM_LLM_TIMEOUT_S": ""}, clear=False), \
                mock.patch.object(self.router.urllib.request, "urlopen", side_effect=fake_urlopen):
            res = self.router.dispatch_task("hi", model_name="task:summary", provider="lm_gateway")
            self.assertEqual(res["status"], "SUCCESS")
            self.assertEqual(seen_timeouts, [2400])


if __name__ == "__main__":
    unittest.main()
