"""Feature pipelines must never drop, replace or work around fix-pipeline publication evidence.

These run the real feature_drive / feature_build code against the real processed store. Only
GitHub, model, git and receipt-journal access are fakes. This file checks publication
evidence guards; same-issue claims, push intent and reconciliation have separate tests.
"""
import copy
from pathlib import Path
from types import SimpleNamespace as N

import git
import pytest

import main  # noqa: F401 -- preserve production import order (circular with llm_client)
import app_state as app
import config_store as storage
import fix_engine
import local_requests
import feature_build
import feature_drive
from feature_checkpoint import FeatureCheckpoint
from test_issue_admission import history, seed  # noqa: F401 -- real store fixture

ISSUE_ID = "o/r:1"
SHA = "a" * 40
MARKER = {"run": "r1", "op": "o1", "phase": "pushed", "branch": "dev", "commit": SHA,
          "commit_type": "Direct Commit"}


def forbidden(*args, **kwargs):
    """Any call made after a refusal is a failure."""
    pytest.fail("no GitHub, model, receipt, journal or build call may run here")


def record():
    """The stored record, read through the real store."""
    return storage.load_processed().get(ISSUE_ID)


def put_marker(marker=None):
    """Add a marker to the existing record the way the fix pipeline does."""
    app.update_processed(lambda current: current[ISSUE_ID].update(
        publication_evidence=copy.deepcopy(MARKER if marker is None else marker)))


def snapshot(history):
    """The exact bytes of the history file."""
    return history.read_bytes()


def make_issue():
    """A feature issue that records any label or comment written to it."""
    issue = N(number=1, title="Add a button", body="x <!-- report-type: feature -->", labels=[], pull_request=None,
              html_url="https://example.invalid/issues/1", comments=[], added=[])
    issue.create_comment = issue.comments.append
    issue.add_to_labels = issue.added.append
    return issue


def make_repo(issue):
    """A fake repository that serves the issue and fails on any PR or branch lookup."""
    return N(full_name="o/r", name="r", owner=N(login="o"), default_branch="dev",
             clone_url="https://example.invalid/repo", get_issues=lambda **kw: [issue],
             get_pulls=forbidden, get_branch=lambda name: N(commit=N(sha=SHA)), create_pull=forbidden)


def scan_config():
    """Settings that let the feature scan run on the one fake repository."""
    return {"feature_drive_enabled": True, "feature_drive_repos": ["o/r"], "GITHUB_TOKEN": "t",
            "feature_drive_max_per_cycle": 5}


def run_scan(monkeypatch, issue):
    """Run one scan cycle with the scheduler open and GitHub reduced to the fake repository."""
    repo = make_repo(issue)
    monkeypatch.setattr(feature_drive, "_schedule_check", lambda config: {"allowed": True})
    monkeypatch.setattr(feature_drive, "get_monitored_repos", lambda config: ["o/r"])
    feature_drive.scan_feature_requests(N(get_repo=lambda name: repo), scan_config())
    return repo


# 1. Admission -----------------------------------------------------------------------------------

@pytest.mark.parametrize("marker", [MARKER, {}], ids=["marker", "empty_marker"])
def test_admission_refuses_before_any_github_call_on_key_presence(history, monkeypatch, marker):
    """Any publication_evidence key, even an empty one, refuses before GitHub is read."""
    seed({ISSUE_ID: {"status": "failed", "title": "t", "publication_evidence": marker}})
    monkeypatch.setattr(feature_drive, "read_github_issue_state", forbidden)
    before = snapshot(history)
    admitted, why = feature_drive.issue_admits_work("o/r", 1, ISSUE_ID, {"GITHUB_TOKEN": "t"})
    assert admitted is False and "unreconciled publication evidence" in why and "reconcile" in why
    assert snapshot(history) == before


def test_admission_fails_closed_when_history_is_corrupt(history, monkeypatch):
    """An unreadable history is never treated as "no marker"."""
    history.write_text("{not json")
    monkeypatch.setattr(feature_drive, "read_github_issue_state", forbidden)
    with pytest.raises(storage.ProcessedStoreError):
        feature_drive.issue_admits_work("o/r", 1, ISSUE_ID, {"GITHUB_TOKEN": "t"})


def test_scan_with_existing_marker_skips_before_any_github_model_or_receipt_access(history, monkeypatch):
    """The scan reaches the issue but touches no state read, model, reconcile, build or receipt."""
    seed({ISSUE_ID: {"status": "processing", "title": "t", "publication_evidence": copy.deepcopy(MARKER)}})
    for owner, name in ((feature_drive, "read_github_issue_state"), (feature_drive, "classify"),
                        (feature_build, "build_feature"), (feature_build, "reconcile_published_feature"),
                        (local_requests, "pending"), (local_requests, "status")):
        monkeypatch.setattr(owner, name, forbidden)
    issue = make_issue()
    before = snapshot(history)
    run_scan(monkeypatch, issue)
    assert snapshot(history) == before and issue.comments == [] and issue.added == []


def test_direct_build_with_existing_marker_refuses_before_receipt_or_model_access(history, monkeypatch):
    """build_feature returns an explicit false and changes nothing."""
    seed({ISSUE_ID: {"status": "feature_failed", "title": "t", "publication_evidence": copy.deepcopy(MARKER)}})
    for owner, name in ((feature_drive, "read_github_issue_state"), (local_requests, "pending"),
                        (local_requests, "status"), (local_requests, "consume"),
                        (feature_build, "_build_mode"), (feature_build, "_mark_failed")):
        monkeypatch.setattr(owner, name, forbidden)
    issue = make_issue()
    before = snapshot(history)
    result = feature_build.build_feature(None, make_repo(issue), issue, {"skill": "s"}, {"GITHUB_TOKEN": "t"})
    assert result[0] is False and "publication evidence" in result[1]
    assert snapshot(history) == before and issue.comments == [] and issue.added == []


# 2. Reconcile -----------------------------------------------------------------------------------

def test_reconcile_refuses_before_any_lookup_or_journal_write(history, monkeypatch):
    """The guard runs first: no journal read, PR or branch lookup, and the block propagates."""
    seed({ISSUE_ID: {"status": "processing", "title": "t", "publication_evidence": copy.deepcopy(MARKER)}})
    for name in ("load_feature_publications", "find_existing_pull_request", "clear_feature_publication"):
        monkeypatch.setattr(feature_build, name, forbidden)
    before = snapshot(history)
    issue = make_issue()
    with pytest.raises(fix_engine.PublicationBlocked):
        feature_build.reconcile_published_feature(make_repo(issue), issue, {"dev_branch": "dev"})
    assert snapshot(history) == before


@pytest.mark.parametrize("where", ["open_pr", "merged_pr", "closed_pr", "branch"])
def test_reconcile_block_in_a_writer_propagates_and_is_never_a_recovery(history, monkeypatch, where):
    """A marker appearing after the entry guard blocks every recovery write; nothing is cleared or recovered."""
    seed({ISSUE_ID: {"status": "processing", "title": "t"}})
    pr = N(html_url="https://example.invalid/pr/5", number=5, head=N(sha=SHA), merged=where == "merged_pr")
    issue = make_issue()
    repo = make_repo(issue)
    if where == "open_pr":
        monkeypatch.setattr(feature_build, "find_existing_pull_request", lambda *a: pr)
    else:
        monkeypatch.setattr(feature_build, "find_existing_pull_request", lambda *a: None)
        repo.get_pulls = lambda **kw: [pr] if where in ("merged_pr", "closed_pr") else []
        repo.get_branch = lambda name: N(commit=N(sha=SHA))
    real_load = feature_build.load_feature_publications

    def load_then_marker():
        """The fix pipeline writes its marker right after the entry guard passed."""
        put_marker()
        return real_load()

    monkeypatch.setattr(feature_build, "load_feature_publications", load_then_marker)
    cleared = []
    monkeypatch.setattr(feature_build, "clear_feature_publication", cleared.append)
    with pytest.raises(fix_engine.PublicationBlocked):
        feature_build.reconcile_published_feature(repo, issue, {"dev_branch": "dev"})
    rec = record()
    assert rec["status"] == "processing" and rec["publication_evidence"] == MARKER and cleared == []


def test_drive_reconcile_block_stops_the_issue_before_classify_or_build(history, monkeypatch):
    """Both reconcile call sites stop the issue on PublicationBlocked; no classify, build or fallback."""
    seed({ISSUE_ID: {"status": "processing", "title": "t"}})
    monkeypatch.setattr(feature_drive, "issue_admits_work", lambda *a: (True, ""))

    def blocked(*args, **kwargs):
        """The reconcile guard trips."""
        raise fix_engine.PublicationBlocked([ISSUE_ID])

    monkeypatch.setattr(feature_build, "reconcile_published_feature", blocked)
    monkeypatch.setattr(feature_drive, "classify", forbidden)
    monkeypatch.setattr(feature_build, "build_feature", forbidden)
    before = snapshot(history)
    run_scan(monkeypatch, make_issue())
    assert snapshot(history) == before

    # Second call site: classification said build, and reconcile blocks right before dispatch.
    seed({ISSUE_ID: {"status": "feature_needs_info", "title": "t"}})
    calls = []

    def reconcile(*args, **kwargs):
        """Pass the first site, block the second."""
        calls.append(1)
        if len(calls) == 1:
            return False, None
        raise fix_engine.PublicationBlocked([ISSUE_ID])

    monkeypatch.setattr(feature_build, "reconcile_published_feature", reconcile)
    monkeypatch.setattr(feature_drive, "classify", lambda *a: {"verdict": "build", "skill": "s", "confidence": 0.9})
    before = snapshot(history)
    run_scan(monkeypatch, make_issue())
    assert len(calls) == 2 and snapshot(history) == before


# 3. Writers -------------------------------------------------------------------------------------

def writer_cases(monkeypatch):
    """Each feature_build writer, as a zero-argument call against the issue."""
    monkeypatch.setattr(feature_build, "process_single_issue", forbidden)
    monkeypatch.setattr(feature_build, "_ensure_label", forbidden)
    issue = make_issue()
    repo = N(full_name="o/r")
    return {
        "mark_failed": lambda: feature_build._mark_failed(ISSUE_ID, "boom", extra={"branch": "b"}),
        "mark_built": lambda: feature_build._mark_built(ISSUE_ID, "https://example.invalid/pr/1"),
        "flag_incomplete": lambda: feature_build._flag_incomplete(repo, issue, "why"),
        "handoff": lambda: feature_build._handoff_to_fix_pipeline(repo, issue, {"skill": "s"}, "no model"),
    }, issue


@pytest.mark.parametrize("name", ["mark_failed", "mark_built", "flag_incomplete", "handoff"])
def test_feature_build_writers_refuse_when_a_marker_appears_and_change_nothing(history, monkeypatch, name):
    """Each writer sees the marker inside its own transaction and writes nothing (flag also labels nothing)."""
    seed({ISSUE_ID: {"status": "processing", "title": "t", "feature_checkpoint": {"k": 1}}})
    put_marker()
    cases, issue = writer_cases(monkeypatch)
    before = snapshot(history)
    with pytest.raises(fix_engine.PublicationBlocked):
        cases[name]()
    assert snapshot(history) == before and record()["publication_evidence"] == MARKER
    assert issue.comments == [] and issue.added == []


@pytest.mark.parametrize("name", ["mark_failed", "mark_built", "handoff"])
def test_feature_build_writer_guard_trips_inside_the_transaction_not_only_at_entry(history, monkeypatch, name):
    """With the fresh pre-check unavailable, the transaction itself still refuses and writes nothing."""
    seed({ISSUE_ID: {"status": "processing", "title": "t"}})
    put_marker()
    cases, _ = writer_cases(monkeypatch)
    before = snapshot(history)
    with pytest.raises(fix_engine.PublicationBlocked):
        cases[name]()
    assert snapshot(history) == before


@pytest.mark.parametrize("verdict", ["classifier_error", "flag", "clarify"])
def test_feature_drive_writers_refuse_a_marker_that_appears_late(history, monkeypatch, verdict):
    """classify_failure, replace_flagged and replace_clarification never replace a marked record."""
    seed({ISSUE_ID: {"status": "feature_needs_info", "title": "t"}})
    monkeypatch.setattr(feature_drive, "issue_admits_work", lambda *a: (True, ""))
    monkeypatch.setattr(feature_build, "reconcile_published_feature", lambda *a, **k: (False, None))
    # Only the in-transaction guards are under test: silence the earlier fresh checks.
    monkeypatch.setattr(feature_drive, "check_publication_evidence", lambda issue_id: None)
    external = []
    for name in ("_flag_issue", "_clarify_issue", "_flag_classifier_exhausted"):
        monkeypatch.setattr(feature_drive, name, lambda *a, **k: external.append(1))
    results = {"classifier_error": {"classifier_error": "bad", "reason": "r"},
               "flag": {"verdict": "flag", "boundary_ids": [], "reason": "r"},
               "clarify": {"verdict": "clarify", "questions": ["q"]}}

    def classify_then_marker(*args):
        """The fix pipeline writes its marker while classification runs."""
        put_marker()
        return results[verdict]

    monkeypatch.setattr(feature_drive, "classify", classify_then_marker)
    monkeypatch.setattr(feature_build, "build_feature", forbidden)
    run_scan(monkeypatch, make_issue())
    rec = record()
    assert rec["status"] == "feature_needs_info" and rec["publication_evidence"] == MARKER
    assert "attempts" not in rec and "flag_kind" not in rec


# 3b. Stale classification (point-in-time history check after classify) ---------------------------

NEW_STATES = {
    "awaiting_human": {"status": "awaiting_human", "title": "t", "reason": "a person must decide"},
    "pending_verification": {"status": "pending_verification", "title": "t", "reason": "verify the fix"},
}
VERDICTS = {
    "build": {"verdict": "build", "skill": "s", "confidence": 0.9},
    "flag": {"verdict": "flag", "boundary_ids": ["b"], "reason": "r", "confidence": 0.9},
    "clarify": {"verdict": "clarify", "questions": ["q"], "reason": "r", "confidence": 0.5},
    "classifier_error": {"classifier_error": "bad", "reason": "r"},
}


def patch_github_open_and_reconcile_once(monkeypatch):
    """GitHub reports open, and reconcile finds nothing; returns the list of reconcile calls."""
    monkeypatch.setattr(feature_drive, "read_github_issue_state", lambda *a: ("o", "r", None, "open"))
    monkeypatch.setattr(feature_drive, "note_issue_state", lambda *a: None)
    reconciles = []
    monkeypatch.setattr(feature_build, "reconcile_published_feature",
                        lambda *a, **k: reconciles.append(1) or (False, None))
    return reconciles


@pytest.mark.parametrize("state", list(NEW_STATES))
@pytest.mark.parametrize("verdict", list(VERDICTS))
def test_record_changed_during_classification_is_skipped_without_any_action(history, monkeypatch, verdict, state):
    """A stale verdict never overwrites the new state, labels, comments, reconciles, builds or touches receipts."""
    seed({ISSUE_ID: {"status": "feature_needs_info", "title": "t"}})
    reconciles = patch_github_open_and_reconcile_once(monkeypatch)
    for owner, name in ((feature_drive, "_flag_issue"), (feature_drive, "_clarify_issue"),
                        (feature_drive, "_flag_classifier_exhausted"), (feature_build, "build_feature"),
                        (local_requests, "pending"), (local_requests, "status"), (local_requests, "consume")):
        monkeypatch.setattr(owner, name, forbidden)

    def classify_then_change(*args):
        """Another worker moves the record to its new state while classification runs."""
        app.update_processed(lambda current: current.update({ISSUE_ID: copy.deepcopy(NEW_STATES[state])}))
        return copy.deepcopy(VERDICTS[verdict])

    monkeypatch.setattr(feature_drive, "classify", classify_then_change)
    issue = make_issue()
    run_scan(monkeypatch, issue)
    assert record() == NEW_STATES[state]
    assert reconciles == [1] and issue.comments == [] and issue.added == []


def test_unchanged_record_still_classifies_a_clarify_verdict(history, monkeypatch):
    """Positive control: with the record unchanged, a non-build verdict is still recorded and acted on."""
    seed({ISSUE_ID: {"status": "feature_needs_info", "title": "t"}})
    reconciles = patch_github_open_and_reconcile_once(monkeypatch)
    monkeypatch.setattr(feature_drive, "classify", lambda *a: copy.deepcopy(VERDICTS["clarify"]))
    issue = make_issue()
    run_scan(monkeypatch, issue)
    rec = record()
    assert rec["status"] == "feature_needs_info" and rec["questions"] == ["q"]
    assert reconciles == [1] and issue.comments


def test_history_unreadable_after_classification_stops_before_any_action(history, monkeypatch):
    """A store failure during the stale check propagates: nothing is written, labelled, commented or built."""
    seed({ISSUE_ID: {"status": "feature_needs_info", "title": "t"}})
    reconciles = patch_github_open_and_reconcile_once(monkeypatch)
    for owner, name in ((feature_drive, "_flag_issue"), (feature_drive, "_clarify_issue"),
                        (feature_build, "build_feature")):
        monkeypatch.setattr(owner, name, forbidden)

    def classify_then_corrupt(*args):
        """The history file becomes unreadable while classification runs."""
        history.write_text("{not json")
        return copy.deepcopy(VERDICTS["build"])

    monkeypatch.setattr(feature_drive, "classify", classify_then_corrupt)
    issue = make_issue()
    run_scan(monkeypatch, issue)
    assert history.read_text() == "{not json"
    assert reconciles == [1] and issue.comments == [] and issue.added == []


# 4. Racing marker and build ---------------------------------------------------------------------

def test_marker_racing_classification_leads_to_no_build(history, monkeypatch):
    """A marker written during classification is caught by the post-classification admission."""
    seed({ISSUE_ID: {"status": "feature_needs_info", "title": "t"}})
    monkeypatch.setattr(feature_drive, "read_github_issue_state", lambda *a: ("o", "r", None, "open"))
    monkeypatch.setattr(feature_drive, "note_issue_state", lambda *a: None)
    reconciles = []
    monkeypatch.setattr(feature_build, "reconcile_published_feature",
                        lambda *a, **k: reconciles.append(1) or (False, None))

    def classify_then_marker(*args):
        """The marker lands during classification; the verdict says build."""
        put_marker()
        return {"verdict": "build", "skill": "s", "confidence": 0.9}

    monkeypatch.setattr(feature_drive, "classify", classify_then_marker)
    monkeypatch.setattr(feature_build, "build_feature", forbidden)
    issue = make_issue()
    run_scan(monkeypatch, issue)
    assert reconciles == [1]  # only the pre-classification reconcile ran; none before a build dispatch
    assert record()["publication_evidence"] == MARKER and record()["status"] == "feature_needs_info"
    assert issue.comments == [] and issue.added == []


def test_marker_during_build_stops_without_failure_record_journal_clear_or_receipt_retirement(history, monkeypatch, tmp_path):
    """A marker that appears inside the locked build ends with an explicit false and no further writes."""
    monkeypatch.setattr(local_requests, "PATH", str(tmp_path / "persistent" / "local_requests.json"))  # beside the history
    seed({ISSUE_ID: {"status": "feature_flagged", "title": "t"}})
    calls = []

    def gate(repo_name, number, issue_id, config):
        """Open for the first checks; the marker lands just before the in-lock flag."""
        calls.append(1)
        if len(calls) == 2:
            put_marker()
        return True, ""

    spies = {"clear": [], "retire": [], "failed": []}
    monkeypatch.setattr(feature_build, "issue_admits_work", gate)
    monkeypatch.setattr(feature_build, "_build_mode", lambda config: "mutating_agent")
    monkeypatch.setattr(feature_build, "clear_feature_publication", spies["clear"].append)
    monkeypatch.setattr(local_requests, "consume", lambda *a, **k: spies["retire"].append(a))
    real_mark_failed = feature_build._mark_failed
    monkeypatch.setattr(feature_build, "_mark_failed",
                        lambda *a, **k: spies["failed"].append(1) or real_mark_failed(*a, **k))
    monkeypatch.setattr(feature_build, "_ensure_label", forbidden)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    issue = make_issue()
    before_status = record()["status"]
    result = feature_build.build_feature(None, make_repo(issue), issue, {"skill": "s"}, {"GITHUB_TOKEN": ""})
    assert result[0] is False and "publication evidence" in result[1]
    # Late block: the wording must not claim that nothing happened before it.
    assert "Nothing was changed" not in result[1] and "may already have happened" in result[1]
    assert "preserved" in result[1]
    assert spies == {"clear": [], "retire": [], "failed": []}
    assert record()["status"] == before_status and record()["publication_evidence"] == MARKER
    assert issue.comments == [] and issue.added == []
    assert not feature_build._BUILD_LOCK.locked()


def test_corrupt_history_during_the_guard_fails_closed_for_writers(history, monkeypatch):
    """A writer on an unreadable history raises a store error rather than writing."""
    seed({ISSUE_ID: {"status": "processing", "title": "t"}})
    history.write_text("{not json")
    with pytest.raises(storage.ProcessedStoreError):
        feature_build._mark_failed(ISSUE_ID, "boom")
    assert history.read_text() == "{not json"


@pytest.mark.parametrize("site", ["first", "second"])
def test_reconcile_store_error_stops_the_issue_at_both_call_sites(history, monkeypatch, site):
    """Entry checks pass, then the reconcile's authoritative read fails: no classify, build or receipt access."""
    seed({ISSUE_ID: {"status": "feature_needs_info", "title": "t"}})
    monkeypatch.setattr(feature_drive, "issue_admits_work", lambda *a: (True, ""))
    calls = []

    def reconcile(*args, **kwargs):
        """Pass the first site when testing the second; otherwise the authoritative read fails."""
        calls.append(1)
        if site == "second" and len(calls) == 1:
            return False, None
        raise storage.ProcessedStoreError("authoritative read failed")

    monkeypatch.setattr(feature_build, "reconcile_published_feature", reconcile)
    monkeypatch.setattr(feature_drive, "classify",
                        forbidden if site == "first" else (lambda *a: {"verdict": "build", "skill": "s", "confidence": 0.9}))
    for owner, name in ((feature_build, "build_feature"), (local_requests, "pending"),
                        (local_requests, "status"), (local_requests, "consume")):
        monkeypatch.setattr(owner, name, forbidden)
    issue = make_issue()
    before = snapshot(history)
    run_scan(monkeypatch, issue)
    assert len(calls) == (1 if site == "first" else 2) and snapshot(history) == before
    assert issue.comments == [] and issue.added == []


# 5. Feature checkpoint transactions --------------------------------------------------------------

@pytest.fixture
def checkpoint_repo(tmp_path, monkeypatch):
    """A private git checkout with one committed file, and a private receipt journal."""
    monkeypatch.setattr(local_requests, "PATH", str(Path(storage.STATE_FILE).parent / "requests.json"))  # beside the history
    repo = git.Repo.init(tmp_path / "checkout")
    (tmp_path / "checkout" / "module.py").write_text("value = 1\n")
    repo.index.add(["module.py"])
    repo.index.commit("base")
    return repo


def open_checkpoint(repo):
    """A checkpoint bound to the real history store, as feature_build constructs it."""
    return FeatureCheckpoint(ISSUE_ID, repo, "identity", {"skill": "s"}, storage.load_processed, app.update_processed)


def edit_checkout(repo):
    """Change the proposed tree so save has a real patch to record."""
    Path(repo.working_tree_dir, "module.py").write_text("value = 2\n")


@pytest.mark.parametrize("marker", [MARKER, {}], ids=["dict", "empty_dict"])
@pytest.mark.parametrize("action", ["save", "pause", "pause_uncertain"])
def test_checkpoint_refuses_a_marker_that_appears_after_construction(history, monkeypatch, checkpoint_repo,
                                                                    marker, action):
    """A marker written after the checkpoint was built blocks save and pause, consumes nothing, keeps every byte."""
    seed({ISSUE_ID: {"status": "processing", "title": "t"}})
    checkpoint = open_checkpoint(checkpoint_repo)
    put_marker(marker)
    edit_checkout(checkpoint_repo)
    monkeypatch.setattr(local_requests, "consume", forbidden)
    before = snapshot(history)
    with pytest.raises(fix_engine.PublicationBlocked):
        if action == "save":
            checkpoint.save("guard")
        else:
            checkpoint.pause("capacity", uncertain=action == "pause_uncertain")
    rec = record()
    assert snapshot(history) == before
    assert rec["status"] == "processing" and "reason" not in rec and "feature_checkpoint" not in rec
    assert rec["publication_evidence"] == marker


@pytest.mark.parametrize("marker", [MARKER, {}], ids=["dict", "empty_dict"])
def test_checkpoint_refuses_a_marker_present_before_construction(history, monkeypatch, checkpoint_repo, marker):
    """Evidence already recorded when the checkpoint is built still blocks its first save."""
    seed({ISSUE_ID: {"status": "processing", "title": "t", "publication_evidence": copy.deepcopy(marker)}})
    checkpoint = open_checkpoint(checkpoint_repo)
    edit_checkout(checkpoint_repo)
    monkeypatch.setattr(local_requests, "consume", forbidden)
    before = snapshot(history)
    with pytest.raises(fix_engine.PublicationBlocked):
        checkpoint.save("guard")
    assert snapshot(history) == before and record()["publication_evidence"] == marker


def test_checkpoint_store_error_propagates_and_is_never_success(history, monkeypatch, checkpoint_repo):
    """An unreadable history stops save and pause with the store error; no receipt is consumed."""
    seed({ISSUE_ID: {"status": "processing", "title": "t"}})
    checkpoint = open_checkpoint(checkpoint_repo)
    edit_checkout(checkpoint_repo)
    history.write_text("{not json")
    monkeypatch.setattr(local_requests, "consume", forbidden)
    with pytest.raises(storage.ProcessedStoreError):
        checkpoint.save("guard")
    with pytest.raises(storage.ProcessedStoreError):
        checkpoint.pause("capacity")
    assert history.read_text() == "{not json"


def test_unmarked_save_persists_checkpoint_and_consumes_receipts_once(history, monkeypatch, checkpoint_repo):
    """Without evidence, save writes the proposal and acknowledges its receipts exactly once."""
    seed({ISSUE_ID: {"status": "processing", "title": "t"}})
    checkpoint = open_checkpoint(checkpoint_repo)
    edit_checkout(checkpoint_repo)
    consumed = []
    monkeypatch.setattr(local_requests, "consume", lambda *args: consumed.append(args))
    checkpoint.save("guard", summary={"pr_body": "fixture"})
    rec = record()
    assert rec["status"] == "feature_building" and rec["reason"] == ""
    assert rec["feature_checkpoint"]["stage"] == "guard"
    assert "value = 2" in rec["feature_checkpoint"]["patch"]
    assert "publication_evidence" not in rec
    assert consumed == [(ISSUE_ID, [])]


def test_unmarked_pause_records_the_wait_and_keeps_the_proposal(history, monkeypatch, checkpoint_repo):
    """Without evidence, pause records awaiting_local, or awaiting_human when uncertain, and consumes nothing."""
    seed({ISSUE_ID: {"status": "processing", "title": "t"}})
    checkpoint = open_checkpoint(checkpoint_repo)
    edit_checkout(checkpoint_repo)
    checkpoint.save("guard")
    monkeypatch.setattr(local_requests, "consume", forbidden)
    checkpoint.pause("capacity")
    assert record()["status"] == "awaiting_local" and record()["reason"] == "capacity"
    checkpoint.pause("unclear", uncertain=True)
    rec = record()
    assert rec["status"] == "awaiting_human" and rec["reason"] == "unclear"
    assert rec["feature_checkpoint"]["stage"] == "guard" and "publication_evidence" not in rec
