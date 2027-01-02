"""fix_one_pr must retry with accurate feedback, like the issue-fix loop does.

fix_one_pr used to make ONE blind attempt. A parse failure, a skeptical-panel
rejection or a verification failure each returned immediately, and the reason —
which fix_engine already computes precisely (per-call parser reasons, missed
anchors, and the panel's critique) — was flattened into a UI string and
discarded. fix_engine's ISSUE loop has always fed that reason back into
apply_ai_fix(error_context=...); the PR path never did, so every "Fix" click
regenerated the same fix from identical inputs and the panel rejected it again
for the same reason.

pr_review.py can't be imported standalone (circular imports + optional deps), so
these use the codebase's AST-extraction pattern, with fix_one_pr's function-local
imports (git / github / fix_engine) satisfied via sys.modules fakes.
"""
import ast
import sys
import types

import pytest

import fix_failures
# fix_one_pr lazily imports local_requests -> config_store -> `from main import
# logger`, and that cycle only resolves when main is ALREADY fully imported
# (importing the chain cold dies in llm_client with "cannot import name
# 'load_config' from partially initialized module 'main'"). In a full-suite run
# an earlier test file imports main first; importing it here keeps this file
# passing in isolation too. conftest sets AB_DISABLE_WORKERS=1, so no workers
# start.
import main  # noqa: F401,E402
from pathlib import Path


def _extract(path, funcs):
    src = Path(path).read_text(encoding="utf-8")
    segs = []
    for node in ast.parse(src).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in funcs:
            segs.append(ast.get_source_segment(src, node))
    return "\n\n".join(segs)


def _extract_assigns(path, names):
    """Module-level constants the extracted functions close over (_extract
    only lifts functions)."""
    src = Path(path).read_text(encoding="utf-8")
    segs = []
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in names:
            segs.append(ast.get_source_segment(src, node))
    return "\n\n".join(segs)


class _GithubException(Exception):
    """Stand-in for PyGithub's GithubException. fix_one_pr's lazy
    ``import local_requests`` pulls in config_store -> main, which does
    ``from github import Github, GithubException`` against whatever ``github``
    module is in sys.modules at that moment — here the fake below, so the
    fake must carry the name too or the import fails when this file runs in
    isolation."""

    def __init__(self, status, data=None, message=None):
        super().__init__(status, data, message)
        self.status = status


class _Logger:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if name in ("debug", "info", "warning", "error", "exception"):
            return lambda msg, *a: self.calls.append(msg % a if a else msg)
        raise AttributeError(name)


class _Git:
    """Stands in for repo_git.git — records reset/clean so we can prove each
    retry restarts from the PR head rather than a half-applied fix."""

    def __init__(self, rec):
        self.rec = rec

    def checkout(self, *a, **kw):
        self.rec.append(("checkout",) + a)

    def reset(self, *a):
        self.rec.append(("reset",) + a)

    def clean(self, *a):
        self.rec.append(("clean",) + a)

    def add(self, **kw):
        self.rec.append(("add",))


class _RepoGit:
    def __init__(self, rec, head="deadbeef"):
        self.git = _Git(rec)
        self.rec = rec
        self.remotes = types.SimpleNamespace(
            origin=types.SimpleNamespace(set_url=lambda u: None,
                                         push=lambda spec: rec.append(("push", spec))))
        self.index = types.SimpleNamespace(
            commit=lambda msg: rec.append(("commit", msg)))
        self.head = types.SimpleNamespace(commit=types.SimpleNamespace(hexsha=head))


class _PR:
    def __init__(self):
        self.number, self.title, self.body = 7, "t", "b"
        self.merged, self.state = False, "open"
        self.head = types.SimpleNamespace(sha="deadbeef", ref="feature/x")
        self.comments = []

    def get_files(self):
        return [types.SimpleNamespace(filename="a.py")]

    def create_issue_comment(self, body):
        self.comments.append(body)


class _Repo:
    def __init__(self, pr):
        self._pr = pr
        self.clone_url = "https://github.com/o/r.git"

    def get_pull(self, n):
        return self._pr


class FakeHold:
    """Stands in for pr_local_hold: records the marker calls, in memory only."""

    def __init__(self):
        self.calls = []          # ("begin", head) / ("finish", status)
        self.refuse = None       # an exception begin_pr_fix raises
        self.finish_error = None  # an exception finish_pr_fix raises

    def module(self):
        """Return a module object with the two functions fix_one_pr uses."""
        mod = types.ModuleType("pr_local_hold")

        def begin_pr_fix(repo, number, head):
            if self.refuse:
                raise self.refuse
            self.calls.append(("begin", head))
            return "marker-1"

        def finish_pr_fix(repo, number, marker_id, status=None):
            if self.finish_error:
                raise self.finish_error
            self.calls.append(("finish", status))

        mod.begin_pr_fix, mod.finish_pr_fix = begin_pr_fix, finish_pr_fix
        return mod


class Harness:
    """Drives fix_one_pr with scripted per-attempt outcomes."""

    def __init__(self, parse_results, reviews, verify=None, qa=False, max_attempts=3,
                 panel_critique="", desc_fix=(False, "not exercised here")):
        self.panel_critique = panel_critique
        self.desc_fix = desc_fix
        self.desc_fix_calls = []
        self.parse_results = list(parse_results)
        self.reviews = list(reviews)
        self.verify = list(verify or [])
        self.rec = []
        self.hold = FakeHold()
        self.push_error = None   # an exception the push raises (an ambiguous publication)
        self.reviewed = []       # one entry per post-fix re-review
        self.claims = []   # ("claim"|"release", lock id)
        self.pr = _PR()
        self.parse_kw = []   # kwargs each parse_and_apply call received
        self.error_contexts = []   # the feedback handed to each apply_ai_fix call
        self.log = _Logger()
        self.qa = qa
        self.max_attempts = max_attempts

    # -- fix_engine fakes -------------------------------------------------
    def apply_ai_fix(self, repo_path, issue_body, error_context=None, **kw):
        self.error_contexts.append(error_context)
        return "<<fix-%d>>" % len(self.error_contexts)

    def _make_parse_and_apply(self):
        """Return a parser fake that fills caller-owned retry feedback."""
        harness = self

        def parse_and_apply(fix_code, path, *, feedback_out=None, **kw):
            harness.parse_kw.append(kw)
            i = len(harness.error_contexts) - 1
            res = harness.parse_results[min(i, len(harness.parse_results) - 1)]
            if isinstance(res, tuple):
                ok, reason, misses = res
            else:
                ok, reason, misses = res, None, []
            if feedback_out is not None:
                feedback_out.update(last_reason=reason, last_failures=misses, last_raw_prefix="")
            if not ok:
                return False, None, 0.0
            return True, {"a.py": "x"}, 0.9

        return parse_and_apply

    def _push(self, remote, refspec, force=False):
        """Push like the real helper. A configured push error is raised AFTER the remote
        accepts the ref, which is the ambiguous case: the publication happened."""
        remote.push(refspec)
        if self.push_error:
            raise self.push_error

    def review_fix(self, *a, **kw):
        i = len(self.error_contexts) - 1
        return self.reviews[min(i, len(self.reviews) - 1)]

    def verify_fix(self, *a, **kw):
        i = len(self.error_contexts) - 1
        return self.verify[min(i, len(self.verify) - 1)]

    def _fix_pr_description(self, *a, **kw):
        self.desc_fix_calls.append((a, kw))
        return self.desc_fix

    def run(self, extra_config=None, **kw):
        """Run fix_one_pr once with the fakes, then put the real git, github
        and fix_engine modules back. All test files share one pytest process,
        so a fake left in sys.modules would be imported by later tests.
        Subclasses call this rather than _namespace(), so they restore too:
        extra_config is added to fix_one_pr's config, kw is passed to it."""
        saved = {name: sys.modules.get(name)
                 for name in ("fix_engine", "git", "github", "pr_local_hold")}
        try:
            ns = self._namespace()
            config = {"qa_enabled": self.qa, "pr_fix_max_attempts": self.max_attempts,
                      "GITHUB_TOKEN": "tok", **(extra_config or {})}
            return ns["fix_one_pr"]("o/r", 7, config=config, **kw)
        finally:
            for name, mod in saved.items():
                if mod is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = mod

    def _namespace(self):
        import contextlib
        import os as _os
        import re as _re

        fix_engine = types.ModuleType("fix_engine")
        fix_engine._claim_issue = lambda i: self.claims.append(("claim", i)) or True
        fix_engine._release_issue = lambda i: self.claims.append(("release", i))
        fix_engine._authenticated_remote = lambda *a, **kw: contextlib.nullcontext()
        fix_engine.push_or_raise = self._push
        fix_engine.apply_ai_fix = self.apply_ai_fix
        fix_engine.parse_and_apply = self._make_parse_and_apply()
        fix_engine.review_fix = self.review_fix
        fix_engine.verify_fix = self.verify_fix
        fix_engine.prepare_environment = lambda p: None
        fix_engine.fleet_gate = lambda *a, **kw: ""
        fix_engine.FLEET_FEEDBACK = "%s"
        # Verification runs the repo's tests, which write into the repo; the
        # real pair snapshots the worktree and reverts only what the test run
        # touched, so the fix is never clobbered.
        fix_engine._worktree_state = lambda p: {}
        fix_engine.discard_verification_artifacts = lambda p, before: None
        # A broken sandbox is reported by a message sentinel rather than an
        # exception, so fix_one_pr can tell "cannot verify" apart from "the fix
        # is wrong" without any caller risking an unhandled raise.
        fix_engine.VERIFICATION_INFRA_PREFIX = "Verification infrastructure unavailable:"
        fix_engine.is_verification_infra_failure = (
            lambda m: bool(m) and str(m).startswith("Verification infrastructure unavailable:"))

        git_mod = types.ModuleType("git")
        git_mod.Repo = types.SimpleNamespace(
            clone_from=lambda url, path: _RepoGit(self.rec, getattr(self, "checkout_head", self.pr.head.sha)))

        gh_mod = types.ModuleType("github")
        gh_mod.Github = lambda tok: types.SimpleNamespace(
            get_repo=lambda name: _Repo(self.pr))
        gh_mod.GithubException = _GithubException

        for name, mod in (("fix_engine", fix_engine), ("git", git_mod),
                          ("github", gh_mod), ("pr_local_hold", self.hold.module())):
            sys.modules[name] = mod

        ns = {
            "os": _os, "re": _re, "logger": self.log,
            # fix_one_pr builds its barren-failure strings from this shared
            # module so pr_remediate can classify them without respelling the
            # contract; the extracted source needs it in scope.
            "fix_failures": fix_failures,
            "state": {"pr_reviews": {"o/r#7": {"panel_critique": self.panel_critique}}},
            "load_config": lambda: {},
            "check_parity": lambda r, c: [{"level": "warning", "title": "t", "detail": "d"}],
            "_resolve_cross_repo_twins": lambda gh, f, since=None: f,
            "check_secrets": lambda f: [],
            "find_missing_tooltips_in_files": lambda f: [],
            "check_undefined_names": lambda r, f, s: [],
            "_fleet_findings": lambda *a, **kw: [],
            "_review_one": lambda *a, **kw: self.reviewed.append(a),
            # fix_one_pr now short-circuits to the description-repair path when
            # the panel's objection is about the PR body. These cases all carry
            # an empty critique, so the REAL detector below returns False and
            # the code-fix path under test runs exactly as before.
            "_fix_pr_description_locked": self._fix_pr_description,
        }
        exec(_extract_assigns("pr_review.py",
                              {"_DESC_NOUN_RE", "_DESC_COMPLAINT_RE",
                               "_DESC_OBJECTION_WINDOW", "_LOCAL_OUTCOME_STATUSES",
                               "MIN_FIX_ATTEMPTS", "MAX_FIX_ATTEMPTS_CAP",
                               "DEFAULT_PR_FIX_MAX_ATTEMPTS"}), ns)
        exec(_extract("pr_review.py",
                      {"fix_one_pr", "_panel_objects_to_description", "_FixMarker",
                       "_pool_status"}), ns)
        return ns


APPROVE = {"verdict": "Approve", "confidence": 0.9, "critique": ""}


def _reject(critique="the fix ignores the null check"):
    return {"verdict": "Reject", "confidence": 0.2, "critique": critique}


# --------------------------------------------------------------------------
# Panel rejection must be fed back, not discarded
# --------------------------------------------------------------------------

def test_failed_local_edit_rollback_aborts_before_retry():
    """A PR fix never retries or publishes from a checkout that could not be restored."""
    from repo_tools import LocalFixRollbackError

    h = Harness(parse_results=[True], reviews=[])
    calls = []

    def failed_generation(*args, **kwargs):
        """Report an unusable temporary checkout."""
        calls.append(True)
        raise LocalFixRollbackError("restore failed")

    h.apply_ai_fix = failed_generation
    with pytest.raises(LocalFixRollbackError, match="restore failed"):
        h.run()
    assert len(calls) == 1
    assert not h.parse_kw


def test_panel_rejection_is_fed_into_the_next_attempt():
    h = Harness(parse_results=[True], reviews=[_reject("missing bounds check"), APPROVE])
    ok, msg = h.run()
    assert ok is True
    assert len(h.error_contexts) == 2
    assert h.error_contexts[0] is None          # first attempt has no feedback
    assert "missing bounds check" in h.error_contexts[1]


def test_retry_after_rejection_resets_the_worktree():
    """Attempt 2 must start from the PR head, not from attempt 1's edits."""
    h = Harness(parse_results=[True], reviews=[_reject(), APPROVE])
    h.run()
    assert ("reset", "--hard") in h.rec
    assert ("clean", "-fd") in h.rec


def test_repeated_rejection_stops_at_max_attempts():
    h = Harness(parse_results=[True], reviews=[_reject()], max_attempts=3)
    ok, msg = h.run()
    assert ok is False
    assert len(h.error_contexts) == 3
    assert "rejected" in msg.lower()


def test_pr_cloud_coding_requires_completed_local_stagnation():
    """PR retries use measured gate progress, not the last-attempt index."""
    h = Harness(parse_results=[True], reviews=[_reject()], max_attempts=3)
    generate = h.apply_ai_fix
    flags = []

    def record(*args, **kwargs):
        """Supply the same builder identity the real local path reports."""
        flags.append(kwargs["cloud_ok"])
        kwargs["used_model_out"]["provider"] = "copilot" if kwargs["cloud_ok"] else "lm"
        return generate(*args, **kwargs)

    h.apply_ai_fix = record
    assert h.run()[0] is False
    # Two non-improving local rounds unlock cloud without consuming the 3-turn cloud cap.
    assert flags == [False, False, True, True, True]


def test_only_one_rejection_comment_is_posted():
    """Previously each click posted a comment; a retry loop must not spam the
    PR with one comment per internal attempt."""
    h = Harness(parse_results=[True], reviews=[_reject()], max_attempts=3)
    h.run()
    assert len(h.pr.comments) == 1


def test_nothing_is_pushed_when_every_attempt_is_rejected():
    h = Harness(parse_results=[True], reviews=[_reject()], max_attempts=2)
    h.run()
    assert not [r for r in h.rec if r[0] == "push"]


# --------------------------------------------------------------------------
# Parse failures must be classified, not flattened to "invalid JSON"
# --------------------------------------------------------------------------

def test_anchor_miss_feedback_tells_the_model_to_requote_the_file():
    """The old code said "AI generated invalid JSON format" even when the JSON
    was perfectly valid and only the search anchors missed — sending the model
    to fix the wrong thing."""
    h = Harness(parse_results=[(False, "edit_anchor_miss", ["a.py: 'def foo():'"]), True],
                reviews=[APPROVE])
    ok, _ = h.run()
    assert ok is True
    fb = h.error_contexts[1]
    assert "search" in fb and "not found" in fb
    assert "a.py: 'def foo():'" in fb
    assert "not valid JSON" not in fb


def test_anchor_miss_message_is_not_mislabelled_as_invalid_json():
    h = Harness(parse_results=[(False, "edit_anchor_miss", ["x"])], max_attempts=1,
                reviews=[APPROVE])
    ok, msg = h.run()
    assert ok is False
    assert "invalid JSON" not in msg


def test_partial_fix_is_reset_and_retried_before_review():
    """A missing source edit cannot leave a test-only fix for the reviewer."""
    h = Harness(parse_results=[(True, None, ["app.py: search snippet not found"]), True],
                reviews=[APPROVE])
    reviewed = []
    review = h.review_fix
    h.review_fix = lambda *a, **kw: reviewed.append(len(h.error_contexts)) or review(*a, **kw)
    assert h.run()[0] is True
    assert reviewed == [2]
    assert "app.py: search snippet not found" in h.error_contexts[1]
    assert ("reset", "--hard") in h.rec and ("clean", "-fd") in h.rec


@pytest.mark.parametrize("reason,expected", [
    ("no_json", "No JSON object was found"),
    ("no_edits", "contained no edits"),
    ("empty", "empty response"),
    ("invalid_json", "not valid JSON"),
])
def test_each_parse_failure_gets_its_own_feedback(reason, expected):
    h = Harness(parse_results=[(False, reason, []), True], reviews=[APPROVE])
    h.run()
    assert expected in h.error_contexts[1]


def test_parse_failure_then_success_pushes():
    h = Harness(parse_results=[(False, "invalid_json", []), True], reviews=[APPROVE])
    ok, msg = h.run()
    assert ok is True
    assert [r for r in h.rec if r[0] == "push"]


# --------------------------------------------------------------------------
# Verification failures
# --------------------------------------------------------------------------

def test_verification_failure_is_fed_back():
    h = Harness(parse_results=[True], reviews=[APPROVE], qa=True,
                verify=[(False, "test_x failed"), (True, "")])
    ok, _ = h.run()
    assert ok is True
    assert "test_x failed" in h.error_contexts[1]


def test_verification_failure_exhausts_and_reports():
    h = Harness(parse_results=[True], reviews=[APPROVE], qa=True,
                verify=[(False, "boom")], max_attempts=2)
    ok, msg = h.run()
    assert ok is False
    assert "verification" in msg.lower()
    assert len(h.pr.comments) == 1


# --------------------------------------------------------------------------
# Loop bounds — this must not become the token-burning loop we just removed
# --------------------------------------------------------------------------

def test_first_attempt_success_costs_exactly_one_generation():
    h = Harness(parse_results=[True], reviews=[APPROVE])
    ok, _ = h.run()
    assert ok is True
    assert len(h.error_contexts) == 1
    assert ("reset", "--hard") not in h.rec


@pytest.mark.parametrize("configured,expected", [
    (1, 1), (2, 2), (3, 3), (5, 5),
    (99, 5),     # hard ceiling
    (0, 1), (-4, 1), (None, 1), ("junk", 3),
])
def test_attempt_count_is_bounded(configured, expected):
    h = Harness(parse_results=[True], reviews=[_reject()], max_attempts=configured)
    h.run()
    assert len(h.error_contexts) == expected


# The attempt clamp's bounds must stay a single named source of truth so the
# magic 1/5 cannot be re-inlined in a second site (#1077, #1112).
def _constant_value(name):
    """Read a module-level constant from pr_review.py without importing it.

    pr_review.py cannot be imported standalone (see the module docstring), so
    execute the single assignment in isolation -- the same technique the
    _extract_assigns harness uses to hand fix_one_pr its closed-over constants."""
    src = Path("pr_review.py").read_text(encoding="utf-8")
    ns = {}
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == name:
            exec(ast.get_source_segment(src, node), ns)
    return ns.get(name)


def _fix_one_pr_source():
    src = Path("pr_review.py").read_text(encoding="utf-8")
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name == "fix_one_pr":
            return ast.get_source_segment(src, node)
    raise AssertionError("fix_one_pr not found in pr_review.py")


def test_fix_attempt_bounds_are_named_constants():
    """The clamp's bounds are module-level named constants, not inline magic."""
    assert _constant_value("MIN_FIX_ATTEMPTS") == 1
    assert _constant_value("MAX_FIX_ATTEMPTS_CAP") == 5


def test_fix_attempt_default_is_a_named_constant():
    """The unset-knob default is pr_review.DEFAULT_PR_FIX_MAX_ATTEMPTS (#1110):
    the review follow-up to #1077 asked that every site re-inlining the literal
    3 reference the constant instead."""
    assert _constant_value("DEFAULT_PR_FIX_MAX_ATTEMPTS") == 3


def test_fix_one_pr_clamp_uses_the_constants_not_literals():
    """The clamp must reference the named bounds; the bare magic literal is gone."""
    src = _fix_one_pr_source()
    assert "MAX_FIX_ATTEMPTS_CAP" in src
    assert "MIN_FIX_ATTEMPTS" in src
    assert "min(max_attempts, 5)" not in src
    # The config-read default and its parse-failure fallback both come from the
    # named constant, not a second inline 3 (#1110).
    assert "DEFAULT_PR_FIX_MAX_ATTEMPTS" in src
    assert 'config.get(\n                    "pr_fix_max_attempts", 3)' not in src
    assert '"pr_fix_max_attempts", 3' not in src


def test_routes_registers_the_default_by_name_not_literal():
    """routes.py's two parallel default blocks (ensure_config_defaults and
    settings_page) must setdefault pr_fix_max_attempts from the pr_review
    constant, never re-inline the literal 3 (#1110)."""
    src = Path("routes.py").read_text(encoding="utf-8")
    assert '"pr_fix_max_attempts", 3' not in src
    for fname in ("ensure_config_defaults", "settings_page"):
        block = _function_source(src, fname)
        assert "from pr_review import DEFAULT_PR_FIX_MAX_ATTEMPTS" in block, fname
        assert 'config.setdefault("pr_fix_max_attempts", DEFAULT_PR_FIX_MAX_ATTEMPTS)' in block, fname


def test_no_attempt_clamp_literal_reinlined_filewide():
    """#1107 class guard: a FILE-WIDE grep of pr_review.py must find no site
    re-inlining the attempt ceiling, floor, or default as a bare literal. The
    existing guards are fix_one_pr-scoped, so a re-inline in any other function
    (a future helper that clamps attempts) would slip past them -- this one runs
    over the whole module so the named constants stay the single source of truth
    everywhere, not just in the function the original diff touched."""
    import re
    src = Path("pr_review.py").read_text(encoding="utf-8")
    # Re-inlined ceiling: min(max_attempts, <digit>)
    assert not re.search(r"min\(\s*max_attempts\s*,\s*\d", src), \
        "pr_review.py re-inlines the attempt ceiling as a literal"
    # Re-inlined floor+ceiling: max(<digit>, min(max_attempts ...)
    assert not re.search(r"max\(\s*\d+\s*,\s*min\(\s*max_attempts", src), \
        "pr_review.py re-inlines the attempt floor as a literal"
    # Re-inlined default in a config read: "pr_fix_max_attempts", <digit>
    assert not re.search(r'"pr_fix_max_attempts"\s*,\s*\d', src), \
        "pr_review.py re-inlines the attempt default as a literal"


def _function_source(src, name):
    """Source segment of a top-level function in `src`."""
    for node in ast.parse(src).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return ast.get_source_segment(src, node)
    raise AssertionError("%s not found" % name)


def test_configured_attempt_clamp_tracks_the_named_constants():
    """A hostile/misconfigured pr_fix_max_attempts is clamped to the named
    bounds, so the constant -- not a second literal -- owns the ceiling and
    the floor."""
    high = _constant_value("MAX_FIX_ATTEMPTS_CAP")
    low = _constant_value("MIN_FIX_ATTEMPTS")
    h = Harness(parse_results=[True], reviews=[_reject()], max_attempts=999)
    h.run()
    assert len(h.error_contexts) == high
    h2 = Harness(parse_results=[True], reviews=[_reject()], max_attempts=0)
    h2.run()
    assert len(h2.error_contexts) == low


def test_panel_outage_does_not_burn_retries():
    """A queued/unavailable panel is an outage, not a bad fix — regenerating
    would spend tokens against the same outage."""
    h = Harness(parse_results=[True],
                reviews=[{"status": "queue_for_retry", "reason": "all reviewers down"}],
                max_attempts=3)
    ok, msg = h.run()
    assert ok is False
    assert len(h.error_contexts) == 1
    assert "could not run" in msg


# --------------------------------------------------------------------------
# A description-level objection must be repaired as a description, not as code
# --------------------------------------------------------------------------

_DESC_CRITIQUE = (
    "VERSION contradicts the description. The diff bumps VERSION from 1.35 to "
    "1.36. The description says promotion pins every VERSION file back to qa's "
    "value.")


def test_description_objection_short_circuits_the_code_fix():
    """The real production stall: the panel said 'needs a PR-body edit, not
    code' and the loop spent every attempt editing files anyway."""
    h = Harness(parse_results=[True], reviews=[APPROVE],
                panel_critique=_DESC_CRITIQUE,
                desc_fix=(True, "Description updated to match the diff."))
    ok, msg = h.run()
    assert ok is True
    assert "Description updated" in msg
    assert len(h.desc_fix_calls) == 1
    assert h.error_contexts == [], "no code fix should have been attempted"


def test_a_refused_description_fix_falls_through_to_the_code_fix():
    """If the description cannot be rewritten, the old behaviour must remain:
    silently doing nothing would be worse than trying a code fix."""
    h = Harness(parse_results=[True], reviews=[APPROVE],
                panel_critique=_DESC_CRITIQUE,
                desc_fix=(False, "already rewritten twice for this head"))
    ok, _msg = h.run()
    assert ok is True
    assert len(h.desc_fix_calls) == 1
    assert len(h.error_contexts) == 1, "the code-fix path should still have run"


def test_a_code_objection_never_touches_the_description():
    h = Harness(parse_results=[True], reviews=[APPROVE],
                panel_critique="The retry budget is off by one in fix_engine.py.")
    ok, _msg = h.run()
    assert ok is True
    assert h.desc_fix_calls == []
    assert len(h.error_contexts) == 1


def test_pr_fix_passes_function_edit_guards():
    """The PR path hands parse_and_apply the knob and the shown code, as the issue path does."""
    h = Harness(parse_results=[True], reviews=[APPROVE])
    h.run()
    assert h.parse_kw and "function_edits" in h.parse_kw[0]
    assert isinstance(h.parse_kw[0]["shown_text"], dict)


# --------------------------------------------------------------------------
# The in-flight marker is cleared only after the push is confirmed
# --------------------------------------------------------------------------

def _order(h):
    """Marker and push events in the order they happened (begin, push, finish)."""
    return [r for r in h.rec if r[0] in ("begin", "finish", "push")]


def test_marker_clears_only_after_the_push_lands():
    """The marker must cover the commit and push: it is cleared after the push, not before."""
    h = Harness(parse_results=[True], reviews=[APPROVE])
    h.hold.calls = h.rec  # one ordered log for marker calls and pushes
    ok, _msg = h.run()
    assert ok is True
    events = _order(h)
    assert [e[0] for e in events] == ["begin", "push", "finish"]
    assert events[-1] == ("finish", None)
    assert h.reviewed, "the re-review runs after the clear"


def test_ambiguous_push_keeps_the_marker_and_does_not_report_success():
    """The remote accepts the push, then the call raises: publication happened, so the marker stays."""
    h = Harness(parse_results=[True], reviews=[APPROVE])
    h.hold.calls = h.rec
    h.push_error = RuntimeError("connection reset after the remote accepted the push")
    with pytest.raises(RuntimeError):
        h.run()
    assert [r for r in h.rec if r[0] == "push"] == [("push", "HEAD:feature/x")], \
        "the fake remote accepted the ref before the error"
    assert not [e for e in _order(h) if e[0] == "finish"], "the marker must survive an unknown push"
    assert h.reviewed == []


def test_failed_clear_after_a_confirmed_push_reports_applied_but_held():
    """A confirmed push whose marker clear fails is reported as applied, held, and not re-reviewed."""
    h = Harness(parse_results=[True], reviews=[APPROVE])
    h.hold.calls = h.rec
    h.hold.finish_error = OSError("disk full")
    ok, msg = h.run()
    assert ok is False
    assert "applied" in msg and "held" in msg
    assert "not pushed" not in msg
    assert [r for r in h.rec if r[0] == "push"], "the push really happened"
    assert h.reviewed == [], "no re-review while the PR is held"


def test_fix_one_pr_free_only_loop_terminates_cleanly():
    """End-to-end PR fix loop terminates cleanly when every attempt is answered by a free provider."""
    class _FreeOnlyHarness(Harness):
        def apply_ai_fix(self, repo_path, issue_body, error_context=None, **kw):
            assert len(self.error_contexts) < 5, "fix_one_pr entered an infinite free-only loop"
            used = kw.get("used_model_out")
            if isinstance(used, dict):
                used.update(provider="openrouter",
                            model="nvidia/nemotron-3-ultra-550b-a55b:free",
                            cost_tier="free")
            return super().apply_ai_fix(repo_path, issue_body, error_context=error_context, **kw)

    h = _FreeOnlyHarness(
        parse_results=[(False, "no_edits", [])],
        reviews=[],
        max_attempts=3,
    )
    ok, _msg = h.run()
    assert ok is False
    assert len(h.error_contexts) == 3


def test_fix_one_pr_unscored_failures_do_not_consume_cloud_attempts():
    """Unranked parse reasons increment unscored_errors separately without spending paid cloud turns."""
    h = Harness(
        parse_results=[
            (False, "unranked_transient_reason", []),
            (False, "no_edits", []),
            (False, "no_edits", []),
            (True, None, []),
        ],
        reviews=[APPROVE],
        max_attempts=3,
    )
    ok, _msg = h.run()
    assert ok is True
    assert len(h.error_contexts) == 4
