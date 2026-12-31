"""Self-test: review ladder runs cheap filters first, then one frontier reviewer.

``.github/model-policy.json`` contains a ``review`` section with ladder,
pass_confidence and frontier model ids.  The review ladder:
  1. Each cheap ``ladder`` model reviews in order as a filter.
     A filter ``Reject`` ends the panel immediately (frontier is not called).
  2. Then ONE frontier reviewer gives the final verdict: Approve only when
     its verdict is "Approve" AND its confidence >= pass_confidence (0.90),
     otherwise Reject.

fix_engine cannot be imported directly (circular main.py chain), so the
pieces under test are ast-extracted and exec'd with stubbed dependencies.
"""
import ast
import json
import os
import types

import pytest
from pathlib import Path

from _paths import FIX_ENGINE, repo_path

# Names of the helpers we extract from fix_engine.py.
_FIX_NAMES = {
    "_model_allowed",
    "_review_policy", "_csv_models",
    "_resolve_builder",
    "_review_ladder",
    "_lm_review_filters", "_is_openrouter_candidate",
    "_build_critique_reviews",
    "_ladder_result",
    "_run_review_filters", "_run_review_ladder",
    "_frontier_rework_local",
}

# Assignments we need from fix_engine.py.
_FIX_ASSIGNS = {"MODEL_POLICY_FILE", "_REVIEW_PASS_FLOOR", "_LM_REVIEW_PASSES"}


class _NoLog:
    """Silent logger stub."""
    def __getattr__(self, _):
        return lambda *a, **k: None


def _load(enumerate_fn, policy_data):
    """Extract ladder helpers into a namespace with a fake enumerator and policy."""
    src = Path(FIX_ENGINE).read_text(encoding="utf-8")
    segs = []
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name in _FIX_NAMES:
            segs.append(ast.get_source_segment(src, node))
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) in _FIX_ASSIGNS for t in node.targets):
            segs.append(ast.get_source_segment(src, node))
    llm_src = Path(repo_path("llm_client.py")).read_text(encoding="utf-8")
    llm_segs = [
        ast.get_source_segment(llm_src, node)
        for node in ast.parse(llm_src).body
        if isinstance(node, ast.FunctionDef) and node.name in {
            "openrouter_free_first_enabled", "_is_openrouter_free_model",
            "_openrouter_free_sort_key", "_openrouter_free_max_attempts",
        }
    ]
    llm_assigns = [
        ast.get_source_segment(llm_src, node)
        for node in ast.parse(llm_src).body
        if isinstance(node, ast.Assign) and any(
            getattr(t, "id", None) == "_OPENROUTER_FREE_MAX_ATTEMPTS" for t in node.targets
        )
    ]
    llm_ns = {"model_registry": __import__("model_registry")}
    exec("\n\n".join(llm_assigns + llm_segs), llm_ns)
    llm = types.SimpleNamespace(
        _enumerate_candidates=enumerate_fn,
        openrouter_free_first_enabled=llm_ns["openrouter_free_first_enabled"],
        _is_openrouter_free_model=llm_ns["_is_openrouter_free_model"],
        _openrouter_free_sort_key=llm_ns["_openrouter_free_sort_key"],
        _openrouter_free_max_attempts=llm_ns["_openrouter_free_max_attempts"],
    )
    ns = {"json": json, "os": os, "re": __import__("re"), "fnmatch": __import__("fnmatch"),
          "logger": _NoLog(), "llm_client": llm,
          "__file__": os.path.abspath("fix_engine.py")}
    exec("\n\n".join(segs), ns)
    # Patch MODEL_POLICY_FILE to point at our tmp file.
    return ns


def _cand(model, available=True):
    """Create a fake candidate dict."""
    return {"model": model, "key": ("provider", "", model), "available": available}


# Policy data used by most tests.
REVIEW_POLICY = {
    "review": {
        "ladder": ["mai-code-2-flash"],
        "pass_confidence": 0.9,
        "frontier": {
            "anthropic_author": "gpt-5.6-sol",
            "other_author": "claude-opus-5.5",
        },
    },
}


@pytest.fixture
def ns(tmp_path, monkeypatch):
    """Namespace with the review policy and standard candidates."""
    policy = tmp_path / "model-policy.json"
    policy.write_text(json.dumps(REVIEW_POLICY), encoding="utf-8")
    cands = [
        _cand("mai-code-2-flash"),
        _cand("gpt-5.6-sol"),
        _cand("claude-opus-5.5"),
        _cand("claude-sonnet-5.5"),
    ]
    ns = _load(lambda cfg: cands, REVIEW_POLICY)
    monkeypatch.setitem(ns, "MODEL_POLICY_FILE", str(policy))
    return ns


def _seats():
    """One cheap filter seat followed by the frontier seat."""
    return [{"name": "mai", "candidate": _cand("mai-code-2-flash")},
            {"name": "sol", "candidate": _cand("gpt-5.6-sol")}]


def _runner(answers):
    """A fake review_one that answers per seat name and records who was asked."""
    asked = []

    def review_one(r):
        """Return the scripted (vote, failed_name) for this seat."""
        asked.append(r["name"])
        return answers[r["name"]]
    return review_one, asked


def test_filter_reject_skips_frontier(ns):
    """A filter Reject ends the panel; the frontier model is never called."""
    review_one, asked = _runner({"mai": ({"reviewer": "mai", "verdict": "Reject", "confidence": 0.7}, None)})
    result = ns["_run_review_ladder"](_seats(), review_one, 0.9)
    assert asked == ["mai"]
    assert (result["verdict"], result["ladder_stage"], result["confidence"]) == ("Reject", "filter", 0.7)


def test_frontier_below_threshold_rejects(ns):
    """A filter Approve at 0.99 cannot pass; a frontier Approve at 0.85 is a Reject."""
    review_one, asked = _runner({
        "mai": ({"reviewer": "mai", "verdict": "Approve", "confidence": 0.99}, None),
        "sol": ({"reviewer": "sol", "verdict": "Approve", "confidence": 0.85}, None)})
    result = ns["_run_review_ladder"](_seats(), review_one, 0.9)
    assert asked == ["mai", "sol"]
    assert (result["verdict"], result["confidence"], result["ladder_stage"]) == ("Reject", 0.85, "frontier")
    assert len(result["reviews"]) == 2


def test_frontier_approve_passes(ns):
    """A frontier Approve at 0.92 passes with the frontier's own confidence."""
    review_one, _ = _runner({
        "mai": ({"reviewer": "mai", "verdict": "Approve", "confidence": 0.6}, None),
        "sol": ({"reviewer": "sol", "verdict": "Approve", "confidence": 0.92}, None)})
    result = ns["_run_review_ladder"](_seats(), review_one, 0.9)
    assert (result["verdict"], result["confidence"], result["ladder_stage"]) == ("Approve", 0.92, "frontier")
    assert result["panel_models"] == ["mai-code-2-flash", "gpt-5.6-sol"]


def test_failed_filter_queues_before_frontier(ns):
    """A filter that gives no vote queues for retry; the frontier is never paid for."""
    review_one, asked = _runner({
        "mai": (None, "mai"),
        "sol": ({"reviewer": "sol", "verdict": "Approve", "confidence": 0.95}, None)})
    result = ns["_run_review_ladder"](_seats(), review_one, 0.9)
    assert asked == ["mai"]
    assert result["status"] == "queue_for_retry"
    assert result["reason"] == "local_reviewer_failed: mai"


@pytest.mark.parametrize("verdict", ["Approve", "Reject"])
def test_escalated_filter_queues_before_frontier(ns, verdict):
    """A filter seat answered by an escalated model is no valid local vote: queue, no frontier."""
    review_one, asked = _runner({
        "mai": ({"reviewer": "mai", "verdict": verdict, "confidence": 0.9, "escalated_to": "x"}, None),
        "sol": ({"reviewer": "sol", "verdict": "Approve", "confidence": 0.93}, None)})
    result = ns["_run_review_ladder"](_seats(), review_one, 0.9)
    assert asked == ["mai"]
    assert result["status"] == "queue_for_retry"
    assert "local_reviewer_failed" in result["reason"]


@pytest.mark.parametrize("frontier_answer", [
    (None, "sol"),
    ({"reviewer": "sol", "verdict": "Approve", "confidence": 0.95, "escalated_to": "other"}, None),
])
def test_frontier_without_own_verdict_falls_back_to_filters(ns, frontier_answer):
    """No frontier vote (or an escalated answer) with the filters at/above the bar:
    the LM panel's Approve stands — a deliberate, logged fallback, not a stalled fix."""
    review_one, asked = _runner({
        "mai": ({"reviewer": "mai", "verdict": "Approve", "confidence": 0.93}, None),
        "sol": frontier_answer})
    result = ns["_run_review_ladder"](_seats(), review_one, 0.9)
    assert asked == ["mai", "sol"]
    assert result["verdict"] == "Approve"
    assert result["ladder_stage"] == "local_fallback"
    assert result["confidence"] == 0.93
    assert [r["reviewer"] for r in result["reviews"]] == ["mai"]


@pytest.mark.parametrize("frontier_answer", [
    (None, "sol"),
    ({"reviewer": "sol", "verdict": "Approve", "confidence": 0.95, "escalated_to": "other"}, None),
])
def test_frontier_without_own_verdict_queues_when_filters_below_bar(ns, frontier_answer):
    """Filters below the bar cannot carry the fix: a missing frontier verdict still queues."""
    review_one, _ = _runner({
        "mai": ({"reviewer": "mai", "verdict": "Approve", "confidence": 0.85}, None),
        "sol": frontier_answer})
    result = ns["_run_review_ladder"](_seats(), review_one, 0.9)
    assert result["status"] == "queue_for_retry"
    assert result["seats"] == ["mai", "sol"]


# ---------------------------------------------------------------------------
# Test 5: REVIEW_MODEL_LADDER False -> _review_ladder returns None.
# ---------------------------------------------------------------------------
def test_knob_off_returns_none(ns, monkeypatch):
    """REVIEW_MODEL_LADDER=False -> _review_ladder returns None."""
    result = ns["_review_ladder"]({"REVIEW_MODEL_LADDER": False})
    assert result is None


# ---------------------------------------------------------------------------
# Test 6: builder model "claude-sonnet-5.5" -> frontier gpt-5.6-sol;
#         builder "gpt-5.6-sol" -> frontier claude-opus-5.5.
# ---------------------------------------------------------------------------
def test_frontier_claude_builder(ns, monkeypatch):
    """Builder contains 'claude' -> use anthropic_author (gpt-5.6-sol)."""
    ladder = ns["_review_ladder"](
        {}, builder_key="claude-sonnet-5.5",
    )
    assert ladder is not None
    assert ladder["frontier"]["model"] == "gpt-5.6-sol"


def test_frontier_other_builder(ns, monkeypatch):
    """Builder NOT containing 'claude' -> use other_author (claude-opus-5.5)."""
    ladder = ns["_review_ladder"](
        {}, builder_key="gpt-5.6-sol",
    )
    assert ladder is not None
    assert ladder["frontier"]["model"] == "claude-opus-5.5"


# ---------------------------------------------------------------------------
# Test 7: frontier model not among candidates -> _review_ladder returns None.
# ---------------------------------------------------------------------------
def test_frontier_not_available(ns, monkeypatch, tmp_path):
    """When no candidate matches the frontier model, _review_ladder returns None."""
    policy = tmp_path / "model-policy.json"
    policy.write_text(json.dumps({
        "review": {
            "ladder": ["mai-code-2-flash"],
            "pass_confidence": 0.9,
            "frontier": {
                "anthropic_author": "nonexistent-model-x",
                "other_author": "also-missing",
            },
        },
    }), encoding="utf-8")
    cands = [_cand("mai-code-2-flash"), _cand("other-model")]
    ns2 = _load(lambda cfg: cands, {"review": {
        "ladder": ["mai-code-2-flash"],
        "pass_confidence": 0.9,
        "frontier": {
            "anthropic_author": "nonexistent-model-x",
            "other_author": "also-missing",
        },
    }})
    monkeypatch.setitem(ns2, "MODEL_POLICY_FILE", str(policy))
    result = ns2["_review_ladder"]({})
    assert result is None


# ---------------------------------------------------------------------------
# Additional: _review_policy returns the review dict.
# ---------------------------------------------------------------------------
def test_review_policy_returns_dict(ns, monkeypatch):
    """_review_policy returns the review dict from the policy file."""
    policy = ns["_review_policy"]()
    assert "ladder" in policy
    assert "frontier" in policy
    assert "pass_confidence" in policy


# ---------------------------------------------------------------------------
# Additional: _resolve_builder returns (excluded, builder_model).
# ---------------------------------------------------------------------------
def test_resolve_builder(ns, monkeypatch):
    """_resolve_builder returns (excluded_set, builder_model)."""
    excluded, builder_model = ns["_resolve_builder"](
        {}, [_cand("mai-code-2-flash"), _cand("other")],
        builder_n=1, builder_key=None,
    )
    assert isinstance(excluded, set)
    assert isinstance(builder_model, str) or builder_model is None


@pytest.mark.parametrize("value,expected", [(0.5, 0.9), (0.95, 0.95), ("abc", None), (None, None)])
def test_pass_confidence_never_below_floor(ns, tmp_path, monkeypatch, value, expected):
    """A policy pass_confidence below 0.90 is raised to 0.90; a malformed one disables the ladder."""
    policy = json.loads(json.dumps(REVIEW_POLICY))
    policy["review"]["pass_confidence"] = value
    path = tmp_path / "p.json"
    path.write_text(json.dumps(policy), encoding="utf-8")
    monkeypatch.setitem(ns, "MODEL_POLICY_FILE", str(path))
    ladder = ns["_review_ladder"]({})
    assert (ladder and ladder["pass_confidence"]) == expected


@pytest.mark.parametrize("builder, cands", [
    # Policy maps the builder to itself: no other-vendor handover.
    ("claude-opus-5.5", ["claude-opus-5.5", "gpt-5.6-sol"]),
    (("provider", "", "claude-opus-5.5"), ["claude-opus-5.5", "gpt-5.6-sol"]),
    # Claude builder, chosen frontier (GPT) unavailable, Opus available.
    ("claude-sonnet-5.5", ["claude-opus-5.5", "claude-sonnet-5.5"]),
])
def test_frontier_unusable_falls_back_to_panel(tmp_path, monkeypatch, builder, cands):
    """The builder never reviews itself and the other vendor is never swapped in."""
    anth = "claude-opus-5.5" if builder in ("claude-opus-5.5", ("provider", "", "claude-opus-5.5")) else "gpt-5.6-sol"
    data = {"review": {"ladder": ["mai-code-2-flash"], "pass_confidence": 0.9,
                       "frontier": {"anthropic_author": anth, "other_author": "claude-opus-5.5"}}}
    policy = tmp_path / "model-policy.json"
    policy.write_text(json.dumps(data), encoding="utf-8")
    allc = [_cand("mai-code-2-flash")] + [_cand(m) for m in cands]
    ns2 = _load(lambda cfg: allc, data)
    monkeypatch.setitem(ns2, "MODEL_POLICY_FILE", str(policy))
    assert ns2["_review_ladder"]({}, builder_key=builder) is None


@pytest.mark.parametrize("builder, frontier", [("gpt-5.6-sol", "claude-opus-5.5"),
                                                ("claude-sonnet-5.5", "gpt-5.6-sol")])
def test_pr_fix_names_its_builder_to_the_ladder(ns, builder, frontier):
    """fix_one_pr passes the fix's model key, so the other vendor reviews it."""
    tree = ast.parse(Path("pr_review.py").read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "fix_one_pr")
    calls = [c for c in ast.walk(fn) if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "review_fix"]
    assert calls and all(any(k.arg == "builder_key" for k in c.keywords) for c in calls)
    assert ns["_review_ladder"]({}, builder_key=("provider", "", builder))["frontier"]["model"] == frontier


def test_lm_passes_are_the_only_filter_seats(ns):
    """Qwen then DeepSeek are the only filters: the policy's cheap cloud ladder ids are not seats."""
    seats = ns["_review_ladder"]({})["filters"]
    assert [c["model"] for c in seats] == ["lm:review", "lm:review_deep"]
    assert ns["_review_ladder"]({"lm_llm_tasks": {}})["filters"] == []
    only_qwen = ns["_review_ladder"]({"lm_llm_tasks": {"review": "review"}})["filters"]
    assert [c["model"] for c in only_qwen] == ["lm:review"]


def test_nonlocal_cheap_filters_and_openrouter_never_become_seats_or_frontier(tmp_path, monkeypatch):
    """OpenRouter :free and nonlocal cheap models are not filters; an OpenRouter frontier is skipped."""
    data = {"review": {"ladder": ["mai-code-2-flash"], "pass_confidence": 0.9,
                       "frontier": {"anthropic_author": "gpt-5.6-sol", "other_author": "gpt-5.6-sol"}}}
    policy = tmp_path / "model-policy.json"
    policy.write_text(json.dumps(data), encoding="utf-8")
    free = {"provider": "openrouter", "model": "nvidia/nemotron-3-ultra:free", "available": True,
            "key": ("openrouter", "", "nvidia/nemotron-3-ultra:free"), "caps": {"cost_tier": "free"}}
    or_frontier = {"provider": "openrouter", "model": "openai/gpt-5.6-sol", "available": True,
                   "key": ("openrouter", "", "gpt-5.6-sol")}
    cands = [free, _cand("mai-code-2-flash"), or_frontier]
    ns2 = _load(lambda cfg: cands, data)
    monkeypatch.setitem(ns2, "MODEL_POLICY_FILE", str(policy))
    # Only OpenRouter offers the frontier model: no ladder, so review_fix uses the fallback path.
    assert ns2["_review_ladder"]({}, builder_key="x") is None
    # With a direct frontier candidate the filters are still the LM passes only.
    cands.append(_cand("gpt-5.6-sol"))
    ladder = ns2["_review_ladder"]({}, builder_key="x")
    assert ladder["frontier"]["key"] == ("provider", "", "gpt-5.6-sol")
    assert [c["model"] for c in ladder["filters"]] == ["lm:review", "lm:review_deep"]


def test_lm_filter_reject_never_reaches_the_frontier(ns):
    """A Qwen Reject goes back to the coder without paying for DeepSeek or the frontier."""
    seats = [{"name": "qwen", "candidate": {"provider": "lm"}},
             {"name": "deep", "candidate": {"provider": "lm"}},
             {"name": "sol", "candidate": _cand("gpt-5.6-sol")}]
    review_one, asked = _runner({"qwen": ({"verdict": "Reject", "confidence": 0.8}, None)})
    result = ns["_run_review_ladder"](seats, review_one, 0.9)
    assert asked == ["qwen"] and result["ladder_stage"] == "filter"


def test_frontier_findings_go_to_the_local_coder_first(ns):
    """A frontier reject sends the findings to the local coder once; a filter
    reject, a first attempt, or an already-local builder does not."""
    f = ns["_frontier_rework_local"]
    frontier = {"kind": "review_rejected", "stage": "frontier"}
    assert f(frontier, {"provider": "claude"}) is True
    assert f(frontier, {}) is True
    # Already written by the local coder: the next try climbs to the cloud.
    assert f(frontier, {"provider": "lm"}) is False
    assert f(frontier, {"key": ("lm_pool", "", "coding")}) is False
    # A local filter seat rejected it, or it failed for another reason.
    assert f({"kind": "review_rejected", "stage": "filter"}, {}) is False
    assert f({"kind": "qa_failed"}, {}) is False
    assert f({}, None) is False


@pytest.mark.parametrize("provider,expected", [("lm", False), ("copilot", True)])
def test_issue_retry_remembers_frontier_builder(monkeypatch, provider, expected):
    """Frontier feedback goes to the local coder only when a cloud coder wrote the fix."""
    import contextlib
    import main  # noqa: F401
    import fix_engine
    import llm_client

    issue = types.SimpleNamespace(title="bug", body="bug", create_comment=lambda *_: None,
                                  add_to_labels=lambda *_: None)
    repo = types.SimpleNamespace(clone_url="https://example.invalid/repo",
                                 get_issue=lambda _: issue)
    fake_git = types.SimpleNamespace(reset=lambda *a: None, clean=lambda *a: None)
    cloned = types.SimpleNamespace(
        head=types.SimpleNamespace(commit=types.SimpleNamespace(hexsha="a" * 40)),
        git=fake_git, remotes=types.SimpleNamespace(origin=types.SimpleNamespace(set_url=lambda *_: None)),
        config_writer=lambda: contextlib.nullcontext(types.SimpleNamespace(set_value=lambda *a: None)))
    monkeypatch.setattr(fix_engine, "_claim_issue", lambda *_: True)
    monkeypatch.setattr(fix_engine, "_release_issue", lambda *_: None)
    monkeypatch.setattr(fix_engine, "recompute_issue_counters", lambda: None)
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"GITHUB_TOKEN": "test"})
    monkeypatch.setattr(fix_engine, "Github", lambda *_: types.SimpleNamespace(get_repo=lambda *_: repo))
    monkeypatch.setattr(fix_engine.git.Repo, "clone_from", lambda *a, **k: cloned)
    monkeypatch.setattr(fix_engine, "integration_branch", lambda *a: ("dev", "test"))
    monkeypatch.setattr(fix_engine, "load_processed", lambda: {})
    monkeypatch.setattr(fix_engine, "update_processed", lambda fn: fn({}))
    monkeypatch.setattr(fix_engine, "update_task_state", lambda **kw: None)
    monkeypatch.setattr(fix_engine, "analyze_issue", lambda *_: (True, ""))
    monkeypatch.setattr(fix_engine, "_notify_bug_in_progress", lambda *_: None)
    monkeypatch.setattr(fix_engine, "_bug_report_fix_context", lambda *_: "")
    monkeypatch.setattr(fix_engine, "_module_log_fix_context", lambda *_: "")
    monkeypatch.setattr(fix_engine, "_should_precheck_landed_fix", lambda *_: False)
    monkeypatch.setattr(fix_engine, "fleet_gate", lambda *a: "")
    monkeypatch.setattr(fix_engine, "parse_and_apply", lambda *a, **kw: (True, {"a.py": "x"}, 0.9))
    monkeypatch.setattr(fix_engine, "review_fix", lambda *a, **kw: {
        "verdict": "Reject", "confidence": 0.7, "critique": "bug", "ladder_stage": "frontier"})
    calls = []

    def generate(*args, **kwargs):
        calls.append(kwargs["local_first"])
        if len(calls) == 1:
            kwargs["used_model_out"].update(provider=provider, key=(provider, "", "coding"))
            return "{}"
        raise llm_client.LlmHumanEscalationNeeded("test stop")

    monkeypatch.setattr(fix_engine, "apply_ai_fix", generate)
    fix_engine.process_single_issue("o/r", 1)
    # The second dead-end is classified complex_fix (review_rejected): one
    # rotated autonomous attempt runs before the hold, so generate is called
    # three times — and the frontier feedback still goes to the local coder
    # only when a cloud coder wrote the fix.
    assert calls == [False, expected, expected]


def test_apply_ai_fix_tries_lm_before_the_cloud_when_local_first():
    """apply_ai_fix asks lm_complete('fix') first only when local_first is set."""
    src = Path(FIX_ENGINE).read_text(encoding="utf-8")
    body = src[src.index("def apply_ai_fix("):]
    body = body[:body.index("\ndef ", 10)]
    assert "local_first=False" in body
    assert body.index("if local_first:") < body.index("_reply = call_llm(")
    assert 'llm_client.lm_complete("fix"' in body


def test_settings_override_the_policy_frontier_and_bar(ns):
    """Settings values replace the policy file's; blanks keep it; the bar never drops below 0.90."""
    cfg = {"REVIEW_FRONTIER_FOR_CLAUDE": " gpt-6-sol ", "REVIEW_LADDER_MODELS": "a, b",
           "REVIEW_PASS_CONFIDENCE": "0.95", "REVIEW_FRONTIER_FOR_OTHER": ""}
    pol = ns["_review_policy"](cfg)
    assert pol["frontier"] == {"anthropic_author": "gpt-6-sol", "other_author": "claude-opus-5.5"}
    # The retired REVIEW_LADDER_MODELS override no longer changes the policy's ladder.
    assert pol["ladder"] == ["mai-code-2-flash"] and pol["pass_confidence"] == "0.95"
    assert ns["_review_policy"]({})["frontier"]["anthropic_author"] == "gpt-5.6-sol"
    ladder = ns["_review_ladder"]({"REVIEW_PASS_CONFIDENCE": "0.5"})
    assert ladder["pass_confidence"] == 0.9


@pytest.mark.parametrize("local_vote,cloud_vote,expected,calls", [
    ("Reject", "Approve", "Reject", ["lm:review"]),
    ("Approve", "Reject", "Reject", ["lm:review", "cloud"]),
    ("Approve", "Approve", "Approve", ["lm:review", "cloud"]),
    (None, "Approve", "queue_for_retry", ["lm:review"]),
    ("Approve", None, "queue_for_retry", ["lm:review", "cloud"]),
])
def test_fallback_review_uses_local_filter_without_counting_its_vote(
        monkeypatch, local_vote, cloud_vote, expected, calls):
    """A local filter can reject, but cannot influence the fallback panel's decision."""
    import main  # noqa: F401
    import fix_engine

    cloud = {"key": ("cloud", "", "model"), "provider": "cloud", "model": "cloud"}
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"lm_llm_tasks": {"review": "custom"}})
    monkeypatch.setattr(fix_engine, "_review_ladder", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "_select_review_panel", lambda *a, **k: [cloud])
    monkeypatch.setattr(fix_engine, "_progress", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "reviewer_prompt", lambda *a: "review")
    seen = []

    def vote(reviewer, *args, **kwargs):
        candidate = reviewer["candidate"]
        model = candidate["model"]
        seen.append(model)
        verdict = local_vote if model == "lm:review" else cloud_vote
        if model == "lm:review":
            assert candidate["lm_task"] == "custom"
            assert kwargs["allow_fallback"] is False
        if verdict is None:
            return None, reviewer["name"]
        return {"reviewer": reviewer["name"], "verdict": verdict,
                "confidence": 0.95 if verdict == "Approve" else 0.7}, None

    monkeypatch.setattr(fix_engine, "_reviewer_vote", vote)
    result = fix_engine.review_fix(None, "issue", {}, diff_override="diff")
    assert result.get("verdict", result.get("status")) == expected
    assert seen == calls
    if seen[-1] == "cloud" and cloud_vote is not None:
        import app_state
        import pr_review
        assert len(result["reviews"]) == 2
        assert any(r["reviewer"] == fix_engine._reviewer_name(cloud) for r in result["reviews"])
        assert result["confidence"] == (0.95 if cloud_vote == "Approve" else 0.7)
        assert "lm:review" in "\n".join(pr_review._render_panel(result))
        assert app_state._panel_dissent_stats(result) == (
            0 if cloud_vote == "Approve" else 1, 1, result["confidence"], 0)
    if cloud_vote is None:
        assert len(result["seats"]) == 2


def test_fallback_without_frontier_does_not_run_local_as_a_panel(monkeypatch):
    """A local approval cannot fill an absent allowlisted panel."""
    import main  # noqa: F401
    import fix_engine

    monkeypatch.setattr(fix_engine, "load_config", lambda: {})
    monkeypatch.setattr(fix_engine, "_review_ladder", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "_select_review_panel", lambda *a, **k: [])
    monkeypatch.setattr(fix_engine, "_panel_allowlist", lambda *a: ["frontier"])
    result = fix_engine.review_fix(None, "issue", {}, diff_override="diff")
    assert result["status"] == "queue_for_retry"


def test_custom_local_review_mapping_reaches_hub(monkeypatch):
    """A configured review task is sent to the hub without remapping it."""
    import main  # noqa: F401
    import fix_engine
    import llm_client

    sent = []
    monkeypatch.setattr(fix_engine, "load_config", lambda: {})
    monkeypatch.setattr(llm_client, "_lm_hub_request", lambda task, prompt: (
        sent.append(task) or {"status": "SUCCESS", "text": "ok"}))
    seat = fix_engine._lm_review_filters({"lm_llm_tasks": {"review": "custom"}})[0]
    assert fix_engine._run_reviewer_turn("prompt", "system", seat, None, None, None) == "ok"
    assert sent == ["custom"]


def test_ladder_disabled_does_not_add_local_filters(monkeypatch):
    """The ladder switch does not bypass the LM seats: both run before the cloud reviewer."""
    import main  # noqa: F401
    import fix_engine

    cloud = {"key": ("cloud", "", "model"), "provider": "cloud", "model": "cloud"}
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"REVIEW_MODEL_LADDER": False})
    monkeypatch.setattr(fix_engine, "_review_ladder", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "_select_review_panel", lambda *a, **k: [cloud])
    monkeypatch.setattr(fix_engine, "_progress", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "reviewer_prompt", lambda *a: "review")
    seen = []

    def vote(reviewer, *a, **k):
        seen.append(reviewer["candidate"]["model"])
        return {"reviewer": reviewer["name"], "verdict": "Approve", "confidence": 0.95}, None

    monkeypatch.setattr(fix_engine, "_reviewer_vote", vote)
    assert fix_engine.review_fix(None, "issue", {}, diff_override="diff")["verdict"] == "Approve"
    assert seen == ["lm:review", "lm:review_deep", "cloud"]


@pytest.mark.parametrize("error,status", [
    ("LmPoolDeferred", "awaiting_local"),
    ("LmPoolDispatchUnknown", "dispatch_outcome_unknown"),
    ("LmPoolUnavailable", "local_unavailable"),
])
def test_local_review_control_signal_stops_before_frontier(monkeypatch, error, status):
    import main  # noqa: F401
    import fix_engine
    import llm_client

    cloud = {"key": ("cloud", "", "model"), "provider": "cloud", "model": "cloud"}
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"lm_llm_tasks": {"review": "review"}})
    monkeypatch.setattr(fix_engine, "_review_ladder", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "_select_review_panel", lambda *a, **k: [cloud])
    monkeypatch.setattr(fix_engine, "_progress", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "reviewer_prompt", lambda *a: "review")
    seen = []

    def vote(reviewer, *args, **kwargs):
        seen.append(reviewer["candidate"]["provider"])
        raise getattr(llm_client, error)("local request")

    monkeypatch.setattr(fix_engine, "_reviewer_vote", vote)
    assert fix_engine.review_fix(None, "issue", {}, diff_override="diff")["status"] == status
    assert seen == ["lm"]


@pytest.mark.parametrize("error", ["LmPoolDeferred", "LmPoolDispatchUnknown", "LmPoolUnavailable"])
def test_reviewer_does_not_retry_local_control_signal(monkeypatch, error):
    import main  # noqa: F401
    import fix_engine
    import llm_client

    calls = []

    def run(*args, **kwargs):
        calls.append(True)
        raise getattr(llm_client, error)("local request")

    monkeypatch.setattr(fix_engine, "_run_reviewer_turn", run)
    with pytest.raises(getattr(llm_client, error)):
        fix_engine._reviewer_vote({"name": "local", "candidate": {"provider": "lm"}},
                                  "prompt", None, None, None, None, {}, allow_fallback=False)
    assert len(calls) == 1


def test_unconfigured_local_review_filter_fails_before_cloud(monkeypatch):
    import time
    import main  # noqa: F401
    import fix_engine
    import llm_client

    cloud = {"key": ("cloud", "", "model"), "provider": "cloud", "model": "cloud"}
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"lm_llm_tasks": {"review": "review"}})
    monkeypatch.setattr(fix_engine, "_review_ladder", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "_select_review_panel", lambda *a, **k: [cloud])
    monkeypatch.setattr(fix_engine, "_progress", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "reviewer_prompt", lambda *a: "review")
    monkeypatch.setattr(time, "sleep", lambda _: None)
    seen = []

    def run(prompt, system, candidate, *args, **kwargs):
        seen.append(candidate["provider"])
        if candidate["provider"] == "lm":
            raise llm_client.LmPoolUnavailable("not_configured")
        return '{"verdict":"Approve","confidence":0.95,"critique":"ok"}'

    monkeypatch.setattr(fix_engine, "_run_reviewer_turn", run)
    result = fix_engine.review_fix(None, "issue", {}, diff_override="diff")
    assert result["status"] == "local_unavailable"
    assert seen == ["lm"]


def test_unconfigured_local_triage_and_file_selection_fail_open(monkeypatch, tmp_path):
    import main  # noqa: F401
    import fix_engine
    import llm_client

    def unavailable(*args, **kwargs):
        raise llm_client.LmPoolUnavailable("not_configured")

    monkeypatch.setattr(fix_engine, "call_llm", unavailable)
    monkeypatch.setattr(fix_engine, "load_config", lambda: {})
    issue = types.SimpleNamespace(title="error", body="bad_symbol", get_comments=lambda: [])
    assert fix_engine.analyze_issue(issue) == (True, "")
    (tmp_path / "module.py").write_text("bad_symbol = 1\n")
    assert "module.py" in fix_engine.identify_files_to_fix(str(tmp_path), "bad_symbol")


@pytest.mark.parametrize("status", ["awaiting_local", "dispatch_outcome_unknown", "local_unavailable",
                                    "spend_gate_hold"])
def test_feature_guardrails_do_not_treat_local_wait_as_rejection(monkeypatch, status):
    import main  # noqa: F401
    import feature_build

    calls = []
    repo = types.SimpleNamespace(git=types.SimpleNamespace(add=lambda **kw: None))
    issue = types.SimpleNamespace(title="feature", body="details")
    monkeypatch.setattr(feature_build, "_changed_files", lambda *_: [])
    monkeypatch.setattr(feature_build, "_syntax_errors", lambda *_: [])
    monkeypatch.setattr(feature_build.fleet_checks, "gate", lambda *a: "")
    monkeypatch.setattr(feature_build, "review_fix", lambda *a, **kw: (
        calls.append(status) or {"status": status, "reason": status}))
    monkeypatch.setattr(feature_build, "prepare_environment", lambda *_: pytest.fail("unexpected tests"))
    assert feature_build._run_guardrails(".", repo, "o/r", issue, "o/r:1", {}, None) == (
        False, status if status in ("awaiting_local", "dispatch_outcome_unknown") else "review_unavailable", status, None)
    assert calls == [status]


def test_issue_capacity_wait_preserves_fix_and_resumes_review(monkeypatch):
    import contextlib
    from datetime import datetime, timedelta
    import main  # noqa: F401
    import fix_engine

    issue = types.SimpleNamespace(title="bug", body="bug", create_comment=lambda *_: None)
    repo = types.SimpleNamespace(clone_url="https://example.invalid/repo", get_issue=lambda _: issue)
    fake_git = types.SimpleNamespace(reset=lambda *a: None, clean=lambda *a: None)
    cloned = types.SimpleNamespace(
        head=types.SimpleNamespace(commit=types.SimpleNamespace(hexsha="a" * 40)),
        git=fake_git, remotes=types.SimpleNamespace(origin=types.SimpleNamespace(set_url=lambda *_: None)),
        config_writer=lambda: contextlib.nullcontext(types.SimpleNamespace(set_value=lambda *a: None)))
    records = {"o/r:1": {"status": "failed", "auto_retries": 1, "_auto_retry_in_flight": True}}
    monkeypatch.setattr(fix_engine, "_claim_issue", lambda *_: True)
    monkeypatch.setattr(fix_engine, "_release_issue", lambda *_: None)
    monkeypatch.setattr(fix_engine, "recompute_issue_counters", lambda: None)
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"GITHUB_TOKEN": "test"})
    monkeypatch.setattr(fix_engine, "Github", lambda *_: types.SimpleNamespace(get_repo=lambda *_: repo))
    monkeypatch.setattr(fix_engine.git.Repo, "clone_from", lambda *a, **k: cloned)
    monkeypatch.setattr(fix_engine, "integration_branch", lambda *a: ("dev", "test"))
    monkeypatch.setattr(fix_engine, "load_processed", lambda: records)
    monkeypatch.setattr(fix_engine, "update_processed", lambda fn: fn(records))
    monkeypatch.setattr(fix_engine, "update_task_state", lambda **kw: None)
    monkeypatch.setattr(fix_engine, "analyze_issue", lambda *_: (True, ""))
    monkeypatch.setattr(fix_engine, "_notify_bug_in_progress", lambda *_: None)
    monkeypatch.setattr(fix_engine, "_bug_report_fix_context", lambda *_: "")
    monkeypatch.setattr(fix_engine, "_module_log_fix_context", lambda *_: "")
    monkeypatch.setattr(fix_engine, "_should_precheck_landed_fix", lambda *_: False)
    monkeypatch.setattr(fix_engine, "fleet_gate", lambda *a: "")
    monkeypatch.setattr(fix_engine, "parse_and_apply", lambda *a, **kw: (True, {"a.py": "x"}, 0.9))
    calls = []

    def generate(*args, **kwargs):
        calls.append("generate")
        kwargs["used_model_out"]["key"] = ("lm_pool", "", "coding")
        return "{}"

    monkeypatch.setattr(fix_engine, "apply_ai_fix", generate)
    monkeypatch.setattr(fix_engine, "review_fix", lambda *a, **kw: {
        "status": "awaiting_local", "reason": "waiting"})
    fix_engine.process_single_issue("o/r", 1)
    record = records["o/r:1"]
    assert record["status"] == "awaiting_local" and record["auto_retries"] == 0
    assert record["pending_fix"]["fixes"] == {"a.py": "x"}
    import llm_client
    record["timestamp"] = (datetime.now() - timedelta(minutes=1)).isoformat()

    def defer_triage(*args):
        raise llm_client.LmPoolDeferred("waiting")

    monkeypatch.setattr(fix_engine, "analyze_issue", defer_triage)
    fix_engine.process_single_issue("o/r", 1)
    record = records["o/r:1"]
    assert record["pending_fix"]["fixes"] == {"a.py": "x"}
    monkeypatch.setattr(fix_engine, "analyze_issue", lambda *_: (True, ""))
    record["timestamp"] = (datetime.now() - timedelta(minutes=1)).isoformat()
    monkeypatch.setattr(fix_engine, "review_fix", lambda *a, **kw: {
        "status": "dispatch_outcome_unknown", "reason": "unknown"})
    fix_engine.process_single_issue("o/r", 1)
    assert calls == ["generate"]
    record = records["o/r:1"]
    assert record["status"] == "awaiting_local"
    assert record["local_retry_attempts"] == 1
    assert record["pending_fix"]["fixes"] == {"a.py": "x"}

    record["status"] = "awaiting_local"
    record["timestamp"] = (datetime.now() - timedelta(minutes=1)).isoformat()
    monkeypatch.setattr(fix_engine, "review_fix", lambda *a, **kw: {
        "verdict": "Reject", "confidence": 0.9, "critique": "incorrect"})

    def defer_generation(*args, **kwargs):
        calls.append("deferred")
        raise llm_client.LmPoolDeferred("waiting")

    monkeypatch.setattr(fix_engine, "apply_ai_fix", defer_generation)
    fix_engine.process_single_issue("o/r", 1)
    assert calls == ["generate", "deferred"]
    assert records["o/r:1"]["status"] == "awaiting_local"
    assert "pending_fix" not in records["o/r:1"]
    records["o/r:1"]["timestamp"] = (datetime.now() - timedelta(minutes=1)).isoformat()
    fix_engine.process_single_issue("o/r", 1)
    assert calls == ["generate", "deferred", "deferred"]


@pytest.mark.parametrize("error,status,expected_retries", [
    ("LmPoolDeferred", "awaiting_local", 0),
    ("LmPoolDispatchUnknown", "awaiting_local", 1),
])
def test_issue_triage_local_signal_is_persisted_without_a_fix_attempt(monkeypatch, error, status, expected_retries):
    import main  # noqa: F401
    import fix_engine
    import llm_client

    issue = types.SimpleNamespace(title="bug", body="bug")
    repo = types.SimpleNamespace(get_issue=lambda _: issue)
    records = {"o/r:1": {"status": "failed", "auto_retries": 1, "_auto_retry_in_flight": True}}
    monkeypatch.setattr(fix_engine, "_claim_issue", lambda *_: True)
    monkeypatch.setattr(fix_engine, "_release_issue", lambda *_: None)
    monkeypatch.setattr(fix_engine, "recompute_issue_counters", lambda: None)
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"GITHUB_TOKEN": "test"})
    monkeypatch.setattr(fix_engine, "Github", lambda *_: types.SimpleNamespace(get_repo=lambda *_: repo))
    monkeypatch.setattr(fix_engine, "load_processed", lambda: records)
    monkeypatch.setattr(fix_engine, "update_processed", lambda fn: fn(records))
    monkeypatch.setattr(fix_engine, "update_task_state", lambda **kw: None)

    def stop(*args, **kwargs):
        raise getattr(llm_client, error)("local request")

    monkeypatch.setattr(fix_engine, "call_llm", stop)
    issue.get_comments = lambda: []
    fix_engine.process_single_issue("o/r", 1)
    record = records["o/r:1"]
    assert record["status"] == status
    assert record["auto_retries"] == expected_retries


def test_interrupted_issue_run_is_held_without_redispatch(monkeypatch):
    import main  # noqa: F401
    import fix_engine

    issue = types.SimpleNamespace(title="bug", body="bug")
    repo = types.SimpleNamespace(get_issue=lambda _: issue)
    records = {"o/r:1": {"status": "processing", "_processing_unfinished": True}}
    monkeypatch.setattr(fix_engine, "_claim_issue", lambda *_: True)
    monkeypatch.setattr(fix_engine, "_release_issue", lambda *_: None)
    monkeypatch.setattr(fix_engine, "recompute_issue_counters", lambda: None)
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"GITHUB_TOKEN": "test"})
    monkeypatch.setattr(fix_engine, "Github", lambda *_: types.SimpleNamespace(get_repo=lambda *_: repo))
    monkeypatch.setattr(fix_engine, "load_processed", lambda: records)
    monkeypatch.setattr(fix_engine, "update_processed", lambda fn: fn(records))
    monkeypatch.setattr(fix_engine, "analyze_issue", lambda *_: pytest.fail("unexpected redispatch"))
    assert fix_engine.process_single_issue("o/r", 1)[0] is False
    assert records["o/r:1"]["status"] == "awaiting_human"


SECRET_TEXT = "token=abc123 https://secret.invalid"


class _HoldLog:
    """Records warnings so tests can check each notification failure is logged."""
    def __init__(self):
        self.warnings = []

    def warning(self, msg, *args):
        self.warnings.append(msg % args if args else msg)

    def __getattr__(self, _):
        return lambda *a, **k: None


def _hold_issue(**overrides):
    """A fake GitHub issue that records labels and comments."""
    posted = {"labels": [], "comments": []}
    issue = types.SimpleNamespace(
        title="bug", body="bug", posted=posted,
        create_comment=lambda text: posted["comments"].append(text),
        add_to_labels=lambda name: posted["labels"].append(name))
    for key, value in overrides.items():
        setattr(issue, key, value)
    return issue


def _run_issue_with_fake_pool(monkeypatch, records, issue, apply_fn=None, review=None, config=None,
                              parse=None, reset=None, preserve_cloud_attempts=False):
    """Drive process_single_issue through clone, fix, review and persistence stubs.

    The fake clone creates the directory: apply_ai_fix routes natively only when
    repo_path is a real directory, which the production path always is. With
    apply_fn None the real apply_ai_fix runs, so only the network edge is stubbed.
    """
    import contextlib
    import os
    import main  # noqa: F401
    import fix_engine

    repo = types.SimpleNamespace(clone_url="https://example.invalid/repo", get_issue=lambda _: issue)
    fake_git = types.SimpleNamespace(reset=reset or (lambda *a: None), clean=lambda *a: None)
    cloned = types.SimpleNamespace(
        head=types.SimpleNamespace(commit=types.SimpleNamespace(hexsha="a" * 40)),
        git=fake_git, remotes=types.SimpleNamespace(origin=types.SimpleNamespace(set_url=lambda *_: None)),
        config_writer=lambda: contextlib.nullcontext(types.SimpleNamespace(set_value=lambda *a: None)))

    def clone(url, to, *a, **k):
        os.makedirs(to, exist_ok=True)
        return cloned

    monkeypatch.setattr(fix_engine, "_claim_issue", lambda *_: True)
    monkeypatch.setattr(fix_engine, "_release_issue", lambda *_: None)
    monkeypatch.setattr(fix_engine, "recompute_issue_counters", lambda: None)
    monkeypatch.setattr(fix_engine, "load_config", lambda: config or {"GITHUB_TOKEN": "test"})
    monkeypatch.setattr(fix_engine, "Github", lambda *_: types.SimpleNamespace(get_repo=lambda *_: repo))
    monkeypatch.setattr(fix_engine.git.Repo, "clone_from", clone)
    monkeypatch.setattr(fix_engine, "integration_branch", lambda *a: ("dev", "test"))
    monkeypatch.setattr(fix_engine, "load_processed", lambda: records)
    monkeypatch.setattr(fix_engine, "update_processed", lambda fn: fn(records))
    monkeypatch.setattr(fix_engine, "update_task_state", lambda **kw: None)
    monkeypatch.setattr(fix_engine, "analyze_issue", lambda *_: (True, ""))
    monkeypatch.setattr(fix_engine, "_notify_bug_in_progress", lambda *_: None)
    monkeypatch.setattr(fix_engine, "_bug_report_fix_context", lambda *_: "")
    monkeypatch.setattr(fix_engine, "_module_log_fix_context", lambda *_: "")
    monkeypatch.setattr(fix_engine, "_should_precheck_landed_fix", lambda *_: False)
    monkeypatch.setattr(fix_engine, "_should_check_already_resolved", lambda *_: False)
    monkeypatch.setattr(fix_engine, "fleet_gate", lambda *a: "")
    monkeypatch.setattr(fix_engine, "parse_and_apply", parse or (lambda *a, **kw: (True, {"a.py": "x"}, 0.9)))
    if apply_fn is not None:
        monkeypatch.setattr(fix_engine, "apply_ai_fix", apply_fn)
    monkeypatch.setattr(fix_engine, "review_fix", review or (lambda *a, **kw: {
        "verdict": "Approve", "confidence": 0.95, "critique": ""}))
    return fix_engine.process_single_issue("o/r", 1, preserve_cloud_attempts=preserve_cloud_attempts)


def test_issue_partial_fix_retries_without_review(monkeypatch):
    """A partially applied fix is rejected before the review panel is called."""
    import main  # noqa: F401
    import llm_client
    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    feedback = []
    reviewed = []

    def generate(path, body, error_context, **kwargs):
        """Stop after capturing the feedback on the second attempt."""
        feedback.append(error_context)
        if len(feedback) == 2:
            raise llm_client.LmHumanEscalationNeeded("test stop")
        return "{}"

    def parse(*args, feedback_out, **kwargs):
        """Simulate a test file applied while the source edit missed."""
        feedback_out["last_failures"] = ["app.py: search snippet not found"]
        return True, {"tests/test_app.py": "x"}, 0.9

    _run_issue_with_fake_pool(monkeypatch, records, _hold_issue(), generate,
                              review=lambda *a, **kw: reviewed.append(True), parse=parse)
    assert not reviewed
    assert "app.py: search snippet not found" in feedback[1]


def test_issue_invalid_json_retry_receives_safe_decoder_location(monkeypatch):
    """A malformed response gives the next attempt a useful parser location."""
    import main  # noqa: F401 - load before llm_client to avoid the circular import
    import llm_client
    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    feedback = []

    def generate(path, body, error_context, **kwargs):
        """Capture retry feedback, then stop."""
        feedback.append(error_context)
        if len(feedback) == 2:
            raise llm_client.LlmHumanEscalationNeeded("test stop")
        return "{}"

    def parse(*args, feedback_out, **kwargs):
        """Simulate an unrecoverable parse without exposing response content."""
        feedback_out.update(last_reason="invalid_json", last_json_error={
            "category": "expecting_comma", "line": 2, "column": 7, "offset": 23})
        return False, {}, 0.0

    _run_issue_with_fake_pool(monkeypatch, records, _hold_issue(), generate, parse=parse)
    assert "expecting_comma at line 2, column 7 (offset 23" in feedback[1]


def test_issue_partial_fix_stops_if_reset_fails(monkeypatch):
    """A dirty checkout must not be used for another attempt."""
    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    generated = []
    reviewed = []

    def parse(*args, feedback_out, **kwargs):
        """Return one applied file and one rejected edit."""
        feedback_out["last_failures"] = ["app.py: search snippet not found"]
        return True, {"tests/test_app.py": "x"}, 0.9

    def reset(*args):
        """Fail the checkout cleanup."""
        raise OSError("reset failed")

    result = _run_issue_with_fake_pool(
        monkeypatch, records, _hold_issue(),
        lambda *a, **kw: generated.append(True) or "{}",
        review=lambda *a, **kw: reviewed.append(True), parse=parse, reset=reset)
    assert result[0] is False and "Could not reset" in result[1]
    assert len(generated) == 1 and not reviewed


def test_issue_free_only_loop_terminates_cleanly(monkeypatch):
    """End-to-end issue fix loop stops cleanly when every attempt is answered by a free provider."""
    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    attempts = []

    def generate(path, body, error_context, **kwargs):
        attempts.append(kwargs.get("cloud_ok"))
        assert len(attempts) <= 5, "process_single_issue entered an infinite free-only loop"
        used = kwargs.get("used_model_out")
        if isinstance(used, dict):
            used.update(provider="openrouter",
                        model="nvidia/nemotron-3-ultra-550b-a55b:free",
                        cost_tier="free")
        return "{}"

    def parse(*args, feedback_out, **kwargs):
        feedback_out["last_reason"] = "no_edits"
        return False, {}, 0.0

    result = _run_issue_with_fake_pool(
        monkeypatch, records, _hold_issue(), generate,
        review=lambda *a, **kw: {"verdict": "Approve", "confidence": 0.95},
        parse=parse,
    )
    assert result[0] is False
    assert attempts == [False, False, True]


def test_issue_persists_cloud_attempts_across_scans_and_derives_provider_from_key(monkeypatch):
    """Automatic rescans honor saved cloud_attempts; key fallback preserves free provider identity."""
    from fix_progress import FixProgress

    issue = _hold_issue()
    posted = []
    issue.create_comment = lambda text: posted.append(text)
    saved = FixProgress([issue.body or "", "a" * 40])
    saved.record({"kind": "no_edits", "detail": "d"}, "lm", model="lm:coding")
    saved.record({"kind": "no_edits", "detail": "d"}, "lm", model="lm:coding")
    saved.record({"kind": "no_edits", "detail": "d"}, "anthropic", model="claude-opus-5.5")
    saved.record({"kind": "no_edits", "detail": "d"}, "anthropic", model="claude-opus-5.5")
    saved.record({"kind": "no_edits", "detail": "d"}, "anthropic", model="claude-opus-5.5")
    assert saved.data["cloud_attempts"] == 3

    records = {"o/r:1": {"status": "awaiting_local", "auto_retries": 0,
                         "failure_kind": "no_edits", "failure_detail": "prior detail",
                         "error": "prior error", "fix_progress": saved.data}}
    calls = []

    def generate(path, body, error_context, **kwargs):
        calls.append(kwargs)
        return "{}"

    # Automatic in-flight rescan (preserve_cloud_attempts=True) stops immediately when 3 cloud turns
    # are already spent, without posting a duplicate comment or clobbering stored failure_kind/detail.
    result = _run_issue_with_fake_pool(
        monkeypatch, records, issue, generate,
        review=lambda *a, **kw: {"verdict": "Approve", "confidence": 0.95},
        parse=lambda *a, feedback_out, **kw: (False, {}, 0.0),
        preserve_cloud_attempts=True,
    )
    assert result[0] is False
    assert calls == [], "saved 3 cloud_attempts on same head must stop automatic rescan immediately"
    assert records["o/r:1"]["failure_kind"] == "no_edits"
    assert records["o/r:1"]["failure_detail"] == "prior detail"
    assert posted == []

    # Manual trigger (default preserve_cloud_attempts=False, used by Retry/Retry All/Chat/Reopen) starts fresh.
    manual_calls = []

    def gen_manual(path, body, error_context, **kwargs):
        manual_calls.append(kwargs)
        used = kwargs.get("used_model_out")
        if isinstance(used, dict):
            used.update(provider="anthropic", model="claude-opus-5.5")
        return "{}"

    records_manual = {"o/r:1": {"status": "failed", "auto_retries": 0, "fix_progress": dict(saved.data)}}
    res_manual = _run_issue_with_fake_pool(
        monkeypatch, records_manual, _hold_issue(), gen_manual,
        review=lambda *a, **kw: {"verdict": "Approve", "confidence": 0.95},
        parse=lambda *a, feedback_out, **kw: (feedback_out.__setitem__("last_reason", "no_edits"), (False, {}, 0.0))[1],
        preserve_cloud_attempts=False,
    )
    assert res_manual[0] is False
    assert len(manual_calls) == 3
    assert records_manual["o/r:1"]["fix_progress"]["cloud_attempts"] == 3

    # When used_model_out has key=("openrouter", "", "...:free") without provider, it stays free.
    records2 = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    seen = []

    def gen_key_only(path, body, error_context, **kwargs):
        seen.append(kwargs.get("cloud_ok"))
        used = kwargs.get("used_model_out")
        if isinstance(used, dict):
            used["key"] = ("openrouter", "", "nvidia/nemotron-3-ultra-550b-a55b:free")
        return "{}"

    res2 = _run_issue_with_fake_pool(
        monkeypatch, records2, _hold_issue(), gen_key_only,
        review=lambda *a, **kw: {"verdict": "Approve", "confidence": 0.95},
        parse=lambda *a, feedback_out, **kw: (feedback_out.__setitem__("last_reason", "no_edits"), (False, {}, 0.0))[1],
    )
    assert res2[0] is False
    assert seen == [False, False, True]
    assert records2["o/r:1"]["fix_progress"]["cloud_attempts"] == 0
    assert records2["o/r:1"]["fix_progress"]["free_attempts"] == 3
    assert records["o/r:1"]["status"] == "failed"


@pytest.mark.parametrize("code", ["not_configured", "error", "empty"])
def test_plain_pool_failure_does_not_authorize_cloud(monkeypatch, code):
    import main  # noqa: F401  (import order: main before llm_client avoids a cycle)
    import llm_client
    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    attempts = []

    def generate(path, *args, **kwargs):
        # Each attempt records its cloud_ok flag and whether native routing applies.
        attempts.append((kwargs["cloud_ok"], os.path.isdir(path)))
        if not kwargs["cloud_ok"]:
            raise llm_client.LmPoolUnavailable("LM pool coding unavailable: %s" % code)
        raise RuntimeError("cloud final attempt failed")

    _run_issue_with_fake_pool(monkeypatch, records, _hold_issue(), generate)
    # Infrastructure failures are not completed, stagnant coding attempts.
    assert attempts == [(False, True)] * 3
    assert records["o/r:1"]["status"] not in ("awaiting_local", "awaiting_human")


def test_issue_cloud_coding_requires_two_completed_stagnant_failures(monkeypatch):
    """The actual issue loop authorizes cloud from review evidence, not its final-attempt index."""
    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    flags = []

    def generate(*args, **kwargs):
        """Produce two locally rejected candidates, then observe the authorized alternate."""
        flags.append(kwargs["cloud_ok"])
        if kwargs["cloud_ok"]:
            raise RuntimeError("stop before external publication")
        kwargs["used_model_out"].update(provider="lm", key=("lm_pool", "", "coding"))
        return "{}"

    _run_issue_with_fake_pool(monkeypatch, records, _hold_issue(), generate,
                              review=lambda *a, **k: {"verdict": "Reject", "confidence": 0.95,
                                                     "critique": "same concrete failure"})
    # Two stagnant free rounds unlock cloud without consuming the 3-turn cloud cap.
    assert flags == [False, False, True, True, True]


@pytest.mark.parametrize("error,status,notified", [
    ("LmPoolDeferred", "awaiting_local", False),
    ("LmPoolDispatchUnknown", "awaiting_local", False),
])
def test_capacity_and_unknown_dispatch_are_retried_not_frozen(monkeypatch, error, status, notified):
    """A pool signal during fix generation routes the issue to a retryable
    state instead of freezing it. Capacity waits (deferred) and unknown
    dispatches alike now resume through the local retry lane; neither posts a
    human-hold notification on the first signal — only an exhausted dispatch
    retry budget escalates (see the budget-exhaustion test below)."""
    import main  # noqa: F401  (import order: main before llm_client avoids a cycle)
    import llm_client
    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    issue = _hold_issue()
    calls = []

    def generate(*args, **kwargs):
        calls.append(error)
        raise getattr(llm_client, error)("local request")

    _run_issue_with_fake_pool(monkeypatch, records, issue, generate)
    assert calls == [error]
    assert records["o/r:1"]["status"] == status
    assert bool(issue.posted["labels"]) is notified
    assert bool(issue.posted["comments"]) is notified


@pytest.mark.parametrize("error,status,notified", [
    ("LmPoolDeferred", "awaiting_local", False),
    ("LmPoolDispatchUnknown", "awaiting_human", True),
])
def test_dispatch_retry_budget_exhaustion_escalates_to_human(monkeypatch, error, status, notified):
    """Once an unknown dispatch's bounded retry budget is spent the issue is
    handed to a person exactly once (label + comment) instead of looping or
    freezing silently. A capacity wait never spends the dispatch budget, so it
    stays retryable even with the counter pre-loaded."""
    import main  # noqa: F401
    import llm_client
    # Pre-load the record at the dispatch retry budget (lm_dispatch_retry_max
    # defaults to 5) so the next unknown dispatch exhausts it and escalates.
    records = {"o/r:1": {"status": "failed", "auto_retries": 0, "local_retry_attempts": 5}}
    issue = _hold_issue()
    calls = []

    def generate(*args, **kwargs):
        calls.append(error)
        raise getattr(llm_client, error)("local request")

    _run_issue_with_fake_pool(monkeypatch, records, issue, generate)
    assert calls == [error]
    record = records["o/r:1"]
    assert record["status"] == status
    # A capacity wait never touches the dispatch counter; an unknown one spends it.
    assert record.get("local_retry_attempts") == (5 if error == "LmPoolDeferred" else 6)
    assert bool(issue.posted["labels"]) is notified
    assert bool(issue.posted["comments"]) is notified


def test_dispatch_retry_boundary_stays_retryable_at_the_budget(monkeypatch):
    """Budget=5 means five retries: the attempt landing exactly on the budget
    is still retryable, and only the one past it escalates."""
    import main  # noqa: F401
    import llm_client
    records = {"o/r:1": {"status": "failed", "auto_retries": 0, "local_retry_attempts": 4}}
    issue = _hold_issue()

    def generate(*args, **kwargs):
        raise llm_client.LmPoolDispatchUnknown("local request")

    _run_issue_with_fake_pool(monkeypatch, records, issue, generate)
    record = records["o/r:1"]
    assert record["status"] == "awaiting_local"
    assert record["local_retry_attempts"] == 5
    assert not issue.posted["labels"] and not issue.posted["comments"]


def test_reconcilable_unknown_dispatch_does_not_spend_the_budget(monkeypatch):
    """An unknown outcome that local_requests still tracks is reconcilable: it
    resumes through the retry lane without spending the dispatch budget, even
    when the counter is pre-loaded at exhaustion."""
    import main  # noqa: F401
    import llm_client
    import local_requests
    monkeypatch.setattr(local_requests, "pending", lambda _issue_id: [{"id": "req-1"}])
    records = {"o/r:1": {"status": "failed", "auto_retries": 0, "local_retry_attempts": 5}}
    issue = _hold_issue()

    def generate(*args, **kwargs):
        raise llm_client.LmPoolDispatchUnknown("local request")

    _run_issue_with_fake_pool(monkeypatch, records, issue, generate)
    record = records["o/r:1"]
    assert record["status"] == "awaiting_local"
    # Reconcilable never increments: the tracked receipt, not the budget, decides.
    assert record.get("local_retry_attempts") == 5
    assert not issue.posted["labels"] and not issue.posted["comments"]


def test_bare_pool_unavailable_during_triage_is_retried_not_frozen(monkeypatch):
    """A bare LmPoolUnavailable raised outside the coding loop (here: the
    triage dispatch) reaches the pool-failure handler directly. It must route
    to the retryable local state and never freeze at awaiting_human — the old
    dead end — without spending the unknown-dispatch budget or notifying."""
    import main  # noqa: F401
    import fix_engine
    import llm_client
    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    issue = _hold_issue()
    repo = types.SimpleNamespace(get_issue=lambda _: issue)
    monkeypatch.setattr(fix_engine, "_claim_issue", lambda *_: True)
    monkeypatch.setattr(fix_engine, "_release_issue", lambda *_: None)
    monkeypatch.setattr(fix_engine, "recompute_issue_counters", lambda: None)
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"GITHUB_TOKEN": "test"})
    monkeypatch.setattr(fix_engine, "Github", lambda *_: types.SimpleNamespace(get_repo=lambda *_: repo))
    monkeypatch.setattr(fix_engine, "load_processed", lambda: records)
    monkeypatch.setattr(fix_engine, "update_processed", lambda fn: fn(records))

    def triage(*_args):
        raise llm_client.LmPoolUnavailable("LM pool unavailable")

    monkeypatch.setattr(fix_engine, "analyze_issue", triage)
    assert fix_engine.process_single_issue("o/r", 1)[0] is False
    record = records["o/r:1"]
    assert record["status"] == "awaiting_local"
    # A bare failure dispatched nothing: no budget is spent and no charge is kept.
    assert "local_retry_attempts" not in record
    assert not issue.posted["labels"] and not issue.posted["comments"]


def test_bare_pool_unavailable_from_review_stays_retryable(monkeypatch):
    """A review-stage local_unavailable signal (a bare LmPoolUnavailable) is
    absorbed by the internal coding loop as an ordinary attempt failure and
    resurfaces at "failed" — a status the scan loop re-queues
    (FAILED_RETRY_STATUSES). It is never frozen at awaiting_human, which was
    the old dead end; the bounded hand-to-a-person on retry-budget exhaustion
    is the deliberate operator gate, not a silent wedge."""
    import main  # noqa: F401
    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    issue = _hold_issue()
    attempts = []

    def generate(*args, **kwargs):
        attempts.append(1)
        return "{}"

    def review(*args, **kwargs):
        return {"status": "local_unavailable", "reason": "Local pool unavailable"}

    _run_issue_with_fake_pool(monkeypatch, records, issue, generate, review=review)
    record = records["o/r:1"]
    # Three absorbed attempts, then a retryable status — not the old freeze.
    assert len(attempts) == 3
    assert record["status"] == "failed"
    assert "ab-needs-human" not in issue.posted["labels"]


def test_interrupted_run_hold_is_notified_after_persist(monkeypatch):
    import main  # noqa: F401
    import fix_engine
    records = {"o/r:1": {"status": "processing", "_processing_unfinished": True}}
    issue = _hold_issue()
    repo = types.SimpleNamespace(get_issue=lambda _: issue)
    monkeypatch.setattr(fix_engine, "_claim_issue", lambda *_: True)
    monkeypatch.setattr(fix_engine, "_release_issue", lambda *_: None)
    monkeypatch.setattr(fix_engine, "recompute_issue_counters", lambda: None)
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"GITHUB_TOKEN": "test"})
    monkeypatch.setattr(fix_engine, "Github", lambda *_: types.SimpleNamespace(get_repo=lambda *_: repo))
    monkeypatch.setattr(fix_engine, "load_processed", lambda: records)
    monkeypatch.setattr(fix_engine, "update_processed", lambda fn: fn(records))
    monkeypatch.setattr(fix_engine, "analyze_issue", lambda *_: pytest.fail("unexpected redispatch"))
    ensured = []
    monkeypatch.setattr(fix_engine.github_ops, "_ensure_label", lambda repo_obj, name: ensured.append(name))
    assert fix_engine.process_single_issue("o/r", 1)[0] is False
    assert records["o/r:1"]["status"] == "awaiting_human"
    assert ensured == ["ab-needs-human"] and issue.posted["labels"] == ["ab-needs-human"]
    assert "remove the ab-needs-human label" in issue.posted["comments"][0]
    assert "Retry in AppBuilder" in issue.posted["comments"][0]


def test_human_hold_notification_logs_each_failure_without_leaking(monkeypatch):
    import main  # noqa: F401
    import fix_engine
    log = _HoldLog()
    monkeypatch.setattr(fix_engine, "logger", log)

    def fail_label_lookup(repo_obj, name):
        raise RuntimeError("token=abc123 https://secret.invalid")

    monkeypatch.setattr(fix_engine.github_ops, "_ensure_label", fail_label_lookup)
    issue = _hold_issue(add_to_labels=lambda name: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
                        create_comment=lambda text: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)))
    fix_engine._notify_human_hold(object(), issue, "o/r:1")
    # Each step fails on its own; each failure is logged by type only; nothing is posted.
    assert len(log.warnings) == 3
    assert all("RuntimeError" in w for w in log.warnings)
    assert not any(s in w for w in log.warnings for s in ("abc123", "secret.invalid"))
    assert any("ensure ab-needs-human label" in w for w in log.warnings)
    assert any("add ab-needs-human label" in w for w in log.warnings)
    assert any("post human-hold comment" in w for w in log.warnings)
    assert issue.posted == {"labels": [], "comments": []}


def test_human_hold_comment_is_fixed_text_and_actionable(monkeypatch):
    import main  # noqa: F401
    import fix_engine
    log = _HoldLog()
    monkeypatch.setattr(fix_engine, "logger", log)
    monkeypatch.setattr(fix_engine.github_ops, "_ensure_label", lambda repo_obj, name: None)

    def fail_label(name):
        raise RuntimeError(SECRET_TEXT)

    issue = _hold_issue(add_to_labels=fail_label)
    fix_engine._notify_human_hold(object(), issue, "o/r:1")
    comment = issue.posted["comments"][0]
    # The operator is told the exact next step; the label failure is logged, never posted.
    assert "remove the ab-needs-human label" in comment and "Retry in AppBuilder" in comment
    assert not any(s in text for text in log.warnings + issue.posted["comments"]
                   for s in ("abc123", "secret.invalid"))
    assert len(log.warnings) == 1 and "RuntimeError" in log.warnings[0]


def test_human_hold_label_creation_does_not_log_secrets(monkeypatch):
    import main  # noqa: F401
    import fix_engine

    log = _HoldLog()
    monkeypatch.setattr(fix_engine.github_ops, "logger", log)

    def fail(*args, **kwargs):
        raise RuntimeError(SECRET_TEXT)

    repo = types.SimpleNamespace(full_name="o/r", get_label=fail, create_label=fail)
    issue = _hold_issue()
    fix_engine._notify_human_hold(repo, issue, "o/r:1")
    assert log.warnings and "RuntimeError" in log.warnings[0]
    assert not any(s in text for text in log.warnings + issue.posted["comments"]
                   for s in ("abc123", "secret.invalid"))


@pytest.mark.parametrize("code", ["not_configured", "error", "empty"])
def test_real_fix_path_does_not_spend_cloud_on_pool_misses(monkeypatch, code):
    """The real generation loop never treats pool transport/config failures as stagnation."""
    import main  # noqa: F401  (import order: main before llm_client avoids a cycle)
    import llm_client
    import fix_engine
    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    hub_calls, native_calls = [], []

    def hub(task, prompt, **kwargs):
        """Fake hub edge: every local request misses in the parametrised way."""
        hub_calls.append(task)
        if code == "empty":
            return {"status": "SUCCESS", "text": "   "}
        return {"status": "ERROR", "code": code}

    def native(prompt, *args, **kwargs):
        """Answer file identification with no files; record the final fix call and stop the run."""
        if kwargs.get("lm_task") != "fix":
            return "[]"
        # Check the directory now: process_single_issue deletes its temporary checkout on return.
        native_calls.append(dict(kwargs, checkout_is_dir=os.path.isdir(kwargs["repo_checkout_path"])))
        raise RuntimeError("native call reached")

    monkeypatch.setattr(llm_client, "_lm_hub_request", hub)
    monkeypatch.setattr(fix_engine, "call_llm", native)
    config = {"GITHUB_TOKEN": "test", "lm_pool_wait_s": 0}
    _run_issue_with_fake_pool(monkeypatch, records, _hold_issue(), config=config)
    assert len(hub_calls) == 3
    assert native_calls == []
    assert records["o/r:1"]["status"] not in ("awaiting_local", "awaiting_human")


@pytest.mark.parametrize("error", ["LmPoolDeferred", "LmPoolDispatchUnknown"])
def test_verifier_file_identification_propagates_pool_signal(monkeypatch, tmp_path, error):
    """A pool signal from file identification is not a 'not resolved' verdict: it propagates."""
    import main  # noqa: F401
    import fix_engine
    import llm_client

    def identify(*args, **kwargs):
        raise getattr(llm_client, error)("local request")

    monkeypatch.setattr(fix_engine, "identify_files_to_fix", identify)
    with pytest.raises(getattr(llm_client, error)):
        fix_engine.verify_already_resolved(str(tmp_path), "bug", {})


@pytest.mark.parametrize("error", ["LmPoolDeferred", "LmPoolDispatchUnknown"])
def test_verifier_call_llm_propagates_pool_signal(monkeypatch, tmp_path, error):
    """The verifier's call_llm may be an uncertain dispatch; it must not fail open to fix generation."""
    import main  # noqa: F401
    import fix_engine
    import llm_client

    (tmp_path / "module.py").write_text("x = 1\n")
    monkeypatch.setattr(fix_engine, "identify_files_to_fix", lambda *a, **k: ["module.py"])

    def call(*args, **kwargs):
        raise getattr(llm_client, error)("local request")

    monkeypatch.setattr(fix_engine, "call_llm", call)
    with pytest.raises(getattr(llm_client, error)):
        fix_engine.verify_already_resolved(str(tmp_path), "bug", {}, task_id="o/r:1")
    repo_git = types.SimpleNamespace(working_dir=str(tmp_path))
    with pytest.raises(getattr(llm_client, error)):
        fix_engine._already_resolved_verdict(repo_git, "bug", {}, "o/r:1")


def test_verifier_ordinary_failure_still_fails_open(monkeypatch, tmp_path):
    """An ordinary provider error still returns no verdict, so the normal path continues."""
    import main  # noqa: F401
    import fix_engine

    (tmp_path / "module.py").write_text("x = 1\n")
    monkeypatch.setattr(fix_engine, "identify_files_to_fix", lambda *a, **k: ["module.py"])

    def boom(*args, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(fix_engine, "call_llm", boom)
    repo_git = types.SimpleNamespace(working_dir=str(tmp_path))
    assert fix_engine.verify_already_resolved(str(tmp_path), "bug", {}) == {}
    assert fix_engine._already_resolved_verdict(repo_git, "bug", {}, "o/r:1") == {}


@pytest.mark.parametrize("error,status", [
    ("LmPoolDeferred", "awaiting_local"),
    ("LmPoolDispatchUnknown", "awaiting_local"),
])
def test_landed_fix_precheck_signal_holds_without_fix_generation(monkeypatch, tmp_path, error, status):
    """A pool signal inside the landed-fix pre-check reaches the outer handler and routes the
    issue to a retryable local state with no fix generation, instead of being swallowed as a
    skipped pre-check."""
    import contextlib
    import main  # noqa: F401
    import fix_engine
    import llm_client

    (tmp_path / "module.py").write_text("x = 1\n")
    issue = types.SimpleNamespace(title="bug", body="bug", create_comment=lambda *_: None,
                                  add_to_labels=lambda *_: None, get_comments=lambda: [])
    repo = types.SimpleNamespace(clone_url="https://example.invalid/repo", get_issue=lambda _: issue)
    cloned = types.SimpleNamespace(
        head=types.SimpleNamespace(commit=types.SimpleNamespace(hexsha="a" * 40)),
        git=types.SimpleNamespace(reset=lambda *a: None, clean=lambda *a: None),
        working_dir=str(tmp_path),
        remotes=types.SimpleNamespace(origin=types.SimpleNamespace(set_url=lambda *_: None)),
        config_writer=lambda: contextlib.nullcontext(types.SimpleNamespace(set_value=lambda *a: None)))
    records = {"o/r:1": {"status": "failed", "auto_retries": 1, "_auto_retry_in_flight": True}}
    monkeypatch.setattr(fix_engine, "_claim_issue", lambda *_: True)
    monkeypatch.setattr(fix_engine, "_release_issue", lambda *_: None)
    monkeypatch.setattr(fix_engine, "recompute_issue_counters", lambda: None)
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"GITHUB_TOKEN": "test"})
    monkeypatch.setattr(fix_engine, "Github", lambda *_: types.SimpleNamespace(get_repo=lambda *_: repo))
    monkeypatch.setattr(fix_engine.git.Repo, "clone_from", lambda *a, **k: cloned)
    monkeypatch.setattr(fix_engine, "integration_branch", lambda *a: ("dev", "test"))
    monkeypatch.setattr(fix_engine, "load_processed", lambda: records)
    monkeypatch.setattr(fix_engine, "update_processed", lambda fn: fn(records))
    monkeypatch.setattr(fix_engine, "update_task_state", lambda **kw: None)
    monkeypatch.setattr(fix_engine, "analyze_issue", lambda *_: (True, ""))
    monkeypatch.setattr(fix_engine, "_notify_bug_in_progress", lambda *_: None)
    monkeypatch.setattr(fix_engine, "_bug_report_fix_context", lambda *_: "")
    monkeypatch.setattr(fix_engine, "_module_log_fix_context", lambda *_: "")
    monkeypatch.setattr(fix_engine, "fleet_gate", lambda *a: "")
    monkeypatch.setattr(fix_engine, "_should_precheck_landed_fix", lambda *_: True)
    monkeypatch.setattr(fix_engine, "_landed_fix_commits", lambda *a, **k: [{"sha": "abcdef1234"}])
    monkeypatch.setattr(fix_engine, "_landed_fix_still_applied", lambda *a, **k: (True, 1.0))
    monkeypatch.setattr(fix_engine, "_landed_fix_context", lambda *a, **k: "landed diff")
    monkeypatch.setattr(fix_engine, "identify_files_to_fix", lambda *a, **k: ["module.py"])

    def stop(*args, **kwargs):
        raise getattr(llm_client, error)("local request")

    monkeypatch.setattr(fix_engine, "call_llm", stop)
    calls = []
    monkeypatch.setattr(fix_engine, "apply_ai_fix", lambda *a, **k: calls.append("generate") or "{}")
    fix_engine.process_single_issue("o/r", 1)
    assert calls == []
    assert records["o/r:1"]["status"] == status


def _stub_review_fix(monkeypatch, config, ladder, seen, behaviours):
    """Wire fix_engine.review_fix to a fake panel; ``behaviours`` maps model -> vote/exception/None."""
    import main  # noqa: F401
    import fix_engine

    cloud = {"key": ("cloud", "", "model"), "provider": "cloud", "model": "cloud"}
    monkeypatch.setattr(fix_engine, "load_config", lambda: config)
    monkeypatch.setattr(fix_engine, "_review_ladder", lambda *a, **k: (
        {"filters": fix_engine._lm_review_filters(config), "frontier": cloud, "pass_confidence": 0.9}
        if ladder else None))
    monkeypatch.setattr(fix_engine, "_select_review_panel", lambda *a, **k: [cloud])
    monkeypatch.setattr(fix_engine, "_progress", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "reviewer_prompt", lambda *a: "review")

    def vote(reviewer, *args, **kwargs):
        model = reviewer["candidate"]["model"]
        seen.append(model)
        result = behaviours.get(model, "Approve")
        if isinstance(result, Exception):
            raise result
        if result is None:
            return None, reviewer["name"]
        return {"reviewer": reviewer["name"], "verdict": result, "confidence": 0.95}, None

    monkeypatch.setattr(fix_engine, "_reviewer_vote", vote)
    return fix_engine


@pytest.mark.parametrize("ladder", [True, False])
def test_both_lm_seats_run_before_the_cloud_reviewer(monkeypatch, ladder):
    """Ladder or fallback, Qwen then DeepSeek vote before the frontier, which still decides."""
    seen = []
    fe = _stub_review_fix(monkeypatch, {}, ladder, seen, {})
    assert fe.review_fix(None, "issue", {}, diff_override="diff")["verdict"] == "Approve"
    assert seen == ["lm:review", "lm:review_deep", "cloud"]


@pytest.mark.parametrize("ladder", [True, False])
@pytest.mark.parametrize("first,expected_seen,status", [
    (None, ["lm:review"], "queue_for_retry"),
    ("invalid", ["lm:review"], "queue_for_retry"),
    ("reject", ["lm:review"], "queue_for_retry"),
    ("Reject", ["lm:review"], None),
])
def test_first_lm_seat_no_verdict_or_reject_never_calls_cloud(
        monkeypatch, ladder, first, expected_seen, status):
    """No verdict queues with an explicit reason; a Reject returns its critique; neither pays for cloud."""
    seen = []
    fe = _stub_review_fix(monkeypatch, {}, ladder, seen, {"lm:review": first})
    result = fe.review_fix(None, "issue", {}, diff_override="diff")
    assert seen == expected_seen
    if status:
        assert result["status"] == status and result["reason"].startswith("local_reviewer_failed")
    else:
        assert result["verdict"] == "Reject" and result["ladder_stage"] == "filter"


@pytest.mark.parametrize("ladder", [True, False])
def test_second_lm_seat_failure_never_calls_cloud(monkeypatch, ladder):
    """Every preceding LM seat needs a valid vote: a DeepSeek failure blocks the cloud reviewer."""
    seen = []
    fe = _stub_review_fix(monkeypatch, {}, ladder, seen, {"lm:review_deep": None})
    result = fe.review_fix(None, "issue", {}, diff_override="diff")
    assert seen == ["lm:review", "lm:review_deep"]
    assert result["status"] == "queue_for_retry" and "lm:review_deep" in result["reason"]


@pytest.mark.parametrize("ladder", [True, False])
@pytest.mark.parametrize("error,status", [
    ("LmPoolDeferred", "awaiting_local"),
    ("LmPoolDispatchUnknown", "dispatch_outcome_unknown"),
    ("LmPoolUnavailable", "local_unavailable"),
])
def test_lm_busy_unknown_unavailable_keep_their_status_without_cloud(monkeypatch, ladder, error, status):
    """Busy, unknown-dispatch and unavailable pool signals keep distinct statuses and skip cloud."""
    import llm_client

    seen = []
    fe = _stub_review_fix(monkeypatch, {}, ladder, seen, {"lm:review": getattr(llm_client, error)("x")})
    assert fe.review_fix(None, "issue", {}, diff_override="diff")["status"] == status
    assert seen == ["lm:review"]


@pytest.mark.parametrize("ladder", [True, False])
@pytest.mark.parametrize("mapping", [{}, {"other": "other"}])
def test_missing_lm_review_mapping_blocks_without_cloud(monkeypatch, ladder, mapping):
    """No mapped review/review_deep task: local_unavailable, never a cloud approval."""
    seen = []
    fe = _stub_review_fix(monkeypatch, {"lm_llm_tasks": mapping}, ladder, seen, {})
    result = fe.review_fix(None, "issue", {}, diff_override="diff")
    assert result["status"] == "local_unavailable"
    assert seen == []


def _real_vote_review_fix(monkeypatch, ladder, local_reply):
    """review_fix wired to the REAL _reviewer_vote; the first LM seat replies ``local_reply``.

    Returns (fix_engine, models that were asked)."""
    import fix_engine

    real_vote = fix_engine._reviewer_vote
    asked = []
    fe = _stub_review_fix(monkeypatch, {}, ladder, [], {})
    monkeypatch.setattr(fe, "_reviewer_vote", real_vote)

    def turn(prompt, system, candidate, *a, **k):
        """Fake model call: the first LM seat gets ``local_reply``, everyone else a clean Approve."""
        asked.append(candidate["model"])
        if candidate["model"] == "lm:review":
            return local_reply
        return '{"verdict":"Approve","confidence":0.95,"critique":"ok"}'

    monkeypatch.setattr(fe, "_run_reviewer_turn", turn)
    return fe, asked


@pytest.mark.parametrize("ladder", [True, False])
@pytest.mark.parametrize("confidence", [
    "", '"confidence": "high",', '"confidence": null,', '"confidence": true,', '"confidence": NaN,',
    '"confidence": Infinity,', '"confidence": -Infinity,', '"confidence": -1,', '"confidence": 101,',
    '"confidence": "1e999",',
])
@pytest.mark.parametrize("verdict", ["Approve", "Reject"])
def test_invalid_local_confidence_queues_before_cloud(monkeypatch, ladder, confidence, verdict):
    """A local filter with a missing/non-numeric/NaN/infinite/out-of-range confidence is no vote at all."""
    reply = '{"verdict": "%s", %s "critique": "c"}' % (verdict, confidence)
    fe, asked = _real_vote_review_fix(monkeypatch, ladder, reply)
    result = fe.review_fix(None, "issue", {}, diff_override="diff")
    assert result["status"] == "queue_for_retry" and result["reason"].startswith("local_reviewer_failed")
    assert asked == ["lm:review"]


@pytest.mark.parametrize("ladder", [True, False])
@pytest.mark.parametrize("confidence", ["0", "0.0", "0.5", "0.95", "95", "100", '"95"', '"0.9"'])
def test_valid_local_approve_confidence_still_reaches_cloud(monkeypatch, ladder, confidence):
    """Zero, fractional, percent-style and numeric-string confidences stay accepted."""
    reply = '{"verdict": "Approve", "confidence": %s, "critique": "c"}' % confidence
    fe, asked = _real_vote_review_fix(monkeypatch, ladder, reply)
    assert fe.review_fix(None, "issue", {}, diff_override="diff")["verdict"] == "Approve"
    assert asked == ["lm:review", "lm:review_deep", "cloud"]


@pytest.mark.parametrize("ladder", [True, False])
def test_valid_local_reject_with_zero_confidence_is_a_reject(monkeypatch, ladder):
    """A well-formed Reject (even at confidence 0) still ends the pass with its critique."""
    reply = '{"verdict": "Reject", "confidence": 0, "critique": "bad"}'
    fe, asked = _real_vote_review_fix(monkeypatch, ladder, reply)
    result = fe.review_fix(None, "issue", {}, diff_override="diff")
    assert result["verdict"] == "Reject" and result["ladder_stage"] == "filter"
    assert asked == ["lm:review"]


@pytest.mark.parametrize("ladder", [True, False])
def test_invalid_local_confidence_keeps_pool_exception_statuses(monkeypatch, ladder):
    """The confidence check must not swallow a distinct LM pool signal raised by the real vote."""
    import llm_client

    fe, asked = _real_vote_review_fix(monkeypatch, ladder, "")

    def busy(*a, **k):
        """Fake model call: the pool is busy."""
        asked.append("busy")
        raise llm_client.LmPoolDeferred("x")

    monkeypatch.setattr(fe, "_run_reviewer_turn", busy)
    assert fe.review_fix(None, "issue", {}, diff_override="diff")["status"] == "awaiting_local"


def test_frontier_below_bar_still_rejects_after_lm_approval(monkeypatch):
    """LM approvals never lower the frontier bar: a 0.85 cloud Approve is a Reject."""
    fe = _stub_review_fix(monkeypatch, {}, True, [], {})
    monkeypatch.setattr(fe, "_reviewer_vote", lambda r, *a, **k: (
        {"reviewer": r["name"], "verdict": "Approve",
         "confidence": 0.85 if r["candidate"]["model"] == "cloud" else 0.99}, None))
    assert fe.review_fix(None, "issue", {}, diff_override="diff")["verdict"] == "Reject"


def test_reviewer_vote_never_escalates_to_openrouter(monkeypatch):
    """A failed review call retries on a non-OpenRouter cloud model, or the same seat."""
    import main  # noqa: F401
    import fix_engine
    import time

    openrouter = {"key": ("openrouter", "", "x"), "provider": "openrouter", "model": "gpt-5.6-sol",
                  "available": True}
    monkeypatch.setattr(fix_engine.llm_client, "_enumerate_candidates", lambda cfg: [openrouter])
    monkeypatch.setattr(fix_engine, "_panel_allowlist", lambda cfg: ["gpt-5.6-sol"])
    assert fix_engine._cloud_frontier_fallback(set(), {}) is None

    used = []

    def run(prompt, system, candidate, *a, **k):
        used.append(candidate["provider"])
        if len(used) == 1:
            raise RuntimeError("boom")
        return '{"verdict":"Approve","confidence":0.95,"critique":"ok"}'

    monkeypatch.setattr(fix_engine, "_run_reviewer_turn", run)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    seat = {"name": "local", "candidate": {"provider": "lm", "key": ("lm", "", "q"), "model": "lm:review"}}
    fix_engine._reviewer_vote(seat, "p", None, None, None, None, {})
    assert used == ["lm", "lm"]
    # Cloud seat with an OpenRouter sibling in the panel and no allowlist: still not chosen.
    used.clear()
    monkeypatch.setattr(fix_engine, "_panel_allowlist", lambda cfg: [])
    cloud = {"key": ("cloud", "", "c"), "provider": "cloud", "model": "c"}
    fix_engine._reviewer_vote({"name": "c", "candidate": cloud}, "p", None, None, None, None, {},
                              panel_candidates=[cloud, openrouter])
    assert used == ["cloud", "cloud"]


# Candidate shapes that reach OpenRouter, and controls that must not be classified as it.
_OR_URLS = ["https://openrouter.ai/api/v1", "HTTPS://OpenRouter.AI/api/v1", "https://api.openrouter.ai/v1",
            "openrouter.ai/api/v1"]
_NOT_OR_URLS = ["https://openrouter.ai.evil.example/v1", "https://notopenrouter.ai/v1",
                "https://example.com/openrouter.ai/v1", "https://api.openai.com/v1", "", None]


@pytest.mark.parametrize("url", _OR_URLS)
def test_openai_compatible_openrouter_url_is_classified(ns, url):
    """provider=openai with an OpenRouter base_url is OpenRouter; the host match is case-insensitive."""
    assert ns["_is_openrouter_candidate"]({"provider": "openai", "base_url": url})
    assert ns["_is_openrouter_candidate"]({"provider": "openrouter"})


@pytest.mark.parametrize("url", _NOT_OR_URLS)
def test_non_openrouter_url_is_not_classified(ns, url):
    """Suffix spoofs, path mentions and ordinary endpoints are not OpenRouter."""
    assert not ns["_is_openrouter_candidate"]({"provider": "openai", "base_url": url})


@pytest.mark.parametrize("url,expected", [("https://openrouter.ai/api/v1", None),
                                          ("https://api.openai.com/v1", "gpt-5.6-sol")])
def test_ladder_frontier_skips_openai_compatible_openrouter(tmp_path, monkeypatch, url, expected):
    """The frontier is never an OpenAI-compatible OpenRouter endpoint; a normal OpenAI one still seats."""
    data = {"review": {"ladder": [], "pass_confidence": 0.9,
                       "frontier": {"anthropic_author": "gpt-5.6-sol", "other_author": "gpt-5.6-sol"}}}
    policy = tmp_path / "model-policy.json"
    policy.write_text(json.dumps(data), encoding="utf-8")
    cand = {**_cand("gpt-5.6-sol"), "provider": "openai", "base_url": url}
    ns2 = _load(lambda cfg: [cand], data)
    monkeypatch.setitem(ns2, "MODEL_POLICY_FILE", str(policy))
    ladder = ns2["_review_ladder"]({}, builder_key="x")
    assert (ladder["frontier"]["model"] if ladder else None) == expected


@pytest.mark.parametrize("url,retried_on", [("https://openrouter.ai/api/v1", ["lm", "lm"]),
                                            ("https://api.openai.com/v1", ["lm", "openai"])])
def test_retry_escalation_skips_openai_compatible_openrouter(monkeypatch, url, retried_on):
    """A failed local review escalates only to a non-OpenRouter cloud model (control: plain OpenAI)."""
    import main  # noqa: F401
    import fix_engine

    cloud = {"key": ("openai", "", "gpt-5.6-sol"), "provider": "openai", "model": "gpt-5.6-sol",
             "base_url": url, "available": True}
    monkeypatch.setattr(fix_engine.llm_client, "_enumerate_candidates", lambda cfg: [cloud])
    monkeypatch.setattr(fix_engine, "_panel_allowlist", lambda cfg: ["gpt-5.6-sol"])
    monkeypatch.setattr(fix_engine.time, "sleep", lambda _: None)
    used = []

    def run(prompt, system, candidate, *a, **k):
        used.append(candidate["provider"])
        if len(used) == 1:
            raise RuntimeError("boom")
        return '{"verdict":"Approve","confidence":0.95,"critique":"ok"}'

    monkeypatch.setattr(fix_engine, "_run_reviewer_turn", run)
    seat = {"name": "local", "candidate": {"provider": "lm", "key": ("lm", "", "q"), "model": "lm:review"}}
    fix_engine._reviewer_vote(seat, "p", None, None, None, None, {})
    assert used == retried_on
    # Cloud seat whose panel sibling is the OpenRouter-URL candidate, with no allowlist.
    used.clear()
    monkeypatch.setattr(fix_engine, "_panel_allowlist", lambda cfg: [])
    other = {"key": ("cloud", "", "c"), "provider": "cloud", "model": "c", "available": True}
    fix_engine._reviewer_vote({"name": "c", "candidate": other}, "p", None, None, None, None, {},
                              panel_candidates=[other, cloud])
    assert used == (["cloud", "cloud"] if "openrouter" in url else ["cloud", "openai"])


def test_review_filter_override_is_gone_from_ui_config_and_save():
    """The obsolete REVIEW_LADDER_MODELS field is not rendered, defaulted or saved; the others remain."""
    for path in ("templates/index.html", "routes.py", "config_store.py"):
        assert "REVIEW_LADDER_MODELS" not in Path(path).read_text(encoding="utf-8"), path
    html = Path("templates/index.html").read_text(encoding="utf-8")
    assert "Review filter models" not in html
    assert 'name="REVIEW_FRONTIER_FOR_CLAUDE"' in html and 'name="REVIEW_PASS_CONFIDENCE"' in html
    assert "LM pool review filters" in html
    routes = Path("routes.py").read_text(encoding="utf-8")
    assert '"REVIEW_FRONTIER_FOR_CLAUDE", "REVIEW_FRONTIER_FOR_OTHER", "FIX_LADDER_MODELS"' in routes


# ---------------------------------------------------------------------------
# AI spend gate hold: a review that needs a gate-blocked paid reviewer HOLDS
# (status spend_gate_hold) instead of queueing for bounded retries; the held
# fix is parked as awaiting_spend_gate and resumes when the gate reopens.
# ---------------------------------------------------------------------------
def test_spend_gate_hold_seconds(monkeypatch):
    """Hold seconds only when the gate is closed AND a reviewer-eligible candidate is gate-blocked."""
    import main  # noqa: F401  (import order: main before llm_client avoids a cycle)
    import fix_engine

    monkeypatch.setattr(fix_engine.ai_spend, "closed", lambda config: True)
    monkeypatch.setattr(fix_engine.ai_spend, "seconds_left_today", lambda: 4320.0)
    monkeypatch.setattr(fix_engine.llm_client, "_enumerate_candidates", lambda cfg: [
        {"model": "claude-opus-5", "available": False, "unavailable_reason": "spend_gate"}])
    assert fix_engine._spend_gate_hold_seconds({}) == 4320.0
    # Gate open: never hold, whatever the candidates look like.
    monkeypatch.setattr(fix_engine.ai_spend, "closed", lambda config: False)
    assert fix_engine._spend_gate_hold_seconds({}) == 0.0
    # Gate closed, but the blocked candidate failed for another reason: not the gate's doing.
    monkeypatch.setattr(fix_engine.ai_spend, "closed", lambda config: True)
    monkeypatch.setattr(fix_engine.llm_client, "_enumerate_candidates", lambda cfg: [
        {"model": "claude-opus-5", "available": False, "unavailable_reason": "offline"}])
    assert fix_engine._spend_gate_hold_seconds({}) == 0.0
    # Gate closed and blocked, but the model is not a panel reviewer: nothing to hold for.
    monkeypatch.setattr(fix_engine.llm_client, "_enumerate_candidates", lambda cfg: [
        {"model": "gemini-3.5-flash", "available": False, "unavailable_reason": "spend_gate"}])
    assert fix_engine._spend_gate_hold_seconds({}) == 0.0

    def boom(cfg):
        raise RuntimeError("enumeration down")

    monkeypatch.setattr(fix_engine.llm_client, "_enumerate_candidates", boom)
    # Enumeration failure fails open: the old queue_for_retry path stands.
    assert fix_engine._spend_gate_hold_seconds({}) == 0.0


def test_review_fix_holds_when_spend_gate_closed(monkeypatch):
    """The panel's only reviewer-eligible candidate is gate-blocked: HOLD, not queue."""
    import main  # noqa: F401
    import fix_engine

    monkeypatch.setattr(fix_engine, "load_config", lambda: {})
    monkeypatch.setattr(fix_engine, "_review_ladder", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "_select_review_panel", lambda *a, **k: [])
    monkeypatch.setattr(fix_engine.ai_spend, "closed", lambda config: True)
    monkeypatch.setattr(fix_engine.ai_spend, "seconds_left_today", lambda: 1234.0)
    monkeypatch.setattr(fix_engine.llm_client, "_enumerate_candidates", lambda cfg: [
        {"model": "claude-opus-5", "available": False, "unavailable_reason": "spend_gate"}])
    result = fix_engine.review_fix(None, "issue", {}, diff_override="diff")
    assert result["status"] == "spend_gate_hold"
    assert result["reason"] == "ai_spend_gate_closed"
    assert result["retry_after_s"] == 1234.0


def test_spend_gate_hold_parks_and_resumes_the_fix(monkeypatch):
    """A held review parks the fix as awaiting_spend_gate; when the gate reopens the
    saved fix resumes (no regeneration) and the panel runs again."""
    import main  # noqa: F401
    import fix_engine
    import llm_client

    records = {"o/r:1": {"status": "failed", "auto_retries": 0}}
    gate = {"closed": True}
    monkeypatch.setattr(fix_engine.ai_spend, "closed", lambda config: gate["closed"])
    monkeypatch.setattr(fix_engine.ai_spend, "seconds_left_today", lambda: 3600.0)
    generated, parsed = [], []

    def generate(*args, **kwargs):
        generated.append(True)
        kwargs["used_model_out"].update(provider="lm", key=("lm_pool", "", "coding"))
        return "{}"

    def parse(data, *a, **kw):
        parsed.append(data)
        return True, {"marker.py": "x"}, 0.9

    # Phase 1: the gate is closed — the review holds and the fix is parked.
    res = _run_issue_with_fake_pool(
        monkeypatch, records, _hold_issue(), generate,
        review=lambda *a, **kw: {"status": "spend_gate_hold", "reason": "ai_spend_gate_closed"},
        parse=parse)
    assert res[0] is False and "AI spend gate closed" in res[1]
    record = records["o/r:1"]
    assert record["status"] == "awaiting_spend_gate"
    assert record["pending_fix"]["fixes"] == {"marker.py": "x"}
    assert len(generated) == 1

    # Phase 2: still closed — the held issue returns without regenerating or re-reviewing.
    def never(*args, **kwargs):
        pytest.fail("a held issue must not regenerate while the gate is closed")

    res = _run_issue_with_fake_pool(
        monkeypatch, records, _hold_issue(), never,
        review=lambda *a, **kw: pytest.fail("a held issue must not re-review while the gate is closed"))
    assert res[0] is False and "AI spend gate closed" in res[1]
    assert records["o/r:1"]["status"] == "awaiting_spend_gate"

    # Phase 3: the gate reopens — the saved fix resumes and the panel runs again.
    gate["closed"] = False
    generated.clear()
    parsed.clear()

    def gen_stop(*args, **kwargs):
        generated.append(True)
        raise llm_client.LlmHumanEscalationNeeded("test stop")

    res = _run_issue_with_fake_pool(
        monkeypatch, records, _hold_issue(), gen_stop,
        review=lambda *a, **kw: {"verdict": "Reject", "confidence": 0.9, "critique": "bug"},
        parse=parse)
    assert res[0] is False
    assert "marker.py" in parsed[0], "the held fix must resume from pending_fix, not regenerate"
    # The post-rejection regeneration dead-ends and is classified complex_fix
    # (review_rejected): exactly one rotated autonomous attempt regenerates
    # again before the hold for a human.
    assert generated == [True, True]
