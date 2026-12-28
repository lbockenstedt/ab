"""Model family wildcards: one checkbox that covers a whole model family.

Settings -> Models & Ladders lets the operator tick model categories (the
premium escalation tier, the diagnostic-stage ladders). The same family ships
under several endpoints -- "Nemotron" exists on OpenRouter (``:free``) and on
NVIDIA NIM, "Qwen"/"Gemma" on local Ollama, "Opus"/"Sonnet"/"Haiku" on Claude
-- so ticking every duplicate entry is both tedious and silently wrong the
day a new variant appears. A family wildcard ("Opus*", "Nemotron*") covers
every current and future model of that family with a single tick.

Matching rules (``pattern_matches``), in order:

1. **Exact / glob (backward compatible).** The pattern is matched, via
   fnmatch and case-insensitively, against the FULL model id first (a
   registry rule may pin the ``vendor/`` prefix, e.g. the ``openrouter/free``
   router rule) and then against the id with that prefix removed -- exactly
   as before. Existing exact model ids and globs such as
   ``claude-opus-5*`` in config.json keep working unchanged.
2. **Family wildcard (new).** A pattern whose trailing ``*`` is stripped to a
   bare family token ("Opus*" -> "opus", or the bare name "Opus") matches when
   the token appears at a boundary in the model id: as a prefix, or after a
   ``-``/``_``/``:``/``.`` separator and followed by a digit or another
   separator or the end. So ``Opus*`` covers ``claude-opus-5.6`` and
   ``claude-opus-4.1-20260101``, ``Nemotron*`` covers both
   ``nvidia/nemotron-3.5-super-vl:free`` and
   ``nvidia/nemotron-3.5-lightning-30b-a3b``, and ``GPT*`` never matches a
   model that merely contains "gpt" mid-word.

This module imports nothing from the repository, so every matcher
(stage_models, fix_engine, model_registry, config_store, routes) can use it
without import cycles.
"""
import fnmatch
import re

#: The model families offered as wildcard checkboxes in Settings -> Models &
#: Ladders. Order is display order; the list is a superset of every family the
#: fleet currently routes (Claude family, NVIDIA/OpenRouter Nemotron, local
#: Qwen/Gemma, and the common cloud families).
FAMILIES = (
    "Opus",
    "Sonnet",
    "Haiku",
    "Fable",
    "Claude",
    "Nemotron",
    "Qwen",
    "Gemma",
    "GPT",
    "Llama",
    "DeepSeek",
    "Mistral",
    "Gemini",
    "Grok",
)

#: A family token must sit at a boundary like this: start of the name, or
#: after a separator, and be followed by a digit, another separator or the end.
#: The trailing boundary is a LOOKAHEAD -- a consuming group would eat the
#: separator and skip the token that follows it.
_BOUNDARY_RE = re.compile(r"(?:^|[-_:.])(?P<fam>[a-z0-9]+)(?=$|[-_:.0-9])")


def normalize_model(model):
    """Lower-case a model id and drop any leading ``vendor/`` prefix.

    ``nvidia/nemotron-3.5-super-vl:free`` -> ``nemotron-3.5-super-vl:free``.
    """
    return str(model or "").strip().lower().split("/")[-1]


def family_pattern(family):
    """The wildcard checkbox value for a family: ``Opus`` -> ``opus*``."""
    return str(family or "").strip().lower().rstrip("*") + "*"


def normalize_model_patterns(value):
    """Canonicalize a model-pattern list for config storage.

    Settings -> Models & Ladders saves model categories (the premium
    escalation allowlist, the diagnostic-stage ladders) as checkbox values:
    exact model ids, fnmatch globs and family wildcards ("Opus*", "Nemotron*").
    This helper accepts None, a comma/space-separated string (the historic
    free-text shape, kept for backward compatibility) or any iterable, and
    returns an order-preserving, de-duplicated tuple of trimmed lower-case
    patterns. Wildcards pass through unchanged except for case, so existing
    exact model ids in config.json keep resolving exactly as before.

    This lives here rather than in config_store so save_settings can import
    it WITHOUT dragging in config_store's ``from main import logger``: the
    AST-extraction test harnesses exec save_settings in a namespace where
    main has never been imported, and that chain is a circular-import bomb
    there. config_store re-exports the name for backward compatibility.
    """
    if value is None:
        return ()
    # Every item is split again on commas/whitespace: a historic free-text
    # value can arrive as ONE list element when the form posts it through
    # getlist("claude-opus-7*, GPT-6*" -> ["claude-opus-7*, GPT-6*"]), and
    # checkbox values never contain a comma or space, so splitting is safe.
    items = value if isinstance(value, (list, tuple)) else [value]
    parts = []
    for item in items:
        parts.extend(re.split(r"[,\s]+", str(item)))
    return tuple(dict.fromkeys(p.strip().lower() for p in parts if p and p.strip()))


def family_matches(model, family):
    """True when *model* belongs to the *family* (case-insensitive).

    *family* may be written ``Opus``, ``opus`` or ``opus*``. Matches when the
    family token is a prefix of the normalized model id or appears at a
    ``-``/``_``/``:``/``.`` boundary inside it -- never mid-word.
    """
    fam = str(family or "").strip().lower().rstrip("*").rstrip("-_:.")
    if not fam or not re.fullmatch(r"[a-z0-9]+", fam):
        return False
    m = normalize_model(model)
    if not m:
        return False
    if m.startswith(fam):
        return True
    # Token at a boundary: e.g. "claude-opus-5.6" contains "-opus-" followed
    # by a digit; "nemotron" in "nemotron-3.5..." is a prefix (caught above).
    for match in _BOUNDARY_RE.finditer(m):
        if match.group("fam") == fam:
            return True
    return False


def pattern_matches(pattern, model):
    """True when *pattern* selects *model* (case-insensitive).

    Backward compatible: an exact model id or an fnmatch glob (``claude-opus-5*``)
    matches exactly as it did before family wildcards existed -- against the
    FULL id first (a registry rule may pin the ``vendor/`` prefix, e.g. the
    ``openrouter/free`` router rule), then against the id with the prefix
    removed. New: a family wildcard (``Opus*``) matches every model of that
    family across vendors and endpoints.
    """
    p = str(pattern or "").strip().lower()
    if not p:
        return False
    full = str(model or "").strip().lower()
    if not full:
        return False
    # 1a. Exact id / glob against the full id (the historic behaviour).
    if fnmatch.fnmatchcase(full, p):
        return True
    # 1b. Exact id / glob against the id with any "vendor/" prefix removed.
    m = full.split("/")[-1]
    if fnmatch.fnmatchcase(m, p):
        return True
    # 2. Family wildcard ("Opus*", "opus*"): the family token covers every
    #    model of that family across vendors and endpoints. A BARE token keeps
    #    the historic exact-id meaning (steps 1a/1b already handled it) so
    #    existing config values cannot silently widen.
    if p.endswith("*"):
        return family_matches(model, p)
    return False


def which_families(model):
    """The families (display names) *model* belongs to -- used by the Settings
    page to hint which family checkboxes a configured model falls under."""
    return [f for f in FAMILIES if family_matches(model, f)]