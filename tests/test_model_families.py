"""Model family wildcards (model_families.py) — the matcher behind the
Settings -> Models & Ladders rebuild.

Pinned, in order of how badly each would bite:

1. BACKWARD COMPATIBILITY. Exact model ids and existing globs in config.json
   must keep resolving exactly as before; a family tick may only WIDEN
   matching for patterns that end in "*", never reinterpret an old value.
2. ONE FAMILY TICK COVERS THE OVERLAPPING MODELS. "Nemotron*" has to select
   the same family on OpenRouter (:free) and NVIDIA NIM; "Opus*"/"Sonnet*"/
   "Haiku*" the Claude family; "Qwen*"/"Gemma*" the local Ollama models —
   the whole point of the rebuild is that the operator ticks a family once
   instead of every duplicate entry.
3. FAMILY MATCHING IS A TOKEN-BOUNDARY MATCH, NOT A SUBSTRING. "GPT*" must
   not select a model that merely contains "gpt" mid-word.
"""
import model_families as mf


def test_families_include_the_requested_names():
    for name in ("Opus", "Nemotron", "Qwen", "Gemma", "Sonnet", "Haiku"):
        assert name in mf.FAMILIES


def test_family_pattern_renders_the_checkbox_value():
    assert mf.family_pattern("Opus") == "opus*"
    assert mf.family_pattern("nemotron*") == "nemotron*"


def test_exact_ids_and_globs_are_unchanged():
    """Backward compatibility: old config.json values resolve as before."""
    assert mf.pattern_matches("claude-opus-5.6", "claude-opus-5.6")
    assert mf.pattern_matches("claude-opus-5*", "claude-opus-5.6")
    assert mf.pattern_matches("CLAUDE-OPUS-5.6", "claude-opus-5.6")
    assert not mf.pattern_matches("claude-sonnet-5*", "claude-opus-5.6")
    assert not mf.pattern_matches("", "claude-opus-5.6")
    assert not mf.pattern_matches("claude-opus-5.6", "")


def test_a_bare_token_keeps_its_exact_meaning():
    """A pattern without "*" must NOT silently widen to the family: existing
    configs store bare pool-task names ("scout", "coding") and exact ids."""
    assert mf.pattern_matches("scout", "scout")
    assert not mf.pattern_matches("scout", "scout-2")
    assert not mf.pattern_matches("opus", "claude-opus-5.6")


def test_opus_family_wildcard_covers_every_opus_model():
    assert mf.pattern_matches("Opus*", "claude-opus-5.6")
    assert mf.pattern_matches("opus*", "claude-opus-4.1-20260101")
    assert mf.pattern_matches("OPUS*", "claude-opus")
    assert not mf.pattern_matches("Opus*", "claude-sonnet-5.6")


def test_one_family_tick_spans_openrouter_and_nim():
    """The overlapping-models case the rebuild exists for: the same family
    served by two providers needs one tick, not two duplicate entries."""
    assert mf.pattern_matches("Nemotron*", "nvidia/nemotron-3.5-super-vl:free")
    assert mf.pattern_matches("Nemotron*", "nvidia/nemotron-3.5-lightning-30b-a3b")
    assert mf.pattern_matches("nemotron*", "NVIDIA/Nemotron-3-Ultra-550B-A55B")


def test_local_and_claude_families():
    assert mf.pattern_matches("Qwen*", "qwen4:35b-a3b")
    assert mf.pattern_matches("Gemma*", "gemma4:26b-a4b")
    assert mf.pattern_matches("Sonnet*", "claude-sonnet-5.6")
    assert mf.pattern_matches("Haiku*", "claude-haiku-5.5")
    assert mf.pattern_matches("Fable*", "claude-fable-5.2")
    assert mf.pattern_matches("GPT*", "gpt-5.6-terra")
    assert mf.pattern_matches("Claude*", "claude-opus-5.6")


def test_family_matching_is_token_boundary_not_substring():
    assert not mf.family_matches("agptx-1", "GPT")
    assert not mf.family_matches("myqwen-model", "Qwen")
    assert mf.family_matches("claude-opus-5.6", "Opus")   # "-opus-" boundary
    assert mf.family_matches("claude-opus-5.6", "opus*")  # wildcard form too


def test_vendor_pinned_globs_still_match_the_full_id():
    """The registry's openrouter-free-router rule pins the vendor prefix
    ("openrouter/free"): full-id matching must keep working next to the
    stripped-id family matching, or that rule silently stops selecting."""
    assert mf.pattern_matches("openrouter/free", "openrouter/free")
    assert mf.pattern_matches("openrouter/free", "OPENROUTER/Free")
    assert not mf.pattern_matches("openrouter/free", "openrouter/other")
    assert not mf.pattern_matches("gpt-6*", "openrouter/free")
    # The stripped id matches too, exactly as the fix-engine allowlists
    # always have (they match on the id with "vendor/" removed).
    assert mf.pattern_matches("free", "openrouter/free")


def test_which_families_lists_the_display_names():
    fams = mf.which_families("claude-opus-5.6")
    assert "Opus" in fams and "Claude" in fams
    assert "Sonnet" not in fams and "Nemotron" not in fams