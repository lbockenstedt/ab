"""WebUI shell and compact log viewer tests."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import auth
import main
import routes

BANNER = [
    "2026-11-13 08:53:42 - AppBuilder - WARNING - ",
    "=" * 20,
    "!!  LLM CONFIGURATION WARNING  !!",
    "Neither LLM provider is fully configured.",
    "2026-11-13 08:53:43 - httpx - INFO - HTTP Request: GET /logs",
]


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "any_users", lambda: True)
    monkeypatch.setattr(auth, "verify_session", lambda token: "admin")
    log = tmp_path / "ab.log"
    log.write_text("\n".join(BANNER) + "\n")
    monkeypatch.setattr(routes, "get_log_path", lambda: str(log))
    return TestClient(main.app)


def test_continuation_lines_join_the_entry_above_them():
    entries = routes.group_log_lines(BANNER)
    assert [e["module"] for e in entries] == ["httpx", "AppBuilder"]
    assert entries[1]["level"] == "warning" and entries[1]["ts"] == "2026-11-13 08:53:42"
    assert entries[1]["msg"] == "=" * 20 + "\n!!  LLM CONFIGURATION WARNING  !!\nNeither LLM provider is fully configured."
    assert entries[0]["msg"] == "HTTP Request: GET /logs"


def test_a_line_in_another_shape_keeps_its_text():
    assert routes.log_entry("Traceback (most recent call last):", "hub") == {
        "module": "hub", "ts": "", "level": "", "msg": "Traceback (most recent call last):"}


def test_every_level_spelling_keeps_its_level_and_its_own_row():
    entries = routes.group_log_lines([
        "2026-11-13 08:00:00 - hub - WARN - disk 91%",
        "2026-11-13 08:00:01 - hub - FATAL - gave up",
        "2026-11-13 08:00:02 - hub - NOTICE - rotated",
        "2026-11-13 08:00:03 - hub - TRACE - tick",
        "2026-11-13 08:00:04 plain timestamped line",
    ])
    assert [(e["level"], e["msg"]) for e in entries][::-1] == [
        ("warning", "disk 91%"), ("critical", "gave up"), ("info", "rotated"),
        ("debug", "tick"), ("", "plain timestamped line")]
    assert entries[0]["ts"] == "2026-11-13 08:00:04"


def test_logs_page_shows_one_row_per_entry_without_repeating_the_timestamp(client):
    html = client.get("/logs").text
    assert html.count('class="log-row') == 2
    assert 'data-level="warning"' in html and ">Log Message</th>" not in html
    row = html.split('class="log-row')[2].split('id="log-empty"')[0]
    assert "2026-11-13 08:53:42 - AppBuilder" not in row


def test_hub_logs_page_uses_the_same_viewer(client, monkeypatch):
    monkeypatch.setattr(routes, "get_hub_logs", lambda *a: [
        {"module": "LM-AGENT", "log": "2026-11-13 13:28:54 - netbox.autorack - ERROR - conflicts=2"}])
    monkeypatch.setattr(routes, "hub_log_line_count", lambda: 1)
    html = client.get("/hub-logs").text
    assert html.count('class="log-row') == 1
    assert 'data-level="error"' in html and ">conflicts=2<" in html and ">LM-AGENT<" in html


@pytest.mark.parametrize("path", ["/logs", "/hub-logs", "/chat"])
def test_shell_controls_move_to_footer_without_duplication(client, monkeypatch, path):
    """Keep global actions and connection status available on every page."""
    monkeypatch.setattr(routes, "get_hub_logs", lambda *a: [])
    monkeypatch.setattr(routes, "hub_log_line_count", lambda: 0)
    html = client.get(path).text
    assert html.count("<footer") == 1
    footer = html[html.index("<footer"):html.index("</footer>")]
    header = html[html.index("<header"):html.index("</header>")]
    for needle in ('action="/scan_now"', 'action="/update_now"', 'action="/restart"',
                   'action="/trigger_hub_update"', 'id="blackout-btn"', 'id="pause-btn"',
                   'id="refresh-pause-btn"', 'id="hub-status-group"', 'id="hdr-actions"'):
        assert footer.count(needle) == 1 and html.count(needle) == 1, needle
        assert needle not in header
    for needle in ('id="hdr-blackout-chip"', 'id="hdr-paused-chip"'):
        assert header.count(needle) == 1 and html.count(needle) == 1, needle
    assert "AppBuilder" in footer
    assert 'action="/update_now"' in footer[:footer.index('id="hdr-actions"')]
    assert 'id="hdr-version"' not in html


def test_header_brand_is_not_constrained_to_content_width(client):
    """Keep the AppBuilder brand at the header's left edge on wide screens."""
    header = client.get("/").text.split("<header", 1)[1].split("</header>", 1)[0]
    container = re.search(r'<div class="([^"]+)"', header).group(1).split()
    assert "w-full" in container and "ab-wrap" not in container


def test_update_splash_covers_update_and_restart(monkeypatch, tmp_path):
    """An applied update or a manual restart shows the full-screen splash, then reloads on /api/health."""
    html = (Path(__file__).resolve().parents[1] / "templates" / "index.html").read_text()
    assert 'id="update-splash"' in html and "showUpdateSplash(result.message)" in html
    assert "showUpdateSplash(d.message)" in html and "/api/health" in html.split("function showUpdateSplash")[1][:1500]
    body = html.split("function showUpdateSplash")[1][:2500]
    assert "AbortSignal.timeout" in body and "fastReload" in body and "Date.now() - started" in body  # stalled poll and sub-interval restart
    routes_src = (Path(__file__).resolve().parents[1] / "routes.py").read_text()
    assert '"restarting": True' in routes_src and '"restarting": bool(updated)' in routes_src


def test_diagnostics_omits_code_version_card_and_keeps_other_cards(client):
    """The Code Version tile is gone, but its stale warning lives on inside the Update & Restart card."""
    html = client.get("/diagnostics").text
    assert "Code Version" not in html
    for element in ("diag-v-running", "diag-v-disk", "diag-v-origin", "diag-v-compare",
                    "diag-started", "diag-pid"):
        assert element not in html
    assert 'id="diag-providers-body"' in html
    assert 'id="diag-restart-pending"' in html
    assert 'action="/update_now"' in html
    # The warning banner and the Update pending row are inside the Update & Restart card and add no duplicate buttons.
    card = html[html.index("Update &amp; Restart"):html.index('id="diag-restart-log"')]
    assert 'id="diag-stale-banner"' in card and 'id="diag-stale-msg"' in card
    assert 'id="diag-pending"' in card
    assert card.count("Restart now") == 1 and card.count("Check for updates") == 1


def _refresh_diagnostics_script(html):
    """The real refreshDiagnostics function source, cut from the served page."""
    script = html.split("        async function refreshDiagnostics() {", 1)[1]
    return "async function refreshDiagnostics() {" + script.split("\n        }\n", 1)[0] + "\n}"


def _run_refresh_scenarios(html, scenarios):
    """Run the real refreshDiagnostics once per scenario in Node and return each snapshot of the Diagnostics elements."""
    script = _refresh_diagnostics_script(html)
    ids = re.findall(r'id="([^"]+)"', html)
    runner = """
const vm = require('node:vm');
const [script, idsJson, scenariosJson] = process.argv.slice(1);
const ids = JSON.parse(idsJson);
const scenarios = JSON.parse(scenariosJson);
// Each element keeps a real class set so the banner's hidden state can be read back.
const makeEl = () => { const cls = new Set(); return {textContent: '', innerHTML: '',
  classList: {add: c => cls.add(c), remove: c => cls.delete(c), contains: c => cls.has(c)}}; };
const elements = Object.fromEntries(ids.map(id => [id, makeEl()]));
elements['diag-stale-banner'].classList.add('hidden');  // the page starts with the banner hidden
const context = {
  document: {getElementById: id => elements[id] || null},
  fetch: async () => ({json: async () => context.current}),
  _diagPill: () => 'available', _bfEsc: String, _tpsFor: () => '',
  refreshSystemStats: () => {}
};
vm.runInNewContext(script, context);
(async () => {
  const out = [];
  for (const data of scenarios) {
    context.current = data;
    await context.refreshDiagnostics();
    const banner = elements['diag-stale-banner'];
    out.push({hidden: banner.classList.contains('hidden'),
      msg: elements['diag-stale-msg'].textContent,
      lkg: elements['diag-lkg'].textContent,
      pending: elements['diag-pending'].textContent,
      restartPending: elements['diag-restart-pending'].textContent,
      providers: elements['diag-providers-body'].innerHTML});
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
    result = subprocess.run(["node", "-e", runner, script, json.dumps(ids), json.dumps(scenarios)],
                            capture_output=True, text=True, check=True, timeout=15)
    return json.loads(result.stdout)


def test_diagnostics_warning_priority_and_hide_on_normal_refresh(client):
    """Stale beats a scheduled update, the banner hides on a later normal refresh, and the other cards still refresh."""
    html = client.get("/diagnostics").text
    scenarios = [
        {"versions": {"stale": True}, "watchdog_signal": True,
         "update": {"restart_pending": True, "last_known_good_version": "v1"},
         "providers": [{"provider": "stale-provider", "model": "m"}]},
        {"versions": {"stale": False}, "watchdog_signal": True,
         "update": {"restart_pending": False, "last_known_good_version": "v2"},
         "providers": [{"provider": "watchdog-provider", "model": "m"}]},
        {"versions": {"stale": False}, "watchdog_signal": False,
         "update": {"restart_pending": False, "last_known_good_version": "v3"},
         "providers": [{"provider": "normal-provider", "model": "m"}]},
    ]
    stale, watchdog, normal = _run_refresh_scenarios(html, scenarios)
    assert stale["hidden"] is False and stale["msg"].startswith("⚠ Running code is stale")
    assert stale["lkg"] == "v1" and stale["restartPending"] == "yes" and "stale-provider" in stale["providers"]
    assert watchdog["hidden"] is False and watchdog["msg"].startswith("⚠ Update pending")
    assert watchdog["lkg"] == "v2" and watchdog["restartPending"] == "no" and "watchdog-provider" in watchdog["providers"]
    assert normal["hidden"] is True
    assert normal["lkg"] == "v3" and normal["restartPending"] == "no" and "normal-provider" in normal["providers"]


def test_update_pending_row_follows_watchdog_or_update_pending_independently_of_restart(client):
    """Update pending = watchdog_signal OR update.pending, and it does not follow restart_pending."""
    html = client.get("/diagnostics").text
    base = {"versions": {"stale": False}, "providers": []}
    scenarios = [
        dict(base, watchdog_signal=True, update={"pending": False, "restart_pending": False}),
        dict(base, watchdog_signal=False, update={"pending": True, "restart_pending": False}),
        dict(base, watchdog_signal=False, update={"pending": False, "restart_pending": False}),
        dict(base, watchdog_signal=False, update={"pending": False, "restart_pending": True}),
    ]
    watchdog, pending_only, both_clear, restart_only = _run_refresh_scenarios(html, scenarios)
    assert watchdog["pending"] == "yes" and watchdog["restartPending"] == "no"
    assert pending_only["pending"] == "yes" and pending_only["restartPending"] == "no"
    assert both_clear["pending"] == "no" and both_clear["restartPending"] == "no"
    assert restart_only["pending"] == "no" and restart_only["restartPending"] == "yes"


def test_diagnostics_refresh_after_code_version_card_removal(client):
    """The remaining cards still refresh when the removed elements are absent."""
    html = client.get("/diagnostics").text
    script = html.split("        async function refreshDiagnostics() {", 1)[1]
    script = "async function refreshDiagnostics() {" + script.split("\n        }\n", 1)[0] + "\n}"
    ids = re.findall(r'id="([^"]+)"', html)
    runner = """
const vm = require('node:vm');
const ids = JSON.parse(process.argv[2]);
const elements = Object.fromEntries(ids.map(id => [id, {
  textContent: '', innerHTML: '', classList: {add() {}, remove() {}}
}]));
const data = {update: {restart_pending: true, last_known_good_version: 'v1'},
  providers: [{provider: 'example', model: 'model'}],
  heartbeat: {approved: true}, hub_connection: {available: false},
  feature_ingest: {features_total: 9}};
const context = {
  document: {getElementById: id => elements[id] || null},
  fetch: async () => ({json: async () => data}),
  _diagPill: () => 'available', _bfEsc: String, _tpsFor: () => '',
  refreshSystemStats: () => {}
};
vm.runInNewContext(process.argv[1], context);
context.refreshDiagnostics().then(() => console.log(JSON.stringify({
  pending: elements['diag-restart-pending'].textContent,
  lkg: elements['diag-lkg'].textContent,
  providers: elements['diag-providers-body'].innerHTML,
  features: elements['diag-fi-total'].textContent,
  log: elements['diag-restart-log'].innerHTML
}))).catch(e => { console.error(e); process.exitCode = 1; });
"""
    result = subprocess.run(["node", "-e", runner, script, json.dumps(ids)],
                            capture_output=True, text=True, check=True, timeout=15)
    output = json.loads(result.stdout)
    assert output["pending"] == "yes" and output["lkg"] == "v1"
    assert "example" in output["providers"] and output["features"] == 9
    assert "No recent events" in output["log"]


def test_pause_toggle_leaves_the_chip_alone_when_the_save_fails():
    """A failed pause save (HTTP 500) must show the error toast, not flip the Stop/Resume chip."""
    html = (Path(__file__).resolve().parents[1] / "templates" / "index.html").read_text()
    body = html.split("async function togglePause()")[1].split("async function toggleBlackout")[0]
    guard = body.index("if (!resp.ok) throw")
    assert guard < body.index("resp.json()") < body.index("pause-btn")
    assert "showToast('Failed to toggle pause state', 'error')" in body


def test_hub_log_tracebacks_stay_with_their_entry(monkeypatch, tmp_path):
    import log_scan
    (tmp_path / "hub.log").write_text(
        "2026-11-13 08:00:00 - core - ERROR - sync failed\n"
        "Traceback (most recent call last):\n"
        "ValueError: bad\n")
    (tmp_path / "nw.log").write_text("2026-11-13 09:00:00 - nw - INFO - walk done\n")
    monkeypatch.setattr(log_scan, "HUB_LOG_DIR", str(tmp_path))
    rows = log_scan.get_hub_logs(500, fold=True)
    assert [r["module"] for r in rows] == ["nw", "hub"]
    entry = routes.log_entry(rows[1]["log"], rows[1]["module"])
    assert entry["level"] == "error"
    assert entry["msg"] == "sync failed\nTraceback (most recent call last):\nValueError: bad"
    assert len(log_scan.get_hub_logs(500)) == 4


def test_bracketed_levels_and_untimestamped_sources():
    assert routes.log_entry("2026-11-13 08:00:00 [ERROR] boom")["level"] == "error"
    syslog = ["Nov 13 08:00:00 host a", "Nov 13 08:00:01 host b"]
    assert len(routes.group_log_lines(syslog)) == 2


def test_syslog_style_hub_file_is_not_folded(monkeypatch, tmp_path):
    import log_scan
    (tmp_path / "sys.log").write_text("Nov 13 08:00:00 a\nNov 13 08:00:01 b\n")
    monkeypatch.setattr(log_scan, "HUB_LOG_DIR", str(tmp_path))
    assert len(log_scan.get_hub_logs(500, fold=True)) == 2


def test_failed_log_read_shows_as_an_error(client, monkeypatch, tmp_path):
    monkeypatch.setattr(routes, "get_log_path", lambda: str(tmp_path / "missing.log"))
    html = client.get("/logs").text
    assert 'data-level="error"' in html and "Error reading logs" in html


def test_a_traceback_across_the_100_line_cut_keeps_its_entry(client, monkeypatch, tmp_path):
    log = tmp_path / "long.log"
    log.write_text("2026-11-13 08:00:00 - ab - ERROR - crashed\n" + "  frame\n" * 100)
    monkeypatch.setattr(routes, "get_log_path", lambda: str(log))
    html = client.get("/logs").text
    assert "crashed" in html and html.count('class="log-row') == 1


# ---- Shell navigation and Diagnostics sub-tabs ----

def _tab(html):
    """The highlighted sidebar item's label."""
    nav = html[html.index("<aside"):html.index("</aside>")]
    return nav.split('nav-item active')[1].split(">", 1)[1].split("<", 1)[0].strip()


@pytest.mark.parametrize("path, tab", [("/", "Mission Control"), ("/history", "Mission Control"),
                                       ("/release", "Release"), ("/settings", "Settings"),
                                       ("/diagnostics", "Diagnostics"), ("/logs", "Diagnostics"),
                                       ("/health", "Diagnostics"), ("/hub-logs", "Diagnostics"),
                                       ("/chat", "Diagnostics")])
def test_every_page_keeps_its_url_under_one_of_four_tabs(client, monkeypatch, path, tab):
    monkeypatch.setattr(routes, "get_hub_logs", lambda *a: [])
    monkeypatch.setattr(routes, "hub_log_line_count", lambda: 0)
    # Other tests leave partial pr_reviews rows and a fix_engine stub behind.
    from app_state import state
    monkeypatch.setitem(state, "pr_reviews", {})
    monkeypatch.setitem(state, "processed", {})
    stub = sys.modules.get("fix_engine")
    if stub is not None and not getattr(stub, "__file__", None):
        monkeypatch.delitem(sys.modules, "fix_engine")
    resp = client.get(path)
    assert resp.status_code == 200 and _tab(resp.text) == tab
    nav = resp.text[resp.text.index("<aside"):resp.text.index("</aside>")]
    assert nav.count('class="nav-item') == 4
    assert nav.count('aria-current="page"') == 1
    assert all(f'href="{href}"' in nav for href in ("/", "/release", "/diagnostics", "/settings"))
    # Logs, Hub Health, Hub Logs and Chat are Diagnostics sub-tabs.
    assert ('href="/hub-logs" class="sub-nav-item' in resp.text) == (tab == "Diagnostics")
    if tab == "Settings":
        sections = set(re.findall(r'<section id="([^"]+)" data-settings-section', resp.text))
        buttons = re.findall(r'data-tab="([^"]+)"', nav)
        assert len(buttons) == 12 and len(set(buttons)) == 12
        assert set(buttons) == sections
    else:
        assert 'data-tab="sec-github"' not in nav


@pytest.fixture
def mc_state(monkeypatch):
    """Sample stores: a split-verdict PR, a held PR and a fix running now."""
    from datetime import datetime, timedelta
    from app_state import state
    now = datetime.now()
    monkeypatch.setitem(state, "processed", {"o/lm:5": {"status": "processing", "timestamp": now.isoformat(), "title": "T"}})
    monkeypatch.setitem(state, "pr_reviews", {
        "o/lm#3": {"repo": "o/lm", "number": 3, "title": "Split", "url": "u3", "reviewed_at": now.isoformat(), "items": [],
                   "panel_verdict": "Approve", "panel2_verdict": "Reject", "auto_merge_blocked_reason": "panel 2 did not Approve"},
        "o/lm#4": {"repo": "o/lm", "number": 4, "title": "Held", "url": "u4", "reviewed_at": now.isoformat(), "items": [],
                   "auto_merge_blocked_reason": "CI is failing on head h — needs human review"},
    })
    monkeypatch.setitem(state, "active_tasks", {"o/lm:5": {
        "name": "Fix Attempt 1/3 for o/lm:5", "start_time": now - timedelta(minutes=3), "stage": "fix",
        "stages": ["triage", "fix"], "step": "attempt 1/3: generating the fix", "models": ["qwen3.8-27b"]}})


def test_dashboard_actions_fit_each_state_and_history_holds_all_activity(client, mc_state):
    html = client.get("/").text
    html = html[html.index('id="mc-attention"'):]
    split = html[html.index('data-num="3"') - 400:html.index("lm #4")]
    assert 'data-mc="approve-merge"' in split and ">Retry review<" in split and ">Deny<" in split
    held = html[html.index('>lm #4<'):]
    held = held[:held.index('</details>')]
    assert ">Open PR<" in held and 'href="u4/checks"' in held and ">Re-run CI<" in held
    assert "Sorted by urgency · oldest first within a group" in html
    assert 'id="activity"' not in html and 'href="/history"' in html
    assert 'id="activity"' in client.get("/history").text


def test_working_on_now_renders_the_live_card_and_its_fragment_endpoint(client, mc_state):
    html = client.get("/").text
    assert "live · refreshed every 5s" in html and 'id="wk-host"' in html
    frag = client.get("/api/mission-control/working").text
    assert "<html" not in frag and 'data-tid="o/lm:5"' in frag
    assert "attempt 1/3: generating the fix" in frag and "qwen3.8-27b" in frag
    assert frag.count("wk-step wk-done") >= 1 and frag.count("wk-step wk-current") >= 1
    # The held PR is in flight too, with its own stepper and Now line.
    assert "lm #4" in frag and "held: CI is failing" in frag


def test_working_log_endpoint_returns_recorded_details_not_a_none_reply(client, mc_state, monkeypatch):
    """The real route and button require output beyond the already-visible step."""
    task = routes.state["active_tasks"]["o/lm:5"]
    monkeypatch.setitem(task, "stream", "none")
    assert "data-wk-log=" not in client.get("/api/mission-control/working").text
    data = client.get("/api/task-details", params={"task_id": "o/lm:5"}).json()
    assert data["log"] == "" and data["step"] == task["step"]
    assert data["stream"] == "none"
    monkeypatch.setitem(task, "stream", "")
    assert "data-wk-log=" not in client.get("/api/mission-control/working").text
    assert client.get("/api/task-details", params={"task_id": "o/lm:5"}).json()["log"] == ""
    monkeypatch.setitem(task, "stream", "Read src/a.py\nApplied the patch")
    assert 'data-wk-log="o/lm:5"' in client.get("/api/mission-control/working").text
    assert client.get("/api/task-details", params={"task_id": "o/lm:5"}).json()["log"] == task["stream"]


@pytest.mark.parametrize("path", ["/api/task-details?task_id=o/lm:5", "/api/mission-control/working"])
def test_working_details_remain_session_protected(client, mc_state, monkeypatch, path):
    """Neither details nor the fragment becomes accessible without the existing session."""
    monkeypatch.setattr(auth, "verify_session", lambda token: None)
    response = client.get(path)
    assert response.status_code == 401
    assert "generating the fix" not in response.text


def test_a_stopped_app_shows_no_next_poll(client, monkeypatch):
    import time
    stub = sys.modules.get("fix_engine")
    if stub is not None and not getattr(stub, "__file__", None):
        monkeypatch.delitem(sys.modules, "fix_engine")
    monkeypatch.setitem(routes.state, "next_poll_at", time.time() + 600)
    monkeypatch.setitem(routes.state, "paused", False)
    assert "Next poll" in client.get("/settings").text
    monkeypatch.setitem(routes.state, "paused", True)
    assert "Next poll" not in client.get("/settings").text
