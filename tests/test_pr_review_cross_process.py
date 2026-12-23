"""A stale process must not erase PR checkpoints or retire their receipts."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time


_REPO = Path(__file__).resolve().parents[1]
_IDS = ["1234567890-" + "a" * 32, "1234567891-" + "b" * 32]
_CHILD = r"""
import asyncio, os, sys, time
root, repo, number, first_id, second_id = sys.argv[1:]
sys.path.insert(0, repo)
os.environ["AB_DISABLE_WORKERS"] = "1"
os.environ["LOG_FILE_PATH"] = os.path.join(root, "log-" + number)
import main, app_state, config_store, feature_build, feature_drive, fix_engine, fix_update_guard
import llm_proxy, local_requests, pr_actions, pr_panel_receipts, pr_state_owner, routes, workers
from fastapi import HTTPException
config_store.STATE_FILE = os.path.join(root, "processed_issues.json")
config_store.PR_REVIEWS_FILE = os.path.join(root, "pr_reviews.json")
config_store.PR_MERGE_LEDGER_FILE = os.path.join(root, "pr_merge_ledger.json")
local_requests.PATH = os.path.join(root, "local_requests.json")
# Both children load before either one acquires ownership.
app_state.state["pr_reviews"] = config_store.load_pr_reviews(strict=True)
open(os.path.join(root, "ready-" + number), "w").close()
deadline = time.monotonic() + 40
def wait(name):
    while not os.path.exists(os.path.join(root, name)):
        if time.monotonic() >= deadline:
            raise TimeoutError("parent did not release " + name)
        time.sleep(.02)
wait("go-" + number)
won = pr_state_owner.claim_primary(os.path.join(root, "ab.workers.lock"))
if number == "1":
    assert won
    app_state.reload_pr_state_under_ownership()
    scope = local_requests.ReceiptScope("pr-review:o/r#1:panel1")
    scope.delivered.add(first_id)
    ids = pr_panel_receipts._save_checkpoint("o/r", 1, 1, "id",
                                             {"verdict": "Approve"}, scope)
    local_requests.consume(scope, ids)
    open(os.path.join(root, "saved"), "w").close()
    wait("release")
else:
    assert not won
    def forbidden(*args, **kwargs):
        raise AssertionError("non-owner performed inference or a remote action")
    for action in (
        lambda: pr_panel_receipts.run_panel("o/r", 2, 1, "id", forbidden),
        lambda: pr_panel_receipts.acknowledge_panel_hold("o/r", 2, second_id),
        lambda: pr_actions.merge_pr(object(), "o/r", 2),
    ):
        try:
            action()
        except app_state.ReviewPersistenceError:
            pass
        else:
            raise AssertionError("non-owner PR action was not refused")
    try:
        config_store.save_pr_reviews(app_state.state["pr_reviews"])
    except pr_state_owner.ReviewStateUnavailable:
        pass
    else:
        raise AssertionError("non-owner wrote a stale snapshot")
    for action in (
        lambda: fix_engine.process_single_issue("o/r", 1),
        lambda: feature_build.build_feature(None, None, None, None, {}),
        lambda: feature_drive.scan_feature_requests(None, {}),
        lambda: workers.run_scan_cycle(),
        lambda: fix_update_guard.begin_update(),
    ):
        try:
            action()
        except pr_state_owner.ReviewStateUnavailable:
            pass
        else:
            raise AssertionError("non-owner worker was not refused")
    for action in (routes.trigger_fix, routes.retry_issue, routes.reopen_issue,
                   routes.retry_all_failed, routes.chat_confirm_fix):
        try:
            asyncio.run(action(None))
        except HTTPException as exc:
            assert exc.status_code == 503
        else:
            raise AssertionError("non-owner route did not fail before consuming input")
    for action in (routes.scan_now, routes.update_now):
        try:
            asyncio.run(action())
        except HTTPException as exc:
            assert exc.status_code == 503
        else:
            raise AssertionError("non-owner route did not fail before starting work")
    response = llm_proxy._proxy_fix_proposal(
        {"repo": "o/r", "number": 1}, "", {"llm_proxy_autofix_enabled": True}, None)
    assert "couldn't launch" in response and "Triggered the automated fix" not in response
"""


def test_stale_nonowner_cannot_erase_or_retire_checkpoint_evidence(tmp_path):
    """Only the state owner may write, dispatch, merge or consume PR receipts."""
    root = Path(os.path.realpath(tmp_path))
    scopes = [f"pr-review:o/r#{n}:panel1" for n in (1, 2)]
    (root / "local_requests.json").write_text(json.dumps({
        hashlib.sha256(scope.encode()).hexdigest():
            {"scope": scope, "task": "review", "request_id": request_id,
             "result": {"status": "SUCCESS"}}
        for scope, request_id in zip(scopes, _IDS)
    }))
    (root / "pr_reviews.json").write_text(json.dumps({
        "o/r#2": {"head": "X", "approved": True,
                  "panel_receipts": {"1": {"identity": "id", "result": {"verdict": "Approve"},
                                            "request_ids": [_IDS[1]]}},
                  "local_hold": {"id": _IDS[1], "scope": scopes[1], "panel": 1}}
    }))
    children = [
        subprocess.Popen([sys.executable, "-c", _CHILD, str(root), str(_REPO), n, *_IDS],
                         cwd=root, env={**os.environ, "AB_DISABLE_WORKERS": "1"},
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for n in ("1", "2")
    ]

    def wait_for(name):
        deadline = time.monotonic() + 40
        while not (root / name).exists():
            assert all(child.poll() is None for child in children), "checkpoint worker exited"
            assert time.monotonic() < deadline, f"timed out waiting for {name}"
            time.sleep(.05)

    try:
        wait_for("ready-1")
        wait_for("ready-2")
        (root / "go-1").touch()
        wait_for("saved")
        (root / "go-2").touch()
        _, stderr = children[1].communicate(timeout=30)
        assert children[1].returncode == 0, stderr.decode()[-3000:]
        reviews = json.loads((root / "pr_reviews.json").read_text())
        receipts = json.loads((root / "local_requests.json").read_text())
        assert reviews["o/r#1"]["panel_receipts"]["1"]["request_ids"] == [_IDS[0]]
        assert reviews["o/r#2"]["local_hold"]["id"] == _IDS[1]
        assert [row["request_id"] for row in receipts.values()] == [_IDS[1]]
    finally:
        (root / "release").touch()
        for child in children:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=10)
