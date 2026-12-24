"""ab#735: durable ordinary-panel receipts and the strict review record.

Real local_requests journal rows, real app_state records and real
pr_panel_receipts helpers. Only the external edges are replaced: the hub client
(a counting fake), the save function (a failing fake when a test needs it) and
fix_engine.review_fix (a fake that still journals through the real complete()).
"""
import copy

import pytest

import main  # noqa: F401  (imported first to break the main <-> llm_client cycle, as sibling tests do)
import app_state
import fix_engine
import local_requests
import pr_panel_receipts as pp
import pr_review
import workers
from pr_review_retry import MAX_AUTO_QUEUE_RETRIES
from app_state import ReviewPersistenceError

REPO, NUM, KEY = "o/r", 7, "o/r#7"
HEAD = "a" * 40
VERDICT = {"verdict": "Approve", "confidence": 0.9, "critique": "ok"}


class FakePR:
    """The few PR attributes the review helpers read."""

    def __init__(self, title="Fix the thing", body="Describes the change."):
        self.title = title
        self.body = body


class FakeHub:
    """Counts dispatches and status queries; a lost dispatch raises after it is sent.

    ``lose`` loses every dispatch; ``lose_at`` loses only the listed dispatch numbers (1-based).
    ``replies`` is consumed one per dispatch before falling back to ``reply``. A ``done`` status
    answers with the real terminal reply envelope, as the hub does, not a bare request_state."""

    def __init__(self, status="done", reply=None, lose=False, lose_at=()):
        self.status = status
        self.reply = reply or {"status": "SUCCESS", "request_state": "done", "text": "ok"}
        self.replies = []
        self.lose = lose
        self.lose_at = set(lose_at)
        self.on_dispatch = None
        self.dispatches = 0
        self.status_calls = 0

    def request_sync(self, kind, payload, timeout=None, report_failure=None):
        """Answer status queries; a fresh dispatch is sent, then lost when configured."""
        if payload.get("operation") == "status":
            self.status_calls += 1
            if self.status == "done":
                return dict(self.reply, request_state="done")
            return {"request_state": self.status}
        self.dispatches += 1
        if self.on_dispatch:
            self.on_dispatch(self.dispatches)
        if self.lose or self.dispatches in self.lose_at:
            raise RuntimeError("connection lost after send")
        return dict(self.replies.pop(0) if self.replies else self.reply)


class Saves:
    """Fake save_pr_reviews: keeps a deep copy per successful save; raises when ``fail`` is set."""

    def __init__(self):
        self.fail = False
        self.saved = []

    def __call__(self, reviews, durable=False):
        """Record the on-disk image, or fail like a full disk."""
        if self.fail:
            raise OSError("disk full")
        self.durable = getattr(self, "durable", []) + [durable]
        self.saved.append(copy.deepcopy(reviews))


@pytest.fixture
def journal(tmp_path, monkeypatch):
    """Isolate the request journal to a temp file."""
    monkeypatch.setattr(local_requests, "PATH", str(tmp_path / "requests.json"))
    return local_requests


@pytest.fixture
def store(monkeypatch):
    """Isolate pr_reviews in memory and replace the disk save with a recording fake."""
    reviews = {}
    monkeypatch.setitem(app_state.state, "pr_reviews", reviews)
    saves = Saves()
    monkeypatch.setattr(app_state, "save_pr_reviews", saves)
    return saves


@pytest.fixture
def panel_review(monkeypatch):
    """Route fix_engine.review_fix through the real journal; record each call's scope and brief."""
    calls = []
    monkeypatch.setattr(pr_review, "_pr_diff_text", lambda files: "+changed line\n")

    def install(hub, verdict=VERDICT):
        """Install the fake panel for this hub; ERROR replies map to transient panel statuses."""
        def fake_review_fix(repo_path, issue_body, proposed_fixes, task_id=None, **kwargs):
            """Journal the turn exactly as the real panel does, then map the reply."""
            calls.append({"scope": task_id, "brief": issue_body})
            try:
                reply = local_requests.complete(hub, {"task": "review", "prompt": issue_body}, task_id, 30)
            except Exception:  # a lost response: the real panel maps it to an unknown outcome
                return {"status": "dispatch_outcome_unknown"}
            if reply.get("status") == "ERROR":
                transient = {"request_running": "awaiting_local",
                             "request_status_unavailable": "awaiting_local",
                             "no_capacity": "awaiting_local", "no_hub": "awaiting_local"}
                return {"status": transient.get(reply.get("code"), "dispatch_outcome_unknown")}
            if reply.get("status") != "SUCCESS" or not reply.get("text"):
                # A bare request_state=done is not a verdict; only a real terminal reply is.
                return {"status": "dispatch_outcome_unknown"}
            return dict(verdict)
        monkeypatch.setattr(fix_engine, "review_fix", fake_review_fix)
        return calls
    return install


def _use_hub(monkeypatch, hub):
    """Make the status and dispatch path reach this fake hub (None means no hub)."""
    monkeypatch.setattr(workers, "_get_hub_agent_client", lambda: hub)


def _skeptical(pr):
    """Runner for panel 1 under the given scope."""
    return lambda scope: pr_review._skeptical_review(pr, [], {"pr_review_llm_enabled": True},
                                                     repo=REPO, head_sha=HEAD, scope=scope)


def _state_logic(pr):
    """Runner for panel 2 under the given scope."""
    return lambda scope: pr_review._state_logic_review(pr, [], {"pr_review_state_logic_enabled": True},
                                                       repo=REPO, head_sha=HEAD, scope=scope)


def _rec():
    """The in-memory pr_reviews record for the test PR."""
    return app_state.state["pr_reviews"].get(KEY) or {}


def _record(review, review2=None, strict=True):
    """Persist a review result for the test PR through the real record_pr_review."""
    app_state.record_pr_review(REPO, NUM, "Fix the thing", "https://x/7", [], HEAD,
                               review=review, review2=review2, strict=strict)


def test_both_panels_receive_a_scope_and_the_identity_prompt_line(store, journal, panel_review, monkeypatch):
    """Each advisory panel runs under its fixed scope, and its brief opens with the exact identity."""
    calls = panel_review(FakeHub())
    _use_hub(monkeypatch, FakeHub())
    pr = FakePR()
    pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr))
    pp.run_panel(REPO, NUM, 2, pp.identity(pr, HEAD), _state_logic(pr))
    assert [str(c["scope"]) for c in calls] == [
        "pr-review:o/r#7:panel1", "pr-review:o/r#7:panel2"]
    assert all(isinstance(c["scope"], local_requests.ReceiptScope) for c in calls)
    for call in calls:
        assert call["brief"].startswith("REVIEW INPUT IDENTITY: head %s, sha256 %s" % (HEAD, pp.identity(pr, HEAD)))


def test_identity_changes_beyond_the_prompt_cap_and_invalidates_the_checkpoint(store, journal, panel_review, monkeypatch):
    """A tail-only body edit past any truncation point changes the identity and forces a fresh panel."""
    hub = FakeHub()
    calls = panel_review(hub)
    _use_hub(monkeypatch, hub)
    long_body = "x" * 200000
    before = FakePR(body=long_body)
    after = FakePR(body=long_body[:-1] + "y")
    assert pp.identity(before, HEAD) != pp.identity(after, HEAD)
    pp.run_panel(REPO, NUM, 1, pp.identity(before, HEAD), _skeptical(before))
    pp.run_panel(REPO, NUM, 1, pp.identity(after, HEAD), _skeptical(after))
    assert len(calls) == 2
    assert calls[0]["brief"] != calls[1]["brief"]
    assert pp.identity(before, HEAD) in calls[0]["brief"]
    assert pp.identity(after, HEAD) in calls[1]["brief"]


def test_crash_after_network_before_owner_save_recovers_from_status_only(store, journal, panel_review, monkeypatch):
    """A result that reached the journal but not the owner is reused by status, with no new dispatch."""
    hub = FakeHub()
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    ident = pp.identity(pr, HEAD)
    store.fail = True
    with pytest.raises(ReviewPersistenceError):
        pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr))
    assert hub.dispatches == 1
    store.fail = False
    # Restart: the journal holds the terminal reply; status answers done without a new dispatch.
    assert pp.preflight(REPO, NUM, HEAD) is False
    assert hub.dispatches == 1 and hub.status_calls == 0
    review = pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr))
    assert review == VERDICT
    assert hub.dispatches == 1


def test_crash_after_owner_save_before_consume_reuses_the_aggregate(store, journal, panel_review, monkeypatch):
    """The checkpoint is saved first; a crash before consume leaves it reusable and consumable."""
    hub = FakeHub()
    calls = panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    ident = pp.identity(pr, HEAD)
    # An earlier input can have completed before the new aggregate superseded it.
    journal.complete(hub, {"task": "review", "prompt": "older inputs"},
                     str(pp.panel_scope(REPO, NUM, 1)), 30)
    real_consume = local_requests.consume
    crashes = []

    def crash_once(scope, request_ids=None):
        """The first consume crashes, as a restart between save and consume would."""
        if not crashes:
            crashes.append(True)
            raise RuntimeError("crash")
        return real_consume(scope, request_ids)
    monkeypatch.setattr(local_requests, "consume", crash_once)
    with pytest.raises(RuntimeError):
        pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr))
    assert _rec()["panel_receipts"]["1"]["identity"] == ident
    # Restart: the checkpoint answers for the same identity; no panel inference runs again.
    review = pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr))
    assert review == VERDICT
    assert len(calls) == 1
    # Only the delivered row of this invocation goes; the older input's settled row stays.
    remaining = journal.pending(pp.panel_scope(REPO, NUM, 1))
    assert len(remaining) == 1 and all("result" in r for r in remaining.values())


def test_cached_terminal_response_is_served_with_the_hub_gone(store, journal, panel_review, monkeypatch):
    """A checkpointed panel answers without the hub, and its receipts are consumed."""
    hub = FakeHub()
    calls = panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    ident = pp.identity(pr, HEAD)
    pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr))
    _use_hub(monkeypatch, None)
    assert pp.preflight(REPO, NUM, HEAD) is False
    assert pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr)) == VERDICT
    assert len(calls) == 1


def test_disk_failure_does_not_consume_publish_or_approve(store, journal, panel_review, monkeypatch):
    """A failed checkpoint consumes nothing; a failed strict record publishes no approval."""
    hub = FakeHub()
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    consumed = []
    monkeypatch.setattr(local_requests, "consume", lambda scope, ids=None: consumed.append(ids))
    store.fail = True
    with pytest.raises(ReviewPersistenceError):
        pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr))
    assert consumed == []
    assert journal.pending(pp.panel_scope(REPO, NUM, 1)) != {}
    # A strict record that cannot be saved restores memory and raises, so nothing approves.
    app_state.state["pr_reviews"][KEY] = {"repo": REPO, "number": NUM, "head": "old", "approved": False}
    before = copy.deepcopy(app_state.state["pr_reviews"])
    with pytest.raises(ReviewPersistenceError):
        _record({"verdict": "Approve", "confidence": 0.99, "critique": "x"})
    assert app_state.state["pr_reviews"] == before
    assert _rec().get("approved") is False


def test_partial_panel1_complete_and_panel2_capacity_resumes_without_panel1_inference(store, journal, panel_review, monkeypatch):
    """Panel 1 is checkpointed; panel 2 queues on capacity; the next pass runs only panel 2."""
    hub = FakeHub()
    calls = panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    ident = pp.identity(pr, HEAD)
    review = pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr))
    # Panel 2 finds no capacity on the hub; panel 1 has already completed.
    hub.reply = {"status": "ERROR", "code": "no_capacity"}
    state_review = pp.run_panel(REPO, NUM, 2, ident, _state_logic(pr))
    assert review == VERDICT and state_review == {"status": "awaiting_local"}
    _record(review, state_review)
    assert "1" in _rec()["panel_receipts"] and "2" not in _rec()["panel_receipts"]
    # Capacity returns: panel 2 runs; panel 1 is reused from its checkpoint.
    hub.reply = {"status": "SUCCESS", "request_state": "done", "text": "ok"}
    assert pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr)) == VERDICT
    assert pp.run_panel(REPO, NUM, 2, ident, _state_logic(pr)) == VERDICT
    assert [str(c["scope"]) for c in calls] == [
        "pr-review:o/r#7:panel1", "pr-review:o/r#7:panel2", "pr-review:o/r#7:panel2"]


def test_unknown_hold_never_replays_and_force_does_not_bypass_it(store, journal, panel_review, monkeypatch):
    """An unknown panel persists the exact hold and blocks, whatever head or panel is asked for."""
    hub = FakeHub(lose=True)
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr))
    assert hub.dispatches == 1
    hub.status = "unknown"
    assert pp.preflight(REPO, NUM, HEAD) is True
    hold = _rec()["local_hold"]
    assert hold["scope"] == "pr-review:o/r#7:panel1" and hold["panel"] == 1 and hold["id"]
    assert pp.preflight(REPO, NUM, "b" * 40) is True
    assert hub.dispatches == 1


@pytest.mark.parametrize("status", ["running", "unavailable"])
def test_running_or_unavailable_blocks_without_writing_a_hold(store, journal, panel_review, monkeypatch, status):
    """A running or unreachable panel blocks dispatch and writes no hold."""
    hub = FakeHub(lose=True)
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr))
    _use_hub(monkeypatch, None if status == "unavailable" else FakeHub(status="running"))
    assert pp.preflight(REPO, NUM, HEAD) is True
    assert "local_hold" not in _rec()
    assert hub.dispatches == 1


def test_comment_failure_after_checkpoint_keeps_the_result(store, journal, panel_review, monkeypatch):
    """A comment failure after the checkpoint leaves the result recoverable, with no replay."""
    hub = FakeHub()
    calls = panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    ident = pp.identity(pr, HEAD)
    pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr))
    # The comment edit fails here in production; the checkpoint must already be durable.
    assert _rec()["panel_receipts"]["1"]["result"] == VERDICT
    assert pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr)) == VERDICT
    assert len(calls) == 1


def test_review_claim_is_released_on_error_and_refuses_a_second_holder(journal, monkeypatch):
    """The review claim is released even when the body raises, and a busy claim is refused."""
    claim = pp.review_claim_id(REPO, NUM)
    with pytest.raises(RuntimeError):
        with pp.review_claim(REPO, NUM):
            raise RuntimeError("review failed")
    assert fix_engine._claim_issue(claim) is True
    with pytest.raises(ReviewPersistenceError):
        with pp.review_claim(REPO, NUM):
            pass
    fix_engine._release_issue(claim)


def test_ordinary_hold_is_acknowledged_by_exact_request_id_and_keeps_fix_holds(store, journal, panel_review, monkeypatch):
    """The UI's marker is the exact request ID; acknowledgement clears only that scope, and a fix hold is refused."""
    hub = FakeHub(lose=True)
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr))
    hub.status = "unknown"
    assert pp.preflight(REPO, NUM, HEAD) is True
    marker = _rec()["local_hold"]["id"]
    # A wrong marker is not an ordinary hold: the fix path handles it, and nothing changes.
    assert pp.acknowledge_panel_hold(REPO, NUM, "not-the-id") is False
    assert "local_hold" in _rec()
    # Running is refused and keeps the hold.
    hub.status = "running"
    with pytest.raises(ReviewPersistenceError):
        pp.acknowledge_panel_hold(REPO, NUM, marker)
    assert _rec()["local_hold"]["id"] == marker
    # Confirmed unknown: the hold and its journal rows go.
    hub.status = "unknown"
    assert pp.acknowledge_panel_hold(REPO, NUM, marker) is True
    assert "local_hold" not in _rec()
    assert journal.pending(pp.panel_scope(REPO, NUM, 1)) == {}


def test_fix_hold_is_never_overwritten_by_an_ordinary_hold(store, journal, panel_review, monkeypatch):
    """A fix's own hold stays put; an ordinary unknown still blocks dispatch without replacing it."""
    hub = FakeHub(lose=True)
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr))
    app_state.state["pr_reviews"][KEY] = {"repo": REPO, "number": NUM}
    fix_hold = {"id": "fix-marker", "head": HEAD, "at": "t", "status": "dispatch_outcome_unknown"}
    app_state.state["pr_reviews"][KEY]["local_hold"] = fix_hold
    hub.status = "unknown"
    assert pp.preflight(REPO, NUM, HEAD) is True
    assert _rec()["local_hold"] == fix_hold
    assert pp.acknowledge_panel_hold(REPO, NUM, "fix-marker") is False


def test_ack_failure_keeps_hold_and_retry_succeeds(store, journal, panel_review, monkeypatch):
    """A failed save during acknowledgement restores the hold; the retry clears it."""
    hub = FakeHub(lose=True)
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr))
    hub.status = "unknown"
    pp.preflight(REPO, NUM, HEAD)
    marker = _rec()["local_hold"]["id"]
    store.fail = True
    with pytest.raises(ReviewPersistenceError):
        pp.acknowledge_panel_hold(REPO, NUM, marker)
    assert _rec()["local_hold"]["id"] == marker
    store.fail = False
    assert pp.acknowledge_panel_hold(REPO, NUM, marker) is True
    assert "local_hold" not in _rec()


def test_acknowledging_one_panel_leaves_the_other_panel_blocking(store, journal, panel_review, monkeypatch):
    """After panel 1 is acknowledged, a still-unknown panel 2 is held again by the next preflight."""
    hub = FakeHub(lose=True)
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr))
    pp.run_panel(REPO, NUM, 2, pp.identity(pr, HEAD), _state_logic(pr))
    hub.status = "unknown"
    pp.preflight(REPO, NUM, HEAD)
    first = _rec()["local_hold"]
    assert first["panel"] == 1
    assert pp.acknowledge_panel_hold(REPO, NUM, first["id"]) is True
    assert pp.preflight(REPO, NUM, HEAD) is True
    assert _rec()["local_hold"]["panel"] == 2
    assert journal.pending(pp.panel_scope(REPO, NUM, 2)) != {}


def test_strict_record_failure_restores_memory_and_legacy_record_stays_best_effort(store, journal, monkeypatch):
    """A strict record restores the prior state and raises; the legacy call still logs and returns."""
    app_state.state["pr_reviews"][KEY] = {"repo": REPO, "number": NUM, "head": "old", "approved": True}
    before = copy.deepcopy(app_state.state["pr_reviews"])
    store.fail = True
    with pytest.raises(ReviewPersistenceError):
        _record({"verdict": "Reject", "confidence": 0.1, "critique": "x"})
    assert app_state.state["pr_reviews"] == before
    assert app_state.record_pr_review(REPO, NUM, "t", "u", [], HEAD, review={"verdict": "Approve"}) is None
    assert _rec()["head"] == HEAD


def test_panel_checkpoints_survive_partial_records_and_drop_when_both_panels_are_final(store, journal, monkeypatch):
    """A partial record keeps the completed panel's checkpoint; a final record drops checkpoints."""
    app_state.state["pr_reviews"][KEY] = {
        "repo": REPO, "number": NUM,
        "panel_receipts": {"1": {"identity": "i", "result": VERDICT, "request_ids": []}},
    }
    _record(VERDICT, {"status": "awaiting_local"})
    assert "1" in _rec()["panel_receipts"]
    _record(VERDICT, {"verdict": "Approve", "confidence": 0.9, "critique": "ok"})
    assert "panel_receipts" not in _rec()
    assert store.durable[-1] is True


# --------------------------------------------------------------------------------------
# Integration: the real _review_one, a lightweight PR, the real record and receipt helpers.
# --------------------------------------------------------------------------------------

CONFIG = {"pr_review_llm_enabled": True, "pr_review_state_logic_enabled": True}


class FakeComment:
    """A review comment whose edit can be made to fail."""

    def __init__(self, body, fail_edit=False):
        self.body = body
        self.fail_edit = fail_edit

    def edit(self, body):
        """Replace the body, or fail like a GitHub error."""
        if self.fail_edit:
            raise RuntimeError("500 edit failed")
        self.body = body


class ReviewPR:
    """The PR attributes _review_one reads, with a comment that can fail to post."""

    def __init__(self, title="Fix the thing", body="Describes the change.", sha=HEAD):
        self.title, self.body, self.number = title, body, NUM
        self.html_url, self.draft, self.created_at = "https://x/7", False, None
        self.head = type("H", (), {"sha": sha, "ref": "feature/x"})()
        self.base = type("B", (), {"ref": "main"})()
        self.comment = None
        self.fail_create = False
        self.on_create = None

    def get_files(self):
        """No changed files; the checks are stubbed."""
        return []

    def create_issue_comment(self, body):
        """Post the comment, after the test's hook, unless told to fail."""
        if self.on_create:
            self.on_create()
        if self.fail_create:
            raise RuntimeError("500 create failed")
        self.comment = FakeComment(body)


class FakeRepo:
    """The repo attributes _review_one reads."""
    full_name = REPO
    default_branch = "main"

    def get_commit(self, sha):
        """A commit whose status write always works."""
        return type("C", (), {"create_status": staticmethod(lambda **kw: None)})()


class Harness:
    """Stubs every external edge of _review_one except panels, receipts and the record."""

    def __init__(self, monkeypatch):
        self.remediated = []
        self.merged = []
        self.claim_free_at_remediation = []
        self.record_claim_held = []
        for name, value in (("check_parity", lambda repo, changed: []),
                            ("_resolve_cross_repo_twins", lambda gh, findings, since=None: findings),
                            ("check_secrets", lambda files: []),
                            ("find_missing_tooltips_in_files", lambda files: []),
                            ("check_undefined_names_verified", lambda repo, files, sha: ([], [])),
                            ("check_unattended_mutation", lambda files: []),
                            ("_fleet_findings", lambda *a, **k: []),
                            ("check_test_regressions", lambda *a, **k: []),
                            ("_summarize_changes", lambda *a, **k: "summary"),
                            ("_local_review", lambda *a, **k: None),
                            ("_attestation_still_holds", lambda *a, **k: True),
                            ("_find_marker_comment", lambda pr: pr.comment),
                            ("_render", lambda findings, head_sha, *a, **k: "<!-- head: %s -->" % head_sha),
                            ("_maybe_auto_remediate", self._remediate),
                            ("_maybe_auto_merge", self._merge)):
            monkeypatch.setattr(pr_review, name, value)
        real_record = app_state.record_pr_review

        def record(*args, **kwargs):
            """Note whether the review claim is held while the final record is written."""
            self.record_claim_held.append(not _claim_free())
            return real_record(*args, **kwargs)
        monkeypatch.setattr(pr_review, "record_pr_review", record)

    def _remediate(self, gh, repo, pr, config):
        """Remember that remediation ran and whether the review claim was free by then."""
        self.remediated.append(_rec().get("head"))
        self.claim_free_at_remediation.append(_claim_free())
        return False

    def _merge(self, gh, repo, pr, config):
        """Remember that the merge gate ran, and whether the record it reads is committed."""
        self.merged.append(_rec().get("head"))

    def scan(self, pr, force=False):
        """Run the real _review_one once."""
        pr_review._review_one(None, FakeRepo(), pr, CONFIG, force=force)


def _claim_free():
    """True when the per-PR review claim is free (it is taken and released to find out)."""
    claim = pp.review_claim_id(REPO, NUM)
    if fix_engine._claim_issue(claim):
        fix_engine._release_issue(claim)
        return True
    return False


@pytest.fixture
def harness(store, journal, panel_review, monkeypatch):
    """A _review_one harness with a fake panel and a counting hub; returns (harness, hub, pr, calls)."""
    hub = FakeHub()
    calls = panel_review(hub)
    _use_hub(monkeypatch, hub)
    return Harness(monkeypatch), hub, ReviewPR(), calls


def test_force_never_discards_a_staged_aggregate(store, journal, panel_review, monkeypatch):
    """A forced scan reuses the staged panel result; once the final record drops it, force runs fresh."""
    hub = FakeHub()
    calls = panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    ident = pp.identity(pr, HEAD)
    pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr))
    assert pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr), force=True) == VERDICT
    assert len(calls) == 1
    # A changed full body is a new input: the staged checkpoint no longer applies.
    other = FakePR(body="Describes another change.")
    pp.run_panel(REPO, NUM, 1, pp.identity(other, HEAD), _skeptical(other), force=True)
    assert len(calls) == 2
    # After the owner's final strict commit the checkpoint is gone, so force starts fresh.
    _record(VERDICT, None)
    assert "panel_receipts" not in _rec()
    pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr), force=True)
    assert len(calls) == 3


@pytest.mark.parametrize("force", [False, True])
def test_review_one_partial_panel1_done_panel2_capacity_resumes_without_panel1_inference(harness, force):
    """Panel 1 completes, panel 2 lacks capacity; the next scan (even forced) runs only panel 2."""
    h, hub, pr, calls = harness
    hub.replies = [dict(hub.reply), {"status": "ERROR", "code": "no_capacity"}]
    h.scan(pr)
    assert hub.dispatches == 2 and "1" in _rec()["panel_receipts"]
    assert _rec()["panel2_status"] == "awaiting_local"
    h.scan(pr, force=force)
    assert hub.dispatches == 3
    assert [str(c["scope"]) for c in calls] == ["pr-review:o/r#7:panel1", "pr-review:o/r#7:panel2",
                                                 "pr-review:o/r#7:panel2"]
    assert "panel_receipts" not in _rec() and _rec()["panel2_verdict"] == "Approve"
    assert journal_empty()


def journal_empty():
    """True when neither ordinary panel has any journal row left."""
    return pp.pending_rows(REPO, NUM) == []


@pytest.mark.parametrize("lost", [1, 2])
def test_review_one_lost_response_unknown_running_unavailable_then_done_completes_without_replay(
        harness, monkeypatch, lost):
    """A lost response goes unknown, running, unreachable, then done; the review finishes by status only."""
    h, hub, pr, calls = harness
    hub.lose_at = {lost}
    h.scan(pr)
    assert hub.dispatches == lost
    hub.status = "unknown"
    h.scan(pr)
    hold = _rec()["local_hold"]
    assert hold["panel"] == lost and hold["id"]
    for state in ("running", "unavailable"):
        if state == "unavailable":
            _use_hub(monkeypatch, None)
        else:
            hub.status = state
        h.scan(pr, force=True)
        assert _rec()["local_hold"] == hold and hub.dispatches == lost
    # The hub answers again and reports a terminal reply: only now does the hold clear.
    _use_hub(monkeypatch, hub)
    hub.status = "done"
    h.scan(pr)
    assert not _rec().get("local_hold")
    assert hub.dispatches == 2
    assert _rec()["panel_verdict"] == "Approve" and _rec()["panel2_verdict"] == "Approve"
    assert "panel_receipts" not in _rec() and journal_empty()
    # Merge ran once after the first (unknown-outcome) scan and once after the completed review.
    assert h.merged == [HEAD, HEAD]


@pytest.mark.parametrize("fail_dispatch", [1, 2])
def test_review_one_cached_terminal_result_before_owner_save_needs_no_status_or_dispatch(
        harness, store, fail_dispatch):
    """A result the journal holds but the owner never saved is reused, for either panel, with no requests."""
    h, hub, pr, calls = harness
    hub.on_dispatch = lambda n: setattr(store, "fail", n == fail_dispatch)
    with pytest.raises(ReviewPersistenceError):
        h.scan(pr)
    store.fail = False
    sent, queried = hub.dispatches, hub.status_calls
    assert sent == fail_dispatch
    h.scan(pr)
    assert hub.dispatches == 2
    assert hub.status_calls == queried == 0
    assert _rec()["panel_verdict"] == "Approve" and _rec()["panel2_verdict"] == "Approve"
    assert journal_empty() and "panel_receipts" not in _rec()


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("change", ["none", "head", "body"])
@pytest.mark.parametrize("status", ["unknown", "running"])
def test_review_one_unresolved_request_is_not_bypassed_by_force_head_or_body(harness, force, change, status):
    """An unresolved request blocks the scan whatever changed: no dispatch, no comment, no record."""
    h, hub, pr, calls = harness
    hub.lose = True
    h.scan(pr)
    assert hub.dispatches == 1
    hub.lose = False
    hub.status = status
    if change == "head":
        pr.head.sha = "b" * 40
    elif change == "body":
        pr.body = "A different description."
    comment = pr.comment.body
    h.scan(pr, force=force)
    assert hub.dispatches == 1 and pr.comment.body == comment
    assert h.merged == [HEAD]
    assert bool(_rec().get("local_hold")) == (status == "unknown")


@pytest.mark.parametrize("change", ["head", "body"])
def test_review_one_done_status_resumes_even_after_a_head_or_body_edit(harness, change):
    """A terminal result found by status lets the review finish; the stale row of the old input is preserved."""
    h, hub, pr, calls = harness
    hub.lose = True
    h.scan(pr)
    hub.lose = False
    hub.status = "unknown"
    h.scan(pr)
    hub.status = "done"
    if change == "head":
        pr.head.sha = "b" * 40
    else:
        pr.body = "A different description."
    h.scan(pr, force=True)
    assert not _rec().get("local_hold") and _rec()["panel_verdict"] == "Approve"
    # The stale-input row was never delivered to this invocation, so it is preserved (not broad-retired).
    assert all("result" in r for r in pp.pending_rows(REPO, NUM))
    dispatches = hub.dispatches
    h.scan(pr)
    assert hub.dispatches == dispatches
    assert all("result" in r for r in pp.pending_rows(REPO, NUM))


@pytest.mark.parametrize("field", ["ref", "sha"])
def test_staged_panels_are_invalidated_when_the_diff_base_changes(harness, field):
    """A retarget or base advance changes the reviewed diff even with the same head and description."""
    h, hub, pr, calls = harness
    pr.fail_create = True
    with pytest.raises(RuntimeError):
        h.scan(pr)
    assert hub.dispatches == 2 and set(_rec()["panel_receipts"]) == {"1", "2"}
    setattr(pr.base, field, "changed-base")
    pr.fail_create = False
    h.scan(pr)
    assert hub.dispatches == 4 and not _rec().get("panel_receipts")


def _queue_panel2(monkeypatch):
    """Make panel 2 always queue for retry, and return the list that counts each real run."""
    runs = []

    def state_logic(pr, files, config, repo=None, head_sha=None, scope=None):
        """Count one panel 2 run and report it unavailable, as a busy local agent does."""
        runs.append(scope)
        return {"status": "queue_for_retry"}
    monkeypatch.setattr(pr_review, "_state_logic_review", state_logic)
    return runs


@pytest.mark.parametrize("terminal_row", [False, True])
def test_exhausted_panel2_retries_stop_polling_and_force_resumes_only_panel2(harness, monkeypatch, terminal_row):
    """Once panel 2 uses its automatic retries, polls stop re-running it; force runs panel 2 once more."""
    h, hub, pr, calls = harness
    runs = _queue_panel2(monkeypatch)
    for _ in range(MAX_AUTO_QUEUE_RETRIES):
        h.scan(pr)
    assert len(runs) == MAX_AUTO_QUEUE_RETRIES and "1" in _rec()["panel_receipts"]
    # A completed panel 2 vote may sit in the journal, unsaved; the cache may reuse it.
    if terminal_row:
        local_requests.complete(hub, {"task": "review", "prompt": "completed vote"},
                                pp.panel_scope(REPO, NUM, 2), 30)
    receipts, rows = copy.deepcopy(_rec()["panel_receipts"]), pp.pending_rows(REPO, NUM)
    assert bool(rows) == terminal_row
    h.scan(pr)
    h.scan(pr)
    assert len(runs) == MAX_AUTO_QUEUE_RETRIES and len(calls) == 1
    assert _rec()["panel_receipts"] == receipts and pp.pending_rows(REPO, NUM) == rows
    # Explicit force resumes the unfinished panel 2 and never re-infers the checkpointed panel 1.
    h.scan(pr, force=True)
    assert len(runs) == MAX_AUTO_QUEUE_RETRIES + 1 and len(calls) == 1


@pytest.mark.parametrize("change", ["head", "body", "base_sha", "base_ref"])
def test_exhausted_queue_reruns_when_the_reviewed_input_changes(harness, monkeypatch, change):
    """A new head, description or base invalidates the exhausted cache: panel 2 runs on the fresh input."""
    h, hub, pr, calls = harness
    runs = _queue_panel2(monkeypatch)
    for _ in range(MAX_AUTO_QUEUE_RETRIES):
        h.scan(pr)
    assert len(runs) == MAX_AUTO_QUEUE_RETRIES and len(calls) == 1
    if change == "head":
        pr.head.sha = "b" * 40
    elif change == "body":
        pr.body = "A different description."
    elif change == "base_sha":
        pr.base.sha = "c" * 40
    else:
        pr.base.ref = "release"
    h.scan(pr)
    assert len(runs) == MAX_AUTO_QUEUE_RETRIES + 1 and len(calls) == 2
    assert _rec()["panel_receipts"]["1"]["identity"] == pp.identity(pr, pr.head.sha)


@pytest.mark.parametrize("field", ["base_sha", "base_ref"])
def test_panel1_queue_exhaustion_resets_when_the_base_changes(harness, monkeypatch, field):
    """Panel 1 that keeps queuing stops at the retry ceiling; a changed base earns one fresh retry budget."""
    h, hub, pr, calls = harness
    runs = []

    def skeptical(*args, **kwargs):
        """Count one panel 1 run and report it unavailable, as a busy local agent does."""
        runs.append(kwargs.get("scope"))
        return {"status": "queue_for_retry"}
    monkeypatch.setattr(pr_review, "_skeptical_review", skeptical)
    for _ in range(MAX_AUTO_QUEUE_RETRIES):
        h.scan(pr)
    assert len(runs) == MAX_AUTO_QUEUE_RETRIES
    assert "panel_receipts" not in _rec() and hub.dispatches == 0
    # The ceiling is reached: an unchanged re-scan runs nothing.
    h.scan(pr)
    assert len(runs) == MAX_AUTO_QUEUE_RETRIES
    if field == "base_sha":
        pr.base.sha = "c" * 40
    else:
        pr.base.ref = "release"
    # One scan on the new base runs panel 1 once and restarts the count at 1.
    h.scan(pr)
    assert len(runs) == MAX_AUTO_QUEUE_RETRIES + 1
    assert _rec()["queue_retry_count"] == 1
    assert _rec()["review_identity"] == pp.identity(pr, HEAD)
    # The remaining attempts run, then the ceiling binds again and polling stops.
    for _ in range(MAX_AUTO_QUEUE_RETRIES - 1):
        h.scan(pr)
    assert len(runs) == 2 * MAX_AUTO_QUEUE_RETRIES
    h.scan(pr)
    assert len(runs) == 2 * MAX_AUTO_QUEUE_RETRIES


@pytest.mark.parametrize("field", ["title", "body", "base_sha", "base_ref", "head"])
def test_completed_review_is_reused_until_any_reviewed_input_changes(harness, field):
    """A completed review is cached while its inputs hold; editing any of them reruns both panels once."""
    h, hub, pr, calls = harness
    h.scan(pr)
    assert hub.dispatches == 2
    h.scan(pr)
    assert hub.dispatches == 2
    if field == "title":
        pr.title = "Retitled the thing"
    elif field == "body":
        pr.body = "A different description."
    elif field == "base_sha":
        pr.base.sha = "c" * 40
    elif field == "base_ref":
        pr.base.ref = "release"
    else:
        pr.head.sha = "b" * 40
    h.scan(pr)
    assert hub.dispatches == 4
    assert _rec()["review_identity"] == pp.identity(pr, pr.head.sha)


def test_legacy_record_without_identity_is_reviewed_once_then_cached(harness):
    """A record saved before review_identity existed reruns exactly once, then caches on the new identity."""
    h, hub, pr, calls = harness
    h.scan(pr)
    assert hub.dispatches == 2
    _rec().pop("review_identity")
    h.scan(pr)
    assert hub.dispatches == 4
    assert _rec()["review_identity"] == pp.identity(pr, HEAD)
    h.scan(pr)
    assert hub.dispatches == 4


@pytest.mark.parametrize("mode", ["create", "edit"])
def test_review_one_comment_failure_keeps_the_aggregate_and_the_next_scan_does_not_reinfer(harness, mode):
    """A comment create or edit failure leaves the staged aggregate; the next scan posts it without inference."""
    h, hub, pr, calls = harness
    if mode == "create":
        pr.fail_create = True
    else:
        pr.comment = FakeComment("old", fail_edit=True)
    with pytest.raises(RuntimeError):
        h.scan(pr)
    assert hub.dispatches == 2 and set(_rec()["panel_receipts"]) == {"1", "2"}
    assert h.remediated == [] and h.merged == [] and _claim_free()
    pr.fail_create = False
    if pr.comment:
        pr.comment.fail_edit = False
    h.scan(pr)
    assert hub.dispatches == 2 and len(calls) == 2
    assert "panel_receipts" not in _rec() and _rec()["panel2_verdict"] == "Approve"
    assert h.merged == [HEAD]


def test_review_one_final_record_failure_consumes_nothing_more_and_cannot_remediate_or_merge(harness, store):
    """A failed final save keeps the checkpoints, publishes no approval and acts on nothing."""
    h, hub, pr, calls = harness
    pr.on_create = lambda: setattr(store, "fail", True)
    with pytest.raises(ReviewPersistenceError):
        h.scan(pr)
    assert hub.dispatches == 2 and h.remediated == [] and h.merged == []
    assert set(_rec()["panel_receipts"]) == {"1", "2"} and not _rec().get("approved")
    assert "panel_verdict" not in _rec() and _claim_free()
    store.fail = False
    pr.on_create = None
    h.scan(pr)
    assert hub.dispatches == 2 and "panel_receipts" not in _rec() and h.merged == [HEAD]


def test_review_one_holds_the_claim_through_comment_and_record_and_frees_it_before_remediation(harness):
    """The claim is held while the comment posts and the record saves, and free before remediation and merge."""
    h, hub, pr, calls = harness
    held_at_comment = []
    pr.on_create = lambda: held_at_comment.append(not _claim_free())
    h.scan(pr)
    assert held_at_comment == [True] and h.record_claim_held == [True]
    assert h.claim_free_at_remediation == [True] and _claim_free()


def test_review_one_claim_busy_defers_without_any_dispatch(harness):
    """A scan that finds the review claim taken defers; it dispatches nothing and releases nothing it never held."""
    h, hub, pr, calls = harness
    claim = pp.review_claim_id(REPO, NUM)
    assert fix_engine._claim_issue(claim)
    try:
        with pytest.raises(ReviewPersistenceError):
            h.scan(pr)
        assert hub.dispatches == 0
        assert not fix_engine._claim_issue(claim)
    finally:
        fix_engine._release_issue(claim)


def test_review_one_marker_ack_for_one_panel_keeps_the_other_unknown_panel_held(harness):
    """Acknowledging panel 1's marker leaves panel 2's unknown request holding the PR."""
    h, hub, pr, calls = harness
    hub.lose = True
    hub.on_dispatch = None
    # Both panels run (a fake panel 1 approval is not needed: force each panel through the helper).
    ident = pp.identity(pr, HEAD)
    pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr))
    pp.run_panel(REPO, NUM, 2, ident, _state_logic(pr))
    hub.lose = False
    hub.status = "unknown"
    h.scan(pr)
    first = _rec()["local_hold"]
    assert first["panel"] == 1 and pp.acknowledge_panel_hold(REPO, NUM, first["id"]) is True
    h.scan(pr)
    assert _rec()["local_hold"]["panel"] == 2 and hub.dispatches == 2
    assert h.merged == []


# ---- preflight: status reconciliation of a previously unknown panel ---------------------


def _unknown_hold(hub, monkeypatch, pr, panel=1):
    """Lose panel ``panel``'s dispatch, report it unknown and return its persisted ordinary hold."""
    hub.lose = True
    run = _skeptical(pr) if panel == 1 else _state_logic(pr)
    pp.run_panel(REPO, NUM, panel, pp.identity(pr, HEAD), run)
    hub.lose = False
    hub.status = "unknown"
    assert pp.preflight(REPO, NUM, HEAD) is True
    return _rec()["local_hold"]


def test_hold_clears_durably_when_status_later_proves_the_request_done(store, journal, panel_review, monkeypatch):
    """A hold made while the request was unknown is cleared by status alone once it is done, and only it."""
    hub = FakeHub()
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    _unknown_hold(hub, monkeypatch, pr)
    _rec()["local_in_flight"] = {"id": "fix", "head": HEAD, "at": "t"}
    hub.status = "done"
    saves = len(store.saved)
    assert pp.preflight(REPO, NUM, HEAD) is False
    assert "local_hold" not in _rec() and _rec()["local_in_flight"]["id"] == "fix"
    assert len(store.saved) == saves + 1 and "local_hold" not in store.saved[-1][KEY]


def test_hold_stays_when_running_unavailable_unknown_or_the_request_vanished(store, journal, panel_review, monkeypatch):
    """Only explicit terminal proof clears an ordinary hold; a vanished row, running or unknown never does."""
    hub = FakeHub()
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    hold = _unknown_hold(hub, monkeypatch, FakePR())
    for state in ("running", "unknown"):
        hub.status = state
        assert pp.preflight(REPO, NUM, HEAD) is True and _rec()["local_hold"] == hold
    _use_hub(monkeypatch, None)
    assert pp.preflight(REPO, NUM, HEAD) is True and _rec()["local_hold"] == hold
    # The row vanishes (a crashed acknowledgement): that is not proof; the hold stays.
    local_requests.acknowledge_stopped(pp.panel_scope(REPO, NUM, 1))
    _use_hub(monkeypatch, hub)
    hub.status = "done"
    assert pp.preflight(REPO, NUM, HEAD) is True and _rec()["local_hold"] == hold


def test_a_human_hold_naming_no_tracked_request_stays_held(store, journal, monkeypatch):
    """An old hold whose scope names this PR's panel but has no journal row is never auto-cleared."""
    _use_hub(monkeypatch, FakeHub())
    hold = {"id": "1-" + "a" * 32, "scope": "pr-review:o/r#7:panel1", "panel": 1, "head": HEAD,
            "at": "t", "status": "dispatch_outcome_unknown"}
    app_state.state["pr_reviews"][KEY] = {"repo": REPO, "number": NUM, "local_hold": hold}
    assert pp.preflight(REPO, NUM, HEAD) is True and _rec()["local_hold"] == hold


def test_clearing_panel1_hold_still_blocks_on_panel2_unknown_and_holds_it(store, journal, panel_review, monkeypatch):
    """Both panels are reconciled: panel 1 done clears its hold, panel 2 unknown then takes the hold."""
    hub = FakeHub(lose=True)
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    ident = pp.identity(pr, HEAD)
    pp.run_panel(REPO, NUM, 1, ident, _skeptical(pr))
    hub.status = "unknown"
    assert pp.preflight(REPO, NUM, HEAD) is True
    pp.run_panel(REPO, NUM, 2, ident, _state_logic(pr))
    # Panel 1's request completes; panel 2 stays unknown.
    row1 = next(iter(journal.pending(pp.panel_scope(REPO, NUM, 1)).values()))
    local_requests._change(lambda rows: [r.update(result={"status": "SUCCESS", "text": "ok"})
                                         for r in rows.values() if r["request_id"] == row1["request_id"]])
    assert pp.preflight(REPO, NUM, HEAD) is True
    assert _rec()["local_hold"]["panel"] == 2


def test_persisting_a_review_hold_keeps_a_fix_in_flight_marker(store, journal, panel_review, monkeypatch):
    """The ordinary hold writes only local_hold; a fix's in-flight marker is left exactly as it was."""
    hub = FakeHub(lose=True)
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr))
    marker = {"id": "fix", "head": HEAD, "at": "t"}
    app_state.state["pr_reviews"][KEY] = {"repo": REPO, "number": NUM, "local_in_flight": marker}
    hub.status = "unknown"
    assert pp.preflight(REPO, NUM, HEAD) is True
    assert _rec()["local_in_flight"] == marker and _rec()["local_hold"]["panel"] == 1


# ---- app_state: strict rollback inside the lock, and eviction protection ----------------


class HookLock:
    """A task-state lock that runs a hook the instant it is released after an armed save failure."""

    def __init__(self):
        self.inner = app_state.threading.Lock()
        self.after_release = None
        self.log = []

    def __enter__(self):
        """Take the lock."""
        self.inner.acquire()
        return self

    def __exit__(self, *exc):
        """Release, then run the armed hook (another writer slipping in between two critical sections)."""
        self.inner.release()
        hook, self.after_release = self.after_release, None
        if hook:
            hook()


def test_strict_rollback_happens_inside_the_lock_and_never_erases_another_pr(store, monkeypatch):
    """No other writer can see an unsaved approval or have its durable write erased by the rollback."""
    lock = HookLock()
    monkeypatch.setattr(app_state, "_task_state_lock", lock)
    reviews = app_state.state["pr_reviews"]
    reviews[KEY] = {"repo": REPO, "number": NUM, "head": "old", "approved": False}
    seen = []

    def other_writer():
        """Another PR's record is saved the moment the lock is free; it records what it can see of PR 7."""
        with lock.inner:
            seen.append(dict(reviews.get(KEY) or {}))
            reviews["o/r#8"] = {"repo": REPO, "number": 8, "approved": True}

    def failing_save(current, durable=False):
        """The disk write fails; the other writer is armed to run as soon as the lock is released."""
        lock.after_release = other_writer
        raise OSError("disk full")
    monkeypatch.setattr(app_state, "save_pr_reviews", failing_save)
    with pytest.raises(ReviewPersistenceError):
        _record({"verdict": "Approve", "confidence": 0.99, "critique": "x"})
    # The other writer ran after the rollback: it saw the restored record, and its write survived.
    assert seen == [{"repo": REPO, "number": NUM, "head": "old", "approved": False}]
    assert reviews["o/r#8"]["approved"] is True
    assert reviews[KEY]["head"] == "old" and reviews[KEY]["approved"] is False


def test_strict_rollback_restores_an_evicted_record_and_legacy_stays_best_effort(store, monkeypatch):
    """A strict failure restores every mutated or evicted entry; the legacy call keeps its in-memory update."""
    monkeypatch.setattr(app_state, "_PR_REVIEWS_MAX", 1)
    reviews = app_state.state["pr_reviews"]
    reviews["o/r#1"] = {"repo": REPO, "number": 1, "merged": True}
    store.fail = True
    with pytest.raises(ReviewPersistenceError):
        _record(VERDICT)
    assert list(reviews) == ["o/r#1"]
    app_state.record_pr_review(REPO, NUM, "t", "u", [], HEAD, review=VERDICT)
    assert KEY in reviews


def test_records_with_staged_panel_receipts_are_never_evicted(store, monkeypatch):
    """A low cap and another PR's save evict a plain record, never one holding a staged aggregate."""
    monkeypatch.setattr(app_state, "_PR_REVIEWS_MAX", 2)
    reviews = app_state.state["pr_reviews"]
    reviews["o/r#1"] = {"repo": REPO, "number": 1, "closed": True,
                        "panel_receipts": {"1": {"identity": "i", "result": VERDICT, "request_ids": []}}}
    reviews["o/r#2"] = {"repo": REPO, "number": 2, "merged": True}
    _record(VERDICT)
    assert "o/r#1" in reviews and "o/r#2" not in reviews and KEY in reviews


# ---- unknown-outcome envelopes are not results (ab#974: hub "done" + dispatch_outcome_unknown) ----

#: The hub's own lost-response timeout, wrapped by its request journal as a finished request.
WRAPPED_UNKNOWN = {"status": "ERROR", "code": "dispatch_outcome_unknown", "request_state": "done"}
SUCCESS = {"status": "SUCCESS", "request_state": "done", "text": "ok"}


class ByIdHub:
    """Answers status per exact request ID (default ``unknown``); counts every dispatch."""

    def __init__(self, default=None):
        self.by_id = {}
        self.default = default or {"request_state": "unknown"}
        self.dispatches = 0
        self.status_calls = 0

    def request_sync(self, kind, payload, timeout=None, report_failure=None):
        """Status answers come from ``by_id``; any dispatch is counted and succeeds."""
        if payload.get("operation") == "status":
            self.status_calls += 1
            return dict(self.by_id.get(payload["request_id"], self.default))
        self.dispatches += 1
        return dict(SUCCESS)


def _rid(n):
    """A valid, ordered request ID."""
    return f"1700000000-{n:032x}"


def _put(scope, rid, payload=None, **extra):
    """Write one journal row directly, keyed exactly as complete() keys it."""
    import hashlib
    import json as _json
    payload = payload or {"task": "review", "prompt": rid}
    key = hashlib.sha256(_json.dumps([str(scope), payload], sort_keys=True).encode()).hexdigest()
    local_requests._change(lambda rows: rows.__setitem__(
        key, {"scope": str(scope), "task": "review", "request_id": rid, **extra}))
    return payload


def test_wrapped_unknown_reply_is_never_cached_as_a_result_and_holds_without_replay(
        store, journal, panel_review, monkeypatch):
    """A fresh dispatch answered 'done' + dispatch_outcome_unknown stays unresolved and acknowledgeable."""
    hub = FakeHub(reply=dict(WRAPPED_UNKNOWN))
    panel_review(hub)
    _use_hub(monkeypatch, hub)
    pr = FakePR()
    assert pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr)) == {
        "status": "dispatch_outcome_unknown"}
    rows = pp.pending_rows(REPO, NUM)
    assert len(rows) == 1 and "result" not in rows[0]
    assert not any(local_requests.settled(row) for row in rows)
    # The hub keeps answering its wrapped unknown: that is unknown, not done.
    assert pp.reconcile(REPO, NUM)[1] == "unknown"
    assert pp.preflight(REPO, NUM, HEAD) is True
    hold = _rec()["local_hold"]
    assert hold["id"] == rows[0]["request_id"] and hold["panel"] == 1
    # The same turn again (e.g. Reprocess) only queries status; it never re-dispatches.
    assert pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr))["status"] == \
        "dispatch_outcome_unknown"
    assert hub.dispatches == 1 and "local_hold" in _rec()
    # The existing operator acknowledgement now works, and only then is a fresh dispatch allowed.
    assert pp.acknowledge_panel_hold(REPO, NUM, hold["id"]) is True
    assert pp.pending_rows(REPO, NUM) == [] and "local_hold" not in _rec()
    hub.reply = dict(SUCCESS)
    assert pp.preflight(REPO, NUM, HEAD) is False
    assert pp.run_panel(REPO, NUM, 1, pp.identity(pr, HEAD), _skeptical(pr)) == VERDICT
    assert hub.dispatches == 2


def test_legacy_cached_unknown_result_is_unresolved_held_and_never_replayed(store, journal, monkeypatch):
    """A row an older build cached with an unknown envelope reads as unresolved, with its evidence kept."""
    hub = ByIdHub(default=dict(WRAPPED_UNKNOWN))
    _use_hub(monkeypatch, hub)
    scope = pp.panel_scope(REPO, NUM, 1)
    payload = _put(scope, _rid(1), result=dict(WRAPPED_UNKNOWN))
    row = next(iter(local_requests.pending(scope).values()))
    assert "result" not in row and row["inconclusive"]["code"] == "dispatch_outcome_unknown"
    # Same payload: status only, never the cached envelope and never a new dispatch.
    assert local_requests.complete(hub, payload, scope, 30) == {
        "status": "ERROR", "code": "dispatch_outcome_unknown"}
    # A different payload in the same scope is refused while the unknown row is unresolved.
    assert local_requests.complete(hub, {"task": "review", "prompt": "new head"}, scope, 30)["code"] == \
        "dispatch_outcome_unknown"
    assert hub.dispatches == 0
    assert pp.preflight(REPO, NUM, HEAD) is True and _rec()["local_hold"]["id"] == _rid(1)
    # retire/consume never treat it as completed work.
    local_requests.retire_completed(scope)
    local_requests.consume(scope, [_rid(1)])
    assert len(local_requests.pending(scope)) == 1


def test_late_authoritative_completion_recovers_a_cached_unknown_without_dispatch(store, journal, monkeypatch):
    """When status later proves a real result, the hold clears and that result is replayed, no inference."""
    hub = ByIdHub(default=dict(WRAPPED_UNKNOWN))
    _use_hub(monkeypatch, hub)
    scope = pp.panel_scope(REPO, NUM, 1)
    payload = _put(scope, _rid(1), result=dict(WRAPPED_UNKNOWN))
    assert pp.preflight(REPO, NUM, HEAD) is True
    hub.by_id[_rid(1)] = dict(SUCCESS)
    assert pp.preflight(REPO, NUM, HEAD) is False and "local_hold" not in _rec()
    assert local_requests.complete(hub, payload, scope, 30)["text"] == "ok"
    assert hub.dispatches == 0


def test_known_running_sibling_blocks_acknowledgement_and_is_never_discarded(store, journal, monkeypatch):
    """Unknown + running in one scope reports running: the ack is refused and both rows stay."""
    hub = ByIdHub()
    _use_hub(monkeypatch, hub)
    scope = pp.panel_scope(REPO, NUM, 1)
    _put(scope, _rid(1), result=dict(WRAPPED_UNKNOWN))
    _put(scope, _rid(2))
    hub.by_id[_rid(2)] = {"request_state": "running"}
    assert local_requests.reconcile(scope, hub) == "running"
    # Running blocks preflight without a hold; a hold made earlier stays and refuses the ack.
    assert pp.preflight(REPO, NUM, HEAD) is True and "local_hold" not in _rec()
    hold = {"id": _rid(1), "scope": str(scope), "panel": 1, "head": HEAD, "at": "t",
            "status": "dispatch_outcome_unknown"}
    app_state.state["pr_reviews"][KEY] = {"repo": REPO, "number": NUM, "local_hold": dict(hold)}
    with pytest.raises(ReviewPersistenceError, match="running"):
        pp.acknowledge_panel_hold(REPO, NUM, _rid(1))
    # An unreachable hub refuses too.
    _use_hub(monkeypatch, None)
    with pytest.raises(ReviewPersistenceError, match="unavailable"):
        pp.acknowledge_panel_hold(REPO, NUM, _rid(1))
    assert {r["request_id"] for r in local_requests.pending(scope).values()} == {_rid(1), _rid(2)}
    assert _rec()["local_hold"] == hold and hub.dispatches == 0


def test_acknowledgement_removes_only_the_marker_and_keeps_results_and_other_unknowns(
        store, journal, monkeypatch):
    """Mixed scope: the marker row goes; a confirmed result and another unknown row stay, nothing replays."""
    hub = ByIdHub()
    _use_hub(monkeypatch, hub)
    scope = pp.panel_scope(REPO, NUM, 1)
    _put(scope, _rid(1), result=dict(WRAPPED_UNKNOWN))
    _put(scope, _rid(2))
    done_payload = _put(scope, _rid(3), result=dict(SUCCESS))
    assert pp.preflight(REPO, NUM, HEAD) is True
    hold = _rec()["local_hold"]
    assert hold["id"] == _rid(1)
    # Exact marker ownership: another request's ID is not this hold.
    assert pp.acknowledge_panel_hold(REPO, NUM, _rid(2)) is False
    assert pp.acknowledge_panel_hold(REPO, NUM, _rid(1)) is True
    left = {r["request_id"]: r for r in local_requests.pending(scope).values()}
    assert set(left) == {_rid(2), _rid(3)} and local_requests.settled(left[_rid(3)])
    # The other unknown row is held again before any dispatch; the confirmed result is reused.
    assert pp.preflight(REPO, NUM, HEAD) is True and _rec()["local_hold"]["id"] == _rid(2)
    assert local_requests.complete(hub, done_payload, scope, 30)["text"] == "ok"
    assert hub.dispatches == 0


def test_ack_save_failure_in_a_mixed_scope_retries_safely(store, journal, monkeypatch):
    """The marker row is removed, the hold save fails; the retry clears only the hold, the sibling stays held."""
    hub = ByIdHub()
    _use_hub(monkeypatch, hub)
    scope = pp.panel_scope(REPO, NUM, 1)
    _put(scope, _rid(1))
    _put(scope, _rid(2))
    assert pp.preflight(REPO, NUM, HEAD) is True
    store.fail = True
    with pytest.raises(ReviewPersistenceError):
        pp.acknowledge_panel_hold(REPO, NUM, _rid(1))
    assert _rec()["local_hold"]["id"] == _rid(1)
    store.fail = False
    assert pp.acknowledge_panel_hold(REPO, NUM, _rid(1)) is True
    assert [r["request_id"] for r in local_requests.pending(scope).values()] == [_rid(2)]
    assert pp.preflight(REPO, NUM, HEAD) is True and _rec()["local_hold"]["id"] == _rid(2)
    assert hub.dispatches == 0


def test_cached_unknown_in_one_panel_never_touches_the_sibling_panel(store, journal, monkeypatch):
    """Panel 2's confirmed result survives panel 1's acknowledgement and is reused without inference."""
    hub = ByIdHub(default=dict(WRAPPED_UNKNOWN))
    _use_hub(monkeypatch, hub)
    _put(pp.panel_scope(REPO, NUM, 1), _rid(1), result=dict(WRAPPED_UNKNOWN))
    p2 = _put(pp.panel_scope(REPO, NUM, 2), _rid(2), result=dict(SUCCESS))
    assert pp.reconcile(REPO, NUM) == {1: "unknown", 2: "done"}
    assert pp.preflight(REPO, NUM, HEAD) is True
    assert pp.acknowledge_panel_hold(REPO, NUM, _rid(1)) is True
    assert local_requests.complete(hub, p2, pp.panel_scope(REPO, NUM, 2), 30)["text"] == "ok"
    assert hub.dispatches == 0


def test_unreadable_journal_fails_closed_for_preflight_and_acknowledgement(store, journal, monkeypatch):
    """A corrupt journal holds the PR and refuses acknowledgement; it is never read as empty or done."""
    hub = ByIdHub()
    _use_hub(monkeypatch, hub)
    hold = {"id": _rid(1), "scope": "pr-review:o/r#7:panel1", "panel": 1, "head": HEAD, "at": "t",
            "status": "dispatch_outcome_unknown"}
    app_state.state["pr_reviews"][KEY] = {"repo": REPO, "number": NUM, "local_hold": dict(hold)}
    with open(local_requests.PATH, "w", encoding="utf-8") as handle:
        handle.write("{not json")
    assert pp.preflight(REPO, NUM, HEAD) is True
    assert pp.pending_rows(REPO, NUM) is None
    with pytest.raises(ReviewPersistenceError):
        pp.acknowledge_panel_hold(REPO, NUM, _rid(1))
    assert _rec()["local_hold"] == hold and hub.dispatches == 0


def test_fix_scope_unknown_envelope_is_not_done_and_never_replays(journal):
    """A pr-fix / issue scope with a wrapped unknown stays unknown for status and is never re-sent."""
    for scope in ("pr-fix:o/r#7", "o/r:12"):
        hub = ByIdHub(default=dict(WRAPPED_UNKNOWN))
        payload = _put(scope, _rid(len(scope)), result=dict(WRAPPED_UNKNOWN))
        assert local_requests.reconcile(scope, hub) == "unknown"
        assert local_requests.complete(hub, payload, scope, 30)["code"] == "dispatch_outcome_unknown"
        assert hub.dispatches == 0 and len(local_requests.pending(scope)) == 1


def test_review_one_does_not_count_an_unknown_cached_row_as_settled(harness, monkeypatch):
    """Even past preflight, an unknown envelope row keeps the prior unknown status held: no dispatch."""
    h, hub, pr, calls = harness
    hub.lose = True
    h.scan(pr)
    assert hub.dispatches == 1 and _rec()["panel_status"] == "dispatch_outcome_unknown"
    hub.lose = False
    # Defence in depth: assume preflight let the scan through with the legacy cached envelope present.
    rid = pp.pending_rows(REPO, NUM)[0]["request_id"]
    local_requests._change(lambda rows: [r.update(result=dict(WRAPPED_UNKNOWN))
                                         for r in rows.values() if r["request_id"] == rid])
    monkeypatch.setattr(pp, "preflight", lambda *a, **k: False)
    h.scan(pr)
    assert hub.dispatches == 1 and len(calls) == 1


def test_run_panel_retires_only_delivered_ids_and_saves_durably(store, journal):
    """An undelivered settled row survives run_panel, and the checkpoint is saved with fsync first."""
    scope = pp.panel_scope(REPO, NUM, 1)
    _put(scope, _rid(1), result={"x": 1})
    stray = _put(scope, _rid(2), result={"x": 2})

    def runner(sc):
        """Deliver only request 1 to this invocation."""
        sc.delivered.add(_rid(1))
        return dict(VERDICT)

    assert pp.run_panel(REPO, NUM, 1, "ident", runner) == VERDICT
    assert store.durable[-1] is True
    ids = {row["request_id"] for row in local_requests.pending(scope).values()}
    assert ids == {_rid(2)}, "the settled row not delivered here must stay"
    assert stray


def test_run_panel_keeps_receipts_when_the_checkpoint_save_fails(store, journal):
    """No receipt is consumed when the durable checkpoint could not be written."""
    scope = pp.panel_scope(REPO, NUM, 1)
    _put(scope, _rid(1), result={"x": 1})

    def runner(sc):
        """Deliver request 1, then the disk fills."""
        sc.delivered.add(_rid(1))
        store.fail = True
        return dict(VERDICT)

    with pytest.raises(pp.ReviewPersistenceError):
        pp.run_panel(REPO, NUM, 1, "ident", runner)
    assert len(local_requests.pending(scope)) == 1


def test_review_one_cached_scan_keeps_dissent_stats_and_remediation_sees_them(
        store, journal, panel_review, monkeypatch):
    """A fresh review with a dissenting and an unrated seat, then a cached scan: no panel reruns,
    both panels' stored dissent stats survive, and should_remediate still sees the concern."""
    import pr_remediate
    dissent = dict(VERDICT, confidence=0.99, reviews=[
        {"verdict": "Approve", "confidence": 0.99}, {"verdict": "Deny", "confidence": 0.3}, {}])
    hub = FakeHub()
    calls = panel_review(hub, verdict=dissent)
    _use_hub(monkeypatch, hub)
    h, pr = Harness(monkeypatch), ReviewPR()
    h.scan(pr)
    keys = ("panel_dissents", "panel_rated", "panel_unrated", "panel_min_reviewer_confidence",
            "panel2_dissents", "panel2_rated", "panel2_unrated", "panel2_min_reviewer_confidence")
    fresh = {k: _rec()[k] for k in keys}
    assert fresh["panel_dissents"] == fresh["panel2_dissents"] == 1
    assert fresh["panel_unrated"] == fresh["panel2_unrated"] == 1
    assert len(calls) == 2 and hub.dispatches == 2
    # Cached scan: same head, identity and comment.
    h.scan(pr)
    assert len(calls) == 2 and hub.dispatches == 2
    assert {k: _rec()[k] for k in keys} == fresh
    assert _rec()["panel_verdict"] == _rec()["panel2_verdict"] == "Approve"
    should, reason, _deficit = pr_remediate.should_remediate(_rec(), {})
    assert should, reason


REGRESSION = {"level": "error", "title": "1 test(s) newly failing on this PR's branch (not failing on base)",
              "detail": "- `tests/test_x.py::test_y`"}
REGRESSION_CONFIG = dict(CONFIG, pr_test_regression_enabled=True)


class RegressionRun:
    """A counting stand-in for check_test_regressions that returns the queued findings."""

    def __init__(self, monkeypatch, result):
        self.result, self.runs = result, 0
        monkeypatch.setattr(pr_review, "check_test_regressions", self)

    def __call__(self, repo, pr, config, token):
        """Count the suite run and return the queued findings."""
        self.runs += 1
        # Like the real check: nothing is run or found while the opt-in switch is off.
        return list(self.result) if pr_review._regression_check_enabled(config) else []


def _scan(pr, config=REGRESSION_CONFIG):
    """Run the real _review_one once with the given config."""
    pr_review._review_one(None, FakeRepo(), pr, config)


def _regression_setup(store, journal, panel_review, monkeypatch, result=(REGRESSION,)):
    """Fake hub, panels, harness and regression check; returns (calls, check, pr)."""
    hub = FakeHub()
    calls = panel_review(hub)
    _use_hub(monkeypatch, hub)
    harness = Harness(monkeypatch)             # first: it stubs the check, which RegressionRun replaces
    check = RegressionRun(monkeypatch, result)
    check.harness = harness
    return calls, check, ReviewPR()


def test_review_one_regression_error_persists_across_cached_polls_and_restart(
        store, journal, panel_review, monkeypatch):
    """A fresh regression error stays on the record on cached polls: no panel rerun, no suite rerun."""
    calls, check, pr = _regression_setup(store, journal, panel_review, monkeypatch)
    _scan(pr)
    assert _rec()["errors"] == 1 and _rec()["test_regression_findings"][0]["title"] == REGRESSION["title"]
    assert (check.runs, len(calls)) == (1, 2)
    # A restart reloads the record from its saved image; the cached polls then still carry the error.
    app_state.state["pr_reviews"][KEY] = copy.deepcopy(store.saved[-1][KEY])
    for _ in range(2):
        _scan(pr)
        assert _rec()["errors"] == 1 and _rec()["test_regression_findings"] == [REGRESSION]
    assert (check.runs, len(calls)) == (1, 2)


def test_review_one_regression_result_is_not_carried_to_a_new_head_or_identity(
        store, journal, panel_review, monkeypatch):
    """A changed head or changed title/body re-runs the check and never inherits the old result."""
    calls, check, pr = _regression_setup(store, journal, panel_review, monkeypatch)
    _scan(pr)
    check.result = []
    pr.body = "A different description."                  # same comment object, new review identity
    _scan(pr)
    assert check.runs == 2 and _rec()["errors"] == 0 and _rec()["test_regression_findings"] == []
    check.result = [REGRESSION]
    _scan(pr)                                              # cached: the held empty result is kept
    assert check.runs == 2 and _rec()["errors"] == 0
    pr.head.sha = "b" * 40
    _scan(pr)
    assert check.runs == 3 and _rec()["head"] == "b" * 40 and _rec()["errors"] == 1


def _make_legacy(rec, capped=True):
    """Turn a saved record into one written before the field existed (no key, items capped at 20)."""
    del rec["test_regression_findings"]
    if capped:
        rec["items"] = [{"level": "error", "title": "other %d" % i, "detail": ""} for i in range(20)]


@pytest.mark.parametrize("config", [REGRESSION_CONFIG, CONFIG])
def test_review_one_legacy_record_with_errors_is_held_untouched(
        store, journal, panel_review, monkeypatch, caplog, config):
    """A legacy record with errors is left exactly as saved, on or off, restart included:
    no rebuild, remediation, merge, suite run or panel run, even with new static errors present."""
    calls, check, pr = _regression_setup(store, journal, panel_review, monkeypatch)
    _scan(pr)
    h = check.harness
    _make_legacy(_rec())
    legacy = copy.deepcopy(_rec())
    monkeypatch.setattr(pr_review, "check_secrets",
                        lambda files: [{"level": "error", "title": "new secret", "detail": "d"}])
    before = (check.runs, len(calls), len(h.remediated), len(h.merged), len(store.saved))
    for _ in range(2):
        _scan(pr, config)
        # Restart: the in-memory record is replaced by a copy of the same stored image.
        app_state.state["pr_reviews"][KEY] = copy.deepcopy(legacy)
    assert _rec() == legacy
    assert (check.runs, len(calls), len(h.remediated), len(h.merged), len(store.saved)) == before
    assert "cannot be attributed" in caplog.text
    # Re-enabling the check changes nothing: still held.
    _scan(pr)
    assert _rec() == legacy and check.runs == before[0]


def test_review_one_legacy_record_without_errors_is_not_held_and_gets_the_key(
        store, journal, panel_review, monkeypatch):
    """A legacy record with no errors proceeds: no suite or panel run, key stored as None."""
    calls, check, pr = _regression_setup(store, journal, panel_review, monkeypatch, result=())
    _scan(pr)
    del _rec()["test_regression_findings"]
    _scan(pr)
    assert (check.runs, len(calls)) == (1, 2)
    assert _rec()["test_regression_findings"] is None and _rec()["errors"] == 0
    assert len(check.harness.remediated) == 2


def test_review_one_new_disabled_record_with_static_error_is_not_held(
        store, journal, panel_review, monkeypatch):
    """A newly saved record from a disabled check has the key (None), so a positive static error
    never triggers the legacy hold; with the check on later the check runs once (see the
    disabled-to-enabled test), and here its stub returns [] so no pass is claimed or error added."""
    calls, check, pr = _regression_setup(store, journal, panel_review, monkeypatch)
    monkeypatch.setattr(pr_review, "check_secrets",
                        lambda files: [{"level": "error", "title": "secret", "detail": "d"}])
    h = check.harness
    _scan(pr, CONFIG)
    assert _rec()["errors"] == 1 and _rec()["test_regression_findings"] is None
    _scan(pr, CONFIG)
    assert _rec()["errors"] == 1 and _rec()["test_regression_findings"] is None
    check.result = []
    _scan(pr)                                              # enabled: the one run returns []
    assert _rec()["errors"] == 1 and _rec()["test_regression_findings"] == []
    assert len(h.remediated) == 3 and len(h.merged) == 3
    assert (check.runs, len(calls)) == (2, 2)


def test_review_one_disabled_check_holds_nothing_for_a_fresh_review(store, journal, panel_review, monkeypatch):
    """A fresh review with the check off holds no result and a cached poll while off adds nothing;
    a fresh review while off never carries the previous identity's held result."""
    calls, check, pr = _regression_setup(store, journal, panel_review, monkeypatch)
    _scan(pr, CONFIG)
    assert _rec()["test_regression_findings"] is None
    _scan(pr, CONFIG)                                      # cached, still off
    assert check.runs == 1 and _rec()["errors"] == 0 and _rec()["test_regression_findings"] is None
    _scan(pr)                                              # on: the one run holds the error
    assert check.runs == 2 and _rec()["errors"] == 1
    pr.body = "A third description."                      # fresh review while off drops it
    _scan(pr, CONFIG)
    assert _rec()["errors"] == 0 and _rec()["test_regression_findings"] is None


def test_review_one_toggle_off_then_on_keeps_the_held_error_at_the_same_identity(
        store, journal, panel_review, monkeypatch):
    """Off: the cached poll ignores the error but keeps it on the record. On again: it is re-attached."""
    calls, check, pr = _regression_setup(store, journal, panel_review, monkeypatch)
    _scan(pr)
    assert _rec()["errors"] == 1
    _scan(pr, CONFIG)                                      # switch off, same head and identity
    assert _rec()["errors"] == 0 and _rec()["test_regression_findings"] == [REGRESSION]
    _scan(pr, CONFIG)
    assert _rec()["test_regression_findings"] == [REGRESSION]
    _scan(pr)                                              # switch back on
    assert _rec()["errors"] == 1 and _rec()["test_regression_findings"] == [REGRESSION]
    assert (check.runs, len(calls)) == (1, 2)
    # A genuinely fresh review while off (changed identity) drops the old result.
    pr.body = "Changed."
    _scan(pr, CONFIG)
    assert _rec()["test_regression_findings"] is None and _rec()["errors"] == 0


def test_review_one_disabled_then_enabled_cached_scan_runs_the_check_once(
        store, journal, panel_review, monkeypatch):
    """Saved while off (None), then enabled at the same input: one check run, its error attached and
    held for later polls, no extra panel run; an earlier held list is never re-run."""
    calls, check, pr = _regression_setup(store, journal, panel_review, monkeypatch)
    _scan(pr, CONFIG)
    assert _rec()["test_regression_findings"] is None and check.runs == 1
    _scan(pr, CONFIG)                                      # still off: nothing runs
    assert check.runs == 1
    for _ in range(3):                                     # on: runs once, then the held list is used
        _scan(pr)
        assert _rec()["errors"] == 1 and _rec()["test_regression_findings"] == [REGRESSION]
    assert (check.runs, len(calls)) == (2, 2)
    # Off then on again: the held error is kept and re-attached with no further run.
    _scan(pr, CONFIG)
    assert _rec()["errors"] == 0
    _scan(pr)
    assert _rec()["errors"] == 1 and (check.runs, len(calls)) == (2, 2)
    # A changed head is a fresh review and runs its own check.
    check.result = []
    pr.head.sha = "b" * 40
    _scan(pr)
    assert check.runs == 3 and _rec()["errors"] == 0 and _rec()["test_regression_findings"] == []
