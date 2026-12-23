"""Triage sweep: verdicts, the keep rules and the operator-only close step (fakes only)."""

import asyncio
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone

import pytest

import main  # noqa: F401  (import order: main before the split modules)
import app_state
import config_store
import github_ops
import issue_sweep
import issue_sweep_routes
import llm_client

WHEN = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Obj:
    """A bag of attributes."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


class Issue:
    """The parts of a PyGithub issue the sweep reads and writes."""

    def __init__(self, number, title, body="details", comments=(), labels=("automated-fix",), timeline=()):
        self.number, self.title, self.body, self.state = number, title, body, "open"
        self._comments, self.comments = list(comments), len(comments)
        self.labels = [Obj(name=n) for n in labels]
        self.timeline, self.pull_request, self.updated_at = list(timeline), None, WHEN
        self.html_url = f"https://example.invalid/{number}"
        self.posted, self.added, self.edits = [], [], []

    def get_comments(self):
        return [Obj(body=c) for c in self._comments]

    def get_timeline(self):
        return self.timeline

    def create_comment(self, body):
        self.posted.append(body)

    def add_to_labels(self, label):
        self.added.append(label)

    def edit(self, **kw):
        self.edits.append(kw)
        self.state = kw.get("state", self.state)


def pr_event(number, state="open", merged=False, title="a pull request"):
    """A cross-reference from a pull request."""
    ref = Obj(number=number, state=state, title=title, html_url=f"u{number}",
              pull_request=Obj(raw_data={"merged_at": "x" if merged else None}))
    return Obj(event="cross-referenced", source=Obj(issue=ref))


@pytest.fixture
def env(monkeypatch, tmp_path):
    """A fake repo, pool worker, label helper and history store."""
    issues, prompts, records = {}, [], {}
    repo = Obj(get_issues=lambda state: list(issues.values()), get_issue=lambda n: issues[n])
    monkeypatch.setattr(config_store, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config_store, "load_config", lambda: {})
    monkeypatch.setattr(issue_sweep, "_github", lambda config: Obj(get_repo=lambda name: repo))
    monkeypatch.setattr(issue_sweep, "_thread", None)
    issue_sweep._stop.clear()
    monkeypatch.setattr(github_ops, "get_monitored_repos", lambda config: ["o/r"])
    monkeypatch.setattr(github_ops, "_ensure_label", lambda repo, name: True)
    monkeypatch.setattr(config_store, "load_processed", lambda: dict(records))
    monkeypatch.setattr(app_state, "update_processed", lambda mutator: mutator(records))
    answers = {}

    def fake_complete(task, prompt, system_prompt, config, defer_local=False, **kw):
        assert config["lm_pool_only"] is True and defer_local
        number = json.loads(prompt.split("\n", 1)[1])["number"]
        prompts.append(prompt)
        answer = answers.get(number, {"verdict": "keep", "reason": "real bug"})
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)

    monkeypatch.setattr(llm_client, "lm_complete", fake_complete)

    def add(issue):
        issues[issue.number] = issue
        return issue

    def sweep():
        issue_sweep.run_sweep({"lm_pool_poll_s": 0}, "s1")
        return {int(k.split(":")[1]): v for k, v in issue_sweep.status()["items"].items()}

    return Obj(add=add, sweep=sweep, answers=answers, prompts=prompts, records=records, issues=issues)


NOISE = {"verdict": "noise", "category": "log_noise", "reason": "transient timeout"}


def test_sweep_judges_and_writes_nothing(env):
    env.add(Issue(1, "timeout once"))
    env.add(Issue(2, "nothing here", body="<!-- marker -->"))
    env.add(Issue(3, "real bug"))
    env.add(Issue(4, "a person's note", labels=()))
    env.answers[1] = NOISE
    items = env.sweep()
    assert {n: i["verdict"] for n, i in items.items()} == {1: "noise", 2: "cant_fix", 3: "keep"}
    assert items[2]["category"] == "empty_report"
    assert len(env.prompts) == 2
    assert not any(i.posted or i.added or i.edits for i in env.issues.values())


@pytest.mark.parametrize("kwargs", [
    {"body": "the API key is rejected"},
    {"comments": ("contains a password",)},
    {"labels": ("automated-fix", "security")},
])
def test_sensitive_issues_are_kept_and_never_sent(env, kwargs):
    env.add(Issue(1, "something", **kwargs))
    env.add(Issue(2, "other"))
    items = env.sweep()
    assert (items[1]["verdict"], items[1]["category"]) == ("keep", "sensitive")
    assert len(env.prompts) == 1 and "something" not in env.prompts[0]


def test_review_boilerplate_is_not_sensitive():
    assert not issue_sweep.is_sensitive("No regressions, no security concerns.")
    assert issue_sweep.is_sensitive("This is a security hole.")


def test_open_pr_and_active_work_are_kept(env):
    env.add(Issue(1, "has a pr", timeline=[pr_event(9)]))
    env.add(Issue(2, "being fixed"))
    env.records["o/r:2"] = {"status": "processing"}
    items = env.sweep()
    assert [items[1]["category"], items[2]["category"]] == ["open_pr", "in_progress"]
    assert not env.prompts


@pytest.mark.parametrize("status", [
    "processing", "queue_for_retry", "pending_verification", "pending_review", "awaiting_review",
    "awaiting_local", "awaiting_spend_gate", "awaiting_prod_verification", "dispatch_outcome_unknown",
    "local_unavailable", "reopened", "feature_building", "feature_built", "feature_classify_retry",
    "a_status_added_later",
])
def test_active_records_are_never_swept_or_closed(env, status):
    env.add(Issue(1, "already active"))
    late = env.add(Issue(2, "goes active after the sweep"))
    env.records["o/r:1"] = {"status": status}
    env.answers[2] = NOISE
    items = env.sweep()
    assert (items[1]["category"], items[2]["verdict"]) == ("in_progress", "noise")
    env.records["o/r:2"] = {"status": status}
    result = issue_sweep.close_selected({}, "s1", ["o/r:2"])["o/r:2"]
    assert result == f"Skipped: AB is working on it ({status})."
    assert not (late.posted or late.added or late.edits) and env.records["o/r:2"] == {"status": status}


@pytest.mark.parametrize("status", sorted(issue_sweep.IDLE_STATUSES))
def test_records_ab_is_done_with_are_swept_and_closed(env, status):
    env.add(Issue(1, "one"))
    env.records["o/r:1"] = {"status": status}
    env.answers[1] = NOISE
    assert env.sweep()[1]["verdict"] == "noise"
    assert issue_sweep.close_selected({}, "s1", ["o/r:1"]) == {"o/r:1": "Closed."}


@pytest.mark.parametrize("answer", [
    "not json",
    {"verdict": "close"},
    {"verdict": "noise", "category": "not_enough_info", "reason": "x"},
    {"verdict": "noise", "category": "duplicate", "duplicate_of": 99, "reason": "x"},
    {"verdict": "noise", "category": "already_resolved", "reason": "x"},
    llm_client.LmPoolDispatchUnknown("lost"),
])
def test_unusable_answers_are_kept(env, answer):
    env.add(Issue(1, "one"))
    env.answers[1] = answer
    assert env.sweep()[1]["verdict"] == "keep"


def test_same_report_twice_is_a_duplicate(env):
    env.add(Issue(1, "Boom", body="trace"))
    env.add(Issue(2, "boom", body="trace"))
    assert env.sweep()[2]["duplicate_of"] == 1


def test_identical_reports_in_two_repos_are_not_duplicates(env):
    first, second = Issue(1, "Boom", body="trace"), Issue(2, "Boom", body="trace")
    seen = {("o/r", "boom", "trace"): first.number}
    assert issue_sweep._precheck(second, "o/s", {}, [], lambda: [], seen)[0] is None
    assert issue_sweep._precheck(second, "o/r", {}, [], lambda: [], seen)[0]["duplicate_of"] == 1


def test_waits_while_workers_are_busy(env, monkeypatch):
    env.add(Issue(1, "one"))
    calls = []

    def busy_once(*args, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise llm_client.LmPoolDeferred("busy")
        return json.dumps(NOISE)

    monkeypatch.setattr(llm_client, "lm_complete", busy_once)
    assert env.sweep()[1]["verdict"] == "noise" and len(calls) == 2


def test_stops_when_workers_never_answer(env):
    for n in range(1, 6):
        env.add(Issue(n, f"t{n}"))
        env.answers[n] = llm_client.LmPoolUnavailable("not_configured")
    env.sweep()
    data = issue_sweep.status()
    assert data["status"] == "failed" and data["done"] == issue_sweep.UNAVAILABLE_LIMIT


def test_close_only_selected_non_keep(env):
    noise = env.add(Issue(1, "noise"))
    kept = env.add(Issue(2, "keep"))
    unpicked = env.add(Issue(3, "noise too"))
    env.answers.update({1: NOISE, 3: NOISE})
    env.sweep()
    results = issue_sweep.close_selected({}, "s1", ["o/r:1", "o/r:2", "o/r:404"])
    assert results == {"o/r:1": "Closed."}
    assert noise.edits == [{"state": "closed", "state_reason": "not_planned"}]
    assert noise.added == ["triage-closed", "ab-dismissed"] and "transient timeout" in noise.posted[0]
    assert env.records["o/r:1"]["status"] == "closed"
    assert not (kept.edits or kept.posted or unpicked.edits or unpicked.posted)


@pytest.mark.parametrize("change", [
    lambda i: setattr(i, "updated_at", datetime(2026, 2, 1, tzinfo=timezone.utc)),
    lambda i: setattr(i, "state", "closed"),
    lambda i: i.timeline.append(pr_event(9)),
])
def test_close_skips_changed_issues(env, change):
    issue = env.add(Issue(1, "noise"))
    env.answers[1] = NOISE
    env.sweep()
    change(issue)
    assert issue_sweep.close_selected({}, "s1", ["o/r:1"])["o/r:1"].startswith("Skipped")
    assert not (issue.posted or issue.added or issue.edits)


def failing(*args, **kw):
    """A GitHub write that fails."""
    raise RuntimeError("502")


def test_a_failed_close_changes_nothing_and_can_be_retried(env, monkeypatch):
    issue = env.add(Issue(1, "noise"))
    env.answers[1] = NOISE
    env.sweep()
    with monkeypatch.context() as patch:
        patch.setattr(issue, "edit", failing)
        assert issue_sweep.close_selected({}, "s1", ["o/r:1"])["o/r:1"].startswith("Failed")
    assert not (issue.posted or issue.added) and "o/r:1" not in env.records
    assert issue_sweep.close_selected({}, "s1", ["o/r:1"]) == {"o/r:1": "Closed."}


@pytest.mark.parametrize("method, missing", [
    ("create_comment", "the reason comment"),
    ("add_to_labels", "label triage-closed, label ab-dismissed"),
])
def test_a_missing_comment_or_label_is_reported(env, monkeypatch, method, missing):
    issue = env.add(Issue(1, "noise"))
    env.answers[1] = NOISE
    env.sweep()
    monkeypatch.setattr(issue, method, failing)
    results = issue_sweep.close_selected({}, "s1", ["o/r:1"])
    assert results == {"o/r:1": f"Closed, but could not add: {missing}."}
    assert issue.state == "closed" and env.records["o/r:1"]["status"] == "closed"
    assert bool(issue.added) is (method == "create_comment")


def test_a_failed_record_update_still_reads_as_closed(env, monkeypatch):
    env.add(Issue(1, "noise"))
    env.answers[1] = NOISE
    env.sweep()
    monkeypatch.setattr(issue_sweep, "_record_closed", failing)
    assert issue_sweep.close_selected({}, "s1", ["o/r:1"])["o/r:1"].startswith("Closed, but AppBuilder's")
    assert issue_sweep.status()["items"]["o/r:1"]["closed"] is True


def test_close_refuses_an_old_sweep(env):
    env.add(Issue(1, "noise"))
    env.answers[1] = NOISE
    env.sweep()
    with pytest.raises(issue_sweep.SweepError):
        issue_sweep.close_selected({}, "older", ["o/r:1"])


def test_close_route_needs_json():
    request = Obj(headers={"content-type": "application/x-www-form-urlencoded"})
    with pytest.raises(issue_sweep_routes.HTTPException) as error:
        asyncio.run(issue_sweep_routes.sweep_close(request))
    assert error.value.status_code == 415


def test_sensitive_linked_pr_title_is_kept_and_never_sent(env):
    env.add(Issue(1, "something", timeline=[pr_event(9, "closed", True, "Rotate the API key")]))
    env.add(Issue(2, "other"))
    items = env.sweep()
    assert (items[1]["verdict"], items[1]["category"]) == ("keep", "sensitive")
    assert len(env.prompts) == 1 and "something" not in env.prompts[0]


def get(path):
    """GET a page or API route without the login middleware."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(issue_sweep_routes.router)
    return TestClient(app).get(path)


def test_page_renders_the_buttons_and_nav(env, monkeypatch):
    monkeypatch.setattr(config_store, "load_config", lambda: {})
    html = get("/triage-sweep").text
    assert "Run triage sweep" in html and "Close selected" in html
    assert 'href="/triage-sweep"' in html


def test_page_script_parses(env, monkeypatch, tmp_path):
    """A syntax error would leave every button on the page dead."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    monkeypatch.setattr(config_store, "load_config", lambda: {})
    scripts = [s for s in re.findall(r"<script>(.*?)</script>", get("/triage-sweep").text, re.S) if "sw-run" in s]
    assert len(scripts) == 1
    path = tmp_path / "sweep.js"
    path.write_text(scripts[0], encoding="utf-8")
    done = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_knob_off_refuses_the_routes_and_hides_the_nav(env, monkeypatch):
    monkeypatch.setattr(config_store, "load_config", lambda: {"triage_sweep_enabled": False})
    assert get("/triage-sweep").status_code == get("/api/triage-sweep").status_code == 404
    gated = {(r.path, m) for r in issue_sweep_routes.router.routes for m in r.methods if r.dependencies}
    assert gated == {("/triage-sweep", "GET"), ("/api/triage-sweep", "GET"),
                     ("/api/triage-sweep", "POST"), ("/api/triage-sweep/close", "POST")}
    assert main.templates.env.globals["triage_sweep_enabled"]() is False


@pytest.mark.parametrize("ticked", [True, False])
def test_settings_save_the_knob(ticked):
    from test_feature_settings_roundtrip import _FakeRequest, _base_pairs, _load_ns, _run
    ns = _load_ns()
    _run(ns["save_settings"](_FakeRequest(_base_pairs() + [("triage_sweep_enabled", "on")] * ticked)))
    assert ns["_config_holder"]["config"]["triage_sweep_enabled"] is ticked


@pytest.mark.parametrize("error", [None, llm_client.LmPoolDeferred("busy")])
def test_switching_it_off_stops_a_running_sweep(env, monkeypatch, error):
    """Off stops the sweep between issues and while it waits for a worker."""
    knob = {}
    monkeypatch.setattr(config_store, "load_config", lambda: knob)
    env.add(Issue(1, "one"))
    env.add(Issue(2, "two"))

    def switch_off(*args, **kw):
        """The operator switches it off during the first request."""
        knob["triage_sweep_enabled"] = False
        if error:
            raise error
        return json.dumps(NOISE)

    monkeypatch.setattr(llm_client, "lm_complete", switch_off)
    assert len(env.sweep()) == (0 if error else 1)
    assert issue_sweep.status()["status"] == "cancelled"
