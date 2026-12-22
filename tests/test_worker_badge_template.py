"""Render templates/_working.html and check the worker badges and model history text.

The template is rendered directly with Jinja, so these tests need no app or
main module import. Fixtures use only the sanitized activity shape.
"""

import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
ENV = Environment(autoescape=True, loader=FileSystemLoader(str(TEMPLATES)))


def _steps():
    """Return a minimal stepper list for the fixture cards."""
    return [{"key": "ci", "label": "CI", "state": "current"}]


def _card(card_id, activity=None, models="", **extra):
    """Return a minimal working card with the fields the template reads."""
    card = {
        "id": card_id, "kind": "Fix", "title": f"Task {card_id}", "url": "",
        "desc": "", "steps": _steps(), "now": "Running the fix", "models": models,
        "has_log": False, "started": "", "for": "2m", "base_ref": "dev",
    }
    if activity is not None:
        card["activity"] = activity
    card.update(extra)
    return card


def _render(running=(), flight=()):
    """Render _working.html with the given running and in-flight cards."""
    template = ENV.get_template("_working.html")
    return template.render(working={"working": list(running), "flight": list(flight)})


def _activity(**overrides):
    """Return a sanitized activity summary with observed=True and no entries."""
    activity = {
        "observed": True,
        "requests": {"local": 0, "cloud": 0, "unknown": 0},
        "executing": 0,
        "unknown": 0,
        "entries": [],
    }
    activity.update(overrides)
    return activity


def _entry(**overrides):
    """Return one sanitized entry with safe defaults."""
    entry = {
        "category": "review", "state": "executing", "provider": "local",
        "model": "qwen-coder", "worker_name": "worker-a", "queued": None,
        "queue_scope": "",
    }
    entry.update(overrides)
    return entry


def test_mixed_local_cloud_and_executing_badges_show_models_and_nodes():
    """Mixed request locations show request badges, executing shows model and node."""
    activity = _activity(
        requests={"local": 2, "cloud": 1, "unknown": 0},
        executing=1,
        entries=[_entry(category="fix", model="qwen-coder", worker_name="worker-a")],
    )
    html = _render(running=[_card("r1", activity=activity)])
    assert "Local 2 requests" in html
    assert "Cloud 1 request<" in html
    assert "Unknown location" not in html
    assert "1 confirmed worker job<" in html
    assert "fix executing · qwen-coder" in html
    assert "Node worker-a" in html
    assert "Other workers unknown" not in html


def test_request_badge_title_says_not_physical_workers():
    """The request badge title defines requests as AB requests, not physical workers."""
    activity = _activity(requests={"local": 1, "cloud": 0, "unknown": 0})
    html = _render(running=[_card("r1", activity=activity)])
    assert (
        "Current AB provider/completion requests, which can be waiting or assigned; "
        "not executing workers, physical workers or inference"
    ) in html


def test_unknown_badge_title_explains_absent_and_waiting_seats():
    """Workers-unknown badges explain that absent observations are not zero workers."""
    html = _render(running=[_card("r1", activity=_activity(observed=False))])
    assert (
        "Absent, legacy or stale observations are not zero workers; request counts include "
        "selected and waiting seats"
    ) in html


def test_confirmed_job_title_says_not_proof_of_inference():
    """The confirmed-job badge title disclaims inference and physical nodes."""
    activity = _activity(executing=1, entries=[_entry()])
    html = _render(running=[_card("r1", activity=activity)])
    assert (
        "Worker-reported active jobs; not proof of inference; counts request executors, "
        "not physical nodes"
    ) in html


def test_unknown_location_requests_are_shown_when_positive():
    """Unknown-location requests show only when the count is above zero."""
    activity = _activity(requests={"local": 0, "cloud": 0, "unknown": 3})
    html = _render(running=[_card("r1", activity=activity)])
    assert "Unknown location 3 requests" in html
    assert "Local 0" not in html


def test_waiting_card_with_no_observations_shows_workers_unknown():
    """An unobserved card shows Workers unknown and never a zero-worker claim."""
    activity = _activity(observed=False)
    html = _render(running=[_card("r1", activity=activity)])
    assert "Workers unknown" in html
    assert "confirmed worker" not in html
    assert "Other workers unknown" not in html


def test_missing_activity_key_is_supported_and_shows_workers_unknown():
    """Callers that omit activity still render, with Workers unknown."""
    html = _render(running=[_card("r1")], flight=[_card("f1")])
    assert html.count("Workers unknown") == 2


def test_no_render_ever_claims_zero_workers():
    """Across every state, the output never prints a zero-worker count."""
    cases = [
        _activity(observed=False),
        _activity(requests={"local": 1, "cloud": 0, "unknown": 0}),
        _activity(entries=[_entry(state="requesting", worker_name="")]),
        _activity(executing=1, entries=[_entry(state="assigned", worker_name="")]),
        _activity(entries=[_entry(state="stale")]),
    ]
    for activity in cases:
        html = _render(running=[_card("r1", activity=activity)])
        assert not re.search(r"\b0 (workers?|worker jobs?)\b", html, re.IGNORECASE)


def test_assigned_or_requesting_only_shows_workers_unknown():
    """Assigned or requesting entries without an executing job show Workers unknown."""
    activity = _activity(
        entries=[_entry(state="requesting", worker_name="worker-a", model="")],
    )
    html = _render(running=[_card("r1", activity=activity)])
    assert "Workers unknown" in html
    assert "confirmed worker" not in html
    assert "Node unknown" in html


def test_some_executing_with_unproven_entries_shows_other_workers_unknown():
    """Executing plus an unproven entry shows Other workers unknown."""
    activity = _activity(
        executing=1,
        entries=[_entry(), _entry(category="review", state="assigned", worker_name="")],
    )
    html = _render(running=[_card("r1", activity=activity)])
    assert "1 confirmed worker job<" in html
    assert "Other workers unknown" in html
    assert "Workers unknown" not in html.replace("Other workers unknown", "")


def test_unknown_top_level_count_is_unproven_too():
    """A non-zero top-level unknown count marks other workers unknown."""
    activity = _activity(executing=1, unknown=1, entries=[_entry()])
    html = _render(running=[_card("r1", activity=activity)])
    assert "Other workers unknown" in html


def test_stale_entry_hides_prior_model_node_count_and_queue():
    """A stale entry shows only its state, never prior model, node or queue."""
    activity = _activity(
        entries=[_entry(
            category="fix", state="stale", model="old-model", worker_name="old-node",
            queued=7, queue_scope="tenant",
        )],
    )
    html = _render(running=[_card("r1", activity=activity)])
    assert "fix stale" in html
    assert "old-model" not in html
    assert "old-node" not in html
    assert "7 tenant pending" not in html
    assert "Node unknown" in html
    assert "Workers unknown" in html


def test_unknown_state_entry_hides_prior_model_node_and_count():
    """An unknown-state entry shows its state only, never prior model, node or count."""
    activity = _activity(
        unknown=1,
        entries=[_entry(
            category="fix", state="unknown", model="prior-model", worker_name="prior-node",
            queued=5, queue_scope="tenant",
        )],
    )
    html = _render(running=[_card("r1", activity=activity)])
    assert "fix unknown" in html
    assert "prior-model" not in html
    assert "prior-node" not in html
    assert "5 tenant pending" not in html
    assert "Node unknown" in html


def test_queued_entries_show_safe_pending_count_by_scope():
    """Queued entries show a pending count only for tenant or requester scope."""
    activity = _activity(entries=[
        _entry(state="queued", model="", worker_name="", queued=4, queue_scope="tenant"),
        _entry(category="review", state="queued", model="", worker_name="",
               queued=2, queue_scope="requester"),
        _entry(category="test", state="queued", model="", worker_name="",
               queued=9, queue_scope="global"),
    ])
    html = _render(running=[_card("r1", activity=activity)])
    assert "4 tenant pending" in html
    assert "2 requester pending" in html
    assert "9 pending" not in html
    assert "rank" not in html.lower()


def test_compact_flight_rows_show_badges_after_now():
    """Compact in-flight rows render the same badges after the Now text."""
    activity = _activity(
        requests={"local": 1, "cloud": 0, "unknown": 0},
        executing=1,
        entries=[_entry(category="ci", model="qwen-coder", worker_name="worker-b")],
    )
    html = _render(flight=[_card("f1", activity=activity)])
    row = html[html.index('data-id="f1"'):]
    assert "Local 1 request<" in row
    assert "1 confirmed worker job<" in row
    assert "ci executing · qwen-coder" in row
    assert "Node worker-b" in row
    assert row.index("Now:") < row.index("Local 1 request")


def test_model_and_node_text_is_html_escaped():
    """Model and worker names are escaped, so markup cannot reach the page."""
    activity = _activity(
        executing=1,
        entries=[_entry(model="<img src=x onerror=alert(1)>",
                        worker_name='"><script>bad()</script>')],
    )
    html = _render(running=[_card("r1", activity=activity)])
    assert "<img src=x" not in html
    assert "<script>bad()" not in html
    assert "&lt;img src=x onerror=alert(1)&gt;" in html
    assert "&#34;&gt;&lt;script&gt;bad()&lt;/script&gt;" in html


def test_historical_model_chain_is_labelled_and_not_current_activity():
    """The model chain is prefixed as history and does not create badges."""
    html = _render(running=[_card("r1", models="qwen-coder → gemma", activity=None)])
    assert "Models used so far: qwen-coder → gemma" in html
    assert "Workers unknown" in html
    assert "confirmed worker" not in html


def test_empty_model_history_renders_no_history_label():
    """An empty history renders no Models used so far label."""
    html = _render(running=[_card("r1", models="")])
    assert "Models used so far:" not in html


def test_disabled_aggregate_hides_badges_but_keeps_now_and_history():
    """With worker_activity_enabled False, no badges render; Now, steps and model history stay."""
    activity = _activity(requests={"local": 1, "cloud": 0, "unknown": 0}, executing=1,
                         entries=[_entry()])
    template = ENV.get_template("_working.html")
    html = template.render(working={
        "working": [_card("r1", activity=activity, models="qwen-coder")],
        "flight": [_card("f1", activity=activity)],
        "worker_activity_enabled": False,
    })
    assert "Running the fix" in html
    assert "Models used so far: qwen-coder" in html
    assert 'data-id="f1"' in html
    assert "wk-steps" in html
    assert "confirmed worker" not in html
    assert "provider/completion requests" not in html
    assert "Workers unknown" not in html
    assert "Node worker-a" not in html


def test_enabled_aggregate_shows_badges():
    """The default and an explicit True both keep the worker badges."""
    activity = _activity(executing=1, entries=[_entry()])
    template = ENV.get_template("_working.html")
    html = template.render(working={"working": [_card("r1", activity=activity)], "flight": [],
                                    "worker_activity_enabled": True})
    assert "1 confirmed worker job<" in html
