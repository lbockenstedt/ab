"""Only scoped, fresh and request-correlated observations support worker badges."""
import pytest

import worker_activity as activity


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    """Keep process-local telemetry and the test clock deterministic."""
    monkeypatch.setattr(activity, "_ROWS", {})
    monkeypatch.setattr(activity, "_TOKENS", {})
    monkeypatch.setattr(activity.time, "time", lambda: 1000)


def test_exact_owner_and_each_review_seat_stay_separate():
    """Sharing a model or panel scope does not collapse concurrent request seats."""
    activity.begin("o/r#1", "lm_pool", category="local")
    activity.begin("o/r#1", "lm_pool", category="local")
    activity.begin("o/r#1", "openrouter", "vendor/model:free", category="cloud")
    activity.begin("other/r#1", "lm_pool", category="local")
    result = activity.summary(activity.snapshot(), {"o/r#1"})
    assert result["requests"] == {"local": 2, "cloud": 1, "unknown": 0}
    assert result["executing"] == 0
    assert len(result["entries"]) == 3
    assert all("owner" not in row for row in result["entries"])


def test_legacy_running_is_not_execution_or_a_serving_model():
    """Old hubs report a reservation, not worker acceptance or generation."""
    token = activity.begin("issue", "lm_pool", category="local")
    activity.update(token, {"state": "running", "model": "unproven", "worker_name": "unproven"})
    result = activity.summary(activity.snapshot(), {"issue"})
    assert result["executing"] == 0
    assert result["entries"][0]["state"] == "assigned"
    assert not result["entries"][0]["model"]
    assert not result["entries"][0]["worker_name"]


def test_execution_proof_and_phase_transitions_clear_old_assignment():
    """A later queue/wait state cannot inherit a prior worker node or serving model."""
    token = activity.begin("issue", "lm_pool", category="local")
    activity.update(token, {"state": "running", "worker_state": "executing",
                            "worker_name": "GPU North", "model": "qwen"})
    result = activity.summary(activity.snapshot(), {"issue"})
    assert result["executing"] == 1
    assert result["entries"][0]["worker_name"] == "GPU North"
    activity.update(token, {"state": "queued", "queue_scope": "tenant", "queued": 3, "position": 2})
    row = activity.summary(activity.snapshot(), {"issue"})["entries"][0]
    assert row["queued"] == 3 and row["queue_scope"] == "tenant"
    assert not row["worker_name"] and not row["model"] and "position" not in row
    activity.update(token, {"state": "running"})
    row = activity.summary(activity.snapshot(), {"issue"})["entries"][0]
    assert row["queued"] is None and not row["queue_scope"]


@pytest.mark.parametrize("scope,count", [(None, 3), ("global", 3), ("tenant", True),
                                         ("requester", -1), ("tenant", "3")])
def test_unscoped_or_invalid_queue_count_is_not_displayed(scope, count):
    """No hub-global cross-tenant count or coerced input reaches the new badges."""
    token = activity.begin("issue", "lm_pool", category="local")
    activity.update(token, {"state": "queued", "queue_scope": scope, "queued": count, "position": 1})
    row = activity.summary(activity.snapshot(), {"issue"})["entries"][0]
    assert row["queued"] is None and not row["queue_scope"]
    assert "position" not in row


@pytest.mark.parametrize("field,state,extra", [
    ("worker_age_s", "running", {"worker_state": "executing", "model": "qwen", "worker_name": "GPU North"}),
    ("queue_age_s", "queued", {"queue_scope": "tenant", "queued": 4}),
])
def test_cached_status_age_and_expiry_do_not_gain_freshness(field, state, extra):
    """Cached status is dated by its original observation, not repeated delivery."""
    token = activity.begin("issue", "lm_pool", category="local")
    activity.update(token, {"state": state, field: 89, **extra})
    assert activity.summary(activity.snapshot(), {"issue"}, now=1000)["requests"]["local"] == 1
    result = activity.summary(activity.snapshot(), {"issue"}, now=1001)
    assert result["unknown"] == 1 and result["executing"] == 0
    row = result["entries"][0]
    assert row["state"] == "stale"
    assert not row["model"] and not row["worker_name"] and row["queued"] is None


@pytest.mark.parametrize("age", [-1, True, float("nan"), float("inf"), "12"])
@pytest.mark.parametrize("state,field", [("queued", "queue_age_s"), ("running", "worker_age_s")])
def test_invalid_proof_age_stays_unknown(state, field, age):
    """Invalid cached ages cannot prolong or manufacture execution proof."""
    token = activity.begin("issue", "lm_pool", category="local")
    activity.update(token, {"state": state, "worker_state": "executing", field: age,
                            "worker_name": "GPU North", "model": "qwen",
                            "queue_scope": "tenant", "queued": 3})
    result = activity.summary(activity.snapshot(), {"issue"})
    assert result["unknown"] == 1 and result["executing"] == 0
    assert not result["entries"][0]["worker_name"]


@pytest.mark.parametrize("value", ["https://user:secret@host", "172.16.0.10", "GPU 172.16.0.10",
                                  "9d202bb0-78c1-4b24-a4b4-85489b9c68aa",
                                  "bd202bb078c14b24a4b485489b9c68aa", "<img src=x>", "GPU\nNorth"])
def test_unsafe_node_names_are_not_exposed(value):
    """Worker metadata cannot expose address/opaque-ID fields or raw markup."""
    token = activity.begin("issue", "lm_pool", category="local")
    activity.update(token, {"state": "running", "worker_state": "executing", "worker_name": value})
    assert not activity.summary(activity.snapshot(), {"issue"})["entries"][0]["worker_name"]


def test_generic_keepalive_cannot_refresh_an_execution_observation():
    """Transport liveness does not keep an old worker observation current."""
    token = activity.begin("issue", "lm_pool", category="local")
    activity.update(token, {"state": "running", "worker_state": "executing", "model": "qwen",
                            "worker_age_s": 89})
    activity.update(token, {"state": "keepalive", "worker_state": "executing"})
    assert activity.summary(activity.snapshot(), {"issue"}, now=1001)["unknown"] == 1


def test_noncontract_execution_state_is_not_worker_proof():
    """Only running plus the explicit worker-state contract counts as execution."""
    token = activity.begin("issue", "lm_pool", category="local")
    activity.update(token, {"state": "executing", "worker_name": "GPU North", "model": "qwen"})
    assert activity.summary(activity.snapshot(), {"issue"})["executing"] == 0


def test_extremely_old_integer_age_is_stale_not_a_numeric_overflow():
    """Large JSON integers cannot break progress callbacks or revive old proof."""
    token = activity.begin("issue", "lm_pool", category="local")
    activity.update(token, {"state": "running", "worker_state": "executing",
                            "worker_age_s": 10**500})
    assert activity.summary(activity.snapshot(), {"issue"})["unknown"] == 1


def test_terminal_unknown_absent_and_held_are_distinct():
    """No observations means unknown, while a timeout is retained as uncertainty."""
    assert activity.begin(None, "lm_pool") is None
    absent = activity.summary(activity.snapshot(), {"issue"})
    assert not absent["observed"]
    assert activity.summary([], {"issue"}, held=True)["unknown"] == 1
    token = activity.begin("issue", "lm_pool", category="local")
    activity.finish(token, unknown=True)
    assert activity.summary(activity.snapshot(), {"issue"})["unknown"] == 1
    # A detached call cannot settle its receipt; only the journal's terminal clears it.
    activity.finish(token)
    assert activity.summary(activity.snapshot(), {"issue"})["unknown"] == 1


def test_snapshots_and_summaries_do_not_mutate_registry_or_expose_internal_tokens():
    """Display callers cannot alter live records or receive internal call identities."""
    activity.begin("issue", "lm_pool", category="local")
    rows = activity.snapshot()
    rows[0]["state"] = "executing"
    assert activity.snapshot()[0]["state"] == "requesting"
    assert not any(key.startswith("_") or key == "token" for key in activity.snapshot()[0])
