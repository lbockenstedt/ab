"""Regression tests for the claim wiring and the feature write-ahead publication protocol.

Covers: cross-process duplicate entry (busy vs lock error), the feature scan's claim
generator, compare-and-set against newer records, the nested feature->fix handoff,
and the feature push/PR marker order with strict create-response verification.
"""

import multiprocessing
import os
from types import SimpleNamespace

import pytest

import main  # noqa: F401 - initialise the application's import cycle first
import fix_engine
import issue_claims
from github_ops import PublicationLookupError
from test_feature_build import (
    _FakeGhIssue, _FakeGhRepo, _FakePR, _FakeRepoGit, _clone_into, _load_ns,
)

ISSUE = "owner/repo:50"
SHA = "0123456789abcdef0123456789abcdef01234567"


# --- cross-process claims -------------------------------------------------------------------

def _hold(root, key, conn):
    """Child process: hold the claim on key until told to stop."""
    handle, _ = issue_claims.ClaimManager(root).acquire([key])
    conn.send(handle is not None)
    conn.recv()
    handle.close()


@pytest.fixture
def claim_root(tmp_path, monkeypatch):
    """Point fix_engine's shared claim layer at a private root with clean in-process state."""
    root = os.path.realpath(str(tmp_path))
    manager = issue_claims.ClaimManager(root)
    monkeypatch.setattr(fix_engine, "_shared_claim_manager", lambda: manager)
    monkeypatch.setattr(fix_engine, "_inflight_issues", set())
    monkeypatch.setattr(fix_engine, "_shared_claim_handles", {})
    return root, manager


def test_second_process_cannot_enter_a_claimed_issue(claim_root):
    """A claim held by another process is busy here, and is claimable again once it exits."""
    root, _ = claim_root
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    proc = ctx.Process(target=_hold, args=(root, ISSUE, child))
    proc.start()
    try:
        assert parent.poll(30) and parent.recv() is True
        claimed, busy = fix_engine._claim_issues([ISSUE])
        assert claimed is False and busy == [ISSUE]
        assert ISSUE not in fix_engine._inflight_issues
    finally:
        parent.send("stop")
        proc.join(30)
    assert fix_engine._claim_issues([ISSUE]) == (True, [])
    fix_engine._release_issues([ISSUE])


def test_lock_error_is_not_busy_and_leaves_nothing_claimed(claim_root):
    """An OSError from the claim store raises (fail closed) instead of reporting busy."""
    _, manager = claim_root

    def broken(keys):
        """Simulate a claim store that cannot be locked."""
        raise OSError("claim store unavailable")

    manager.acquire = broken
    with pytest.raises(OSError):
        fix_engine._claim_issues([ISSUE])
    assert not fix_engine._inflight_issues and not fix_engine._shared_claim_handles


def test_claim_handoff_requires_a_live_claim(claim_root, monkeypatch):
    """claim_held=True without a held claim is refused, never silently claimed."""
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"GITHUB_TOKEN": "tok"})
    monkeypatch.setattr(fix_engine, "unreconciled_publication", lambda issue_id: (False, None))
    monkeypatch.setattr(fix_engine, "read_github_issue_state", lambda *a: (None, None, None, "open"))
    monkeypatch.setattr(fix_engine, "note_issue_state", lambda *a: None)
    assert fix_engine.process_single_issue("owner/repo", 50, claim_held=True) == (
        False, "Handoff refused: issue claim not held")


def test_feature_scan_generator_skips_busy_and_releases_each_issue(claim_root):
    """The scan holds one claim for the iteration, releases on moving on, and skips busy issues."""
    import feature_drive
    issues = [SimpleNamespace(number=1, pull_request=None), SimpleNamespace(number=2, pull_request=None),
              SimpleNamespace(number=3, pull_request=object())]
    assert fix_engine._claim_issue("owner/repo:2")  # another operation owns #2
    seen = []
    for issue in feature_drive._claimed_issues("owner/repo", issues):
        seen.append(issue.number)
        assert "owner/repo:1" in fix_engine._inflight_issues
    assert seen == [1]  # #2 busy, #3 is a PR
    assert fix_engine._inflight_issues == {"owner/repo:2"}


def test_scan_generator_skips_on_lock_error(claim_root):
    """A lock error skips the issue (fail closed) and never yields it unclaimed."""
    import feature_drive
    _, manager = claim_root
    manager.acquire = lambda keys: (_ for _ in ()).throw(OSError("boom"))
    issues = [SimpleNamespace(number=1, pull_request=None)]
    assert list(feature_drive._claimed_issues("owner/repo", issues)) == []


# --- compare-and-set against newer records --------------------------------------------------

def test_require_unchanged_refuses_a_newer_record():
    """A hold or terminal result written after the decision is never overwritten."""
    import feature_drive
    prior = {"status": "feature_failed", "attempts": 1}
    feature_drive._require_unchanged({ISSUE: dict(prior)}, ISSUE, prior)
    for newer in ({"status": "awaiting_human"}, {"status": "feature_built"}, {**prior, "publication_evidence": {}}):
        with pytest.raises(feature_drive._StaleClassification):
            feature_drive._require_unchanged({ISSUE: newer}, ISSUE, prior)
    with pytest.raises(feature_drive._StaleClassification):
        feature_drive._require_unchanged({}, ISSUE, prior)


# --- nested feature -> fix handoff ----------------------------------------------------------

def _handoff(record):
    """Run the real handoff against a seeded record; return (ns, outcome, calls)."""
    ns = _load_ns()
    calls = []
    ns["process_single_issue"] = lambda repo, num, claim_held=False: calls.append(claim_held) or (True, "ok")
    ns["update_processed"](lambda current: current.__setitem__(ISSUE, dict(record)) if record else None)
    repo = SimpleNamespace(full_name="owner/repo")
    outcome = ns["_handoff_to_fix_pipeline"](repo, SimpleNamespace(number=50), {"skill": "s", "reason": "r"}, "why")
    return ns, outcome, calls


def test_handoff_keeps_checkpoint_and_the_claim():
    """The checkpoint survives (merge, not replace) and the fix run reuses the held claim."""
    ns, outcome, calls = _handoff({"status": "feature_building", "feature_checkpoint": {"phase": "build"}})
    rec = ns["load_processed"]()[ISSUE]
    assert outcome == (True, "ok") and calls == [True]
    assert rec["feature_checkpoint"] == {"phase": "build"} and rec["status"] == "processing"


@pytest.mark.parametrize("status", ["awaiting_human", "feature_built", "fixed", "feature_flagged"])
def test_handoff_refuses_a_newer_hold_or_terminal_state(status):
    """A hold or terminal result written meanwhile is never overwritten and no fix run starts."""
    ns, outcome, calls = _handoff({"status": status, "feature_checkpoint": {"phase": "x"}})
    assert outcome[0] is False and "Handoff refused" in outcome[1] and calls == []
    assert ns["load_processed"]()[ISSUE]["status"] == status
    assert ns["load_processed"]()[ISSUE]["feature_checkpoint"] == {"phase": "x"}


# --- feature write-ahead publication --------------------------------------------------------

def _identity_pr(repo, head, base, sha=SHA, state="open", head_repo=None, base_repo=None):
    """Build a create-response PR carrying the identity strict verification reads."""
    pr = _FakePR()
    pr.head = SimpleNamespace(repo=SimpleNamespace(full_name=head_repo or repo.full_name), ref=head, sha=sha)
    pr.base = SimpleNamespace(repo=SimpleNamespace(full_name=base_repo or repo.full_name), ref=base)
    pr.state = state
    return pr


def _build(monkeypatch, *, push=None, create=None, find=None, finalize=None):
    """Run the real build to its publication; return (ns, repo, result, snapshots).

    Optional hooks replace the push, PR create (given the repo and its kwargs) or the exact
    lookup. snapshots records the marker phase seen at each external call.
    """
    import main  # noqa: F401 - initialise the application's import cycle first
    ns = _load_ns()
    ns["_build_mode"] = lambda config: "agent"
    ns["issue_admits_work"] = lambda *a: (True, "")
    ns["skills_loader"]._instructions["add-webui-control"] = "Recipe."
    ns["_llm_holder"]["responses"] = ['{"pr_body": "built"}']
    ns["update_processed"](lambda current: current.update({ISSUE: {"status": "feature_failed", "title": "t"}}))
    _clone_into(monkeypatch, _FakeRepoGit(changed=["webui/sim-views.js", "docs/cs.md"]))
    repo, snaps = _FakeGhRepo(), []

    def phase():
        """The marker phase currently durable for this issue."""
        return ((ns["load_processed"]().get(ISSUE) or {}).get("publication_evidence") or {}).get("phase")

    real_push = ns["push_or_raise"]
    real_create = repo.create_pull

    def push_hook(*args, **kwargs):
        """Record the marker, then push (or fail)."""
        snaps.append(("push", phase()))
        if push:
            return push()
        return real_push(*args, **kwargs)

    def create_hook(**kwargs):
        """Record the marker, then create (or fail / answer oddly)."""
        snaps.append(("create", phase()))
        if create:
            return create(repo, kwargs)
        return real_create(**kwargs)

    ns["push_or_raise"] = push_hook
    repo.create_pull = create_hook
    if find:
        ns["find_exact_open_pull_request"] = find
    if finalize:
        ns["_finalize_feature_built"] = finalize
    result = ns["build_feature"](None, repo, _FakeGhIssue(number=50), {"skill": "add-webui-control", "reason": "r"},
                                 {"GITHUB_TOKEN": "tok", "feature_require_docs": True})
    return ns, repo, result, snaps


def _rec(ns):
    """The history record of the issue under test."""
    return ns["load_processed"]()[ISSUE]


def test_marker_is_durable_before_the_push_and_before_the_create(monkeypatch):
    """Intent precedes the push, pr_intent precedes the create, and success removes the marker."""
    ns, repo, result, snaps = _build(monkeypatch)
    assert result[0] is True, result[1]
    assert snaps == [("push", "push_intent"), ("create", "pr_intent")]
    assert _rec(ns)["status"] == "feature_built" and "publication_evidence" not in _rec(ns)
    assert len(repo.created_prs) == 1


def test_refused_push_intent_records_no_marker():
    """When the intent cannot be recorded (issue stopped), nothing is pushed or created."""
    import main  # noqa: F401
    ns = _load_ns()
    # Seed a newer hold so the owned-status check in _record_push_intent refuses.
    ns["update_processed"](lambda current: current.update({ISSUE: {"status": "awaiting_human"}}))
    with pytest.raises(ns["IssueStopped"]):
        ns["_record_push_intent"](ISSUE, "run", branch="b", commit=SHA, refspec="r", force=False,
                                  commit_type="Pull Request", owned=("feature_building",))
    assert "publication_evidence" not in _rec(ns)


def test_push_exception_keeps_the_intent_and_creates_nothing(monkeypatch):
    """A push error may mean the remote accepted it: keep the marker, no lookup or create."""
    def boom():
        """The push fails after the intent."""
        raise RuntimeError("connection reset")

    ns, repo, result, snaps = _build(monkeypatch, push=boom)
    assert result[0] is False and repo.created_prs == []
    assert [s[0] for s in snaps] == ["push"]
    assert _rec(ns)["publication_evidence"]["phase"] == "push_intent"
    assert _rec(ns)["status"] != "feature_built"


def test_lookup_error_keeps_the_pushed_marker_and_creates_nothing(monkeypatch):
    """An unprovable existing-PR lookup never leads to a create."""
    def fail(*args, **kwargs):
        """Strict lookup cannot prove absence."""
        raise PublicationLookupError("ambiguous")

    ns, repo, result, snaps = _build(monkeypatch, find=fail)
    assert result[0] is False and repo.created_prs == []
    assert _rec(ns)["publication_evidence"]["phase"] == "pushed"


def test_create_exception_keeps_pr_intent_with_no_second_create(monkeypatch):
    """A create timeout may have created the PR: keep pr_intent, never retry or re-look-up."""
    def boom(repo, kwargs):
        """The create raises after sending."""
        raise TimeoutError("read timed out")

    ns, repo, result, snaps = _build(monkeypatch, create=boom)
    assert result[0] is False and [s[0] for s in snaps] == ["push", "create"]
    assert _rec(ns)["publication_evidence"]["phase"] == "pr_intent"
    assert _rec(ns)["status"] != "feature_built"


@pytest.mark.parametrize("flaw", ["sha", "base", "head_ref", "head_repo", "base_repo", "closed", "malformed"])
def test_unverifiable_create_response_keeps_the_marker(monkeypatch, flaw):
    """A wrong SHA/base/repo, a closed PR or a malformed response is never recorded as success."""
    def answer(repo, kwargs):
        """Return a create response that fails identity verification in one way."""
        repo.created_prs.append(kwargs)
        if flaw == "malformed":
            return SimpleNamespace(number=1, html_url="https://github.com/owner/repo/pull/1")
        args = dict(head=kwargs["head"], base=kwargs["base"])
        if flaw == "sha":
            args["sha"] = "f" * 40
        elif flaw == "base":
            args["base"] = "other"
        elif flaw == "head_ref":
            args["head"] = "ai-feature/other"
        elif flaw == "head_repo":
            args["head_repo"] = "someone/fork"
        elif flaw == "base_repo":
            args["base_repo"] = "someone/else"
        elif flaw == "closed":
            args["state"] = "closed"
        return _identity_pr(repo, **args)

    ns, repo, result, snaps = _build(monkeypatch, create=answer)
    assert result[0] is False and len(repo.created_prs) == 1
    assert _rec(ns)["publication_evidence"]["phase"] == "pr_intent"
    assert _rec(ns)["status"] != "feature_built"


def test_exact_existing_pr_is_reused_without_a_create(monkeypatch):
    """A verified exact open PR is adopted: no create, success, marker removed."""
    def find(*args, **kwargs):
        """The strict lookup returns an exact open PR."""
        pr = _FakePR(77)
        return pr

    ns, repo, result, snaps = _build(monkeypatch, find=find)
    assert result[0] is True and repo.created_prs == []
    assert "publication_evidence" not in _rec(ns) and _rec(ns)["status"] == "feature_built"


def test_failed_finalize_keeps_the_marker_and_never_creates_again(monkeypatch):
    """When the atomic finalize cannot commit, the confirmed-PR marker stays for reconciliation."""
    def refuse(*args, **kwargs):
        """The final write fails."""
        raise _load_ns()["ProcessedStoreError"]("disk full")

    ns, repo, result, snaps = _build(monkeypatch, finalize=refuse)
    assert result[0] is False and len(repo.created_prs) == 1
    assert _rec(ns)["publication_evidence"]["phase"] == "pr_opened"
    assert _rec(ns)["status"] != "feature_built"
