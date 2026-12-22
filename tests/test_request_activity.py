"""Request-lifecycle observations must not become admission or execution claims."""

import pytest

import main
import mission_control
import request_activity
import worker_activity


@pytest.fixture(autouse=True)
def isolated_activity(monkeypatch):
    """Keep process-local observations out of neighboring tests."""
    monkeypatch.setattr(worker_activity, "_ROWS", {})
    monkeypatch.setattr(worker_activity, "_TOKENS", {})
    monkeypatch.setitem(main.state, "active_tasks", {})
    monkeypatch.setattr(request_activity.config_store, "load_config", dict)


def test_provider_candidate_is_one_seat_not_two_and_free_cloud_is_cloud():
    """Waiting and dispatch share one seat; free hosted inference is not local."""
    observed = []

    @request_activity.provider
    def provider(*args, **kwargs):
        """Capture the active provider request without exposing its inputs."""
        observed.extend(worker_activity.snapshot())
        return "ok"

    @request_activity.candidate
    def candidate(entry, messages, tools, stream, task_id, config):
        """Exercise the same nesting as the production candidate/provider path."""
        assert worker_activity.snapshot()[0]["state"] == "waiting"
        return provider(entry["provider"], entry["model"], "secret", "https://private",
                        messages, tools, stream, task_id, config), None

    assert candidate({"provider": "openrouter", "model": "vendor/model:free"},
                     [{"content": "private prompt"}], None, False, "o/r:1", {}) == ("ok", None)
    assert len(observed) == 1
    assert observed[0]["category"] == "cloud"
    assert observed[0]["state"] == "requesting"
    assert all(value not in repr(observed) for value in ("secret", "https://private", "private prompt"))
    assert not worker_activity.snapshot()


def test_timeout_does_not_assert_that_a_remote_worker_stopped():
    """A returned timeout keeps unknown activity instead of reporting zero workers."""
    @request_activity.provider
    def provider(*args, **kwargs):
        """Simulate a provider whose caller's wait expired."""
        raise TimeoutError("private endpoint detail")

    @request_activity.candidate
    def candidate(entry, messages, tools, stream, task_id, config):
        """The production candidate returns the failure after catching it."""
        try:
            provider("copilot", "model", "", "", [], None, False, task_id, config)
        except TimeoutError as exc:
            return None, exc

    candidate({"provider": "copilot", "model": "model"}, [], None, False, "o/r:1", {})
    result = worker_activity.summary(worker_activity.snapshot(), {"o/r:1"})
    assert result["unknown"] == 1
    assert result["executing"] == 0
    assert "private endpoint" not in repr(result)


def test_mixed_local_cloud_seats_and_worker_proof():
    """A local executor and a cloud request are separate current observations."""
    captured = []

    @request_activity.pool
    def pool(task, prompt=None, response_format=None, request_scope=None, *,
             task_id=None, on_progress=None, chat=None):
        """Supply worker-correlated proof without claiming token generation."""
        on_progress({"state": "running", "worker_state": "executing",
                     "worker_name": "GPU North", "model": "qwen"})
        captured.append(worker_activity.snapshot())
        return {"status": "SUCCESS", "text": "done"}

    @request_activity.provider
    def provider(*args, **kwargs):
        """Keep a cloud request in flight while observing a local review seat."""
        return pool("review_deep", "private", request_scope="pr-review:o/r#1:panel1")

    provider("copilot", "frontier", "secret", "private", [], None, False,
             "pr-review:o/r#1:panel2", {})
    summary = worker_activity.summary(captured[0], mission_control._worker_owners("o/r#1"))
    assert summary["requests"] == {"local": 1, "cloud": 1, "unknown": 0}
    assert summary["executing"] == 1
    assert any(row["worker_name"] == "GPU North" for row in summary["entries"])
    assert not worker_activity.snapshot()


def test_pool_unknown_and_legacy_running_remain_unproven():
    """Unknown dispatch retains uncertainty and cannot become an executing worker."""
    @request_activity.pool
    def pool(task, prompt=None, response_format=None, request_scope=None, *,
             task_id=None, on_progress=None, chat=None):
        """A legacy reservation is not worker evidence."""
        on_progress({"state": "running", "model": "unproven", "worker_name": "unproven"})
        current = worker_activity.summary(worker_activity.snapshot(), {"o/r:1"})
        assert current["executing"] == 0
        assert all(not row.get("worker_name") for row in current["entries"])
        return {"status": "ERROR", "code": "dispatch_outcome_unknown"}

    pool("coding", task_id="o/r:1")
    # A fresh legacy reservation is a positive assignment observation; finishing unknown keeps it.
    result = worker_activity.summary(worker_activity.snapshot(), {"o/r:1"})
    assert result["executing"] == 0 and result["requests"]["local"] == 1
    assert result["entries"][0]["state"] == "assigned"


def test_scan_owner_is_frozen_and_panels_match_only_the_exact_pr(monkeypatch):
    """Moving a scan to its next subject cannot relabel a previous call."""
    monkeypatch.setitem(main.state["active_tasks"], "PRReview", {"subject": "tenant/repo#11"})
    captured = []

    @request_activity.provider
    def provider(*args, **kwargs):
        """Change the scan subject while the original request remains observable."""
        main.state["active_tasks"]["PRReview"]["subject"] = "tenant/repo#1"
        captured.extend(worker_activity.snapshot())
        return "done"

    provider("copilot", "model", "", "", [], None, False, "PRReview", {})
    assert captured[0]["owner"] == "tenant/repo#11"
    assert not worker_activity.summary(captured, mission_control._worker_owners("tenant/repo#1"))["observed"]
    assert not worker_activity.summary(captured, mission_control._worker_owners("other/repo#11"))["observed"]
    assert worker_activity.summary(captured, mission_control._worker_owners("tenant/repo#11"))["observed"]


def test_held_card_without_observations_is_unknown():
    """Persisted holds are not stopped jobs or an inferred zero-worker count."""
    now = mission_control.datetime.now()
    card = mission_control.task_card(
        "PRReview", {"subject": "o/r#1"}, {},
        {"o/r#1": {"local_hold": {"id": "private-id"}}}, now, [])
    assert card["activity"]["unknown"] >= 1
    assert "private-id" not in repr(card["activity"])
    rows = mission_control.flight_cards(
        {}, {"o/r#1": {"local_hold": {"id": "private-id"}}}, now=now, activity_rows=[])
    assert rows[0]["activity"]["unknown"] >= 1


def _no_rows(*args, **kwargs):
    """Fail the test if a disabled observation still reads or allocates activity state."""
    raise AssertionError("activity observed while dashboard_mission_control is off")


def test_disabled_knob_candidate_and_provider_run_original_without_rows(monkeypatch):
    """With the knob off, candidate and provider forward unchanged and allocate no row."""
    monkeypatch.setattr(worker_activity, "begin", _no_rows)
    seen = []

    @request_activity.provider
    def provider(*args, **kwargs):
        """Record exactly what the original provider received."""
        seen.append((args, kwargs))
        return "ok"

    @request_activity.candidate
    def candidate(entry, messages, tools, stream, task_id, config):
        """Forward to the provider the way the production candidate does."""
        return provider(entry["provider"], entry["model"], "secret", "https://private",
                        messages, tools, stream, task_id, config, extra=1), None

    off = {"dashboard_mission_control": False}
    assert candidate({"provider": "openrouter", "model": "m"}, [], None, False, "o/r:1", off) == ("ok", None)
    assert seen == [(("openrouter", "m", "secret", "https://private", [], None, False, "o/r:1", off),
                     {"extra": 1})]
    assert not worker_activity.snapshot()


def test_disabled_knob_pool_forwards_progress_and_completion_without_rows(monkeypatch):
    """Pool has no config argument, so it reads the knob itself and passes callbacks through unchanged."""
    monkeypatch.setattr(worker_activity, "begin", _no_rows)
    monkeypatch.setattr(request_activity.config_store, "load_config",
                        lambda: {"dashboard_mission_control": False})
    received, progress_seen = [], []

    def callback(info):
        """Record the exact progress payload the caller sent."""
        progress_seen.append(info)

    @request_activity.pool
    def pool(task, prompt=None, response_format=None, request_scope=None, *,
             task_id=None, on_progress=None, chat=None):
        """Report progress through the caller's own callback, then complete."""
        received.append((task, prompt, response_format, request_scope, task_id, chat, on_progress))
        on_progress({"state": "running", "worker_state": "executing", "worker_name": "GPU"})
        return {"status": "SUCCESS", "text": "done"}

    reply = pool("coding", "private", "json", "scope", task_id="o/r:1", on_progress=callback, chat="c")
    assert reply == {"status": "SUCCESS", "text": "done"}
    assert received == [("coding", "private", "json", "scope", "o/r:1", "c", callback)]
    assert progress_seen == [{"state": "running", "worker_state": "executing", "worker_name": "GPU"}]
    assert not worker_activity.snapshot()


def test_knob_defaults_to_enabled_when_unset(monkeypatch):
    """A config without the knob keeps observation on, for both an explicit and a loaded config."""
    monkeypatch.setattr(request_activity.config_store, "load_config", dict)
    assert request_activity._enabled() is True
    assert request_activity._enabled({}) is True
    rows = []

    @request_activity.provider
    def provider(*args, **kwargs):
        """Capture the one row a default-on provider call allocates."""
        rows.extend(worker_activity.snapshot())
        return "ok"

    provider("copilot", "model", "", "", [], None, False, "o/r:1", {})
    assert rows[0]["owner"] == "o/r:1"


def test_disabled_build_keeps_cards_but_omits_activity(monkeypatch):
    """With the knob off, build reads no activity; cards keep Now, steps and timing, minus activity."""
    # Rows are stamped with the real clock, so the build must use it too or they read as stale.
    now = mission_control.datetime.now()
    worker_activity.begin("o/r:1", "ollama", "qwen", category="local")
    worker_activity.begin("o/r:2", "ollama", "qwen", category="local")
    processed = {"o/r:2": {"status": "processing"}}
    active = {"o/r:1": {"name": "Bug fix"}}
    on = mission_control.build(processed, {}, active, now=now)
    assert on["worker_activity_enabled"] is True
    assert on["working"][0]["activity"]["requests"]["local"] == 1
    assert on["flight"][0]["activity"]["observed"] is True

    monkeypatch.setattr(worker_activity, "snapshot", _no_rows)
    off = mission_control.build(processed, {}, active, now=now, worker_activity_enabled=False)
    assert off["worker_activity_enabled"] is False
    assert off["working"] and off["flight"]
    assert all("activity" not in card for card in off["working"] + off["flight"])
    strip = lambda cards: [{k: v for k, v in card.items() if k != "activity"} for card in cards]
    assert strip(off["working"]) == strip(on["working"])
    assert strip(off["flight"]) == strip(on["flight"])


def test_mission_route_passes_the_saved_knob_to_build(monkeypatch):
    """routes._mission forwards dashboard_mission_control to mission_control.build as the activity gate."""
    import github_ops
    import routes
    seen = []
    monkeypatch.setattr(mission_control, "build", lambda *args, **kwargs: seen.append(kwargs) or {})
    monkeypatch.setattr(github_ops, "get_monitored_repos", lambda config: [])
    monkeypatch.setitem(routes.state, "processed", {})
    monkeypatch.setitem(routes.state, "active_tasks", {})
    routes._mission({"dashboard_mission_control": False})
    routes._mission({})
    assert [kwargs["worker_activity_enabled"] for kwargs in seen] == [False, True]
