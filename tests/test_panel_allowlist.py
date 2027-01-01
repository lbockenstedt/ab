"""Reviewer-panel model allowlist (frontier-only policy).

fix_engine.py / pr_review.py cannot be imported directly (circular main.py chain /
heavy imports), so the pieces under test are extracted via ast and exec'd with
stubbed dependencies -- the convention used by test_fix_engine_reviewer_panel.py.

Covers: _model_allowed, _panel_allowlist, _select_review_panel (allowlist mode and
the legacy escape hatch), review_fix's no-frontier-reviewer refusal, reviewer
naming, and pr_review's single-reviewer-panel notice.
"""
import ast
import fnmatch
import json
import os
import re

import pytest
from pathlib import Path

from _paths import FIX_ENGINE, repo_path

_PANEL_NAMES = {
    "_select_review_panel", "review_fix", "diff_details", "reviewer_prompt",
    "panel_verdict", "_panel_allowlist", "_model_allowed",
    "_reviewer_name", "_reviewer_vote", "_extract_reviewer_verdict",
    "_has_verdict_key", "_canon_verdict_keys", "_balanced_brace_span",
    "_is_local_provider", "_cloud_frontier_fallback", "_progress",
    "_resolve_builder", "_review_ladder", "_review_policy", "_csv_models", "_lm_review_filters",
    "_is_openrouter_candidate",
    "_build_critique_reviews", "_ladder_result", "_run_review_filters", "_run_review_ladder",
    "_spend_gate_hold_seconds",
}
_PANEL_ASSIGNS = {
    "_REVIEW_PANEL_MAX", "_REVIEW_PANEL_MIN", "DEFAULT_PANEL_ALLOWLIST",
    "_REVIEWER_RETRY_NOTE", "SKIP_CONFIDENCE_THRESHOLD",
    "MODEL_POLICY_FILE", "_REVIEW_PASS_FLOOR", "_LM_REVIEW_PASSES",
}


class _NoLog:
    def __getattr__(self, _):
        return lambda *a, **k: None


class _RecLog:
    def __init__(self):
        self.records = []

    def __getattr__(self, level):
        def _log(msg, *a, **k):
            formatted = (str(msg) % a) if a else str(msg)
            self.records.append((level, formatted))
        return _log


class _AiSpendOpen:
    """ai_spend stub: the spend gate is open, so no review ever holds."""

    @staticmethod
    def closed(config):
        return False

    @staticmethod
    def seconds_left_today():
        return 0.0


def _load_fix_engine(extra_ns=None):
    src = Path(FIX_ENGINE).read_text()
    segs = []
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name in _PANEL_NAMES:
            segs.append(ast.get_source_segment(src, node))
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) in _PANEL_ASSIGNS for t in node.targets):
            segs.append(ast.get_source_segment(src, node))
    ns = {"re": re, "json": json, "os": os, "fnmatch": fnmatch, "logger": _NoLog(),
          "ai_spend": _AiSpendOpen, "__file__": "fix_engine.py"}
    ns.update(extra_ns or {})
    exec("\n\n".join(segs), ns)
    # Guard: if a panel function is renamed/moved in fix_engine.py, the AST
    # extraction above silently drops it and every test would pass on a partial
    # namespace. Fail loudly instead of degrading silently.
    missing = _PANEL_NAMES - set(ns)
    assert not missing, f"fix_engine.py is missing expected functions: {missing}"
    return ns


def _cand(provider, model, tier="cheap", max_complexity="large"):
    return {
        "key": (provider, "", model), "provider": provider, "model": model,
        "base_url": "", "api_key": "", "rpm": 0, "available": True, "unavailable_reason": None,
        "caps": {"supports_tools": True, "native_agentic_tools": False,
                 "supports_mutating_agent": False, "supports_structured_output": True,
                 "cost_tier": tier, "max_complexity": max_complexity, "context_window": 200000},
    }


def _production():
    return [
        _cand("copilot", "claude-haiku-4.5", max_complexity="medium"),
        _cand("copilot", "claude-sonnet-5", tier="frontier"),
        _cand("copilot", "claude-opus-5", tier="frontier"),
        _cand("copilot", "gpt-4o-2024-08-06", max_complexity="medium"),
        _cand("copilot", "gemini-3.7-flash"),
        _cand("copilot", "gpt-5-mini", max_complexity="small"),
    ]


class _FakeLlm:
    class LmPoolUnavailable(Exception):
        pass

    class LmPoolDeferred(LmPoolUnavailable):
        pass

    class LmPoolDispatchUnknown(LmPoolUnavailable):
        pass

    def __init__(self, candidates):
        self._c = candidates

    def _enumerate_candidates(self, config):
        return list(self._c)

    def get_llm_perf_snapshot(self):
        return {}

    def _model_key(self, provider, base_url, model):
        return (provider, base_url, model)

    def __getattr__(self, name):
        if name in ("openrouter_free_first_enabled", "_is_openrouter_free_model",
                    "_openrouter_free_sort_key", "_openrouter_free_max_attempts"):
            src = Path(repo_path("llm_client.py")).read_text(encoding="utf-8")
            segs = [
                ast.get_source_segment(src, node)
                for node in ast.parse(src).body
                if (isinstance(node, ast.FunctionDef) and node.name == name)
                or (isinstance(node, ast.Assign) and any(
                    getattr(t, "id", None) == "_OPENROUTER_FREE_MAX_ATTEMPTS" for t in node.targets
                ))
            ]
            ns = {"model_registry": __import__("model_registry")}
            exec("\n\n".join(segs), ns)
            return ns[name]
        raise AttributeError(name)


def _engine(candidates, **extra):
    ns = {"llm_client": _FakeLlm(candidates), "_get_provider_config": lambda n, c: (None,) * 4,
          "load_config": lambda: {"REVIEW_MODEL_LADDER": False}}
    ns.update(extra)
    return _load_fix_engine(ns)


def _models(panel):
    return [c["model"] for c in panel]


# ---- 1. _model_allowed ----
@pytest.mark.parametrize("model", [
    "claude-opus-5", "claude-opus-5.1", "anthropic/claude-opus-6", "gpt-5.6-sol", "GPT-5.6-SOL",
    "gpt-5.6-sol-preview"])
def test_model_allowed_true(model):
    ns = _load_fix_engine()
    assert ns["_model_allowed"](model, ns["DEFAULT_PANEL_ALLOWLIST"])


@pytest.mark.parametrize("model", [
    "claude-sonnet-5", "claude-haiku-4.5", "gemini-3.7-flash", "gpt-5-mini", "gpt-4o-2024-08-06",
    "claude-opus-4", "gpt-5.5", "", None])
def test_model_allowed_false(model):
    ns = _load_fix_engine()
    assert not ns["_model_allowed"](model, ns["DEFAULT_PANEL_ALLOWLIST"])


def test_model_allowed_empty_patterns_is_false():
    assert not _load_fix_engine()["_model_allowed"]("claude-opus-5", ())


# ---- 1b. _is_local_provider ----
@pytest.mark.parametrize("provider", ["ollama", "ollama2", "Ollama", " OLLAMA2 "])
def test_is_local_provider_true(provider):
    assert _load_fix_engine()["_is_local_provider"](provider)


@pytest.mark.parametrize("provider", ["ollama_cloud", "copilot", "anthropic", "", None])
def test_is_local_provider_false(provider):
    assert not _load_fix_engine()["_is_local_provider"](provider)


# ---- 2. _panel_allowlist ----
def test_panel_allowlist_parsing():
    ns = _load_fix_engine()
    f, default = ns["_panel_allowlist"], ns["DEFAULT_PANEL_ALLOWLIST"]
    assert f({}) == default
    assert f({"pr_review_panel_allowlist": None}) == default
    assert f({"pr_review_panel_allowlist": ["Foo-1*", " ", "BAR"]}) == ("foo-1*", "bar")
    assert f({"pr_review_panel_allowlist": []}) == ()
    assert f({"pr_review_panel_allowlist": "Claude-Opus-5*, gpt-5.6-sol*"}) == (
        "claude-opus-5*", "gpt-5.6-sol*")


# ---- 3. _select_review_panel ----
def test_default_allowlist_seats_only_opus_no_backfill():
    ns = _engine(_production())
    assert _models(ns["_select_review_panel"]({}, builder_n=0)) == ["claude-opus-5"]


def test_second_allowlisted_model_joins_panel():
    ns = _engine(_production() + [_cand("copilot", "gpt-5.6-sol", tier="frontier")])
    assert set(_models(ns["_select_review_panel"]({}, builder_n=0))) == {
        "claude-opus-5", "gpt-5.6-sol"}


def test_empty_allowlist_keeps_legacy_picker():
    # Documents the pre-policy behaviour: weak Flash model votes alongside the frontier ones.
    ns = _engine(_production())
    panel = _models(ns["_select_review_panel"]({"pr_review_panel_allowlist": []}, builder_n=0))
    assert {"gemini-3.7-flash", "claude-opus-5", "claude-sonnet-5"} <= set(panel)


def test_custom_allowlist_seats_only_that_model():
    ns = _engine(_production())
    panel = ns["_select_review_panel"]({"pr_review_panel_allowlist": ["gemini-3.7-flash"]}, builder_n=0)
    assert _models(panel) == ["gemini-3.7-flash"]


# ---- 3b. _select_review_panel does NOT auto-backfill with local Ollama ----
def test_local_candidates_are_never_auto_backfilled():
    # Local Ollama is only ever seated when the operator explicitly adds it to
    # the allowlist -- it must never be auto-inserted just because the panel
    # is short. Only the allowlisted frontier candidate is seated here.
    cands = [
        _cand("copilot", "claude-opus-5", tier="frontier"),
        _cand("ollama", "qwen-something"),
        _cand("ollama2", "llama-something"),
        _cand("ollama", "third-local-model"),
    ]
    ns = _engine(cands)
    panel = ns["_select_review_panel"]({}, builder_n=0)
    assert _models(panel) == ["claude-opus-5"]
    assert all(c["provider"] not in ("ollama", "ollama2") for c in panel)


@pytest.mark.parametrize("provider", ["ollama", "ollama2", "ollama-local", "lmstudio"])
def test_local_candidate_is_selectable_when_explicitly_allowlisted(provider):
    # An operator who explicitly allowlists a local model gets it seated like
    # any other candidate -- the policy blocks auto-backfill, not opt-in use.
    cands = [
        _cand("copilot", "claude-opus-5", tier="frontier"),
        _cand(provider, "qwen-something"),
    ]
    ns = _engine(cands)
    panel = ns["_select_review_panel"](
        {"pr_review_panel_allowlist": ["claude-opus-5*", "qwen-something"]}, builder_n=0)
    assert set(_models(panel)) == {"claude-opus-5", "qwen-something"}


@pytest.mark.parametrize("config", [{}, {"pr_review_panel_allowlist": []},
                                    {"pr_review_panel_allowlist": ["*"]}])
def test_panel_does_not_infer_local_opt_in_from_model_patterns(config):
    """Default, disabled and wildcard policies do not explicitly select local seats."""
    cloud = _cand("claude_cli", "claude-opus-6", tier="frontier")
    local = _cand("ollama-local", "claude-opus-5-lookalike", tier="free", max_complexity="medium")
    panel = _engine([local, cloud])["_select_review_panel"](config)
    assert panel == [cloud]


def test_local_backfill_does_not_run_when_frontier_alone_reaches_minimum():
    cands = [
        _cand("copilot", "claude-opus-5", tier="frontier"),
        _cand("copilot", "claude-opus-6", tier="frontier"),
        _cand("ollama", "qwen-something"),
    ]
    ns = _engine(cands)
    panel = ns["_select_review_panel"]({}, builder_n=0)
    assert set(_models(panel)) == {"claude-opus-5", "claude-opus-6"}
    assert all(c["provider"] != "ollama" for c in panel)


def test_no_local_candidates_leaves_panel_short_no_crash():
    log = _RecLog()
    ns = _engine(_production(), logger=log)  # single frontier candidate, no local providers configured
    panel = ns["_select_review_panel"]({}, builder_n=0)
    assert _models(panel) == ["claude-opus-5"]
    warns = [m for lvl, m in log.records if lvl == "warning"]
    assert any("only 1 of 2 reviewer seat(s) filled (frontier allowlist, no weaker-model backfill):" in m
               for m in warns)
    assert not any("local Ollama backfill" in m for m in warns)


def test_short_panel_with_only_local_candidates_seats_none():
    # 0 frontier (allowlisted) candidates; the 1 local candidate is not
    # allowlisted, so it is not auto-seated and the panel is empty.
    cands = [_cand("ollama", "qwen-local")]
    log = _RecLog()
    ns = _engine(cands, logger=log)
    panel = ns["_select_review_panel"]({}, builder_n=0)
    assert _models(panel) == []
    warns = [m for lvl, m in log.records if lvl == "warning"]
    assert any("only 0 of 2 reviewer seat(s) filled (frontier allowlist, no weaker-model backfill):" in m
               for m in warns)


# ---- 3c. _cloud_frontier_fallback ----
def _fallback_mix():
    return [
        _cand("ollama", "local-model"),
        _cand("copilot", "claude-opus-5", tier="frontier"),
        _cand("copilot", "claude-sonnet-5", tier="frontier"),
    ]


def test_cloud_frontier_fallback_returns_non_local_allowlisted_candidate():
    ns = _engine(_fallback_mix())
    c = ns["_cloud_frontier_fallback"](set(), {})
    assert c is not None and c["model"] == "claude-opus-5" and c["provider"] != "ollama"


def test_cloud_frontier_fallback_none_when_all_allowlisted_excluded():
    ns = _engine(_fallback_mix())
    excluded = {c["key"] for c in _fallback_mix() if c["model"] == "claude-opus-5"}
    assert ns["_cloud_frontier_fallback"](excluded, {}) is None


def test_cloud_frontier_fallback_none_when_no_allowlisted_candidate_exists():
    ns = _engine([_cand("ollama", "local-model"), _cand("copilot", "gpt-4o-2024-08-06")])
    assert ns["_cloud_frontier_fallback"](set(), {}) is None


def test_cloud_frontier_fallback_none_when_allowlist_empty():
    ns = _engine(_fallback_mix())
    assert ns["_cloud_frontier_fallback"](set(), {"pr_review_panel_allowlist": []}) is None


# ---- 3d. _reviewer_vote retry model ----
@pytest.mark.parametrize("allow_fallback, expect_models, escalated", [
    (True, ["claude-opus-5", "claude-sonnet-5"], True),
    (False, ["claude-opus-5", "claude-opus-5"], False),
])
def test_reviewer_vote_fallback_only_when_allowed(allow_fallback, expect_models, escalated):
    """A ladder seat (allow_fallback=False) retries its own model, never another one."""
    called = []

    def _turn(prompt, system, cand, *a, **k):
        called.append(cand["model"])
        if len(called) == 1:
            raise RuntimeError("transient")
        return '{"confidence": 0.9, "verdict": "Approve", "critique": "ok"}'

    opus, sonnet = _cand("copilot", "claude-opus-5", tier="frontier"), _cand("copilot", "claude-sonnet-5", tier="frontier")
    ns = _engine([opus, sonnet], _run_reviewer_turn=_turn, _parse_reviewer_json=json.loads,
                 _norm_confidence=float, _confidence_valid=lambda v: True,
                 is_llm_cooldown_error=lambda e: False,
                 is_llm_auth_error=lambda e: False)
    vote, failed = ns["_reviewer_vote"]({"name": "R", "candidate": opus}, "p", None, None, "r", "h", {},
                                        panel_keys=set(), panel_candidates=[opus, sonnet],
                                        allow_fallback=allow_fallback)
    assert failed is None and vote["verdict"] == "Approve"
    assert called == expect_models
    assert ("escalated_to" in vote) is escalated


def test_openrouter_is_never_seated_or_used_as_cloud_fallback():
    """OpenRouter models are not reviewers: not picked (allowlisted or not) and not an escalation target."""
    or_opus = _cand("openrouter", "claude-opus-5", tier="frontier")
    direct = _cand("copilot", "gpt-5.6-sol", tier="frontier")
    ns = _engine([or_opus])
    assert ns["_select_review_panel"]({}, builder_n=0) == []
    assert ns["_select_review_panel"]({"pr_review_panel_allowlist": []}, builder_n=0) == []
    assert ns["_cloud_frontier_fallback"](set(), {}) is None
    ns = _engine([or_opus, direct])
    assert _models(ns["_select_review_panel"]({}, builder_n=0)) == ["gpt-5.6-sol"]
    assert ns["_cloud_frontier_fallback"](set(), {})["provider"] == "copilot"


@pytest.mark.parametrize("url,seated", [("https://openrouter.ai/api/v1", []),
                                         ("https://OpenRouter.ai/api/v1", []),
                                         ("https://openrouter.ai.evil.example/v1", ["gpt-5.6-sol"]),
                                         ("https://api.openai.com/v1", ["gpt-5.6-sol"])])
def test_openai_compatible_openrouter_url_is_not_a_reviewer(url, seated):
    """provider=openai with an OpenRouter base_url is not seated or used as fallback; controls still are."""
    cand = {**_cand("openai", "gpt-5.6-sol", tier="frontier"), "base_url": url}
    ns = _engine([cand])
    assert _models(ns["_select_review_panel"]({}, builder_n=0)) == seated
    assert _models(ns["_select_review_panel"]({"pr_review_panel_allowlist": []}, builder_n=0)) == seated
    fallback = ns["_cloud_frontier_fallback"](set(), {})
    assert (fallback["model"] if fallback else None) == (seated[0] if seated else None)


# ---- 4. review_fix ----
def _boom(*a, **k):
    raise AssertionError("reviewer LLM must not be invoked")


def test_review_fix_no_allowlisted_model_queues_for_retry():
    cands = [_cand("copilot", "claude-sonnet-5", tier="frontier"), _cand("copilot", "gemini-3.7-flash")]
    ns = _engine(cands, _run_reviewer_turn=_boom)
    res = ns["review_fix"](None, "issue", {"a.py": "x"}, builder_n=0, diff_override="diff")
    assert res["status"] == "queue_for_retry"
    assert res["reason"].startswith("no_frontier_reviewer")


def test_review_fix_empty_allowlist_never_uses_unpinned_default_reviewer():
    """No panel and no allowlist: an unpinned Default Reviewer could land on
    OpenRouter, so review_fix queues instead of calling any model."""
    ns = _engine([], load_config=lambda: {"pr_review_panel_allowlist": []},
                 _run_reviewer_turn=_boom)
    res = ns["review_fix"](None, "issue", {"a.py": "x"}, builder_n=0, diff_override="diff")
    assert res["status"] == "queue_for_retry"
    assert res["reason"] == "no_reviewers_configured"


def test_review_fix_holds_when_spend_gate_closed():
    """The only allowlisted candidate is gate-blocked: review_fix HOLDs (the gate
    reopens on its own) instead of queueing for bounded retries."""
    gated = {**_cand("copilot", "claude-opus-5", tier="frontier"),
             "available": False, "unavailable_reason": "spend_gate"}

    class Gate:
        @staticmethod
        def closed(config):
            return True

        @staticmethod
        def seconds_left_today():
            return 3600.0

    ns = _engine([gated], ai_spend=Gate, _run_reviewer_turn=_boom)
    res = ns["review_fix"](None, "issue", {"a.py": "x"}, builder_n=0, diff_override="diff")
    assert res["status"] == "spend_gate_hold"
    assert res["reason"] == "ai_spend_gate_closed"
    assert res["retry_after_s"] == 3600.0


def test_review_fix_success_reports_panel_models():
    ns = _engine(_production(),
                 _run_reviewer_turn=lambda *a, **k: '{"confidence": 0.9, "verdict": "Approve", "critique": "ok"}',
                 _parse_reviewer_json=json.loads, _norm_confidence=float, _confidence_valid=lambda v: True,
                 is_llm_cooldown_error=lambda e: False)
    res = ns["review_fix"](None, "issue", {"a.py": "x"}, builder_n=0, diff_override="diff")
    assert res["panel_size"] == 1 and res["panel_models"] == ["claude-opus-5"]
    # The LM filter seats come first (flagged), then the cloud reviewer.
    assert [r.get("filter", False) for r in res["reviews"]] == [True, True, False]
    assert res["reviews"][-1]["reviewer"] == "Reviewer (copilot/claude-opus-5)"


# ---- 5. reviewer naming ----
def test_reviewer_name_includes_model_and_round_trips_tag_regex():
    name = _load_fix_engine()["_reviewer_name"](_cand("copilot", "claude-opus-5"))
    assert name == "Reviewer (copilot/claude-opus-5)"
    tag_re = re.compile(r"^\[([^\]]{1,60})\]\s*")  # mirrors pr_review._REVIEWER_TAG_RE
    assert tag_re.match("[%s] critique" % name).group(1) == name
    long_name = _load_fix_engine()["_reviewer_name"](_cand("p" * 30, "m" * 80))
    assert tag_re.match("[%s] x" % long_name).group(1) == long_name


def test_reviewer_name_without_model_uses_provider():
    assert _load_fix_engine()["_reviewer_name"]({"provider": "copilot", "model": ""}) == "Reviewer (copilot)"


# ---- 6. pr_review renderer ----
def _load_pr_review():
    src = Path(repo_path("pr_review.py")).read_text()
    ns = {"re": re, "os": os, "json": json, "logger": _NoLog()}
    for node in ast.parse(src).body:
        if isinstance(node, (ast.FunctionDef, ast.Assign)):
            try:
                exec(compile(ast.Module([node], []), "pr_review.py", "exec"), ns)
            except Exception:  # noqa: BLE001 - only the renderer's own helpers matter here
                pass
    return ns


def _review(**extra):
    r = {"confidence": 0.9, "verdict": "Approve", "critique": "[Reviewer (copilot/claude-opus-5)] fine",
         "reviews": [{"reviewer": "Reviewer (copilot/claude-opus-5)", "verdict": "Approve",
                      "confidence": 0.9, "critique": "fine"}]}
    r.update(extra)
    return r


def test_single_reviewer_notice_rendered_only_for_panel_of_one():
    render = _load_pr_review()["_render_panel"]
    one = "\n".join(render(_review(panel_size=1, panel_models=["claude-opus-5"])))
    assert ("_Single-reviewer panel: only 1 of 2 required frontier models was available "
            "(claude-opus-5)._") in one
    assert "Single-reviewer" not in "\n".join(render(_review(panel_size=2)))
    assert "Single-reviewer" not in "\n".join(render(_review()))


def test_a_partial_panel_names_its_failed_reviewers_in_the_comment():
    """review_fix drops a failed seat from `reviews`; the comment must still
    name it, or a reader of the comment (the local review skill reads its seats
    from there) sees a smaller panel than AB seated."""
    def turn(prompt, system_prompt, cand, *a, **k):
        if cand["model"] == "gpt-5.6-sol":
            return "not json"
        return '{"confidence": 0.95, "verdict": "Approve", "critique": "ok"}'
    ns = _engine(_production() + [_cand("copilot", "gpt-5.6-sol", tier="frontier")],
                 _run_reviewer_turn=turn, _parse_reviewer_json=json.loads, _norm_confidence=float,
                 _confidence_valid=lambda v: True,
                 is_llm_cooldown_error=lambda e: False)
    res = ns["review_fix"](None, "issue", {"a.py": "x"}, builder_n=0, diff_override="diff")
    assert res["verdict"] == "Approve"
    assert res["failed_reviewers"] == ["Reviewer (copilot/gpt-5.6-sol)"]

    body = "\n".join(_load_pr_review()["_render_panel"](res))
    seats = re.findall(r"\*\*Reviewer \(([^)\s]+)\)\*\*", body)  # local_review._REVIEWER_RE
    assert set(seats) == {"copilot/claude-opus-5", "copilot/gpt-5.6-sol", "lm/lm:review", "lm/lm:review_deep"}


def test_a_panel_that_must_retry_still_names_every_seat_in_the_comment():
    """A partial panel that is not unanimous returns queue_for_retry; its
    comment must still list the whole panel, or the local review falls back to
    an older comment's seats."""
    def turn(prompt, system_prompt, cand, *a, **k):
        if cand["model"] == "gpt-5.6-sol":
            return "not json"
        if cand["provider"] == "lm":
            return '{"confidence": 0.95, "verdict": "Approve", "critique": "ok"}'
        return '{"confidence": 0.95, "verdict": "Reject", "critique": "bug"}'
    ns = _engine(_production() + [_cand("copilot", "gpt-5.6-sol", tier="frontier")],
                 _run_reviewer_turn=turn, _parse_reviewer_json=json.loads, _norm_confidence=float,
                 _confidence_valid=lambda v: True,
                 is_llm_cooldown_error=lambda e: False)
    res = ns["review_fix"](None, "issue", {"a.py": "x"}, builder_n=0, diff_override="diff")
    assert res["status"] == "queue_for_retry"

    body = "\n".join(_load_pr_review()["_render_panel"](res))
    seats = re.findall(r"\*\*Reviewer \(([^)\s]+)\)\*\*", body)  # local_review._REVIEWER_RE
    assert set(seats) == {"copilot/claude-opus-5", "copilot/gpt-5.6-sol", "lm/lm:review", "lm/lm:review_deep"}
