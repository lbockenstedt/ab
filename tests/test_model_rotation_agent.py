"""model_rotation_agent — discovery, deterministic benchmarking, role-scoped
registration, and the rolling-health cooldown/re-probe cycle.

Every network touch is injected (fetch_fn / call_fn / clock), so these tests
never hit a provider. The benchmark validators are the heart of the module:
a "pass" must be a deterministic fact (code that parses+executes+returns the
right value, a marker word, JSON verdict), never an LLM opinion.
"""
import pytest

import model_rotation_agent as mra


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------
def fake_fetch(pages):
    """fetch_fn serving canned catalog JSON per URL; unknown URLs raise."""
    def fetch(url, headers=None):
        if url not in pages:
            raise RuntimeError(f"no canned page for {url}")
        return pages[url]
    return fetch


NIM_PAGE = {"data": [{"id": "nvidia/nemotron-3.5-bolt-e4b"},
                     {"id": "nvidia/nemotron-3-ultra-550b-a55b"},
                     {"id": "poolside/laguna-xs-2.1"}]}
OR_PAGE = {"data": [{"id": "nvidia/nemotron-3.5-super-vl:free"},
                    {"id": "nvidia/nemotron-3-ultra-550b-a55b:free"},
                    {"id": "anthropic/claude-sonnet-5.6"}]}


def perfect_call(provider, model, system, prompt):
    """call_fn that passes every role: correct code, marker word, verdict."""
    if "add" in prompt:
        return "```python\ndef add(a, b):\n    return a + b\n```"
    if "failing component" in prompt:
        return "DATABASE"
    return '{"verdict": "approve"}'


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------
def test_parse_provider_models_filters_openrouter_to_free():
    nvidia = mra.parse_provider_models(NIM_PAGE, "nvidia")
    assert nvidia == ["nvidia/nemotron-3.5-bolt-e4b",
                      "nvidia/nemotron-3-ultra-550b-a55b",
                      "poolside/laguna-xs-2.1"]
    or_models = mra.parse_provider_models(OR_PAGE, "openrouter")
    # The paid claude seat is NOT this agent's business.
    assert or_models == ["nvidia/nemotron-3.5-super-vl:free",
                         "nvidia/nemotron-3-ultra-550b-a55b:free"]


def test_parse_provider_models_garbage_is_empty():
    assert mra.parse_provider_models(None, "nvidia") == []
    assert mra.parse_provider_models({"data": "nope"}, "nvidia") == []
    assert mra.parse_provider_models({"data": [None, {}, {"id": ""}]}, "nvidia") == []


def test_known_model_pairs_covers_entries_and_auto_registry():
    config = {"llm_entries": [{"provider": "nvidia", "model": "a/b"},
                              {"provider": "", "model": "skip-me"}],
              "model_registry_auto": [{"provider": "openrouter", "model": "c/d:free"}]}
    assert mra.known_model_pairs(config) == {("nvidia", "a/b"), ("openrouter", "c/d:free")}


def test_discover_new_models_excludes_known_and_survives_dead_provider():
    config = {"llm_entries": [{"provider": "nvidia", "model": "poolside/laguna-xs-2.1"}]}
    pages = {mra.NIM_MODELS_URL: NIM_PAGE}  # openrouter URL missing -> raises
    new = mra.discover_new_models(config, fetch_fn=fake_fetch(pages))
    # The dead provider is skipped; the known NIM entry is excluded.
    # Sorted: "nemotron-3-ultra" precedes "nemotron-3.5" ('-' < '.'), both
    # precede "poolside".
    assert new == [("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"),
                   ("nvidia", "nvidia/nemotron-3.5-bolt-e4b")]


def test_discover_attaches_bearer_key_when_configured():
    seen = {}

    def fetch(url, headers=None):
        seen[url] = headers
        return {"data": []}

    config = {"llm_credentials": {"nvidia": {"api_key": "nvapi-test"},
                                  "openrouter": {"api_key": "sk-or-test"}}}
    mra.discover_new_models(config, fetch_fn=fetch)
    assert seen[mra.NIM_MODELS_URL] == {"Authorization": "Bearer nvapi-test"}
    assert seen[mra.OPENROUTER_MODELS_URL] == {"Authorization": "Bearer sk-or-test"}


# ---------------------------------------------------------------------------
# Deterministic benchmark validators
# ---------------------------------------------------------------------------
def test_coder_validator_passes_only_real_working_code():
    ok = "```python\ndef add(a, b):\n    return a + b\n```"
    assert mra._validate_coder(ok) is True
    # Wrong arithmetic fails the behavior gate even though it parses.
    assert mra._validate_coder("```python\ndef add(a, b):\n    return a - b\n```") is False
    # Unparseable code fails the syntax gate.
    assert mra._validate_coder("```python\ndef add(:\n```") is False
    # No fence at all fails.
    assert mra._validate_coder("add(2,3) is 5, trust me") is False
    assert mra._validate_coder("") is False


def test_scout_validator_wants_the_marker_word():
    assert mra._validate_scout("DATABASE") is True
    assert mra._validate_scout("The failing component is the database.") is True
    assert mra._validate_scout("NETWORK") is False


def test_reviewer_validator_wants_approve_json():
    assert mra._validate_reviewer('{"verdict": "approve"}') is True
    assert mra._validate_reviewer('```json\n{"verdict":"APPROVE"}\n```') is True
    assert mra._validate_reviewer('{"verdict": "reject", "reason": "x"}') is False
    assert mra._validate_reviewer("LGTM") is False


def test_benchmark_model_maps_exceptions_to_outcomes():
    def call(provider, model, system, prompt):
        if "add" in prompt:
            raise mra.BenchmarkTimeout("too slow")
        if "failing component" in prompt:
            raise mra.RateLimited("429")
        raise RuntimeError("boom")

    results = mra.benchmark_model("nvidia", "x/y", call)
    assert results == {"coder": "timeout", "scout": "429", "reviewer": "error"}


def test_benchmark_model_records_validator_failure_as_error():
    def call(provider, model, system, prompt):
        return "I cannot help with that."

    results = mra.benchmark_model("nvidia", "x/y", call)
    assert set(results.values()) == {"error"}


# ---------------------------------------------------------------------------
# Role-scoped registration
# ---------------------------------------------------------------------------
def test_register_passed_roles_only_registers_passing_roles():
    config = {}
    results = {"coder": "pass", "scout": "pass", "reviewer": "429"}
    assert mra.register_passed_roles(config, "nvidia", "x/y", results, now=1000.0) is True
    entry = config["model_registry_auto"][0]
    assert entry["provider"] == "nvidia"
    assert entry["model"] == "x/y"
    # ONLY the passed roles — the 429'd reviewer is not registered.
    assert entry["roles"] == ["coder", "scout"]
    assert entry["bench_results"]["reviewer"] == "429"


def test_register_passed_roles_all_fail_registers_nothing():
    config = {}
    results = {"coder": "timeout", "scout": "error", "reviewer": "429"}
    assert mra.register_passed_roles(config, "nvidia", "x/y", results) is False
    assert "model_registry_auto" not in config


def test_register_passed_roles_never_touches_curated_registry():
    config = {"model_registry": [{"id": "curated", "provider": "nvidia", "match": "*"}]}
    mra.register_passed_roles(config, "nvidia", "x/y",
                              {"coder": "pass", "scout": "pass", "reviewer": "pass"})
    # The operator-curated list is untouched; auto entries live in their own key.
    assert config["model_registry"] == [{"id": "curated", "provider": "nvidia", "match": "*"}]
    assert len(config["model_registry_auto"]) == 1


def test_register_passed_roles_rerun_replaces_role_set():
    config = {}
    mra.register_passed_roles(config, "nvidia", "x/y",
                              {"coder": "pass", "scout": "pass", "reviewer": "pass"})
    # A re-benchmark where only the coder passes narrows the entry.
    changed = mra.register_passed_roles(config, "nvidia", "x/y",
                                        {"coder": "pass", "scout": "error", "reviewer": "error"})
    assert changed is True
    entry = config["model_registry_auto"][0]
    assert len(config["model_registry_auto"]) == 1  # no duplicate
    assert entry["roles"] == ["coder"]


# ---------------------------------------------------------------------------
# Rolling health: rates, degradation, cooldown, hourly re-probe
# ---------------------------------------------------------------------------
CFG = {"model_rotation_min_samples": 4, "model_rotation_window_minutes": 60,
       "model_rotation_fail_rate": 0.5, "model_rotation_429_rate": 0.5,
       "model_rotation_cooldown_hours": 1, "model_rotation_reprobe_hours": 1}


def test_rates_below_min_samples_are_not_judged():
    t = mra.HealthTracker()
    key = ("nvidia", "x/y")
    t.record(key, "timeout", now=100.0)
    t.record(key, "timeout", now=101.0)
    total, fail_rate, r429 = t.rates(key, CFG, now=102.0)
    assert total == 2
    # Too few samples: rates read 0.0 so a twice-seen endpoint is not "degraded".
    assert (fail_rate, r429) == (0.0, 0.0)
    assert t.degraded(key, CFG, now=102.0) is False


def test_degradation_on_fail_and_429_rates():
    t = mra.HealthTracker()
    key = ("nvidia", "x/y")
    for i in range(4):
        t.record(key, "timeout" if i % 2 == 0 else "pass", now=100.0 + i)
    assert t.degraded(key, CFG, now=110.0) is True  # 50% fail rate
    t2 = mra.HealthTracker()
    for i in range(4):
        t2.record(key, "429", now=100.0 + i)
    assert t2.degraded(key, CFG, now=110.0) is True
    t3 = mra.HealthTracker()
    for i in range(4):
        t3.record(key, "pass", now=100.0 + i)
    assert t3.degraded(key, CFG, now=110.0) is False


def test_cooldown_windows_and_hourly_reprobe():
    # Cooldown 2h with a 1h re-probe interval: slots arrive while resting.
    cfg2 = dict(CFG, model_rotation_cooldown_hours=2)
    t = mra.HealthTracker()
    key = ("nvidia", "x/y")
    t.cool_down(key, cfg2, now=1000.0)
    assert t.cooling(key, now=1000.0 + 60) is True
    # Re-probe is NOT due immediately: the first hourly slot is an hour out.
    assert t.reprobe_due(key, cfg2, now=1000.0 + 60) is False
    # One hour after the cooldown started, the re-probe slot arrives.
    assert t.reprobe_due(key, cfg2, now=1000.0 + 3600) is True
    # The cooldown itself ends two hours after it started.
    assert t.cooling(key, now=1000.0 + 3601) is True
    assert t.cooling(key, now=1000.0 + 7201) is False
    # A non-cooling pair is not "re-probe due" on this schedule.
    t.clear_cooldown(key)
    assert t.reprobe_due(key, cfg2, now=1000.0 + 7200) is False


# ---------------------------------------------------------------------------
# Full cycle
# ---------------------------------------------------------------------------
def test_run_cycle_discovers_benchmarks_and_registers_passing_roles():
    config = {"model_rotation_max_new_per_cycle": 3}
    config.update(CFG)
    pages = {mra.NIM_MODELS_URL: NIM_PAGE, mra.OPENROUTER_MODELS_URL: OR_PAGE}
    tracker = mra.HealthTracker()

    # A call_fn that passes coder+scout but 429s the reviewer role.
    def call(provider, model, system, prompt):
        if "add" in prompt:
            return "```python\ndef add(a, b):\n    return a + b\n```"
        if "failing component" in prompt:
            return "DATABASE"
        raise mra.RateLimited("429")

    summary = mra.run_cycle(config, fetch_fn=fake_fetch(pages), call_fn=call,
                            now=1000.0, tracker=tracker)
    # 3 NIM + 2 free OpenRouter models discovered.
    assert summary["discovered"] == 5
    assert summary["benchmarked"] == 3  # bounded by max_new_per_cycle
    registered = {(r["provider"], r["model"]): r["roles"] for r in summary["registered"]}
    # Every registered model passed coder+scout only — the reviewer 429'd.
    assert registered
    for roles in registered.values():
        assert roles == ["coder", "scout"]
    # The registry only holds auto entries with role lists.
    for entry in config["model_registry_auto"]:
        assert entry["roles"] == ["coder", "scout"]


def test_run_cycle_cools_down_and_reprobes_degraded_model():
    # Cooldown 2h with a 1h re-probe interval: the pair rests between slots
    # but gets an hourly re-probe while it cools.
    config = {"model_rotation_max_new_per_cycle": 1,
              "model_rotation_cooldown_hours": 2}
    config.update(CFG)
    tracker = mra.HealthTracker()
    # Pre-seed one auto-registered pair with a degraded history.
    config["model_registry_auto"] = [{"provider": "nvidia", "model": "x/y",
                                      "roles": ["coder"]}]
    key = ("nvidia", "x/y")
    for i in range(4):
        tracker.record(key, "timeout", now=1000.0 + i)

    calls = []

    def call(provider, model, system, prompt):
        calls.append((provider, model))
        if "add" in prompt:
            return "```python\ndef add(a, b):\n    return a + b\n```"
        if "failing component" in prompt:
            return "DATABASE"
        raise mra.RateLimited("429")

    pages = {}  # nothing new to discover
    # First cycle: no cooldown yet, so the degraded pair is re-probed.
    summary = mra.run_cycle(config, fetch_fn=fake_fetch(pages), call_fn=call,
                            now=1000.0, tracker=tracker)
    assert summary["reprobed"] == [{"provider": "nvidia", "model": "x/y"}]
    # The re-probe 429s the reviewer again -> still degraded -> cooled again.
    assert {"provider": "nvidia", "model": "x/y"} in summary["cooled"]
    assert tracker.cooling(key, now=1000.0) is True

    # Within the fresh cooldown but before the re-probe slot: the pair rests.
    calls.clear()
    summary2 = mra.run_cycle(config, fetch_fn=fake_fetch(pages), call_fn=call,
                             now=1000.0 + 60, tracker=tracker)
    assert summary2["reprobed"] == []
    # An hour after the NEW cooldown start, the re-probe slot arrives again.
    summary3 = mra.run_cycle(config, fetch_fn=fake_fetch(pages), call_fn=call,
                             now=1000.0 + 3600 + 60, tracker=tracker)
    assert {"provider": "nvidia", "model": "x/y"} in summary3["reprobed"]


def test_run_cycle_restores_model_when_reprobe_comes_back_healthy():
    config = {"model_rotation_max_new_per_cycle": 0}
    config.update(CFG)
    tracker = mra.HealthTracker()
    config["model_registry_auto"] = [{"provider": "nvidia", "model": "x/y",
                                      "roles": ["coder"]}]
    key = ("nvidia", "x/y")
    # Degraded history that has since AGED OUT of the rolling window, and a
    # cooldown that already elapsed: the pair is re-probed and comes back
    # healthy.
    for i in range(4):
        tracker.record(key, "timeout", now=1000.0 - 4000 + i)
    tracker.cool_down(key, CFG, now=1000.0 - 7200)

    summary = mra.run_cycle(config, fetch_fn=fake_fetch({}), call_fn=perfect_call,
                            now=1000.0, tracker=tracker)
    assert {"provider": "nvidia", "model": "x/y"} in summary["reprobed"]
    # A healthy re-probe clears the cooldown: the model is restored.
    assert tracker.cooling(key, now=1000.0) is False


def test_run_cycle_survives_broken_hooks():
    config = {"model_rotation_max_new_per_cycle": 1}

    def bad_fetch(url, headers=None):
        raise RuntimeError("catalog down")

    def bad_call(provider, model, system, prompt):
        raise RuntimeError("endpoint down")

    # Neither hook exploding may propagate: the cycle degrades to a summary.
    summary = mra.run_cycle(config, fetch_fn=bad_fetch, call_fn=bad_call, now=1.0,
                            tracker=mra.HealthTracker())
    assert summary["discovered"] == 0
    assert summary["benchmarked"] == 0