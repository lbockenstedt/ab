"""Receipt-bound observations: one canonical row per receipt, cached proof and journal fences."""
import logging
import sys
import threading
from types import SimpleNamespace

import pytest

# isort: split
import main  # noqa: F401  (ab modules expect main imported first)

# isort: split
import local_requests
import request_activity
import worker_activity as activity

SCOPE = "o/r#1"
RID = "1000000000-" + "a" * 32
OTHER_RID = "1000000000-" + "b" * 32
UNKNOWN = {"status": "ERROR", "code": "dispatch_outcome_unknown"}


class _PlainHub:
    """Hub client without HUB_PROGRESS support: its first answer is ``first``, then ``later`` in order."""

    def __init__(self, first, *later):
        self.replies = [first, *later]

    def request_sync(self, req_type, data, timeout=20.0, report_failure=False):
        """Answer the next scripted reply; the wire never sees a progress callback."""
        return self.replies.pop(0)


class _ProgressHub(_PlainHub):
    """Hub client that accepts on_progress, so complete() may pass the callback on the wire."""

    def request_sync(self, req_type, data, timeout=20.0, report_failure=False, *,
                     on_progress=None, max_total_timeout=None):
        """Answer the next scripted reply, ignoring the live callback."""
        return super().request_sync(req_type, data, timeout, report_failure)


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Give each test an empty registry, a fake clock and a private journal file."""
    monkeypatch.setattr(activity, "_ROWS", {})
    monkeypatch.setattr(activity, "_TOKENS", {})
    clock = [1000.0]
    monkeypatch.setattr(activity, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(request_activity.config_store, "load_config", dict)
    monkeypatch.setattr(local_requests, "PATH", str(tmp_path / "local_requests.json"))
    return clock


def _pool(hub):
    """An LM pool call shaped like _lm_hub_request: complete() keyed by the call's receipt scope."""
    @request_activity.pool
    def call(task, prompt=None, response_format=None, request_scope=None, *,
             task_id=None, on_progress=None, chat=None):
        """Forward the pool's progress callback to the real journal-backed completion."""
        return local_requests.complete(hub, {"task": task, "prompt": prompt}, request_scope, 30,
                                       on_progress=on_progress)
    return call


def _running(**extra):
    """A hub status reply for a request that is still running."""
    return {"status": "ERROR", "code": "request_running", "request_state": "running", **extra}


def _executing(**extra):
    """A hub status reply carrying worker proof, with the age the test sets."""
    return _running(queue_state="running", worker_state="executing", worker_name="GPU North",
                    model="qwen", **extra)


def _summary(owner=SCOPE):
    """Exact-owner summary over the current snapshot."""
    return activity.summary(activity.snapshot(), {owner})


def _bind(token, scope=SCOPE, request_id=RID):
    """Bind one live observer to a receipt, as a journal write made during its pool call does."""
    with activity.pool_scope(token):
        activity.observe_journal(bind=(scope, request_id))


def _receipt(scope):
    """The journal's own request id for the one unresolved receipt of a scope (ids are generated, not fixed)."""
    (row,) = local_requests.pending(scope).values()
    return row["request_id"]


def test_observers_of_one_receipt_share_one_canonical_row_without_its_id():
    """Two observers of one receipt are one record, and its request id never reaches a snapshot."""
    first = activity.begin(SCOPE, "lm_pool", category="local")
    second = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(first)
    _bind(second)
    rows = activity.snapshot()
    assert len(rows) == 1
    assert RID not in repr(rows)
    assert _summary()["requests"]["local"] == 1


def test_distinct_request_ids_and_unbound_seats_stay_distinct():
    """Different receipts, and a call with no receipt, never merge."""
    first = activity.begin(SCOPE, "lm_pool", category="local")
    second = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(first)
    _bind(second, request_id=OTHER_RID)
    activity.begin(SCOPE, "lm_pool", category="local")
    assert len(activity.snapshot()) == 3
    assert _summary()["requests"]["local"] == 3


def test_uncertain_observer_cannot_erase_another_observers_fresh_proof():
    """Non-positive or uncertain reports from one observer leave the other's fresh queue proof intact."""
    first = activity.begin(SCOPE, "lm_pool", category="local")
    second = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(first)
    _bind(second)
    activity.update(first, {"state": "queued", "queue_age_s": 1, "queued": 2, "queue_scope": "tenant"})
    activity.update(second, {"state": "requesting"})
    activity.finish(second, unknown=True)
    result = _summary()
    assert result["unknown"] == 0 and result["requests"]["local"] == 1
    assert result["entries"][0]["state"] == "queued" and result["entries"][0]["queued"] == 2


def test_last_observer_keeps_fresh_proof_at_its_original_time_then_it_expires():
    """Detaching keeps a fresh executing proof only until its original 90-second window ends."""
    token = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(token)
    activity.update(token, _executing(worker_age_s=10))
    activity.finish(token, unknown=True)
    assert _summary()["executing"] == 1
    activity.time.time = lambda: 1080.0
    result = _summary()
    assert result["executing"] == 0 and result["unknown"] == 1


def test_detaching_without_earlier_proof_is_unknown_never_zero():
    """An uncertain end with no valid proof reads as unknown, not as a stopped request."""
    token = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(token)
    activity.finish(token, unknown=True)
    result = _summary()
    assert result["unknown"] == 1 and result["requests"]["local"] == 0 and result["executing"] == 0


def test_definitive_terminal_clears_every_alias_and_late_callbacks_cannot_revive_it():
    """A confirmed terminal clears the receipt for all observers; late tokens match nothing."""
    first = activity.begin(SCOPE, "lm_pool", category="local")
    second = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(first)
    _bind(second)
    activity.update(first, _executing(worker_age_s=5))
    activity.observe_journal(clear=[(SCOPE, RID)])
    assert activity.snapshot() == []
    activity.update(first, {"state": "queued", "queue_age_s": 0, "queued": 1, "queue_scope": "tenant"})
    _bind(first)
    activity.finish(second, unknown=True)
    assert activity.snapshot() == []


def test_detached_rows_are_bounded_but_an_active_call_is_never_evicted():
    """Over 512 detached rows, mixed token and receipt keys evict only detached rows."""
    active = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(active)
    for index in range(600):
        scope = f"o/r#{index + 2}"
        token = activity.begin(scope, "lm_pool", category="local")
        if index % 2:
            _bind(token, scope=scope)
        activity.finish(token, unknown=True)
    rows = activity.snapshot()
    assert len(rows) == 513
    assert _summary()["requests"]["local"] == 1


def test_cached_replay_needs_an_age_and_cannot_renew_its_first_expiry():
    """Polling the same fixed age again never moves expiry past the first observation's window."""
    token = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(token)
    with activity.cached_status():
        activity.update(token, _executing(worker_age_s=89))
    activity.time.time = lambda: 1000.9
    with activity.cached_status():
        activity.update(token, _executing(worker_age_s=89))
    assert len(activity.snapshot()) == 1
    activity.time.time = lambda: 1001.0
    result = _summary()
    assert result["executing"] == 0 and result["unknown"] == 1


def test_invalid_cached_callbacks_keep_an_earlier_fresh_proof():
    """A replay with no age, a bad age or a legacy assignment cannot overwrite fresh queue proof."""
    token = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(token)
    with activity.cached_status():
        activity.update(token, {"state": "queued", "queue_scope": "tenant", "queued": 2, "queue_age_s": 3})
        activity.update(token, {"state": "queued", "queue_scope": "tenant", "queued": 9})
        activity.update(token, {"state": "running"})
        activity.update(token, {"state": "queued", "queue_age_s": -1})
    result = _summary()
    assert result["requests"]["local"] == 1 and result["unknown"] == 0
    assert result["entries"][0]["state"] == "queued" and result["entries"][0]["queued"] == 2


def test_cached_legacy_assignment_without_earlier_proof_is_unknown():
    """A cached reservation has no trustworthy assignment age, so it proves nothing."""
    token = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(token)
    with activity.cached_status():
        activity.update(token, {"state": "running"})
    result = _summary()
    assert result["unknown"] == 1 and result["requests"]["local"] == 0


def test_older_cached_status_cannot_replace_a_newer_observation():
    """A status dated before the held proof leaves the node and state unchanged."""
    token = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(token)
    with activity.cached_status():
        activity.update(token, _executing(worker_age_s=0))
        activity.update(token, {"state": "queued", "queue_scope": "tenant", "queued": 4, "queue_age_s": 50})
    result = _summary()
    assert result["executing"] == 1 and result["entries"][0]["worker_name"] == "GPU North"


def test_live_progress_resets_a_cached_expiry():
    """A newer live report starts a fresh window; cached replays before it cannot extend the old one."""
    token = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(token)
    with activity.cached_status():
        activity.update(token, _executing(worker_age_s=89))
    activity.time.time = lambda: 1000.5
    activity.update(token, _executing(worker_age_s=0))
    activity.time.time = lambda: 1050.0
    assert _summary()["executing"] == 1


def test_pool_keeps_cached_executing_proof_after_request_running_returns():
    """The real complete() path: a status reply's proof survives the pool's request_running return."""
    call = _pool(_PlainHub(UNKNOWN, _executing(worker_age_s=5)))
    assert call("coding", "hi", request_scope=SCOPE)["code"] == "dispatch_outcome_unknown"
    assert call("coding", "hi", request_scope=SCOPE) == {"status": "ERROR", "code": "request_running"}
    result = _summary()
    assert result["executing"] == 1 and result["entries"][0]["worker_name"] == "GPU North"
    assert len(activity.snapshot()) == 1


def test_pool_keeps_scoped_queue_proof_after_request_running_returns():
    """A cached tenant-scoped queue position survives the same return path, with its count."""
    queued = _running(queue_state="queued", queue_scope="tenant", queued=2, queue_age_s=3)
    call = _pool(_ProgressHub(UNKNOWN, queued))
    call("coding", "hi", request_scope=SCOPE)
    call("coding", "hi", request_scope=SCOPE)
    row = _summary()["entries"][0]
    assert row["state"] == "queued" and row["queued"] == 2 and row["queue_scope"] == "tenant"


def test_repeated_same_durable_status_is_one_request_and_cannot_renew_expiry():
    """Three polls of one receipt with the same fixed age: one row, and the window ends on time."""
    call = _pool(_PlainHub(UNKNOWN, _executing(worker_age_s=89), _executing(worker_age_s=89)))
    call("coding", "hi", request_scope=SCOPE)
    call("coding", "hi", request_scope=SCOPE)
    activity.time.time = lambda: 1000.9
    call("coding", "hi", request_scope=SCOPE)
    assert len(activity.snapshot()) == 1
    activity.time.time = lambda: 1001.0
    assert _summary()["executing"] == 0


def test_terminal_status_through_complete_clears_the_observation():
    """A confirmed result from the journal clears the receipt's proof when the pool call returns."""
    call = _pool(_PlainHub(UNKNOWN, _executing(worker_age_s=5),
                           {"request_state": "done", "status": "SUCCESS", "text": "ok"}))
    call("coding", "hi", request_scope=SCOPE)
    call("coding", "hi", request_scope=SCOPE)
    assert len(activity.snapshot()) == 1
    assert call("coding", "hi", request_scope=SCOPE)["text"] == "ok"
    assert activity.snapshot() == []


def test_pool_owner_is_the_receipt_scope_even_when_the_task_subject_is_missing():
    """A PR-review call with no active subject is still attributed to its explicit receipt scope."""
    call = _pool(_PlainHub(UNKNOWN))
    call("coding", "hi", request_scope=SCOPE)
    assert _summary()["observed"]


def test_unrecognized_pool_outcome_is_retained_not_cleared():
    """Only a definitive terminal clears; an unrecognized outcome stays uncertain."""
    @request_activity.pool
    def call(task, prompt=None, response_format=None, request_scope=None, *,
             task_id=None, on_progress=None, chat=None):
        """Return an outcome the terminal test does not recognize."""
        return {"status": "ERROR", "code": "some_new_code"}

    call("coding", "hi", request_scope=SCOPE)
    assert _summary()["unknown"] == 1


def test_definitive_predicate_is_the_single_terminal_test():
    """Only confirmed terminal replies are definitive; running, unknown and inconclusive never are."""
    assert local_requests.definitive({"status": "SUCCESS", "text": "ok"})
    assert local_requests.definitive({"status": "ERROR", "code": "no_capacity"})
    assert not local_requests.definitive({"status": "ERROR", "code": "some_new_code"})
    assert not local_requests.definitive({"status": "SUCCESS", "code": "dispatch_outcome_unknown"})
    assert not local_requests.definitive({"status": "ERROR", "request_state": "running"})
    assert not local_requests.definitive(None)


def test_failed_journal_write_neither_binds_nor_clears(monkeypatch):
    """A write that does not persist changes no observation, in either direction."""
    real_write = local_requests._atomic_write_json
    token = activity.begin(SCOPE, "lm_pool", category="local")
    key = "c" * 64
    row = {"scope": SCOPE, "task": "coding", "request_id": RID}

    def claim(rows):
        """Journal a new receipt for this call."""
        rows[key] = row
        return row

    def remove(rows):
        """Drop the receipt again."""
        rows.pop(key, None)

    def fail(path, data, *, durable=False):
        """Simulate a full disk at the point the write would commit."""
        raise OSError("disk full")

    monkeypatch.setattr(local_requests, "_atomic_write_json", fail)
    with activity.pool_scope(token), pytest.raises(local_requests.ProcessedStoreError):
        local_requests._change(claim, observe_key=key)
    assert activity._TOKENS[token] == token

    monkeypatch.setattr(local_requests, "_atomic_write_json", real_write)
    with activity.pool_scope(token):
        local_requests._change(claim, observe_key=key)
    assert activity._TOKENS[token] == (SCOPE, RID)
    monkeypatch.setattr(local_requests, "_atomic_write_json", fail)
    with activity.pool_scope(token), pytest.raises(local_requests.ProcessedStoreError):
        local_requests._change(remove)
    assert activity._TOKENS[token] == (SCOPE, RID)


def test_telemetry_fault_logs_and_keeps_the_journal_result(monkeypatch, caplog):
    """A registry fault is logged without its detail; the completion's result is returned and cached."""
    def broken(token, key):
        """Fail as a bad registry write would."""
        raise RuntimeError("secret detail")

    monkeypatch.setattr(activity, "_bind", broken)
    done = {"request_state": "done", "status": "SUCCESS", "text": "ok"}
    call = _pool(_PlainHub(done))
    with caplog.at_level(logging.WARNING, logger="AppBuilder"):
        assert call("coding", "hi", request_scope=SCOPE) == done
    assert "Worker activity skipped" in caplog.text and "secret detail" not in caplog.text
    assert activity.snapshot() == []
    assert any("result" in row for row in local_requests.pending(SCOPE).values())


def test_telemetry_fault_outside_the_registry_never_changes_completion(monkeypatch):
    """Even an error raised by the observation hook itself leaves the completion's outcome unchanged."""
    def broken(bind=None, clear=()):
        """Fail as an unexpected observation hook would."""
        raise RuntimeError("hook")

    monkeypatch.setattr(activity, "observe_journal", broken)
    done = {"request_state": "done", "status": "SUCCESS", "text": "ok"}
    reply = local_requests.complete(_PlainHub(done), {"task": "coding", "prompt": "hi"}, SCOPE, 30)
    assert reply == done


def test_knob_off_observes_nothing_even_with_a_journal(monkeypatch):
    """With the dashboard knob off, the pool records no row while the journal still works."""
    monkeypatch.setattr(request_activity.config_store, "load_config",
                        lambda: {"dashboard_mission_control": False})
    done = {"request_state": "done", "status": "SUCCESS", "text": "ok"}
    assert _pool(_PlainHub(done))("coding", "hi", request_scope=SCOPE) == done
    assert activity.snapshot() == []


def test_binding_outside_an_enabled_pool_is_a_noop():
    """Non-journal callers and direct journal writes have no observer to bind."""
    activity.observe_journal(bind=(SCOPE, RID))
    assert activity.snapshot() == []


def test_reconcile_terminal_clears_retained_proof_and_aliases():
    """A confirmed terminal from reconcile() clears retained proof and aliases without any pool finish."""
    call = _pool(_PlainHub(UNKNOWN, _executing(worker_age_s=5)))
    call("coding", "hi", request_scope=SCOPE)
    call("coding", "hi", request_scope=SCOPE)
    alias = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(alias, request_id=_receipt(SCOPE))
    assert _summary()["executing"] == 1
    hub = _PlainHub({"request_state": "done", "status": "SUCCESS", "text": "ok"})
    assert local_requests.reconcile(SCOPE, hub) == "done"
    assert activity.snapshot() == []
    activity.update(alias, _executing(worker_age_s=1))
    assert activity.snapshot() == []


def test_unresolved_fix_terminal_clears_retained_proof_and_aliases(monkeypatch):
    """The fix-admission check clears a confirmed issue receipt's proof and aliases the same way."""
    fix = "o/r:1"
    call = _pool(_PlainHub(UNKNOWN, _executing(worker_age_s=5)))
    call("coding", "hi", request_scope=fix)
    call("coding", "hi", request_scope=fix)
    alias = activity.begin(fix, "lm_pool", category="local")
    _bind(alias, scope=fix, request_id=_receipt(fix))
    assert _summary(fix)["executing"] == 1
    hub = _PlainHub({"request_state": "done", "status": "SUCCESS", "text": "ok"})
    monkeypatch.setitem(sys.modules, "workers", SimpleNamespace(_get_hub_agent_client=lambda: hub))
    assert local_requests.unresolved_fix_status() == "clear"
    assert activity.snapshot() == []
    activity.update(alias, _executing(worker_age_s=1))
    assert activity.snapshot() == []


def test_selection_paused_under_the_journal_lock_cannot_outlive_a_terminal_write(monkeypatch):
    """Deterministic race: a paused selection blocks the terminal writer, and the terminal then clears all aliases."""
    key = "d" * 64
    local_requests._change(lambda rows: rows.__setitem__(key, {"scope": SCOPE, "task": "coding", "request_id": RID}))
    alias = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(alias)
    selector = activity.begin(SCOPE, "lm_pool", category="local")
    real_observe = activity.observe_journal
    paused, release, terminal_entered = threading.Event(), threading.Event(), threading.Event()
    armed = [True]

    def gated_observe(bind=None, clear=()):
        """Pause only the first post-write observation, while the journal lock is still held."""
        if armed[0]:
            armed[0] = False
            paused.set()
            release.wait(10)
        real_observe(bind=bind, clear=clear)

    monkeypatch.setattr(activity, "observe_journal", gated_observe)
    errors = []

    def select():
        """Select the unresolved receipt; its binding happens in the paused observation."""
        try:
            with activity.pool_scope(selector):
                local_requests._change(lambda rows: None, observe_key=key)
        except Exception as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    def settle(rows):
        """Record the confirmed terminal result under the same journal lock."""
        terminal_entered.set()
        rows[key]["result"] = {"request_state": "done", "status": "SUCCESS", "text": "ok"}

    def terminal():
        """Attempt the terminal write while selection holds the journal lock."""
        try:
            local_requests._change(settle)
        except Exception as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    selecting = threading.Thread(target=select)
    selecting.start()
    assert paused.wait(10)
    settling = threading.Thread(target=terminal)
    settling.start()
    assert not terminal_entered.is_set()
    release.set()
    selecting.join(10)
    settling.join(10)
    assert not errors and not selecting.is_alive() and not settling.is_alive()
    assert terminal_entered.is_set()
    assert activity.snapshot() == []
    assert alias not in activity._TOKENS and selector not in activity._TOKENS
    activity.update(selector, _executing(worker_age_s=1))
    assert activity.snapshot() == []
    # A cached-terminal selection clears its receipt and never re-binds the new token.
    late = activity.begin(SCOPE, "lm_pool", category="local")
    with activity.pool_scope(late):
        local_requests._change(lambda rows: None, observe_key=key)
    assert activity._TOKENS[late] == late and len(activity.snapshot()) == 1


def test_bound_receipt_scope_overrides_a_provisional_owner_and_matches_exact_owners_only():
    """A bound receipt names its owner: the committed scope wins, and only that exact owner sees the row."""
    token = activity.begin("tenant/other#9", "lm_pool", category="local")
    _bind(token)
    rows = activity.snapshot()
    assert rows[0]["owner"] == SCOPE
    assert _summary(SCOPE)["observed"]
    assert not activity.summary(rows, {"tenant/other#9"})["observed"]
    assert not activity.summary(rows, {"o/r"})["observed"]
    joiner = activity.begin("tenant/other#9", "lm_pool", category="local")
    _bind(joiner)
    rows = activity.snapshot()
    assert len(rows) == 1 and rows[0]["owner"] == SCOPE


def test_bind_fault_after_provisional_proof_leaves_no_duplicate_proof(monkeypatch):
    """A fault after a provisional row already held proof leaves one canonical row with one proof."""
    shared = activity.begin(SCOPE, "lm_pool", category="local")
    _bind(shared)
    activity.update(shared, _executing(worker_age_s=0))
    real_bind = activity._bind

    def faulty(token, key):
        """Complete the real bind, then fail as a telemetry fault would."""
        real_bind(token, key)
        raise RuntimeError("secret detail")

    monkeypatch.setattr(activity, "_bind", faulty)
    late = activity.begin(SCOPE, "lm_pool", category="local")
    activity.update(late, {"state": "queued", "queue_age_s": 0, "queued": 1, "queue_scope": "tenant"})
    _bind(late)
    rows = activity.snapshot()
    assert len(rows) == 1 and rows[0]["state"] == "executing"
    result = _summary()
    assert result["requests"]["local"] == 1 and result["executing"] == 1


def test_pool_bind_fault_keeps_one_receipt_row_and_no_suppressed_proof(monkeypatch):
    """Through the real pool: a bind fault leaves the receipt's one row, and the suppressed call adds no proof."""
    call = _pool(_PlainHub(UNKNOWN, _executing(worker_age_s=5)))
    call("coding", "hi", request_scope=SCOPE)

    def broken(token, key):
        """Fail before any state changes, as a registry fault would."""
        raise RuntimeError("secret detail")

    monkeypatch.setattr(activity, "_bind", broken)
    assert call("coding", "hi", request_scope=SCOPE) == {"status": "ERROR", "code": "request_running"}
    rows = activity.snapshot()
    assert len(rows) == 1
    result = _summary()
    assert result["executing"] == 0 and result["unknown"] == 1
