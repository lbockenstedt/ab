"""Show log offers recorded output only when it adds information beyond Now."""
import asyncio
import json
import re
import subprocess
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader
from test_active_tasks_elapsed_and_pr_steps import _app_state_ns, _routes_ns

import mission_control

ROOT = Path(__file__).resolve().parents[1]


def _fragment(task):
    """Render the real working fragment using its real task-card projection."""
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=True)
    card = mission_control.task_card("demo", task)
    return env.get_template("_working.html").render(working={"working": [card]})


@pytest.mark.parametrize("fields", [
    {}, {"stream": None}, {"stream": ""}, {"stream": " \n\t"},
    {"stream": "none"}, {"stream": " NONE "}, {"stream": "null"},
    {"step": "none", "stream": " NULL "},
])
def test_no_details_hides_the_button_without_inventing_activity(fields):
    """A phase and stepper alone do not enable an empty log."""
    task = {"name": "Fix Attempt 1/3", "stage": "fix", **fields}
    assert mission_control.task_log(task) == ""
    assert mission_control.task_card("demo", task)["has_log"] is False
    html = _fragment(task)
    assert "wk-step wk-current" in html
    assert "data-wk-log=" not in html


@pytest.mark.parametrize("stream", [None, "", " \n", "none", " NULL "])
def test_step_already_visible_in_now_does_not_enable_the_button(stream):
    """A recorded step is already on the card, not additional log content."""
    task = {"name": "Reviewing demo", "stage": "review",
            "step": "Panel 2 reviewing the diff — 2 of 3 reviewers done", "stream": stream}
    assert mission_control.task_log(task) == ""
    card = mission_control.task_card("demo", task)
    assert card["now"] == task["step"]
    assert card["has_log"] is False
    assert 'data-wk-log=' not in _fragment(task)


@pytest.mark.parametrize(("step", "stream", "expected"), [
    ("", "Reading src/a.py\nApplying patch", "Reading src/a.py\nApplying patch"),
    ("Running tests", "2 passed\n", "2 passed"),
    (" Reading a.py ", "Reading a.py\n", ""),
    ("", "Reading a.py\n", ""),
    ("", "x" * 161, "x" * 161),
])
def test_model_output_is_preserved_only_when_it_adds_to_now(step, stream, expected):
    """Suppress duplicate Now text, including its stream-tail fallback, not extra output."""
    task = {"step": step, "stream": stream}
    assert mission_control.task_log(task) == expected
    assert mission_control.task_card("demo", task)["has_log"] is bool(expected)


def test_stream_repeating_the_scoped_now_line_does_not_enable_a_log():
    """A scope prefix does not turn the visible activity line into new details."""
    task = {"scope": "repo 2/3", "step": "Listing open PRs",
            "stream": "repo 2/3 — Listing open PRs"}
    assert mission_control.task_card("demo", task)["now"] == task["stream"]
    assert mission_control.task_log(task) == ""
    assert "data-wk-log=" not in _fragment(task)


@pytest.mark.parametrize("stream", ["", "none"])
def test_issue_784_generating_fix_step_with_no_output_has_no_log_button(stream):
    """Reproduce #784 using the real task updates, route and working-card template."""
    app = _app_state_ns()
    task_id = "lbockenstedt/ab:784"
    step = "attempt 1/3: generating the fix"
    app["update_task_state"](task_id, f"Fix Attempt 1/3 for {task_id}", stage="fix")
    app["set_task_step"](task_id, step)
    task = app["state"]["active_tasks"][task_id]
    task["stream"] = stream
    data = asyncio.run(_routes_ns(app["state"])["get_task_details"](task_id))
    assert data["step"] == step and data["stream"] == stream
    assert data["log"] == ""
    card = mission_control.task_card(task_id, task)
    assert card["now"] == step and card["has_log"] is False
    assert "data-wk-log=" not in _fragment(task)


def test_route_follows_real_within_phase_updates_and_preserves_existing_fields():
    """The existing task mechanisms, not fabricated phase history, drive details."""
    app = _app_state_ns()
    route = _routes_ns(app["state"])["get_task_details"]
    for stage, name, step in [
        ("triage", "Triaging demo", "Reading the issue requirements"),
        ("fix", "Fix Attempt 1/3", "attempt 1/3: generating the fix"),
        ("review", "Reviewing demo", "Panel 2 reviewing the diff — 2 of 3 reviewers done"),
        ("tests", "Verifying demo", "running the test suite on the fix (attempt 1/3)"),
    ]:
        app["update_task_state"]("demo", name, stage=stage)
        assert asyncio.run(route("demo"))["log"] == ""
        app["set_task_step"]("demo", step)
        detail = asyncio.run(route("demo"))
        assert detail["log"] == ""
        assert detail["step"] == step
        assert detail["stream"] == ""
        assert detail["phase"] == name

    app["state"]["active_tasks"]["demo"]["stream"] = "2 passed\n"
    detail = asyncio.run(route("demo"))
    assert detail["log"] == "2 passed"
    assert detail["stream"] == "2 passed\n"
    app["update_task_state"]("demo", action="end")
    assert asyncio.run(route("demo"))["status_code"] == 404


# Run the real click and refresh code with only the DOM/network boundary stubbed.
RUNNER = r"""
const vm = require('node:vm');
const input = JSON.parse(process.argv[2]);
let click;
let refresh;
let hasButton = true;
let hidden = true;
let fetches = 0;
const pre = {
    textContent: '', scrollHeight: 10,
    classList: {
        contains: () => hidden, add: () => { hidden = true; },
        remove: () => { hidden = false; }, toggle: (_, value) => { hidden = value; }
    }
};
const button = {
    textContent: 'Show log', closest: () => card,
    remove: () => { hasButton = false; }
};
const card = {
    dataset: {tid: 'owner/repo:42'},
    querySelector: sel => sel === '.wk-log' ? pre : (hasButton ? button : null)
};
const host = {
    querySelectorAll: sel => sel === '.wk-card' ? [card] : [],
    addEventListener: (_, fn) => { click = fn; },
    set innerHTML(_) { hidden = true; hasButton = input.refreshHasLog; }
};
const context = {
    document: {getElementById: () => host}, encodeURIComponent,
    setInterval: (fn, delay) => { if (delay === 5000) refresh = fn; },
    fetch: async url => {
        if (url === '/api/mission-control/working') {
            return {ok: true, text: async () => '<fragment>'};
        }
        if (url !== '/api/task-details?task_id=owner%2Frepo%3A42') throw Error(url);
        fetches++;
        if (input.fail) throw Error('offline');
        return {ok: !input.finished, json: async () => input.details};
    }
};
vm.runInNewContext(process.argv[1] + '\nstartWorkingRefresh();', context);
(async () => {
    click({target: {closest: () => button}});
    await new Promise(setImmediate);
    const shown = {text: pre.textContent, hidden, hasButton, label: button.textContent, fetches};
    if (input.refresh) {
        refresh();
        await new Promise(setImmediate);
    } else if (input.hide && hasButton) {
        click({target: {closest: () => button}});
    }
    console.log(JSON.stringify({shown, text: pre.textContent, hidden, hasButton, fetches}));
})().catch(error => { console.error(error); process.exitCode = 1; });
"""


def _working_source():
    """Extract the actual working-card controller without unrelated page code."""
    html = (ROOT / "templates/index.html").read_text()
    return re.search(r"        function startWorkingRefresh\(\) \{.*?\n        \}",
                     html, re.DOTALL).group()


def _click(**payload):
    """Execute Show log and optionally its next refresh in Node, without a server."""
    result = subprocess.run(
        ["node", "-e", RUNNER, _working_source(), json.dumps(payload)],
        capture_output=True, text=True, check=True, timeout=15)
    return json.loads(result.stdout)


def test_show_log_click_uses_activity_details_as_inert_text_and_hide_does_not_fetch():
    """Clicking must consume the details field even when the stream says none."""
    text = 'Reading src/a.py\n<img src=x onerror=alert(1)>'
    result = _click(details={"log": text, "stream": "none", "phase": "Fix"}, hide=True)
    assert result["shown"] == {
        "text": text, "hidden": False, "hasButton": True, "label": "Hide log", "fetches": 1}
    assert result["hidden"] is True and result["fetches"] == 1


@pytest.mark.parametrize("has_log", [True, False])
def test_open_log_survives_refresh_only_while_details_exist(has_log):
    """An empty refreshed card must not reopen an empty log or throw on its missing button."""
    result = _click(details={"log": "Running tests", "stream": ""}, refresh=True,
                    refreshHasLog=has_log)
    assert result["hidden"] is not has_log
    assert result["hasButton"] is has_log
    assert result["fetches"] == (2 if has_log else 1)


def test_details_disappearing_between_fragment_and_click_remove_the_button():
    """The fetch race does not leave a blank or none log open."""
    result = _click(details={"log": "", "stream": "none"})
    assert result["text"] == ""
    assert result["hidden"] is True and result["hasButton"] is False


@pytest.mark.parametrize(("payload", "expected"), [
    ({"finished": True}, "(the task has finished)"),
    ({"fail": True}, "(could not load the log)"),
])
def test_finished_and_failed_log_requests_keep_existing_feedback(payload, expected):
    """Task completion and transient network failures keep their explicit messages."""
    result = _click(**payload)
    assert result["text"] == expected
