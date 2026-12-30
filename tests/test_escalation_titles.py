#!/usr/bin/env python3
"""Escalated hub-log issues must be titled after the actual problem, not the
analysis boilerplate "1. **Is there a problem?** Yes." that every analysis
opens with (which folded unrelated problems into lm#1228).

log_scan.py can't be imported directly (circular import via main.py), so the
helper is extracted via ast, as in test_log_scan_requirements.py.
"""
import ast
import re
from pathlib import Path


def _summary_fn():
    tree = ast.parse(Path("log_scan.py").read_text())
    keep = [n for n in tree.body
            if (isinstance(n, ast.FunctionDef) and n.name == "_escalation_summary_line")
            or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "_ESCALATION_HEADER"
                                                  for t in n.targets))]
    ns = {"re": re}
    exec(compile(ast.Module(body=keep, type_ignores=[]), "log_scan.py", "exec"), ns)
    return ns["_escalation_summary_line"]


ANALYSIS = """1. **Is there a problem?** Yes.

2. **What is going wrong:**
Two distinct issues require attention:

* **CPPM agent timeouts:** Multiple `LIST_ENDPOINTS` requests timed out after 20 seconds.
"""


def test_skips_boilerplate_headers():
    assert _summary_fn()(ANALYSIS) == "Two distinct issues require attention:"


def test_strips_markdown_from_problem_line():
    out = _summary_fn()("1. **Is there a problem?** Yes.\n\n**Certificate push to `ab` fails**")
    assert out == "Certificate push to ab fails"


def test_empty_analysis():
    assert _summary_fn()("") == ""


def test_rule_lines_are_skipped():
    assert _summary_fn()("---\n****\nKea control socket refuses connections") == \
        "Kea control socket refuses connections"


def _recent_fn():
    import logging
    from datetime import datetime
    tree = ast.parse(Path("log_scan.py").read_text())
    keep = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "recent_deploy_changes"]
    ns = {"datetime": datetime, "logger": logging.getLogger("t")}
    exec(compile(ast.Module(body=keep, type_ignores=[]), "log_scan.py", "exec"), ns)
    return ns["recent_deploy_changes"]


def test_post_deploy_watch_lists_recent_commits_on_the_deployed_branch():
    from types import SimpleNamespace as N
    seen = {}

    class Repo:
        default_branch = "main"

        def get_commits(self, sha, since):
            seen.update(sha=sha, since=since)
            return [N(sha="abcdef1234", commit=N(message="nw: dedupe rows\n\nbody"))]

    out = _recent_fn()(Repo(), {"post_deploy_window_h": 2})
    assert out == ["- `abcdef12` nw: dedupe rows"] and seen["sha"] == "main"
    assert _recent_fn()(Repo(), {"post_deploy_window_h": 0}) == []


_CONSTS = ("_OPERATIONAL_FAULT", "OPS_ALERT_LABEL", "_PERFORMANCE_FINDING", "_SLOW_RESPONSE", "_ESCALATION_HEADER",
           "_OPS_SECTION", "_OPS_MARK", "_SLOWNESS", "_BY_DESIGN_SLOW", "_NO_CHANGE_MARK", "_OPS_DISMISSED_MARK", "_OPS_HANDED_MARK")


def _fns(*names):
    names = names + ("is_performance_finding",)
    tree = ast.parse(Path("log_scan.py").read_text())
    keep = [n for n in tree.body
            if (isinstance(n, ast.FunctionDef) and n.name in names)
            or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") in _CONSTS for t in n.targets))]
    ns = {"re": re}
    exec(compile(ast.Module(body=keep, type_ignores=[]), "log_scan.py", "exec"), ns)
    return ns


SLICE_A = """2026-11-10 23:11:39 - Hub - ERROR - Request Timeout: [SPOKE_GET_QUEUE_STATS] req=38da01db from ab after 8.0s
2026-11-10 23:12:27 - Hub - ERROR - Request Timeout: [NETBOX_GET_DEVICES] req=41059bf6 from mipbe-lmagent-netbox (48f15d31) after 8.0s
2026-11-10 23:12:28 - Hub - INFO - cycle done
2026-11-10 23:12:29 - Hub - ERROR - Request Timeout: [NETBOX_GET_DEVICES] req=b6db167b from mipbe-lmagent-netbox (48f15d31) after 8.0s"""

SLICE_B = """2026-11-11 05:11:39 - Hub - ERROR - Request Timeout: [NETBOX_GET_DEVICES] req=0c11aa92 from mipbe-lmagent-netbox (48f15d31) after 30.0s
2026-11-11 05:11:41 - Hub - ERROR - Request Timeout: [NETBOX_GET_DEVICES] req=77de0f13 from mipbe-lmagent-netbox (48f15d31) after 30.0s"""


def test_same_fault_in_two_slices_gets_the_same_signature():
    """The sentinel's prose differs on every run (lm#1800, #1802, #1809, ...);
    the masked log line does not, so dedup can fold the repeats."""
    sig = _fns("_mask_ids", "_slice_signature")["_slice_signature"]
    assert sig(SLICE_A) == sig(SLICE_B) == \
        "Request Timeout: [NETBOX_GET_DEVICES] req=# from mipbe-lmagent-netbox (#) after #s"


def test_slice_without_errors_has_no_signature():
    sig = _fns("_mask_ids", "_slice_signature")["_slice_signature"]
    assert sig("2026-11-10 - Hub - INFO - all good") == ""


def test_operational_faults_are_recognised():
    ops = _fns("is_operational_fault")["is_operational_fault"]
    for title in ("Request Timeout: [NETBOX_GET_DEVICES] req=# from x after #s",
                  "Curl request failed for https://#: curl: (#) Connection timed out after # ms",
                  "HTTP error # for GET https://#/api/endpoint: 403 Forbidden",
                  "All OAuth# attempts failed",
                  "Let's Encrypt certificate renewal failed",
                  "[spoke-alert] cs-spoke-simulation (#) out of contact #s (error threshold #s",
                  "Health check: slow command LLM_PREPARE on mipbe-ssplm-llm01-llm",
                  "Health check: slow command LLM_ACTIVATE on mipbe-ssplm-llm01-llm",
                  "Health check: slow command SPOKE_UPDATE on agent-dxp",
                  "Health check: slow page POST /setup/update",
                  "Health check: slow command NW_GET_ARP on agent-dxp",
                  "Health check: NW_GET_MAC_TABLE keeps timing out on agent-dxp"):
        assert ops(title), title


def test_code_faults_still_go_to_the_fixer():
    ops = _fns("is_operational_fault")["is_operational_fault"]
    for title in ("Health check: excessive Key Vault reads",
                  "Health check: NETBOX_GET_DEVICES is called very often on netbox",
                  "Health check: slow page GET /api/nw/topology",
                  "UNCAUGHT EXCEPTION: 'feed_counts' is undefined",
                  "KeyError: 'device_id' in nw_discovery_sync"):
        assert not ops(title), title


def test_operational_faults_found_beyond_the_masked_title():
    """The 90-char masked title hides "403" and cuts "timed out"; the raw first
    ERROR line and the fixed health-check text still name the fault."""
    op = _fns("is_operational_fault", "escalation_is_operational")["escalation_is_operational"]
    curl = ("Health check: repeated error: - OpnsenseEngine - ERROR - Curl request failed for "
            "https://#.#.#.#:#/a")
    assert op(curl, "", curl + "\n\ncurl: (28) Connection timed out after 10002 milliseconds",
              "health-check")
    cppm = "Health check: repeated error: - CPPMClient - ERROR - HTTP error # for GET https://#.#.#.#/api/endpoi"
    assert not _fns("is_operational_fault")["is_operational_fault"](cppm)
    assert op(cppm, "", "HTTP error 403 for GET https://172.16.1.94/api/endpoint ... Forbidden",
              "health-check")
    assert op("x", "2026-11-12 - CPPMClient - ERROR - HTTP error 403 for GET https://h/api", "", "escalate")
    assert op("renew failed for *.example.com: Saving debug log to /var/log/letsencrypt/letsencrypt.log",
              "", "", "escalate")
    assert op("nw [cx_switch/ssh] device_info # -> error: cli #: SSH connection failed", "", "", "escalate")
    # Sentinel prose mentions timeouts loosely: not a reason on its own.
    assert not op("KeyError: 'device_id'", "", "might be a timeout upstream", "escalate")


def test_slow_response_findings_are_ops_but_call_rate_and_slow_pages_go_to_the_fixer():
    """A slow or timing-out command is a slow remote agent (owner rule): ops-alert, not a bug.
    A command called too often, or a slow hub page, is still the hub's to fix."""
    op = _fns("is_operational_fault", "escalation_is_operational")["escalation_is_operational"]
    title = "Health check: slow command NW_GET_DEVICE_INFO on RSVBE-LM-AGENT"
    log = "2026-11-09 - NwSpoke - ERROR - nw command NW_GET_DEVICE_INFO: SSH connect: timed out"
    assert op(title, log, title + "\nThe spoke handler is slow", "health-check")
    assert op("Health check: NETBOX_GET_IPS keeps timing out on lm-agent-netbox", "",
              "keeps timing out", "health-check")
    # slow_findings_to_ops=False puts them back with the fixer.
    assert not op(title, log, "", "health-check", False)
    assert not op("Health check: NW_GET_DEVICE_INFO is called very often on x", "", "", "health-check")
    assert not op("Health check: slow page GET /api/search", "", "", "health-check")


def test_code_faults_stay_with_the_fixer_on_all_inputs():
    op = _fns("is_operational_fault", "escalation_is_operational")["escalation_is_operational"]
    for title in ("failed to list NetBox devices: 400 Bad Request from /api/dcim/devices/",
                  "Health check: slow page POST /api/dns/cluster/discover"):
        assert not op(title, "", title, "health-check"), title
    tb = "2026-11-12 - Hub - ERROR - TypeError: unsupported operand; KeyError: 'device_id'"
    assert not op("TypeError: unsupported operand", tb, "", "escalate")


class _Label:
    def __init__(self, name):
        self.name = name


class _Issue:
    _bf_was_duplicate = True

    def __init__(self, *labels, title="", body="", number=1):
        self.labels = [_Label(n) for n in labels]
        self.title, self.body, self.number = title, body, number

    def add_to_labels(self, name):
        if name not in [lbl.name for lbl in self.labels]:  # idempotent, like GitHub
            self.labels.append(_Label(name))

    def remove_from_labels(self, name):
        self.labels = [lbl for lbl in self.labels if lbl.name != name]

    def edit(self, body):
        self.body = body


def _filer(issue):
    """file_escalated_issue wired to fakes that return ``issue`` as the dedup match."""
    import logging
    import os
    names = ("file_escalated_issue", "_mark_ops_alert", "_unmark_ops_alert", "reclassify_ops_alerts",
             "is_operational_fault", "escalation_is_operational", "_escalation_summary_line",
             "_slice_signature", "_mask_ids")

    class Gh:
        def __init__(self, token):
            pass

        def get_repo(self, name):
            return object()

    ns = _fns(*names)
    ns.update({"_NO_CHANGE_MARK": "<!-- ab-no-code-change -->", "os": os, "logger": logging.getLogger("t"), "Github": Gh, "redact_identity": str,
               "load_config": dict, "get_monitored_repos": lambda c: [],
               "MODULE_TYPE_REPO": {"hub": "o/lm"}, "resolve_module_repo": lambda *a: None,
               "recent_deploy_changes": lambda *a: [],
               "create_automated_issue": lambda *a, **k: issue})
    ns["dismissed"] = []
    ns["dismiss_ops_alert"] = lambda i: ns["dismissed"].append(i) or True
    return ns


def test_operational_match_on_an_existing_issue_moves_it_to_ops_alert():
    """lm#1739/lm#1826 kept automated-fix after an operational repeat, so the
    fixer kept retrying them."""
    issue = _Issue("automated-fix", "log-detected")
    ok, _ = _filer(issue)["file_escalated_issue"](
        "hub", "2026-11-12 - CPPMClient - ERROR - HTTP error 403 for GET https://h/api",
        "**CPPM rejects us**", config={"GITHUB_TOKEN": "t"})
    assert ok
    assert [lbl.name for lbl in issue.labels] == ["log-detected", "ops-alert"]
    # AB's own relabel is marked, so a later performance repeat may undo it.
    assert _filer(issue)["_unmark_ops_alert"](issue) is True
    # The unmark leaves a marker, so a person re-adding ops-alert later is not auto-dismissed.
    assert "<!-- ab-ops-handed-off -->" in issue.body
    # AB's own move back to ops lifts that shield, so a real recurrence can still be dismissed,
    # but a person's reopen marker survives the move.
    issue.body += "\n<!-- ab-ops-dismissed -->"
    _filer(issue)["_mark_ops_alert"](issue)
    assert "<!-- ab-ops-handed-off -->" not in issue.body and "<!-- ab-ops-dismissed -->" in issue.body


def test_operational_findings_are_dismissed_unless_the_switch_is_off():
    """An environment fault (netbox#292) is closed and suppressed, not left open for the fixer lane."""
    log = "2026-11-12 - CPPMClient - ERROR - HTTP error 403 for GET https://h/api"
    for cfg, count in (({}, 1), ({"ops_alerts_auto_dismiss": False}, 0)):
        issue = _Issue("automated-fix", "log-detected")
        f = _filer(issue)
        ok, _ = f["file_escalated_issue"]("hub", log, "**CPPM rejects us**", config={"GITHUB_TOKEN": "t", **cfg})
        assert ok and len(f["dismissed"]) == count


def test_dismiss_ops_alert_closes_only_issues_ab_marked_as_ops():
    class Fake(_Issue):
        state = "open"
        comments = []

        def update(self):
            pass

        def edit(self, body=None, state=None, state_reason=None):
            if state:
                self.state = state
            if body is not None:
                self.body = body

        def create_comment(self, text):
            self.comments.append(text)

    ns = _fns("dismiss_ops_alert", "dismiss_no_code_change")
    ns.update({"OPS_ALERT_LABEL": "ops-alert", "DISMISSED_LABEL": "ab-dismissed",
               "_OPS_SECTION": "### Operational fault", "_OPS_MARK": "<!-- ab-ops-alert -->",
               "_NO_CHANGE_MARK": "<!-- ab-no-code-change -->", "_OPS_DISMISSED_MARK": "<!-- ab-ops-dismissed -->", "_OPS_HANDED_MARK": "<!-- ab-ops-handed-off -->", "_SLOW_RESPONSE": __import__("re").compile("slow command|keeps timing out"), "_BY_DESIGN_SLOW": __import__("re").compile("slow page POST /setup/update"), "logger": __import__("logging").getLogger("t")})
    mine = Fake("ops-alert", "log-detected", body="### Operational fault\nenv")
    assert ns["dismiss_ops_alert"](mine) is True
    assert mine.state == "closed" and "ab-dismissed" in [lbl.name for lbl in mine.labels]
    class Broken(Fake):
        def edit(self, body=None, state=None, state_reason=None):
            raise RuntimeError("github 502")

    unsafe = Broken("ops-alert", body="### Operational fault")
    assert ns["dismiss_ops_alert"](unsafe) is False and unsafe.state == "open"
    class NoClose(Fake):
        def add_to_labels(self, name):
            raise RuntimeError("github 502")

    retry = NoClose("ops-alert", body="### Operational fault")
    assert ns["dismiss_ops_alert"](retry) is False
    assert retry.body == "### Operational fault"  # marker withdrawn, so the next scan retries
    slow = Fake("ops-alert", title="Health check: slow command X", body="### Operational fault")
    assert ns["dismiss_ops_alert"](slow) is False and slow.state == "open"
    class NoRefresh(Fake):
        def update(self):
            raise RuntimeError("github 502")

    stale = NoRefresh("ops-alert", body="### Operational fault")
    assert ns["dismiss_ops_alert"](stale) is False and stale.state == "open" and stale.body == "### Operational fault"
    old = Fake("ops-alert", "ab-dismissed", body="### Operational fault")
    assert ns["dismiss_ops_alert"](old) is False and old.state == "open"
    class Landed(Fake):
        def add_to_labels(self, name):
            super().add_to_labels(name)
            raise RuntimeError("502 after the label landed")

    landed = Landed("ops-alert", body="### Operational fault")
    ns["dismiss_ops_alert"](landed)
    assert "<!-- ab-ops-dismissed -->" in landed.body  # dismissal landed: the reopen shield stays
    design = Fake("ops-alert", title="Health check: slow page POST /setup/update", body="### Operational fault")
    assert ns["dismiss_ops_alert"](design) is False and design.state == "open"
    for body in ("labelled by a person", "<!-- ab-ops-alert -->", "<!-- ab-no-code-change -->",
                 "### Operational fault\n<!-- ab-ops-dismissed -->", "### Operational fault\n<!-- ab-ops-handed-off -->",
                 "### Operational fault\n<!-- ab-no-code-change -->"):
        kept = Fake("ops-alert", body=body)
        assert ns["dismiss_ops_alert"](kept) is False and kept.state == "open", body


def test_performance_repeat_on_an_ops_alert_issue_moves_it_to_the_fixer():
    issue = _Issue("log-detected", "ops-alert", body="### Operational fault\nenvironment")
    by_hand = _Issue("log-detected", "ops-alert", body="labelled by a person")
    for target in (issue, by_hand):
        ok, _ = _filer(target)["file_escalated_issue"](
            "hub", "26 of 72 calls >= 5.0s", "Health check: NW_GET_ARP is called very often on agent-network\n",
            verdict="health-check", config={"GITHUB_TOKEN": "t"})
        assert ok
    assert [lbl.name for lbl in issue.labels] == ["log-detected", "automated-fix"]
    assert [lbl.name for lbl in by_hand.labels] == ["log-detected", "ops-alert"]


def test_slow_findings_switch_off_sends_a_slow_command_repeat_to_the_fixer():
    """slow_findings_to_ops=False: a repeat of a slow-command finding sitting in ops-alert goes back."""
    title = "Health check: slow command NW_GET_ARP on agent-network\n"
    for cfg, lane in (({}, "ops-alert"), ({"slow_findings_to_ops": False}, "automated-fix")):
        issue = _Issue("log-detected", "ops-alert", body="### Operational fault\nenvironment")
        ok, _ = _filer(issue)["file_escalated_issue"](
            "hub", "26 of 72 calls >= 5.0s", title, verdict="health-check",
            config={"GITHUB_TOKEN": "t", **cfg})
        assert ok
        assert [lbl.name for lbl in issue.labels] == ["log-detected", lane]


def test_performance_repeat_keeps_a_no_code_change_handoff_in_ops_alert():
    issue = _Issue("log-detected", "ops-alert", body="### Operational fault\n<!-- ab-no-code-change -->")
    ok, _ = _filer(issue)["file_escalated_issue"](
        "hub", "26 of 72 calls >= 5.0s", "Health check: NW_GET_ARP is called very often on agent-network\n",
        verdict="health-check", config={"GITHUB_TOKEN": "t"})
    assert ok
    assert [lbl.name for lbl in issue.labels] == ["log-detected", "ops-alert"]


def _handoff(monkeypatch, issue, ensured=None, created=True):
    ns = _fns("mark_no_code_change")
    ns.update({"_NO_CHANGE_MARK": "<!-- m -->", "OPS_ALERT_LABEL": "ops-alert",
               "logger": __import__("logging").getLogger("t")})
    import sys
    monkeypatch.setitem(sys.modules, "github_ops", type("G", (), {"_ensure_label": staticmethod(
        lambda repo, name: (ensured if ensured is not None else []).append(name) or created)}))
    return ns["mark_no_code_change"](issue)


def test_no_code_change_handoff_creates_the_label_and_marks_the_issue(monkeypatch):
    ensured = []
    issue = _Issue("automated-fix", "log-detected", body="b")
    issue.repository = object()
    assert _handoff(monkeypatch, issue, ensured) is True
    assert ensured == ["ops-alert"] and "<!-- m -->" in issue.body
    assert [lbl.name for lbl in issue.labels] == ["log-detected", "ops-alert"]


def test_no_code_change_handoff_is_false_when_the_label_cannot_be_added(monkeypatch):
    class I(_Issue):
        def add_to_labels(self, name):
            raise RuntimeError("github 422")

    issue = I("automated-fix", body="b")
    assert _handoff(monkeypatch, issue) is False
    assert [lbl.name for lbl in issue.labels] == ["automated-fix"]


def test_no_code_change_handoff_fails_when_the_label_cannot_be_created(monkeypatch):
    issue = _Issue("automated-fix", body="b")
    issue.repository = object()
    assert _handoff(monkeypatch, issue, created=False) is False
    assert [lbl.name for lbl in issue.labels] == ["automated-fix"]


def test_no_code_change_handoff_is_true_when_a_landed_write_raised(monkeypatch):
    class I(_Issue):
        def add_to_labels(self, name):
            super().add_to_labels(name)  # GitHub applied it, then the response failed
            raise RuntimeError("timeout")

    issue = I("automated-fix", body="b")
    assert _handoff(monkeypatch, issue) is True
    assert "ops-alert" in [lbl.name for lbl in issue.labels]


def test_no_code_change_handoff_is_true_while_ops_alert_is_on_even_if_the_fixer_label_stays(monkeypatch):
    class I(_Issue):
        def remove_from_labels(self, name):
            raise RuntimeError("github 502")

    issue = I("automated-fix", body="b")
    assert _handoff(monkeypatch, issue) is True  # the scanner skips ops-alert issues
    assert "ops-alert" in [lbl.name for lbl in issue.labels]


def test_no_code_change_handoff_keeps_an_operators_newer_body(monkeypatch):
    class I(_Issue):
        def update(self):
            if not getattr(self, "_seen", False):  # GitHub holds newer text than the cached object
                self._seen, self.body = True, "operator edit"

    issue = I("automated-fix", body="stale")
    assert _handoff(monkeypatch, issue) is True
    assert issue.body.startswith("operator edit") and "<!-- m -->" in issue.body


def test_no_code_change_handoff_is_false_when_the_marker_is_gone_at_the_reread(monkeypatch):
    class I(_Issue):
        def update(self):
            self.body = "b"  # another edit removed the marker

    assert _handoff(monkeypatch, I("automated-fix", body="b")) is False


def test_no_code_change_handoff_is_false_when_the_lane_cannot_be_reread(monkeypatch):
    class I(_Issue):
        def update(self):
            raise RuntimeError("github 502")

    assert _handoff(monkeypatch, I("automated-fix", body="b")) is False


def test_no_code_change_handoff_writes_nothing_else_when_the_marker_write_fails(monkeypatch):
    class I(_Issue):
        def edit(self, **kw):
            raise RuntimeError("github 502")

    issue = I("automated-fix", body="b")
    assert _handoff(monkeypatch, issue) is False
    assert [lbl.name for lbl in issue.labels] == ["automated-fix"]


def test_reclassify_moves_only_ab_filed_performance_findings():
    """Old ops-alert performance findings that never recur (lm#1929) still reach the fixer."""
    ab_body = "### Operational fault\nThis looks like an environment problem"
    slow = _Issue("ops-alert", title="Hub log alert (dhcp): Health check: X is called very often on y",
                  body=ab_body, number=1)
    cert = _Issue("ops-alert", title="Hub log alert (le): renew failed for *.example", body=ab_body, number=2)
    by_hand = _Issue("ops-alert", title="Health check: slow page GET /api/x", body="filed by a person", number=3)
    refused = _Issue("ops-alert", title="Health check: Y is called very often on z",
                     body=ab_body + "\nx - ERROR - HTTP error 401 Unauthorized", number=4)

    no_change = _Issue("ops-alert", title="Health check: Z is called very often on w",
                       body=ab_body + "\n<!-- ab-no-code-change -->", number=5)

    class Repo:
        full_name = "o/lm"

        def get_issues(self, labels, state):
            assert state == "open"
            return [slow, cert, by_hand, refused, no_change] if labels == ["ops-alert"] else []

    assert _filer(None)["reclassify_ops_alerts"](Repo()) == [1]
    assert [lbl.name for lbl in slow.labels] == ["automated-fix"]
    for kept in (cert, by_hand, refused, no_change):
        assert [lbl.name for lbl in kept.labels] == ["ops-alert"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            if fn.__code__.co_argcount:  # a test that takes pytest's monkeypatch
                import pytest
                with pytest.MonkeyPatch.context() as mp:
                    fn(mp)
            else:
                fn()
    print("ok")


def test_reclassify_moves_by_design_findings_from_the_fixer_to_ops():
    ns = _fns("reclassify_ops_alerts", "_mark_ops_alert", "escalation_is_operational", "is_operational_fault")
    ns.update(logger=type("L", (), {"info": staticmethod(lambda *a, **k: None),
                                    "warning": staticmethod(lambda *a, **k: None)})())

    class Lbl:
        """A GitHub label stand-in."""
        def __init__(self, name):
            self.name = name

    class Issue:
        """A GitHub issue stand-in that records label changes."""
        def __init__(self, title):
            self.title, self.body, self.labels, self.added = title, "", [Lbl("automated-fix")], []
        def add_to_labels(self, n):
            self.added.append(n)
        def remove_from_labels(self, n):
            self.labels = [x for x in self.labels if x.name != n]
        def edit(self, **kw):
            self.body = kw.get("body", self.body)

    class Repo:
        """A repo returning fixed issue lists per label."""
        full_name = "o/r"
        def __init__(self, issues):
            self.issues = issues
        def get_issues(self, labels, state):
            return self.issues if "log-detected" in labels else []

    slow = Issue("Hub log alert (hub): Health check: slow command LLM_PREPARE on x")
    real = Issue("Hub log alert (nw): Health check: NW_GET_DEVICE_INFO is called very often on y")
    timeout = Issue("Hub log alert (hub): Request Timeout: [NETBOX_GET_DEVICES] after #s")
    sent_back = Issue("Hub log alert (hub): Health check: slow command LLM_ACTIVATE on x")
    sent_back.body = ns["_OPS_MARK"]
    oc = Issue("[spoke-alert] cs-spoke-simulation (#) out of contact #s")
    slow_cmd = Issue("Hub log alert (nw): Health check: slow command NW_GET_DEVICE_INFO on y")
    ns["reclassify_ops_alerts"](Repo([slow, slow_cmd, real, timeout, sent_back, oc]))
    assert sent_back.added == [] and "ops-alert" in oc.added
    assert timeout.added == [] and [l.name for l in timeout.labels] == ["automated-fix"]
    page = "Hub log alert (hub): Health check: slow page GET /api/other/update"
    assert not ns["is_operational_fault"](page) and ns["is_performance_finding"](page)
    assert ns["is_operational_fault"]("Health check: slow page POST /setup/update")
    assert "ops-alert" in slow.added and not any(l.name == "automated-fix" for l in slow.labels)
    assert "ops-alert" in slow_cmd.added  # a slow remote agent, not a hub bug
    assert real.added == [] and [l.name for l in real.labels] == ["automated-fix"]


class _FakeIssue:
    """A GitHub issue whose writes can fail before or after they land (add_fail/close_fail/rm_fail)."""
    number = 1
    repository = None

    def __init__(self, add_fail=None, close_fail=False, rm_fail=False):
        self.state, self.names = "open", []
        self.add_fail, self.close_fail, self.rm_fail = add_fail, close_fail, rm_fail
        self.reason = None

    @property
    def labels(self):
        return [type("L", (), {"name": n})() for n in self.names]

    def add_to_labels(self, n):
        if self.add_fail != "before":
            self.names.append(n)
        if self.add_fail:
            raise RuntimeError("500")

    def remove_from_labels(self, n):
        if self.rm_fail:
            raise RuntimeError("500")
        self.names.remove(n)

    def edit(self, state, state_reason):
        if self.close_fail:
            raise RuntimeError("422")
        self.state, self.reason = state, state_reason

    def update(self):
        pass


def _dismiss(issue):
    ns = _fns("dismiss_no_code_change")
    ns.update({"DISMISSED_LABEL": "ab-dismissed", "logger": __import__("logging").getLogger("t")})
    return ns["dismiss_no_code_change"](issue)


def test_dismiss_no_code_change_labels_and_closes():
    issue = _FakeIssue()
    assert _dismiss(issue) is True
    assert issue.names == ["ab-dismissed"] and (issue.state, issue.reason) == ("closed", "not_planned")


def test_dismiss_outcome_is_read_back_from_github_state():
    # the label lands but the call raises, and the close lands: still dismissed
    issue = _FakeIssue(add_fail="after")
    assert _dismiss(issue) is True and issue.state == "closed"
    # the label write never lands: not dismissed and the issue is NOT closed unlabelled
    issue = _FakeIssue(add_fail="before")
    assert _dismiss(issue) is False and issue.names == [] and issue.state == "open"
    # the close fails: the label is rolled back, so no dismissed-but-open issue remains
    issue = _FakeIssue(close_fail=True)
    assert _dismiss(issue) is False and issue.names == [] and issue.state == "open"
    # the close and the rollback both fail: reported as not dismissed, never as success
    issue = _FakeIssue(close_fail=True, rm_fail=True)
    assert _dismiss(issue) is False
    # the close raises but landed: still dismissed
    issue = _FakeIssue()
    issue.edit = lambda state, state_reason: (setattr(issue, "state", "closed"), (_ for _ in ()).throw(RuntimeError("t")))
    assert _dismiss(issue) is True


def test_dismiss_rolls_back_when_the_read_back_fails():
    issue = _FakeIssue()
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("read failed")
    issue.update = flaky
    assert _dismiss(issue) is False and issue.names == [] and issue.state == "open"


def test_dismiss_keeps_the_label_when_the_close_may_have_landed():
    issue = _FakeIssue()
    real_edit, calls = issue.edit, {"n": 0}

    def edit(state, state_reason):
        real_edit(state, state_reason)

    def update():
        calls["n"] += 1
        if calls["n"] == 2:  # the read after the close fails
            raise RuntimeError("read failed")
    issue.edit, issue.update = edit, update
    assert _dismiss(issue) is False
    assert issue.names == ["ab-dismissed"] and issue.state == "closed"


def test_dismiss_leaves_an_issue_a_person_already_closed():
    issue = _FakeIssue()
    issue.state = "closed"
    assert _dismiss(issue) is False and issue.names == []
