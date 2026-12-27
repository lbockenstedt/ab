"""The local build agent must respect config["lm_pool_only"] instead of
re-pinning itself to the LM pool.

_run_build_agent's local_agent branch used to hard-code lm_pool_only=True in
the config it handed lm_complete, so an operator setting lm_pool_only=False
(spillover to NVIDIA NIM / OpenRouter :free when the pool is busy or out of
capacity) was silently overridden and the build kept holding on lm_pool.
Same class of override as the reviewer tool turn in fix_engine._run_reviewer_turn
(guarded in test_reviewer_full_file_context.py).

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


def test_local_build_respects_lm_pool_only_false(monkeypatch):
    """lm_pool_only=False must reach lm_complete untouched — no forced True."""
    captured = _run_local_build(
        monkeypatch, {"lm_llm_tasks": {"fix": "coding"}, "lm_pool_only": False})
    assert captured["config"]["lm_pool_only"] is False


def test_local_build_defaults_to_free_pool(monkeypatch):
    """Without an explicit pin the build defaults to the free pool (LM + free NIM/OpenRouter)."""
    captured = _run_local_build(monkeypatch, {"lm_llm_tasks": {"fix": "coding"}})
    assert captured["config"]["lm_pool_only"] is False


def test_local_build_keeps_pool_only_when_set_true(monkeypatch):
    """An explicit True pin is honored unchanged."""
    captured = _run_local_build(
        monkeypatch, {"lm_llm_tasks": {"fix": "coding"}, "lm_pool_only": True})
    assert captured["config"]["lm_pool_only"] is True


def test_local_build_threads_role_and_build_timeout(monkeypatch):
    """The pinned role and the copied build timeout still ride along."""
    captured = _run_local_build(
        monkeypatch, {"lm_llm_tasks": {"fix": "review_deep"}, "lm_pool_only": False,
                      "LLM_TIMEOUT": 1})
    cfg = captured["config"]
    assert captured["lm_task"] == "fix"
    assert cfg["LLM_TIMEOUT"] == 120, "the build timeout must not leak the caller's"
    assert cfg["lm_llm_tasks"] == {"fix": "review_deep"}
    assert captured["kwargs"]["defer_local"] is True
    assert captured["kwargs"]["profile"] == "build"