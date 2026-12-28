"""The local build agent rides the unified free pool and spills over on a miss.

_run_build_agent's local_agent branch used to re-pin itself to the LM pool with
lm_pool_only=True; that flag is gone (issue #1193). A pool miss now returns
None from lm_complete and the build falls through to the normal picker chain
(free NVIDIA NIM / OpenRouter :free) instead of holding on lm_pool.

feature_build imports main/fix_engine/llm_client/github_ops, whose import
boots the live app as a side effect in this checkout — conftest.py sets
AB_DISABLE_WORKERS=1 for the whole suite, so a direct import is safe here
(the same pattern test_feature_publication_recovery.py uses).
"""
import feature_build


def _run_local_build(monkeypatch, config):
    """Run _run_build_agent in local_agent mode; return what lm_complete saw."""
    captured = {}

    def fake_lm_complete(lm_task, prompt, system_prompt, cfg, **kwargs):
        """Record the routing config and return a minimal valid summary."""
        captured["lm_task"] = lm_task
        captured["config"] = cfg
        captured["kwargs"] = kwargs
        return "{}"

    monkeypatch.setattr(feature_build.llm_client, "lm_complete", fake_lm_complete)
    raw = feature_build._run_build_agent(
        "build prompt", config, "/tmp/does-not-matter", None, 120,
        mode="local_agent")
    assert raw == "{}"
    return captured


def test_local_build_passes_config_through_untouched(monkeypatch):
    """No legacy pool-only pin is injected: the caller's config rides along as-is."""
    captured = _run_local_build(
        monkeypatch, {"lm_llm_tasks": {"fix": "coding"}})
    assert "lm_pool_only" not in captured["config"]
    assert captured["config"]["lm_llm_tasks"] == {"fix": "coding"}


def test_local_build_spills_over_to_the_picker_on_a_pool_miss(monkeypatch):
    """A pool miss returns None and the build falls through to the normal chain."""
    monkeypatch.setattr(feature_build.llm_client, "lm_complete", lambda *a, **k: None)
    seen = {}

    def fake_call_llm(prompt, **kwargs):
        """Record the picker request the spill-over made."""
        seen["prompt"] = prompt
        seen["requirements"] = kwargs.get("requirements")
        return "{}"

    monkeypatch.setattr(feature_build, "call_llm", fake_call_llm)
    raw = feature_build._run_build_agent(
        "build prompt", {"lm_llm_tasks": {"fix": "coding"}}, "/tmp/does-not-matter",
        None, 120, mode="local_agent")
    assert raw == "{}"
    assert seen["prompt"] == "build prompt"
    assert seen["requirements"] is not None


def test_local_build_threads_role_and_build_timeout(monkeypatch):
    """The pinned role and the copied build timeout still ride along."""
    captured = _run_local_build(
        monkeypatch, {"lm_llm_tasks": {"fix": "review_deep"}, "LLM_TIMEOUT": 1})
    cfg = captured["config"]
    assert captured["lm_task"] == "fix"
    assert cfg["LLM_TIMEOUT"] == 120, "the build timeout must not leak the caller's"
    assert cfg["lm_llm_tasks"] == {"fix": "review_deep"}
    assert captured["kwargs"]["defer_local"] is True
    assert captured["kwargs"]["profile"] == "build"