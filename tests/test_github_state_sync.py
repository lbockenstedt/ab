"""RepoScan only reads OPEN issues, so a record left failed/non-actionable
stayed in those AB buckets forever after its GitHub issue was closed."""
import copy
import threading
from types import SimpleNamespace as N

import pytest
from github import GithubException

import main  # noqa: F401 - loads workers in import order
import fix_engine
import local_requests
import workers
from _history import patch_history


class Repo:
    def __init__(self, issues):
        self.issues = issues

    def get_issue(self, number):
        if number not in self.issues:
            raise GithubException(404, {"message": "Not Found"}, None)
        issue = self.issues[number]
        if isinstance(issue, GithubException):
            raise issue
        return issue


class Gh:
    def __init__(self, issues):
        self.repo = Repo(issues)
        self.repo_calls = 0

    def get_repo(self, name):
        self.repo_calls += 1
        return self.repo


def _issue(state, *labels):
    return N(state=state, labels=[N(name=n) for n in labels])


RECEIPT_KEY = "a" * 64
RECEIPT_ID = "1700000000-" + "b" * 32


@pytest.fixture(autouse=True)
def journal(monkeypatch, tmp_path):
    """Point the local request journal at an empty temp file: no receipts unless a test adds one."""
    monkeypatch.setattr(local_requests, "PATH", str(tmp_path / "local_requests.json"))


def _add_receipt(scope):
    """Write one unresolved receipt row for ``scope`` into the temp journal."""
    local_requests._change(lambda rows: rows.__setitem__(
        RECEIPT_KEY, {"scope": scope, "task": "fix", "request_id": RECEIPT_ID}))


def _run(monkeypatch, processed, gh, **kw):
    ns = patch_history(monkeypatch, workers, processed)
    changed = workers.sync_github_issue_state(gh, **kw)
    return changed, ns["load_processed"](), ns["state"]


def test_closed_and_ops_alert_issues_leave_the_failed_buckets(monkeypatch):
    processed = {
        "o/lm:1": {"status": "failed", "timestamp": "2026-11-01T00:00:00"},
        "o/lm:2": {"status": "non-actionable", "timestamp": "2026-11-02T00:00:00"},
        "o/lm:1786": {"status": "failed", "timestamp": "2026-11-03T00:00:00"},
        "o/lm:4": {"status": "failed", "timestamp": "2026-11-04T00:00:00"},
        "o/lm:5": {"status": "pending_verification", "timestamp": "2026-11-05T00:00:00"},
        "o/lm:6": {"status": "fixed", "timestamp": "2026-11-06T00:00:00"},
    }
    gh = Gh({1: _issue("closed"), 2: _issue("open", "ops-alert"), 4: _issue("open", "automated-fix"),
             5: _issue("closed"), 6: _issue("closed")})
    changed, saved, recomputed = _run(monkeypatch, processed, gh)

    assert sorted(changed) == ["o/lm:1", "o/lm:2", "o/lm:5", "o/lm:6"]
    assert saved["o/lm:1"]["status"] == "closed" and saved["o/lm:1"]["status_before_close"] == "failed"
    assert saved["o/lm:1"]["closed_at"]
    # 404 is not proof of closure (could be no access): stays failed, unchecked
    assert saved["o/lm:1786"]["status"] == "failed"
    assert "github_checked_at" not in saved["o/lm:1786"]
    assert saved["o/lm:1786"]["github_attempted_at"]
    assert saved["o/lm:2"]["status"] == "ops-alert"
    assert saved["o/lm:2"]["status_before_ops_alert"] == "non-actionable"
    assert saved["o/lm:4"]["status"] == "failed" and saved["o/lm:4"]["github_checked_at"]
    # Inactive, unclaimed records without receipts are closed in AB.
    assert saved["o/lm:5"]["status"] == "closed" and saved["o/lm:5"]["status_before_close"] == "pending_verification"
    assert saved["o/lm:6"]["status"] == "closed" and saved["o/lm:6"]["status_before_close"] == "fixed"
    assert recomputed and gh.repo_calls == 1


def test_access_errors_do_not_mark_an_issue_closed(monkeypatch):
    # 403 (no access) and 500 (GitHub error) say nothing about the issue's state.
    processed = {
        "o/lm:403": {"status": "failed", "timestamp": "2026-11-01T00:00:00"},
        "o/lm:500": {"status": "non-actionable", "timestamp": "2026-11-02T00:00:00"},
    }
    gh = Gh({403: GithubException(403, {"message": "Forbidden"}, None),
             500: GithubException(500, {"message": "Server Error"}, None)})
    changed, saved, _ = _run(monkeypatch, processed, gh)

    assert changed == []
    assert saved["o/lm:403"]["status"] == "failed" and "github_checked_at" not in saved["o/lm:403"]
    assert saved["o/lm:403"]["github_attempted_at"]
    assert saved["o/lm:500"]["status"] == "non-actionable" and "github_checked_at" not in saved["o/lm:500"]
    assert saved["o/lm:500"]["github_attempted_at"]


def test_failed_lookup_does_not_starve_the_next_record(monkeypatch):
    # limit=1: the inaccessible first issue (404) must rotate behind the second.
    processed = {
        "o/lm:1": {"status": "failed", "timestamp": "2020-01-01T00:00:00"},
        "o/lm:2": {"status": "failed", "timestamp": "2020-01-02T00:00:00"},
    }
    gh = Gh({2: _issue("closed")})  # issue 1 is missing, so the lookup 404s
    changed, saved, _ = _run(monkeypatch, processed, gh, limit=1)
    assert changed == []
    assert saved["o/lm:1"]["status"] == "failed" and saved["o/lm:1"]["github_attempted_at"]
    assert "github_checked_at" not in saved["o/lm:1"]

    changed, saved, _ = _run(monkeypatch, saved, gh, limit=1)
    assert changed == ["o/lm:2"]
    assert saved["o/lm:2"]["status"] == "closed" and saved["o/lm:2"]["github_checked_at"]
    assert saved["o/lm:1"]["status"] == "failed" and "github_checked_at" not in saved["o/lm:1"]


def test_lookups_are_bounded_and_rotate_oldest_first(monkeypatch):
    processed = {f"o/lm:{n}": {"status": "failed", "timestamp": f"2026-11-{n:02d}T00:00:00"}
                 for n in range(1, 6)}
    gh = Gh({n: _issue("open") for n in range(1, 6)})
    _, saved, recomputed = _run(monkeypatch, processed, gh, limit=2)
    assert sorted(k for k, v in saved.items() if v.get("github_checked_at")) == ["o/lm:1", "o/lm:2"]
    assert recomputed["processed"] == saved

    _, saved, _ = _run(monkeypatch, saved, gh, limit=2)
    assert sorted(k for k, v in saved.items() if v.get("github_checked_at")) == \
        ["o/lm:1", "o/lm:2", "o/lm:3", "o/lm:4"]


def test_sync_updates_the_cycles_shared_store(monkeypatch):
    # RepoScan's in-memory store is saved again later in the cycle; without
    # the shared update that save put the stale "failed" status back.
    shared = {"o/r:1": {"status": "failed", "timestamp": "2026-11-01"}}
    patch_history(monkeypatch, workers, shared)
    workers.sync_github_issue_state(Gh({1: _issue("closed")}), shared=shared)
    assert shared["o/r:1"]["status"] == "closed"


def test_closed_held_statuses_keep_status_and_only_set_the_marker(monkeypatch):
    # Work in flight or held for a person: GitHub-closed marks it, but status stays.
    processed = {
        "o/lm:10": {"status": "awaiting_local", "timestamp": "2020-01-01T00:00:00"},
        "o/lm:11": {"status": "processing", "timestamp": "2020-01-02T00:00:00"},
        "o/lm:12": {"status": "awaiting_review", "timestamp": "2020-01-03T00:00:00",
                    "pending_fix": {"fixes": {"a.py": "x"}}},
        "o/lm:13": {"status": "awaiting_human", "timestamp": "2020-01-04T00:00:00"},
    }
    gh = Gh({n: _issue("closed") for n in (10, 11, 12, 13)})
    changed, saved, _ = _run(monkeypatch, processed, gh)
    assert changed == []
    for n, status in ((10, "awaiting_local"), (11, "processing"), (12, "awaiting_review"), (13, "awaiting_human")):
        rec = saved[f"o/lm:{n}"]
        assert rec["status"] == status and rec["github_issue_state"] == "closed"
        assert "closed_at" not in rec and "status_before_close" not in rec
    assert saved["o/lm:12"]["pending_fix"] == {"fixes": {"a.py": "x"}}


def test_local_receipt_keeps_the_status_of_a_closed_record(monkeypatch):
    _add_receipt("o/lm:20")
    processed = {"o/lm:20": {"status": "failed", "timestamp": "2020-01-01T00:00:00"}}
    changed, saved, _ = _run(monkeypatch, processed, Gh({20: _issue("closed")}))
    assert changed == []
    assert saved["o/lm:20"]["status"] == "failed" and saved["o/lm:20"]["github_issue_state"] == "closed"


def test_unreadable_receipt_journal_fails_closed(monkeypatch, caplog):
    def unreadable():
        raise OSError("journal unreadable")
    monkeypatch.setattr(local_requests, "_read", unreadable)
    processed = {"o/lm:21": {"status": "failed", "timestamp": "2020-01-01T00:00:00"}}
    changed, saved, _ = _run(monkeypatch, processed, Gh({21: _issue("closed")}))
    assert changed == []
    assert saved["o/lm:21"]["status"] == "failed" and saved["o/lm:21"]["github_issue_state"] == "closed"
    assert "OSError" in caplog.text


def test_claimed_issue_is_not_terminalized(monkeypatch):
    # Another task holds this issue's claim: its status is retained.
    monkeypatch.setattr(fix_engine, "_inflight_issues", {"o/lm:22"})
    processed = {"o/lm:22": {"status": "failed", "timestamp": "2020-01-01T00:00:00"}}
    changed, saved, _ = _run(monkeypatch, processed, Gh({22: _issue("closed")}))
    assert changed == []
    assert saved["o/lm:22"]["status"] == "failed" and saved["o/lm:22"]["github_issue_state"] == "closed"


def test_safe_inactive_closed_issues_still_terminalize_with_the_marker(monkeypatch):
    processed = {
        "o/lm:40": {"status": "failed", "timestamp": "2020-01-01T00:00:00"},
        "o/lm:41": {"status": "fixed", "timestamp": "2020-01-02T00:00:00"},
    }
    changed, saved, _ = _run(monkeypatch, processed, Gh({40: _issue("closed"), 41: _issue("closed")}))
    assert changed == ["o/lm:40", "o/lm:41"]
    for k, before in (("o/lm:40", "failed"), ("o/lm:41", "fixed")):
        assert saved[k]["status"] == "closed" and saved[k]["status_before_close"] == before
        assert saved[k]["closed_at"] and saved[k]["github_issue_state"] == "closed"


def test_open_observation_clears_the_marker_and_keeps_held_status(monkeypatch):
    processed = {
        "o/lm:30": {"status": "failed", "timestamp": "2020-01-01T00:00:00", "github_issue_state": "closed"},
        "o/lm:31": {"status": "awaiting_human", "timestamp": "2020-01-02T00:00:00",
                    "github_issue_state": "closed"},
        "o/lm:32": {"status": "awaiting_review", "timestamp": "2020-01-03T00:00:00",
                    "github_issue_state": "closed"},
    }
    gh = Gh({30: _issue("open"), 31: _issue("open"), 32: _issue("open")})
    changed, saved, _ = _run(monkeypatch, processed, gh)
    assert changed == []
    assert saved["o/lm:30"]["status"] == "failed" and "github_issue_state" not in saved["o/lm:30"]
    assert saved["o/lm:31"]["status"] == "awaiting_human" and "github_issue_state" not in saved["o/lm:31"]
    # Reopened and back in the retry lane once the marker is gone.
    assert [i for i, _ in workers._retry_lane_due(saved)] == ["o/lm:32"]


def test_receipt_writer_cannot_insert_between_snapshot_and_commit(monkeypatch):
    # A writer thread tries to add a receipt while the sync holds the claim and journal locks.
    processed = {"o/lm:60": {"status": "failed", "timestamp": "2020-01-01T00:00:00"}}
    ns = patch_history(monkeypatch, workers, processed)
    real_update = ns["update_processed"]
    events = []
    writer = threading.Thread(target=lambda: (_add_receipt("o/lm:60"), events.append("receipt-written")))

    def racing_update(mutator):
        writer.start()
        # The writer needs the journal lock, which this thread holds, so it must still be blocked.
        writer.join(timeout=0.5)
        assert writer.is_alive(), "a receipt was written inside the snapshot-to-commit window"
        result = real_update(mutator)
        events.append("store-committed")
        return result

    monkeypatch.setattr(workers, "update_processed", racing_update)
    assert workers.sync_github_issue_state(Gh({60: _issue("closed")})) == ["o/lm:60"]
    writer.join(timeout=5)
    assert events == ["store-committed", "receipt-written"]
    assert ns["load_processed"]()["o/lm:60"]["status"] == "closed"


def test_stale_open_lookup_cannot_clear_a_fresh_closed_marker(monkeypatch):
    # Another task writes the same status with a closed marker while this open lookup is in flight.
    processed = {"o/lm:70": {"status": "failed", "timestamp": "2020-01-01T00:00:00"}}
    ns = patch_history(monkeypatch, workers, processed)
    fresh = {"status": "failed", "timestamp": "2020-01-01T00:00:00",
             "github_issue_state": "closed", "github_checked_at": "2026-12-22T15:00:00"}

    class RacingRepo(Repo):
        def get_issue(self, number):
            ns["update_processed"](lambda cur: cur.__setitem__("o/lm:70", dict(fresh)))
            return super().get_issue(number)

    gh = Gh({70: _issue("open")})
    gh.repo = RacingRepo(gh.repo.issues)
    assert workers.sync_github_issue_state(gh) == []
    assert ns["load_processed"]()["o/lm:70"] == fresh


@pytest.mark.parametrize("state", [None, "", "weird-XYZ"])
def test_unrecognised_state_is_a_failed_lookup_and_never_clears_the_marker(monkeypatch, caplog, state):
    processed = {"o/lm:80": {"status": "failed", "timestamp": "2020-01-01T00:00:00",
                             "github_issue_state": "closed"}}
    changed, saved, _ = _run(monkeypatch, processed, Gh({80: N(state=state, labels=[])}))
    assert changed == []
    assert saved["o/lm:80"]["status"] == "failed"
    assert saved["o/lm:80"]["github_issue_state"] == "closed"
    assert "github_checked_at" not in saved["o/lm:80"]
    # The error names only its type; the value GitHub sent is never logged.
    assert "RuntimeError" in caplog.text and "XYZ" not in caplog.text


class _Issue:
    def __init__(self):
        self.labels, self.comments = [], []
        self.repository, self.number = N(), 1

    def add_to_labels(self, name):
        self.labels.append(name)

    def create_comment(self, body):
        self.comments.append(body)


RETRY_CFG = {"failed_retry_hours": 24, "failed_retry_max": 2}


def test_closed_marker_blocks_the_human_handoff_and_the_retry_charge(monkeypatch):
    # Closed on GitHub and at the retry cap: no comment, no label, no needs_human_at.
    closed = {"status": "failed", "timestamp": "2000-01-01 00:00:00", "auto_retries": 2,
              "last_recurrence_at": "2000-01-02T00:00:00", "github_issue_state": "closed"}
    ns = patch_history(monkeypatch, workers, {"o/lm:90": closed})
    issue = _Issue()
    assert workers._retry_failed_issue(issue, "o/lm:90", copy.deepcopy(ns["load_processed"]()), RETRY_CFG) is False
    assert issue.comments == [] and issue.labels == []
    assert "needs_human_at" not in ns["load_processed"]()["o/lm:90"]


def test_closed_marker_refuses_retry_and_keeps_the_callers_record(monkeypatch):
    closed = {"status": "failed", "timestamp": "2000-01-01 00:00:00",
              "last_recurrence_at": "2000-01-02T00:00:00", "github_issue_state": "closed"}
    ns = patch_history(monkeypatch, workers, {"o/lm:91": closed})
    processed = copy.deepcopy(ns["load_processed"]())
    assert workers._retry_failed_issue(_Issue(), "o/lm:91", processed, RETRY_CFG) is False
    assert workers._count_retry("o/lm:91", processed, RETRY_CFG) is False
    assert "o/lm:91" in processed  # the caller's cached record is left in place
    stored = ns["load_processed"]()["o/lm:91"]
    assert "auto_retries" not in stored and "_auto_retry_in_flight" not in stored


def test_reopen_clears_the_marker_and_the_retry_resumes(monkeypatch):
    closed = {"status": "failed", "timestamp": "2000-01-01 00:00:00",
              "last_recurrence_at": "2000-01-02T00:00:00", "github_issue_state": "closed"}
    ns = patch_history(monkeypatch, workers, {"o/lm:92": closed})
    assert workers._retry_failed_issue(_Issue(), "o/lm:92", copy.deepcopy(ns["load_processed"]()),
                                       RETRY_CFG) is False
    # The sync observes the issue open and clears the marker.
    ns["update_processed"](lambda cur: cur["o/lm:92"].pop("github_issue_state"))
    processed = copy.deepcopy(ns["load_processed"]())
    assert workers._retry_failed_issue(_Issue(), "o/lm:92", processed, RETRY_CFG) is True
    assert workers._count_retry("o/lm:92", processed, RETRY_CFG) is True
    assert ns["load_processed"]()["o/lm:92"]["auto_retries"] == 1
