"""Settings -> Models & Ladders rebuild: checkboxes only, with model family
wildcards.

Same convention as test_model_registry_ui.py -- the template is read as text
and compared against the shipped constants -- plus the save_settings harness
from test_feature_settings_roundtrip for the round-trip pins.

What these pin, in order of how badly each would bite:

1. THE TWO MODEL-SELECTION CATEGORIES ARE CHECKBOXES ONLY. The free-text
   stage list inputs, the "+ model" button-click toggles and the
   premium_models_extra field are gone; every saved pattern (exact id, glob,
   family wildcard) echoes back through a checked box, so a save triggered
   from any tab cannot silently drop a value the operator set.
2. THE ALL-UNTICKED SEMANTICS SURVIVE. An all-unticked stage posts no
   checkbox values at all; the hidden "_present" marker is what tells "back
   to the default" apart from "an older form never touched this stage".
3. THE MATCHERS RESOLVE FAMILY WILDCARDS FOR EVERY CATEGORY -- stage
   ladders, the premium allowlist, the review-panel/fix allowlists and the
   model registry -- while exact ids and old globs keep working.
"""
import os

import main  # noqa: F401  (loads before routes/config_store: circular import order,
from pathlib import Path
            #               same as test_stage_models.py -- main must be fully
            #               initialized before llm_client/config_store import it)

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TEMPLATE = os.path.join(_HERE, "templates", "index.html")

with open(_TEMPLATE, encoding="utf-8") as fh:
    HTML = fh.read()


# ---- 1. The template is checkboxes only ----------------------------------

def test_template_parses_as_jinja():
    """The new for-blocks must be well-formed markup, or every Settings save
    from the rebuilt tab 500s."""
    import jinja2
    jinja2.Environment().parse(HTML)


def test_stage_ladders_render_checkbox_groups():
    # Family wildcards, exact configured models and saved custom patterns all
    # post under the stage's field name.
    assert 'name="{{ st.field }}" value="{{ f.pattern }}"' in HTML
    assert 'name="{{ st.field }}" value="{{ m.model }}"' in HTML
    assert 'name="{{ st.field }}" value="{{ p.pattern }}"' in HTML
    # The container the "Reset to default" helper unticks.
    assert 'id="stage-boxes-{{ st.stage }}"' in HTML
    # The presence marker that makes all-unticked mean "back to the default".
    assert 'name="{{ st.field }}_present"' in HTML


def test_old_text_inputs_and_button_toggles_are_gone():
    # The free-text stage list input ...
    assert 'id="{{ st.field }}" name="{{ st.field }}"' not in HTML
    # ... the "+ model" button-click toggle and its append-to-input JS ...
    assert "+ {{ m }}" not in HTML
    assert "i.value.replace(" not in HTML
    # ... and the premium free-text field.
    assert 'name="premium_models_extra"' not in HTML


def test_premium_renders_family_and_custom_checkboxes():
    assert "{% for f in premium_family_boxes %}" in HTML
    assert "{% for p in premium_custom_boxes %}" in HTML
    assert 'name="premium_models" value="{{ f.pattern }}"' in HTML
    assert 'name="premium_models" value="{{ p.pattern }}"' in HTML


def test_reset_stage_models_helper_exists():
    assert "window.resetStageModels" in HTML
    assert "resetStageModels('{{ st.stage }}')" in HTML


def test_new_controls_carry_tooltips():
    """check_tooltips.py nags on every new interactive control without a
    title= nearby; the rebuilt boxes are one-per-line so a per-line check is
    exact."""
    for line in HTML.splitlines():
        if ('name="{{ st.field }}" value=' in line
                or 'name="premium_models" value="{{ ' in line):
            assert "title=" in line, f"control without a tooltip: {line.strip()[:90]}"


# ---- 2. Backend wiring ----------------------------------------------------

def test_stage_rows_carry_the_checkbox_groups():
    import routes
    rows = routes._model_stage_rows({"diagnostic_fix_models": ["Opus*", "claude-opus-5"]},
                                    ["claude-opus-5", "scout"])
    fix = rows[1]
    fam = {fb["pattern"]: fb["checked"] for fb in fix["family_boxes"]}
    assert fam["opus*"] is True and fam["sonnet*"] is False
    models = {mb["model"]: mb["checked"] for mb in fix["model_boxes"]}
    assert models["claude-opus-5"] is True and models["scout"] is False
    # Both saved patterns are covered by a family or model box: no duplicate
    # custom box for either.
    assert [cb["pattern"] for cb in fix["custom_boxes"]] == []
    # The untouched identify stage keeps its defaults, rendered as checked
    # custom boxes for the globs and a checked box for the configured pool
    # task, and is not flagged as overridden.
    ident = rows[0]
    assert ident["overridden"] is False
    customs = [cb["pattern"] for cb in ident["custom_boxes"]]
    assert customs == ["claude-sonnet-5.5*", "claude-opus-5*", "claude-opus-6*"]
    assert all(cb["checked"] for cb in ident["custom_boxes"])


def test_save_accepts_checkbox_lists_and_the_historic_string(tmp_path):
    from test_feature_settings_roundtrip import _FakeRequest, _base_pairs, _load_ns, _run
    ns = _load_ns(env_path=str(tmp_path / "ab.env"))
    holder = ns["_config_holder"]

    # Checkbox lists (the new UI): lower-cased, deduped, order preserved.
    holder["config"] = {}
    pairs = _base_pairs() + [
        ("model_stage_diag_fix", "Opus*"), ("model_stage_diag_fix", "scout"),
        ("model_stage_diag_fix", "scout"), ("model_stage_diag_fix_present", "1")]
    _run(ns["save_settings"](_FakeRequest(pairs)))
    assert holder["config"]["diagnostic_fix_models"] == ["opus*", "scout"]
    # The identify stage was not posted: an older/partial form never touches it.
    assert "diagnostic_identify_models" not in holder["config"]

    # The historic comma-separated string still works (API clients, cached pages).
    holder["config"] = {}
    _run(ns["save_settings"](_FakeRequest(
        _base_pairs(model_stage_diag_fix="claude-opus-7*, GPT-6*"))))
    assert holder["config"]["diagnostic_fix_models"] == ["claude-opus-7*", "gpt-6*"]


def test_all_unticked_stage_returns_to_the_default(tmp_path):
    """An all-unticked stage posts no values; only the hidden presence marker
    says the form was submitted -- and then the override clears so the new
    default flows. Without the marker distinction, an older form that never
    rendered the stage would silently erase the operator's list."""
    from test_feature_settings_roundtrip import _FakeRequest, _base_pairs, _load_ns, _run
    ns = _load_ns(env_path=str(tmp_path / "ab.env"))
    holder = ns["_config_holder"]
    holder["config"] = {"diagnostic_fix_models": ["gpt-7*"]}
    # Marker present, no checkboxes: unticked everything -> back to default.
    _run(ns["save_settings"](_FakeRequest(
        _base_pairs() + [("model_stage_diag_fix_present", "1")])))
    assert "diagnostic_fix_models" not in holder["config"]
    # A selection equal to the default clears the override too.
    holder["config"] = {"diagnostic_fix_models": ["gpt-7*"]}
    _run(ns["save_settings"](_FakeRequest(_base_pairs() + [
        ("model_stage_diag_fix", "coding"), ("model_stage_diag_fix", "claude-opus-5*"),
        ("model_stage_diag_fix", "claude-opus-6*"),
        ("model_stage_diag_fix_present", "1")])))
    assert "diagnostic_fix_models" not in holder["config"]


def test_a_form_that_never_renders_the_stage_keeps_the_saved_list(tmp_path):
    from test_feature_settings_roundtrip import _FakeRequest, _base_pairs, _load_ns, _run
    ns = _load_ns(env_path=str(tmp_path / "ab.env"))
    holder = ns["_config_holder"]
    holder["config"] = {"diagnostic_fix_models": ["gpt-7*"]}
    _run(ns["save_settings"](_FakeRequest(_base_pairs())))
    assert holder["config"]["diagnostic_fix_models"] == ["gpt-7*"]


# ---- 3. Every category's matcher resolves family wildcards ----------------

def test_stage_matcher_resolves_family_wildcards():
    import stage_models as sm
    assert sm._allowed("claude-opus-5.6", ("opus*",))
    assert sm._allowed("claude-opus-5.6", ("Opus*",))
    assert not sm._allowed("claude-sonnet-5.6", ("opus*",))
    # Backward compatibility: exact ids and the old globs keep working.
    assert sm._allowed("claude-opus-5.6", ("claude-opus-5*",))
    assert sm._allowed("claude-opus-5.6", ("claude-opus-5.6",))


def test_fix_engine_matcher_resolves_family_wildcards():
    from test_premium_escalation import _fix_engine_ns
    fe = _fix_engine_ns()
    assert fe["_model_allowed"]("claude-opus-5.6", ("opus*",))
    assert fe["_model_allowed"]("nvidia/nemotron-3.5-super-vl:free", ("nemotron*",))
    # The premium allowlist accepts a family tick from the rebuilt UI.
    cfg = {"pr_remediate_premium_model_allowlist": ["Opus*"]}
    assert fe["is_premium_fix_model"]("claude-opus-5.6", cfg) is True
    assert fe["is_premium_fix_model"]("claude-sonnet-5.6", cfg) is False


def test_registry_rule_matching_resolves_family_wildcards():
    import model_registry
    rules = [{"provider": "anthropic", "match": "Opus*", "id": "opus-family"}]
    cfg = {"model_registry": rules}
    assert model_registry.find_matching_rules("anthropic", "claude-opus-5.6", cfg) == rules
    assert model_registry.find_matching_rules("ANTHROPIC", "Claude-Opus-5.6", cfg) == rules
    assert model_registry.find_matching_rules("anthropic", "claude-sonnet-5.6", cfg) == []
    # A family tick spans the vendor prefix: the same Nemotron family on NIM.
    nim = [{"provider": "nvidia", "match": "nemotron*", "id": "n"}]
    assert model_registry.find_matching_rules(
        "nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b", {"model_registry": nim}) == nim


def test_settings_page_computes_premium_checkbox_groups():
    """The GET-side computation of the premium family/custom boxes, extracted
    from settings_page by name (statement-level convention of
    test_llm_credential_redaction): a family tick in the allowlist checks its
    box, and saved globs echo back as checked custom boxes instead of the old
    free-text field."""
    import ast
    import model_families
    src = Path("routes.py").read_text()
    tree = ast.parse(src)
    seg = next(n for n in tree.body
               if isinstance(n, ast.AsyncFunctionDef) and n.name == "settings_page")
    want = ("premium_family_boxes", "_prem_family_pats", "premium_custom_boxes")
    ns = {"_mf": model_families, "model_families": model_families,
          "_premium_patterns": ["claude-fable-*", "gpt-6*", "opus*"],
          "premium_models_set": {"claude-fable-5.1", "claude-opus-5"},
          "_prem_model_names": {"claude-fable-5.1", "claude-opus-5"}}
    found = set()
    for node in seg.body:  # source order: the boxes build on each other
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", "") in want for t in node.targets):
            exec(compile(ast.Module([node], []), "routes.py", "exec"), ns)
            found.add(node.targets[0].id)
    assert found == set(want), sorted(set(want) - found)
    fam = {fb["pattern"]: fb["checked"] for fb in ns["premium_family_boxes"]}
    assert fam["opus*"] is True and fam["sonnet*"] is False
    # "claude-fable-*" and "gpt-6*" are not configured models nor families:
    # they echo back as checked boxes; "opus*" is the family box, not both.
    assert [cb["pattern"] for cb in ns["premium_custom_boxes"]] == [
        "claude-fable-*", "gpt-6*"]


def test_registry_vendor_pinned_router_rule_still_matches():
    """Regression pin: the shipped openrouter-free-router rule pins the vendor
    prefix in its match glob; full-id matching survives the family-wildcard
    rebuild."""
    import model_registry
    rules = [{"provider": "openrouter", "match": "openrouter/free", "id": "or-router"}]
    assert model_registry.find_matching_rules(
        "openrouter", "openrouter/free", {"model_registry": rules}) == rules
    # The same rule in the SHIPPED defaults keeps selecting its model.
    assert model_registry.find_matching_rules("openrouter", "openrouter/free", {})


def test_normalize_model_patterns_canonicalizes_for_storage():
    import model_families
    from config_store import normalize_model_patterns as nmp
    # The canonical home is model_families (cycle-free); config_store and main
    # re-export the SAME object, and save_settings imports it from there so the
    # AST-extraction harnesses never trip config_store -> main -> llm_client.
    assert nmp is model_families.normalize_model_patterns
    assert nmp(None) == ()
    assert nmp("") == ()
    assert nmp("Opus*, gpt-6*, opus*") == ("opus*", "gpt-6*")
    assert nmp(["Opus*", "GPT-6*"]) == ("opus*", "gpt-6*")
    # Exact ids pass through unchanged (backward compatibility).
    assert nmp("claude-opus-5.6") == ("claude-opus-5.6",)