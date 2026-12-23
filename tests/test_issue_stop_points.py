"""Stop points in process_single_issue: GitHub closed or unknown between inference and each write.

The real pipeline runs against the real processed store. Only the network edges are fakes:
GitHub issue and repo objects, git clone and push, the model calls and the review panel.
Each test closes or breaks the issue at one step, then asserts that no later GitHub write,
push, PR, or spoke fan-out happened, and that the persisted evidence is exact.
"""
import contextlib
import copy
import os
from types import SimpleNamespace as N

import pytest

import main  # noqa: F401 -- preserve production import order
import config_store as storage
import fix_engine
from test_issue_admission import history  # noqa: F401 -- real store fixture


class Issue:
    """A GitHub issue that records every write made against it."""

    def __init__(self):
        self.number, self.title, self.body, self.state = 1, "bug", "bug", "open"
        self.html_url = "https://example.invalid/issues/1"
        self.comments, self.labels, self.edits = [], [], []

    def create_comment(self, text):
        """Record a comment written to the issue."""
        self.comments.append(text)

    def add_to_labels(self, name):
        """Record a label added to the issue."""
        self.labels.append(name)

    def edit(self, **kwargs):
        """Record an edit, such as closing the issue."""
        self.edits.append(kwargs)


class Ledger:
    """Every external write the pipeline makes, for the zero-later-calls assertions."""

    def __init__(self, issue):
        self.issue = issue
        self.pushes, self.pulls, self.spokes, self.lookups = [], [], [], []

    def writes(self):
        """All write counts that must stay zero after a stop."""
        return {"comments": len(self.issue.comments), "labels": len(self.issue.labels),
                "edits": len(self.issue.edits), "pushes": len(self.pushes),
                "pulls": len(self.pulls), "spokes": len(self.spokes)}


def pr_identity(repo="o/r", ref="ai-fix/1", sha="a" * 40, base_repo="o/r", base_ref="dev", state="open"):
    """The identity fields GitHub reports for a PR; the defaults match the publication in _run."""
    return N(head=N(repo=N(full_name=repo), ref=ref, sha=sha),
             base=N(repo=N(full_name=base_repo), ref=base_ref), state=state)


def matching_pr(**identity):
    """A created or listed PR (number 7) whose identity matches the publication unless overridden."""
    pr = pr_identity(**identity)
    pr.number, pr.html_url = 7, "https://example.invalid/pr/7"
    return pr


def _config(direct):
    """Settings for the PR path, or for the trusted direct-commit path."""
    return {"GITHUB_TOKEN": "test", "qa_enabled": False, "skip_review": False,
            "trusted_repos": ["o/r"] if direct else [], "direct_push_enabled": direct,
            "self_diagnosis_repo": "", "dev_branch": "dev", "MIN_BUILDER_CONFIDENCE": 0.80}


def _run(monkeypatch, *, direct=False, confidence=0.99, review_conf=0.99, on_analyze=None,
         on_parse=None, on_review=None, on_followups=None, on_push=None, on_pull=None,
         seed=None, fail_write_after_push=False, pulls=(), pr_response=None, repo_name="o/r"):
    """Drive process_single_issue end to end; return (result, issue, ledger, repo).

    pulls: what the open-PR query yields (a list, or an exception to raise, or a lazy iterator).
    pr_response: what create_pull returns; defaults to a PR whose identity matches the publication.
    The real exact lookup and create-response verification run against these fakes."""
    if seed is not None:
        storage.save_processed({"o/r:1": copy.deepcopy(seed)})
    issue = Issue()
    ledger = Ledger(issue)
    repo = N(clone_url="https://example.invalid/repo", default_branch="main",
             owner=N(login="bot"), get_issue=lambda number: issue, full_name=repo_name)

    def get_pulls(**kwargs):
        """Record the open-PR query; an exception value is raised, else the listed PRs are yielded."""
        ledger.lookups.append(kwargs)
        if isinstance(pulls, BaseException):
            raise pulls
        return iter(pulls)

    def create_pull(**kwargs):
        """Open a PR, letting a hook move the issue first."""
        ledger.pulls.append(kwargs)
        if on_pull:
            on_pull(issue)
        return pr_response if pr_response is not None else matching_pr()

    repo.create_pull = create_pull
    repo.get_pulls = get_pulls
    gh = N(get_user=lambda: N(login="bot"), get_repo=lambda name: repo)
    cloned = N(head=N(commit=N(hexsha="a" * 40)),
               git=N(reset=lambda *a: None, clean=lambda *a: None, add=lambda **k: None,
                     checkout=lambda *a: None),
               remotes=N(origin=N(set_url=lambda *a: None)),
               config_writer=lambda: contextlib.nullcontext(N(set_value=lambda *a: None)),
               index=N(commit=lambda message: None))

    def clone(url, to, *a, **k):
        """Create the checkout directory and return the fake repository."""
        os.makedirs(to, exist_ok=True)
        return cloned

    def push(remote, refspec, force=False):
        """Record the push, then let the hook move the issue (closure during publication)."""
        ledger.pushes.append(refspec)
        if fail_write_after_push:
            monkeypatch.setattr(storage, "_atomic_write_json", broken_write)
        if on_push:
            on_push(issue, refspec)

    def parse(*args, **kwargs):
        """Model output has been parsed into an applicable fix."""
        if on_parse:
            on_parse(issue)
        return True, {"a.py": "x"}, confidence

    def review(*args, **kwargs):
        """The review panel returns Approve; a hook may move the issue first."""
        if on_review:
            on_review(issue)
        return {"verdict": "Approve", "confidence": review_conf, "critique": ""}

    def followups(*args, **kwargs):
        """Review follow-ups are filed here, after approval and before the push."""
        if on_followups:
            on_followups(issue)

    def analyze(item):
        """Analysis finds the issue actionable; a hook may move it first."""
        if on_analyze:
            on_analyze(issue)
        return True, ""

    def spokes(config):
        """Fan-out to spokes: must never run after a stop."""
        ledger.spokes.append("update")

    monkeypatch.setattr(fix_engine, "load_config", lambda: _config(direct))
    monkeypatch.setattr(fix_engine, "Github", lambda token: gh)
    monkeypatch.setattr(fix_engine.git.Repo, "clone_from", clone)
    monkeypatch.setattr(fix_engine, "analyze_issue", analyze)
    monkeypatch.setattr(fix_engine, "apply_ai_fix", lambda *a, **k: "{}")
    monkeypatch.setattr(fix_engine, "parse_and_apply", parse)
    monkeypatch.setattr(fix_engine, "review_fix", review)
    monkeypatch.setattr(fix_engine, "fleet_gate", lambda *a: "")
    monkeypatch.setattr(fix_engine, "_file_review_followups", followups)
    monkeypatch.setattr(fix_engine, "_already_resolved_verdict", lambda *a, **k: {})
    monkeypatch.setattr(fix_engine, "_resolved_gate", lambda v, c: False)
    monkeypatch.setattr(fix_engine, "_should_precheck_landed_fix", lambda *a: False)
    monkeypatch.setattr(fix_engine, "_should_check_already_resolved", lambda *a: False)
    monkeypatch.setattr(fix_engine, "_bug_report_fix_context", lambda *a: "")
    monkeypatch.setattr(fix_engine, "_module_log_fix_context", lambda *a: "")
    monkeypatch.setattr(fix_engine, "_is_triage_only", lambda: False)
    monkeypatch.setattr(fix_engine, "_publication_boundary_requirement", lambda *a: (False, ""))
    monkeypatch.setattr(fix_engine, "may_direct_push", lambda *a, **k: (True, ""))
    monkeypatch.setattr(fix_engine, "may_force_push", lambda *a, **k: (False, "protected"))
    monkeypatch.setattr(fix_engine, "integration_branch", lambda *a: ("dev", "test"))
    monkeypatch.setattr(fix_engine, "auto_branch_name", lambda *a, **k: "ai-fix/1")
    monkeypatch.setattr(fix_engine, "bump_repo_version", lambda path: None)
    monkeypatch.setattr(fix_engine, "_fix_pr_body", lambda *a: "intent")
    monkeypatch.setattr(fix_engine, "_authenticated_remote", lambda *a: contextlib.nullcontext())
    monkeypatch.setattr(fix_engine, "push_or_raise", push)
    monkeypatch.setattr(fix_engine, "_trigger_spoke_updates", spokes)
    monkeypatch.setattr(fix_engine, "_wait_for_spokes_online", lambda *a, **k: None)
    monkeypatch.setattr(fix_engine, "_notify_bug_fixed", lambda issue: None)
    monkeypatch.setattr(fix_engine, "_notify_bug_in_progress", lambda issue: None)
    monkeypatch.setattr(fix_engine, "_apply_closed_label", lambda *a: None)
    monkeypatch.setattr(fix_engine, "update_task_state", lambda **kw: None)
    monkeypatch.setattr(fix_engine, "recompute_issue_counters", lambda *a: None)
    result = fix_engine.process_single_issue("o/r", 1)
    return result, issue, ledger, repo


def _record():
    """The persisted record for the issue, read from the real store."""
    return storage.load_processed()["o/r:1"]


def broken_write(*args, **kwargs):
    """Simulate a failed write of the processed history."""
    raise OSError("history disk full")


def test_closed_after_analysis_posts_no_triage_comment(history, monkeypatch):
    """Closed between analysis output and the non-actionable comment: no comment, no label."""
    def close(issue):
        """Move the issue closed while analysis is running."""
        issue.state = "closed"

    result, issue, ledger, _ = _run(monkeypatch, on_analyze=close)
    assert result == (False, "Issue was closed on GitHub before triage comment; stopped with no new work")
    assert ledger.writes() == {"comments": 0, "labels": 0, "edits": 0, "pushes": 0, "pulls": 0, "spokes": 0}
    assert _record()["github_issue_state"] == "closed"


@pytest.mark.parametrize("direct", [False, True], ids=["pr", "direct"])
def test_closed_between_model_output_and_review_never_reviews_or_pushes(history, monkeypatch, direct):
    """Closed after the model's fix is parsed: no review panel run, no push, no PR, no comment."""
    reviewed = []

    def close(issue):
        """Model output is in; the issue closes before review starts."""
        issue.state = "closed"

    result, issue, ledger, _ = _run(monkeypatch, direct=direct, on_parse=close,
                                    on_review=lambda issue: reviewed.append(True))
    assert result[0] is False and "before review" in result[1]
    assert reviewed == []
    assert ledger.writes() == {"comments": 0, "labels": 0, "edits": 0, "pushes": 0, "pulls": 0, "spokes": 0}


@pytest.mark.parametrize("direct", [False, True], ids=["pr", "direct"])
def test_closed_after_review_before_push_pushes_nothing(history, monkeypatch, direct):
    """Closed during review, so before follow-ups and the push: nothing is published."""
    def close(issue):
        """The issue closes while the panel is still reviewing."""
        issue.state = "closed"

    result, issue, ledger, _ = _run(monkeypatch, direct=direct, on_review=close)
    assert result[0] is False and "filing review follow-ups" in result[1]
    assert ledger.writes() == {"comments": 0, "labels": 0, "edits": 0, "pushes": 0, "pulls": 0, "spokes": 0}


def test_closed_after_followups_before_branch_push_pushes_nothing(history, monkeypatch):
    """Closed after follow-ups are filed, just before the PR-branch push: no push at all."""
    def close(issue):
        """Closure lands in the gap between the follow-up filing and the publication check."""
        issue.state = "closed"

    result, issue, ledger, _ = _run(monkeypatch, on_followups=close)
    assert result[0] is False and "before" in result[1]
    assert ledger.pushes == [] and ledger.pulls == [] and issue.comments == []


def test_closed_after_branch_push_keeps_the_branch_as_evidence_and_skips_the_pr(history, monkeypatch):
    """Closed after the branch push, before the PR: the branch is recorded, no PR or comment."""
    seed = {"status": "failed", "auto_retries": 2, "pending_fix": {"confidence": 0.9, "fixes": {"a.py": "x"}},
            "note": "keep me"}

    def close(issue, refspec):
        """The issue closes during the branch push."""
        issue.state = "closed"

    result, issue, ledger, _ = _run(monkeypatch, on_push=close, seed=seed)
    assert ledger.pushes == ["ai-fix/1"]
    assert ledger.pulls == [] and issue.comments == [] and issue.labels == [] and issue.edits == []
    assert ledger.spokes == []
    assert result[0] is False and result[1].startswith("Published branch (PR unconfirmed) ai-fix/1 at ")
    assert "a" * 40 in result[1] and "stopped:" in result[1]
    rec = _record()
    assert rec["status"] == "awaiting_human" and "ai-fix/1" in rec["reason"] and "a" * 40 in rec["reason"]
    ev = rec["publication_evidence"]
    assert ev["branch"] == "ai-fix/1" and ev["commit"] == "a" * 40
    assert ev["commit_type"] == "Published branch (PR unconfirmed)" and ev["phase"] == "pushed"
    assert rec["auto_retries"] == 2 and rec["note"] == "keep me"
    assert rec["pending_fix"] == seed["pending_fix"]


def test_unknown_state_after_branch_push_keeps_evidence_too(history, monkeypatch):
    """An unrecognised state after the branch push stops the PR and keeps the branch evidence."""
    def break_state(issue, refspec):
        """GitHub reports a state the pipeline cannot verify."""
        issue.state = "merged"

    result, issue, ledger, _ = _run(monkeypatch, on_push=break_state)
    assert ledger.pulls == [] and issue.comments == [] and ledger.spokes == []
    assert "unrecognised issue state" in result[1] and result[1].startswith("Published branch")
    assert _record()["publication_evidence"]["commit"] == "a" * 40 and _record()["status"] == "awaiting_human"


def test_closed_before_publication_notices_keeps_the_pr_and_skips_comments(history, monkeypatch):
    """Closed after the PR is opened: the PR evidence is kept; no comment, label, close or spoke fan-out."""
    def close(issue):
        """The issue closes as the PR is being created."""
        issue.state = "closed"

    result, issue, ledger, _ = _run(monkeypatch, on_pull=close)
    assert len(ledger.pulls) == 1
    assert issue.comments == [] and issue.labels == [] and issue.edits == [] and ledger.spokes == []
    assert result[0] is False and result[1].startswith("Published Pull Request") and "stopped:" in result[1]
    ev = _record()["publication_evidence"]
    assert ev["pr_url"] == "https://example.invalid/pr/7" and ev["phase"] == "pr_opened"
    assert _record()["status"] == "awaiting_human"


def test_closed_before_direct_publication_notices_keeps_the_commit(history, monkeypatch):
    """Direct push to dev, then closed before notices: commit recorded, no spoke fan-out or comment."""
    def close(issue, refspec):
        """The issue closes during the direct push to the integration branch."""
        issue.state = "closed"

    result, issue, ledger, _ = _run(monkeypatch, direct=True, on_push=close)
    assert ledger.pushes == ["HEAD:dev"]
    assert issue.comments == [] and issue.edits == [] and issue.labels == []
    assert ledger.spokes == []
    assert result[0] is False and result[1].startswith("Published Direct Commit dev at ")
    ev = _record()["publication_evidence"]
    assert ev["commit_type"] == "Direct Commit" and ev["commit"] == "a" * 40 and ev["phase"] == "pushed"
    assert _record()["status"] == "awaiting_human"


def test_store_failure_while_keeping_branch_evidence_is_reported_not_success(history, monkeypatch):
    """If the publication evidence cannot be written, the outcome says so and names the pushed branch."""
    def close(issue, refspec):
        """Closure during the push, with the history write failing as the stop is recorded."""
        issue.state = "closed"

    result, issue, ledger, _ = _run(monkeypatch, on_push=close, fail_write_after_push=True)
    assert ledger.pulls == [] and issue.comments == []
    assert result[0] is False and "History persistence failed" in result[1]
    assert "ai-fix/1" in result[1]


def test_closed_at_first_read_still_takes_no_claim_and_writes_nothing_new(history, monkeypatch):
    """Regression guard for the earlier admission contract: a closed issue is never claimed."""
    claims = []
    real_claim = fix_engine._claim_issue

    def claim(issue_id):
        """Record the attempt before the real claim."""
        claims.append(issue_id)
        return real_claim(issue_id)

    monkeypatch.setattr(fix_engine, "_claim_issue", claim)
    seed = {"status": "failed", "keep": True}
    storage.save_processed({"o/r:1": seed})
    monkeypatch.setattr(fix_engine, "Github", lambda token: N(
        get_repo=lambda name: N(get_issue=lambda number: N(state="closed"))))
    monkeypatch.setattr(fix_engine, "load_config", lambda: _config(False))
    assert fix_engine.process_single_issue("o/r", 1) == (False, "Issue is closed on GitHub; not claimed")
    assert claims == [] and fix_engine._inflight_issues == set()
    assert _record()["keep"] is True and _record()["status"] == "failed"
