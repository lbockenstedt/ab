"""pr_remediate must never run on a private copy of the PR review state.

Importing model_selection before main hits an import cycle that makes
``from app_state import ...`` in pr_remediate fail. Each case runs in a fresh
interpreter, because the order is decided by what was imported first and the
shared pytest process cannot reproduce it."""
import json
import os
import subprocess
import sys
import textwrap

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_PROBE = textwrap.dedent('''
    import json, os, sys
    {imports}
    import pr_remediate, pr_review, app_state

    writes, fixes = [], []
    store_file = os.environ["PR_PROBE_STORE"]
    app_state.save_pr_reviews = lambda *a, **k: writes.append(a)
    import config_store
    config_store.PR_REVIEWS_FILE = store_file
    import pr_state_owner
    lock_dir = os.path.join(os.path.dirname(store_file), "owner")
    os.mkdir(lock_dir)
    assert pr_state_owner.claim_primary(os.path.join(lock_dir, "ab.workers.lock"))
    pr_state_owner.activate()  # an owning process: the only refusal left is the state binding

    class Repo:
        full_name = "o/r"
    class Pr:
        number = 1
        draft = merged = False
        state = "open"
        head = type("H", (), {{"sha": "h1", "ref": "feat"}})()
        def get_files(self): fixes.append("files"); return []
        def create_issue_comment(self, *a): writes.append("comment")
        def edit(self, **k): writes.append("edit")

    out = {{"bound": pr_remediate._STATE_BOUND,
           "shared": pr_remediate.state is app_state.state
                     and pr_remediate._task_state_lock is app_state._task_state_lock}}
    outcome = {{}}
    out["auto"] = list(pr_remediate.maybe_auto_remediate(None, Repo(), Pr(), {{}}, outcome=outcome))
    out["indeterminate"] = bool(outcome.get("indeterminate"))
    out["direct"] = list(pr_remediate.auto_remediate_pr(
        None, Repo(), Pr(), {{}}, fix_fn=lambda *a, **k: fixes.append("fix") or (True, "x")))
    try:
        pr_remediate._review_transaction("o/r", 1, lambda cur: ({{"x": 1}}, None))
        out["transaction"] = "ran"
    except pr_remediate.ReviewSaveError as exc:
        out["transaction"] = "refused"
    # The merge gate: the wrapper pr_review uses must defer.
    out["defer"] = pr_review._maybe_auto_remediate(None, Repo(), Pr(), {{}})
    out["fixes"], out["writes"] = fixes, [w for w in writes]
    out["store_exists"] = os.path.exists(store_file)
    print("RESULT" + json.dumps(out, default=str))
''')


def _probe(tmp_path, imports):
    """Run the probe in a fresh interpreter; return its decoded RESULT dict."""
    env = dict(os.environ, AB_DISABLE_WORKERS="1", PYTHONPATH=ROOT,
               PR_PROBE_STORE=str(tmp_path / "pr_reviews.json"))
    done = subprocess.run([sys.executable, "-c", _PROBE.format(imports=imports)], cwd=ROOT,
                          env=env, capture_output=True, text=True, timeout=120)
    lines = [ln for ln in done.stdout.splitlines() if ln.startswith("RESULT")]
    assert lines, done.stdout[-2000:] + done.stderr[-2000:]
    return json.loads(lines[-1][len("RESULT"):])


def test_model_selection_first_fails_closed_and_defers_the_merge(tmp_path):
    out = _probe(tmp_path, "from model_selection import LlmRequirements\nimport pr_remediate\nimport main")
    assert out["bound"] is False and out["shared"] is False
    assert out["auto"][0] is False and "unavailable" in out["auto"][1]
    assert out["indeterminate"] is True, "an unverifiable state must defer the merge"
    assert out["direct"][0] is False and "unavailable" in out["direct"][1]
    assert out["transaction"] == "refused"
    assert out["defer"] is True
    assert out["fixes"] == [] and out["writes"] == []
    assert out["store_exists"] is False, "the real review store was never written"


def test_main_first_shares_the_state_and_is_not_refused(tmp_path):
    out = _probe(tmp_path, "import main")
    assert out["bound"] is True and out["shared"] is True
    assert "unavailable" not in out["auto"][1] and out["indeterminate"] is False
    assert out["transaction"] == "ran"
    assert "unavailable" not in out["direct"][1]


def test_unbound_module_still_imports_pure_helpers(tmp_path):
    """The guardrail helpers stay usable when the state could not be bound."""
    env = dict(os.environ, AB_DISABLE_WORKERS="1", PYTHONPATH=ROOT)
    code = ("from model_selection import LlmRequirements\n"
            "import pr_remediate\n"
            "assert not pr_remediate._STATE_BOUND\n"
            "assert callable(pr_remediate.check_pr_guardrails)\n"
            "print('OK')")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)
    assert "OK" in done.stdout, done.stderr[-2000:]


def test_transaction_refuses_when_the_store_import_fails_after_binding(monkeypatch):
    """A bound module whose lazy store import fails must not succeed in memory only."""
    import builtins
    import pr_remediate
    rec = {"head": "h1"}
    monkeypatch.setitem(pr_remediate.state, "pr_reviews", {"o/r#1": rec})
    real_import, decided = builtins.__import__, []

    def failing_import(name, *args, **kwargs):
        """Fail only the lazy ``import app_state`` made inside the transaction."""
        if name == "app_state":
            raise ImportError("forced")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", failing_import)
    with pytest.raises(pr_remediate.ReviewSaveError, match="unavailable"):
        pr_remediate._review_transaction("o/r", 1, lambda cur: (decided.append(cur), ({"x": 1}, "ok"))[1])
    assert decided == [] and rec == {"head": "h1"}
