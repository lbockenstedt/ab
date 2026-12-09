"""Tests for uncapped progress-gated free/local loops and strict 3-turn cloud cap."""
import fix_progress
import pr_remediate


def test_is_free_provider_classification():
    """Classify OpenRouter :free, LM workers, and local Ollama/LM Studio as free; paid cloud as paid."""
    assert fix_progress.is_free_provider("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free")
    assert fix_progress.is_free_provider("openrouter", "openrouter/free")
    assert fix_progress.is_free_provider("openrouter", "any/model", cost_tier="free")
    assert fix_progress.is_free_provider("lm", "lm:coding")
    assert fix_progress.is_free_provider("lm_pool", "coding")
    assert fix_progress.is_free_provider("ollama", "qwen3.8:27b")
    assert fix_progress.is_free_provider("lmstudio", "local-model")

    assert not fix_progress.is_free_provider("openrouter", "anthropic/claude-opus-5.5")
    assert not fix_progress.is_free_provider("ollama_cloud", "nemotron-3-ultra")
    assert not fix_progress.is_free_provider("anthropic", "claude-opus-5.5")
    assert not fix_progress.is_free_provider("copilot", "gpt-5.6-sol")
    assert not fix_progress.is_free_provider(None, None, None)


def test_free_progress_churns_past_three_rounds_while_improving_and_stops_on_stall():
    """Free/local models keep iterating beyond 3 rounds while making measurable progress."""
    p = fix_progress.FixProgress("issue-free-churn")
    cfg = {"free_stall_limit": 2, "free_max_rounds": 20}

    # 6 improving free rounds across OpenRouter :free and LM workers -> stays free, 0 cloud turns.
    steps = [
        ({"kind": "invalid_json", "detail": "bad json"}, "openrouter", "nvidia/nemotron-3-ultra:free"),
        ({"kind": "syntax", "detail": "syntax error"}, "openrouter", "nvidia/nemotron-3.5-lightning:free"),
        ({"kind": "review_rejected", "detail": "fix edge case"}, "lm", "lm:coding"),
        ({"kind": "tests_failed", "detail": "5 failed, 10 passed"}, "openrouter", "nvidia/nemotron-3-ultra:free"),
        ({"kind": "tests_failed", "detail": "3 failed, 12 passed"}, "openrouter", "nvidia/nemotron-3-ultra:free"),
        ({"kind": "tests_failed", "detail": "1 failed, 14 passed"}, "lm", "lm:coding"),
    ]
    for failure, prov, model in steps:
        p.record(failure, prov, model=model)
        assert p.should_continue_free(cfg) is True
        assert p.cloud_allowed(cfg) is False
    assert p.data["free_attempts"] == 6
    assert p.data["cloud_attempts"] == 0

    # Two consecutive non-improving free rounds -> free stops and cloud is authorized.
    p.record({"kind": "tests_failed", "detail": "1 failed, 14 passed"}, "openrouter", model="nvidia/nemotron-3-ultra:free")
    assert p.should_continue_free(cfg) is True
    assert p.cloud_allowed(cfg) is False
    p.record({"kind": "tests_failed", "detail": "2 failed, 13 passed"}, "lm", model="lm:coding")
    assert p.should_continue_free(cfg) is False
    assert p.cloud_allowed(cfg) is True


def test_free_progress_safety_fuse_stops_runaway_at_max_rounds():
    """Safety fuse (default 20) halts free loops even if each step appears to improve."""
    p = fix_progress.FixProgress("issue-fuse")
    cfg = {"free_stall_limit": 2, "free_max_rounds": 4}
    for n in (10, 8, 6, 4):
        p.record({"kind": "tests_failed", "detail": f"{n} failed"}, "openrouter", model="nvidia/nemotron-3-ultra:free")
    assert p.data["free_attempts"] == 4
    assert p.should_continue_free(cfg) is False


def test_pr_remediate_strict_three_turn_cloud_cap_and_free_rounds_uncharged():
    """Premium/rework cannot exceed 3 cloud turns, while free rounds never consume cloud turns."""
    cfg = {"pr_auto_remediate_enabled": True, "pr_auto_remediate_max_attempts": 3,
           "pr_remediate_target_score": 0.95, "pr_remediate_premium_attempts": 1}

    # Turn 2 -> 3 (attempts=2): premium turn is available INSIDE the 3-turn cap.
    rec_turn2 = {"panel_verdict": "Reject", "panel_confidence": 0.7, "remediation_attempts": 2,
                 "premium_attempts": 0, "head": "abc123"}
    assert pr_remediate.premium_turn_available(rec_turn2, cfg) is True
    pending, _ = pr_remediate.remediation_pending(rec_turn2, cfg)
    assert pending is True

    # At attempts=3: HARD STOP even with premium_attempts=0 and rework_limit unused.
    rec_spent = {"panel_verdict": "Reject", "panel_confidence": 0.7, "remediation_attempts": 3,
                 "premium_attempts": 0, "remediation_reworks": 0, "head": "abc123"}
    assert pr_remediate.premium_turn_available(rec_spent, cfg) is False
    pending, reason = pr_remediate.remediation_pending(rec_spent, cfg)
    assert pending is False
    assert "exhausted" in reason

    # Many free/local remediation rounds (e.g. 8) do NOT exhaust the 3-turn cloud cap.
    rec_free = {"panel_verdict": "Reject", "panel_confidence": 0.7, "remediation_attempts": 0,
                "local_remediation_attempts": 8, "head": "abc123"}
    pending, _ = pr_remediate.remediation_pending(rec_free, cfg)
    assert pending is True

    # Free safety fuse (default 20) stops runaway free oscillation even at 0 cloud turns.
    rec_fuse = {"panel_verdict": "Reject", "panel_confidence": 0.7, "remediation_attempts": 0,
                "local_remediation_attempts": 20, "head": "abc123"}
    pending, reason = pr_remediate.remediation_pending(rec_fuse, cfg)
    assert pending is False
    assert "safety limit" in reason


def test_can_continue_stops_free_only_loop_and_enforces_fuse_even_when_cloud_allowed():
    """Free-only / closed-spend-gate loops terminate cleanly instead of spinning forever."""
    cfg = {"fix_frontier_last_attempt": True, "free_stall_limit": 2, "free_max_rounds": 20}

    # Case 1: Free-only setup (every attempt answered by free provider, never improving).
    # Round 1 (stagnant) -> continue free; Round 2 (stagnant) -> cloud_allowed=True (1 try);
    # Round 3 (still answered by free, stagnant) -> STOP immediately (never spins to 20 or infinity).
    p = fix_progress.FixProgress("free-only-stagnant")
    rounds = 0
    while p.can_continue(cfg, cloud_attempts=0, max_cloud_attempts=3):
        rounds += 1
        assert rounds <= 5, "free-only loop failed to terminate"
        p.record({"kind": "tests_failed", "detail": "2 failed"}, "openrouter",
                 model="nvidia/nemotron-3-ultra-550b-a55b:free")
    assert rounds == 3
    assert p.data["free_attempts"] == 3
    assert p.cloud_allowed(cfg) is True
    assert p.can_continue(cfg, cloud_attempts=0, max_cloud_attempts=3) is False

    # Case 2: Post-unlock free fallback that DOES improve resets stagnation and keeps progressing.
    p_imp = fix_progress.FixProgress("free-recovers")
    p_imp.record({"kind": "tests_failed", "detail": "5 failed"}, "lm", model="lm:coding")
    p_imp.record({"kind": "tests_failed", "detail": "5 failed"}, "lm", model="lm:coding")
    assert p_imp.cloud_allowed(cfg) is True
    assert p_imp.can_continue(cfg, cloud_attempts=0, max_cloud_attempts=3) is True
    p_imp.record({"kind": "tests_failed", "detail": "2 failed"}, "openrouter",
                 model="nvidia/nemotron-3-ultra-550b-a55b:free")
    assert p_imp.cloud_allowed(cfg) is False
    assert p_imp.can_continue(cfg, cloud_attempts=0, max_cloud_attempts=3) is True

    # Case 3: Unconditional free_max_rounds fuse stops even when cloud_allowed is True.
    cfg_small_fuse = {"fix_frontier_last_attempt": True, "free_stall_limit": 2, "free_max_rounds": 4}
    p_fuse = fix_progress.FixProgress("fuse-while-cloud-allowed")
    p_fuse.record({"kind": "invalid_json", "detail": "bad"}, "lm", model="lm:coding")
    p_fuse.record({"kind": "syntax", "detail": "syntax"}, "lm", model="lm:coding")
    p_fuse.record({"kind": "syntax", "detail": "syntax"}, "lm", model="lm:coding")
    p_fuse.record({"kind": "syntax", "detail": "syntax"}, "lm", model="lm:coding")
    assert p_fuse.data["free_attempts"] == 4
    assert p_fuse.cloud_allowed(cfg_small_fuse) is True
    assert p_fuse.free_fuse_reached(cfg_small_fuse) is True
    assert p_fuse.can_continue(cfg_small_fuse, cloud_attempts=0, max_cloud_attempts=3) is False

    # Case 4: Cloud turns work up to 3, then hard stop; spend gate closing mid-cloud also stops cleanly.
    p_cloud = fix_progress.FixProgress("cloud-then-gate-closes")
    p_cloud.record({"kind": "tests_failed", "detail": "3 failed"}, "lm", model="lm:coding")
    p_cloud.record({"kind": "tests_failed", "detail": "3 failed"}, "lm", model="lm:coding")
    assert p_cloud.can_continue(cfg, cloud_attempts=0, max_cloud_attempts=3) is True
    p_cloud.record({"kind": "tests_failed", "detail": "3 failed"}, "anthropic", model="claude-opus-5.5")
    assert p_cloud.can_continue(cfg, cloud_attempts=1, max_cloud_attempts=3) is True
    assert p_cloud.can_continue(cfg, cloud_attempts=3, max_cloud_attempts=3) is False
    # Spend gate closes on turn 2 and falls back to a non-improving free reply -> stops cleanly.
    p_cloud.record({"kind": "tests_failed", "detail": "3 failed"}, "lm", model="lm:coding")
    assert p_cloud.can_continue(cfg, cloud_attempts=1, max_cloud_attempts=3) is False
