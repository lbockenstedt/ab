"""Durable proposals and request identities survive capacity waits without replay."""
import copy
import contextlib
import json
from types import SimpleNamespace

import git
import pytest

import main  # noqa: F401 - initialize the application's existing import cycle
from config_store import ProcessedStoreError
from feature_checkpoint import FeatureCheckpoint
import local_requests
from repo_tools import run_mutating_agent
from test_feature_build import _load_ns, _FakeGhIssue, _FakeGhRepo


@pytest.fixture
def journal(monkeypatch, tmp_path):
    """Use a private journal, never the appliance configuration directory."""
    monkeypatch.setattr(local_requests, "PATH", str(tmp_path / "requests.json"))
    return local_requests


def test_lost_reply_is_status_only_and_terminal_is_retained(journal):
    """A lost reply is not submitted again; a known result outlives the hub TTL."""
    calls = []

    def request(command, payload, **kwargs):
        """Verify the durable claim exists before the first network call."""
        calls.append(payload)
        assert journal.pending("issue")
        if len(calls) == 1:
            raise TimeoutError("lost reply")
        return {"status": "SUCCESS", "request_state": "done", "text": "finished"}

    client = SimpleNamespace(request_sync=request)
    payload = {"task": "coding", "prompt": "synthetic"}
    with pytest.raises(TimeoutError):
        journal.complete(client, payload, "issue", 5)
    assert journal.reconcile("issue", client) == "done"
    client.request_sync = lambda *a, **k: pytest.fail("known terminal result re-queried")
    assert journal.reconcile("issue", client) == "done"
    assert journal.reconcile("issue", None) == "done"
    assert journal.complete(client, payload, "issue", 5)["text"] == "finished"
    saved = journal.pending("issue")
    assert len(saved) == 1 and next(iter(saved.values()))["result"]["text"] == "finished"
    journal.consume("issue", [next(iter(saved.values()))["request_id"]])
    assert not journal.pending("issue")
    assert calls[1]["operation"] == "status"


@pytest.mark.parametrize("reply,expected", [
    ({"request_state": "running"}, "running"),
    ({"request_state": "unknown"}, "unknown"),
    ({"status": "ERROR", "code": "invalid_request"}, "unknown"),
])
def test_reconcile_requires_explicit_hub_proof(journal, reply, expected):
    """Older hubs and missing receipts never imply permission to replay."""
    client = SimpleNamespace(request_sync=lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(TimeoutError):
        journal.complete(client, {"task": "coding", "prompt": "fixture"}, "issue", 5)
    client.request_sync = lambda *a, **k: reply
    assert journal.reconcile("issue", client) == expected


def test_status_transport_unavailable_is_distinct_from_running_or_unknown(journal):
    """A status outage queues without claiming a live job, discarding identity or replaying it."""
    client = SimpleNamespace(request_sync=lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(TimeoutError):
        journal.complete(client, {"task": "coding", "prompt": "original"}, "issue", 5)
    assert journal.reconcile("issue", None) == "unavailable"
    assert journal.reconcile("issue", client) == "unavailable"
    result = journal.complete(client, {"task": "coding", "prompt": "changed"}, "issue", 5)
    assert result["code"] == "request_status_unavailable"
    assert len(journal.pending("issue")) == 1


def test_changed_prompt_cannot_bypass_unresolved_scope(journal):
    """Recomputed review or PR context is not permission to overlap an unknown earlier turn."""
    calls = []

    def request(command, payload, **kwargs):
        """Only the first call may submit inference."""
        calls.append(payload)
        if len(calls) == 1:
            raise TimeoutError()
        assert payload["operation"] == "status"
        return {"request_state": "unknown"}

    client = SimpleNamespace(request_sync=request)
    with pytest.raises(TimeoutError):
        journal.complete(client, {"task": "coding", "prompt": "original"}, "issue", 5)
    assert journal.complete(client, {"task": "coding", "prompt": "changed"}, "issue", 5)[
        "code"] == "dispatch_outcome_unknown"
    assert len(calls) == 2 and len(journal.pending("issue")) == 1


def test_terminal_delivery_survives_restart_until_specific_consumption(journal):
    """Returning a response is not a durable host checkpoint or permission to replay."""
    calls = []

    def request(command, payload, **kwargs):
        """Return a terminal result while recording the actual dispatch identities."""
        calls.append(payload["request_id"])
        return {"status": "SUCCESS", "request_state": "done", "text": "fixture"}

    client = SimpleNamespace(request_sync=request)
    payload = {"task": "coding", "prompt": "same logical turn"}
    first = journal.ReceiptScope("issue")
    journal.complete(client, payload, first, 5)
    recovered = journal.ReceiptScope("issue")
    journal.consume(recovered)
    assert journal.pending(recovered)  # A fresh owner has not consumed the cached output.
    journal.complete(client, payload, recovered, 5)
    assert len(calls) == 1 and journal.evidence(recovered) == calls
    journal.consume("wrong owner", calls)
    assert journal.pending(recovered)
    journal.consume(recovered)
    journal.consume(recovered, calls)  # Duplicate acknowledgement is harmless.
    assert not journal.pending(recovered)
    journal.complete(client, payload, recovered, 5)
    assert len(calls) == 2 and calls[0] != calls[1]


def test_parallel_consumers_and_changed_prompts_preserve_other_receipts(journal):
    """A delivered reply cannot consume another worker's result or an unresolved request."""
    client = SimpleNamespace(request_sync=lambda *a, **k: {
        "status": "SUCCESS", "request_state": "done", "text": "fixture"})
    left, right = journal.ReceiptScope("issue"), journal.ReceiptScope("issue")
    journal.complete(client, {"task": "review", "prompt": "left"}, left, 5)
    journal.complete(client, {"task": "review", "prompt": "right"}, right, 5)
    assert len(journal.pending(left)) == 2  # A changed prompt must not prune a cached result.
    journal.consume(left)
    assert len(journal.pending(right)) == 1
    assert journal.evidence(right) == [next(iter(journal.pending(right).values()))["request_id"]]
    client.request_sync = lambda *a, **k: (_ for _ in ()).throw(TimeoutError())
    with pytest.raises(TimeoutError):
        journal.complete(client, {"task": "review", "prompt": "unresolved"}, right, 5)
    unresolved = [row["request_id"] for row in journal.pending(right).values() if "result" not in row]
    journal.consume(right, unresolved)
    journal.retire_completed(right)
    assert [row["request_id"] for row in journal.pending(right).values()] == unresolved


def test_terminal_cache_write_failure_prevents_delivery(journal, monkeypatch):
    """A failed completion write leaves a status-only receipt, not a replayable empty journal."""
    write = journal._atomic_write_json
    writes = 0

    def fail_completion(*args, **kwargs):
        """Admit the request but fail its terminal-result persistence."""
        nonlocal writes
        writes += 1
        if writes == 2:
            raise OSError("state volume full")
        return write(*args, **kwargs)

    monkeypatch.setattr(journal, "_atomic_write_json", fail_completion)
    scope = journal.ReceiptScope("issue")
    client = SimpleNamespace(request_sync=lambda *a, **k: {
        "status": "SUCCESS", "request_state": "done", "text": "fixture"})
    with pytest.raises(ProcessedStoreError):
        journal.complete(client, {"task": "coding"}, scope, 5)
    assert not journal.evidence(scope)
    assert "result" not in next(iter(journal.pending(scope).values()))


def test_legacy_terminal_results_and_capacity_retry(journal):
    """A completed old-hub reply is cacheable; admission refusals cannot stick in the cache."""
    calls = []
    client = SimpleNamespace(request_sync=lambda *a, **k: calls.append(True) or {
        "status": "SUCCESS", "text": "legacy"})
    payload = {"task": "coding"}
    journal.complete(client, payload, "legacy", 5)
    assert journal.complete(client, payload, "legacy", 5)["text"] == "legacy"
    assert len(calls) == 1
    client.request_sync = lambda *a, **k: {"status": "ERROR", "code": "no_capacity"}
    journal.complete(client, payload, "busy", 5)
    assert not journal.pending("busy")
    client.request_sync = lambda *a, **k: {"status": "SUCCESS", "text": "available"}
    assert journal.complete(client, payload, "busy", 5)["text"] == "available"


def test_journal_corruption_and_write_failure_prevent_dispatch(journal, monkeypatch):
    """A receipt write is mandatory, and malformed rows are not an empty queue."""
    client = SimpleNamespace(request_sync=lambda *a, **k: pytest.fail("unsafe dispatch"))

    def fail(*args, **kwargs):
        """Simulate a full state volume."""
        raise OSError("full")

    monkeypatch.setattr(local_requests, "_atomic_write_json", fail)
    with pytest.raises(ProcessedStoreError):
        journal.complete(client, {"task": "coding"}, "issue", 5)
    with open(journal.PATH, "w") as handle:
        json.dump({"invalid": []}, handle)
    with pytest.raises(ProcessedStoreError):
        journal.pending("issue")


def test_receipt_claim_writes_durably_and_uncertain_rename_blocks_dispatch(journal, monkeypatch):
    """The claim is a durable write; an uncertain rename propagates and sends nothing."""
    import config_store
    seen = []
    real = config_store._atomic_write_json

    def spy(*args, **kwargs):
        """Record the durable flag and delegate to the real writer."""
        seen.append(kwargs.get("durable"))
        return real(*args, **kwargs)

    monkeypatch.setattr(local_requests, "_atomic_write_json", spy)
    ok = SimpleNamespace(request_sync=lambda *a, **k: {
        "status": "SUCCESS", "request_state": "done", "text": "x"})
    journal.complete(ok, {"task": "coding"}, "first", 5)
    assert seen and all(seen)

    def fsync_parent_fails(fd):
        """Fail only fsync of a directory fd (the post-rename step)."""
        import os
        import stat
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("dir fsync failed")

    monkeypatch.setattr(local_requests, "_atomic_write_json", real)
    monkeypatch.setattr(config_store.os, "fsync", fsync_parent_fails)
    client = SimpleNamespace(request_sync=lambda *a, **k: pytest.fail("dispatched after uncertain claim"))
    with pytest.raises(config_store.AtomicDurabilityUncertain):
        journal.complete(client, {"task": "coding"}, "second", 5)


def test_retry_requires_operator_ack_and_refuses_known_running(journal, monkeypatch):
    """The UI/API retry cannot discard unresolved identities without an explicit confirmation."""
    import routes
    client = SimpleNamespace(request_sync=lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    for scope in ("o/r:1", "other"):
        with pytest.raises(TimeoutError):
            journal.complete(client, {"task": "coding", "prompt": "fixture"}, scope, 5)
    claims, releases, workers, held = [], [], [], set()

    def claim(ids):
        """Model the process-shared claim held from route admission through worker completion."""
        ids = list(ids)
        if any(issue in held for issue in ids):
            return False, ids
        claims.append(ids)
        held.update(ids)
        return True, []

    def release(ids):
        """Release only identities this test's route actually acquired."""
        ids = list(ids)
        releases.append(ids)
        held.difference_update(ids)

    monkeypatch.setattr(routes, "_claim_issues", claim)
    monkeypatch.setattr(routes, "_release_issues", release)
    records = {"o/r:1": {"status": "awaiting_human", "_processing_unfinished": True}}
    monkeypatch.setattr(routes, "update_processed", lambda fn: fn(records))
    # The publication guard reads through fix_engine; give it the same history, never the real machine's.
    import fix_engine
    monkeypatch.setattr(fix_engine, "update_processed", lambda fn: fn(records))
    monkeypatch.setattr(journal, "status", lambda scope: "unknown")
    started = []

    def fake_thread(**kw):
        """Capture the retry worker so the test can observe claim transfer."""
        worker = SimpleNamespace(target=kw["target"], start=lambda: (started.append(True), workers.append(worker)))
        return worker
    monkeypatch.setattr(routes.threading, "Thread", fake_thread)
    response = routes._retry_issue_when_idle("o/r:1")
    assert response.status_code == 409 and json.loads(response.body)["requires_local_ack"]
    assert journal.pending("o/r:1") and not started
    for outcome in ("running", "unavailable"):
        monkeypatch.setattr(journal, "status", lambda scope: outcome)
        assert routes._retry_issue_when_idle("o/r:1", True).status_code == 409
        assert journal.pending("o/r:1") and not started
    monkeypatch.setattr(journal, "status", lambda scope: "unknown")
    assert routes._retry_issue_when_idle("o/r:1", True)["status"] == "triggered"
    assert not journal.pending("o/r:1") and journal.pending("other")
    assert "_processing_unfinished" not in records["o/r:1"] and started == [True]
    assert claims == [["o/r:1"]] * 4 and releases == [["o/r:1"]] * 3
    assert routes._retry_issue_when_idle("o/r:1", True).status_code == 409
    assert held == {"o/r:1"}
    monkeypatch.setattr(routes, "process_single_issue",
                        lambda repo, number, claim_held=False: (True, "done") if claim_held else pytest.fail())
    workers[0].target()
    assert releases == [["o/r:1"]] * 4
    assert not held


def test_legacy_acknowledgement_does_not_create_journal(journal, monkeypatch):
    """Old holds have no receipt and must not require a new configuration-file write."""
    monkeypatch.setattr(journal, "_atomic_write_json",
                        lambda *a: pytest.fail("unnecessary empty journal write"))
    journal.acknowledge_stopped("untracked legacy hold")


@pytest.mark.parametrize("flagged", [False, True])
def test_feature_hold_preserves_pipeline_owner(flagged):
    """Manual Retry must resume a retained feature checkpoint, not start an issue fix."""
    ns = _load_ns()
    checkpoint = {"stage": "guard", "classify_result": {"skill": "fixture"}}
    ns["update_processed"](lambda rows: rows.update({
        "owner/repo:42": {"pipeline": "feature_build", "feature_checkpoint": checkpoint}}))
    if flagged:
        ns["_flag_incomplete"](_FakeGhRepo(), _FakeGhIssue(), "synthetic hold")
    else:
        ns["_mark_failed"]("owner/repo:42", "synthetic failure")
    record = ns["load_processed"]()["owner/repo:42"]
    assert record["pipeline"] == "feature_build" and record["feature_checkpoint"] == checkpoint


def test_real_patch_restore_and_changed_inputs(tmp_path):
    """New files and exact base survive disposal of the original private checkout."""
    repo = git.Repo.init(tmp_path / "first")
    (tmp_path / "first" / "module.py").write_text("value = 1\n")
    repo.index.add(["module.py"])
    repo.index.commit("base")
    records = {}
    update = lambda fn: fn(records)
    checkpoint = FeatureCheckpoint("issue", repo, "identity", {"skill": "fixture"}, lambda: records, update)
    (tmp_path / "first" / "module.py").write_text("value = 2\n")
    (tmp_path / "first" / "new.py").write_text("added = True\n")
    checkpoint.save("guard", summary={"pr_body": "fixture"})
    checkpoint.pause("capacity")
    restored = git.Repo.clone_from(str(repo.working_tree_dir), tmp_path / "second")
    saved = FeatureCheckpoint("issue", restored, "identity", {}, lambda: records, update)
    assert saved.data["stage"] == "guard"
    assert (tmp_path / "second" / "new.py").read_text() == "added = True\n"
    assert restored.git.diff("--cached", "HEAD") == repo.git.diff("--cached", "HEAD")
    with pytest.raises(ValueError, match="inputs changed"):
        FeatureCheckpoint("issue", restored, "changed", {}, lambda: records, update)


def test_checkpoint_orders_patch_and_receipt_acknowledgement(tmp_path, monkeypatch, journal):
    """Both sides of the save/ack crash window recover without replaying a consumed tool turn."""
    repo = git.Repo.init(tmp_path / "source")
    target = tmp_path / "source" / "module.py"
    target.write_text("value = 1\n")
    repo.index.add(["module.py"])
    repo.index.commit("base")
    records = {}
    scope = journal.ReceiptScope("issue")
    checkpoint = FeatureCheckpoint(scope, repo, "identity", {}, lambda: records, lambda fn: fn(records))
    client = SimpleNamespace(request_sync=lambda *a, **k: {
        "status": "SUCCESS", "request_state": "done", "text": "edit"})
    payload = {"task": "coding", "prompt": "step zero"}
    checkpoint.save_turn({"step": 0})
    journal.complete(client, payload, scope, 5)
    receipts = journal.evidence(scope)
    checkpoint.update = lambda fn: (_ for _ in ()).throw(ProcessedStoreError("full"))
    target.write_text("value = 2\n")
    with pytest.raises(ProcessedStoreError):
        checkpoint.save_turn({"step": 1})
    assert journal.pending(scope)
    assert records["issue"]["feature_checkpoint"]["agent_state"]["step"] == 0

    checkpoint.update = lambda fn: fn(records)
    consume = journal.consume
    monkeypatch.setattr(journal, "consume", lambda *a: (_ for _ in ()).throw(RuntimeError("crash after save")))
    with pytest.raises(RuntimeError, match="after save"):
        checkpoint.save_turn({"step": 1})
    assert records["issue"]["feature_checkpoint"]["consumed_requests"] == receipts
    assert records["issue"]["feature_checkpoint"]["agent_state"]["step"] == 1
    assert journal.pending(scope)
    monkeypatch.setattr(journal, "consume", consume)
    restored = git.Repo.clone_from(str(repo.working_tree_dir), tmp_path / "restored")
    fresh_scope = journal.ReceiptScope("issue")
    resumed = FeatureCheckpoint(fresh_scope, restored, "identity", {}, lambda: records, lambda fn: fn(records))
    resumed.save_turn(resumed.data["agent_state"])
    assert not journal.pending(scope)
    assert (tmp_path / "restored" / "module.py").read_text() == "value = 2\n"


def test_build_loop_resumes_completed_host_boundary(tmp_path):
    """The edit, conversation, counters and final-step budget survive rollback on capacity."""
    target = tmp_path / "module.py"
    target.write_text("value = 1\n")
    saved = []
    calls = []

    def infer(messages, tools):
        """First edit, then lose local capacity on the next inference turn."""
        calls.append(copy.deepcopy(messages))
        if len(calls) == 1:
            return {"tool_calls": [{"id": "edit", "function": {"name": "edit_file", "arguments": json.dumps(
                {"path": "module.py", "search": "value = 1", "replace": "value = 2"})}}]}
        raise TimeoutError("capacity")

    def checkpoint(state):
        """Retain the actual host tree with its conversation snapshot."""
        saved.append((copy.deepcopy(state), target.read_text()))

    with pytest.raises(TimeoutError):
        run_mutating_agent(infer, [{"role": "user", "content": "fixture"}], str(tmp_path),
                           max_iterations=2, checkpoint=checkpoint)
    assert target.read_text() == "value = 1\n"
    state, tree = saved[-1]
    assert state["step"] == 1 and state["edits"] == 1
    target.write_text(tree)
    resumed = []

    def finish(messages, tools):
        """Do not redo the completed edit or reset build instructions."""
        resumed.append(messages)
        assert messages == state["messages"]
        return {"text": '{"done":true}'}

    assert run_mutating_agent(finish, [], str(tmp_path), max_iterations=2, resume_state=state) == '{"done":true}'
    assert len(resumed) == 1
    state["step"] = 2
    final = []
    run_mutating_agent(lambda messages, tools: final.append((messages, tools)) or {"text": "{}"},
                       [], str(tmp_path), max_iterations=2, resume_state=state)
    assert len(final) == 1 and final[0][1] is None
    assert len(final[0][0]) == len(state["messages"]) + 1


@pytest.mark.parametrize("field,value", [("messages", []), ("step", -1), ("edits", -1),
                                        ("prose_nudges_left", "3")])
def test_invalid_build_resume_fails_before_inference(tmp_path, field, value):
    """Corrupt persisted counters cannot reset the tool budget."""
    state = {"messages": [{"role": "user", "content": "fixture"}], "step": 0, "edits": 0,
             "prose_nudges_left": 3, field: value}
    with pytest.raises(ValueError):
        run_mutating_agent(lambda *a: pytest.fail("unsafe inference"), [], str(tmp_path), resume_state=state)


@pytest.mark.parametrize("pause_at", ["build", "docs", "guard", "correct"])
def test_feature_pipeline_resumes_saved_proposal(tmp_path, monkeypatch, journal, pause_at):
    """Every local-capacity boundary resumes in a fresh clone without rebuilding completed work."""
    ns = _load_ns()
    root = tmp_path / "source"
    source = git.Repo.init(root, initial_branch="dev")
    (root / "module.py").write_text("value = 1\n")
    source.index.add(["module.py"])
    source.index.commit("base")
    gh_repo, issue = _FakeGhRepo(), _FakeGhIssue()
    gh_repo.clone_url = str(root)
    ns["skills_loader"]._instructions["fixture"] = "Implement the bounded fixture."
    ns["llm_client"].lm_complete = lambda *a, **k: None
    config = {"GITHUB_TOKEN": "fixture", "lm_llm_tasks": {"fix": "coding"}}
    classification = {"skill": "fixture", "reason": "bounded"}
    calls, published = [], []
    paused = False

    def build(prompt, config, checkout, *args, **kwargs):
        """Only inference is fake; checkout snapshots and restoration use real git."""
        nonlocal paused
        import pathlib
        path = pathlib.Path(checkout)
        resume = kwargs.get("resume_state")
        kind = "docs" if "docs" in prompt.lower() and (path / "module.py").read_text() == "value = 2\n" else "build"
        if kwargs.get("resume_state"):
            assert (path / "module.py").read_text() == "value = 2\n"
        calls.append((kind, resume))
        (path / "module.py").write_text("value = 2\n")
        if pause_at != "docs" or len(calls) > 1:
            (path / "docs").mkdir(exist_ok=True)
            (path / "docs" / "fixture.md").write_text("Fixture documentation.\n")
        if not paused and pause_at in ("build", "docs", "correct") and (
                pause_at == "build" or (pause_at == "docs" and len(calls) == 2)
                or (pause_at == "correct" and len(calls) == 2)):
            paused = True
            kwargs["checkpoint"]({"messages": [{"role": "user", "content": "fixture"}],
                                  "step": 1, "edits": 1, "prose_nudges_left": 3})
            raise ns["llm_client"].LmPoolDeferred("busy")
        kwargs["used_model_out"].update(provider="lm", model="fixture")
        return '{"pr_body":"Fixture","touchpoints_done":["module.py"]}'

    guard_calls = []

    def guard(*args):
        """Defer review capacity or request a genuine correction once."""
        nonlocal paused
        guard_calls.append(True)
        if pause_at == "guard" and not paused:
            paused = True
            return False, "awaiting_local", "busy", None
        if pause_at == "correct" and len(guard_calls) == 1:
            return False, "syntax", "synthetic correction", None
        return True, "passed", "", 0.95

    ns["_run_build_agent"] = build
    ns["_run_guardrails"] = guard
    ns["_authenticated_remote"] = lambda *a: contextlib.nullcontext()
    ns["push_or_raise"] = lambda remote, *a, **k: (
        setattr(gh_repo, "head_sha", remote.repo.head.commit.hexsha), published.append(True))
    assert ns["build_feature"](None, gh_repo, issue, classification, config)[0] is False
    rec = ns["load_processed"]()["owner/repo:42"]
    assert rec["status"] == "awaiting_local" and not published
    assert rec["feature_checkpoint"]["classify_result"] == classification
    result = ns["build_feature"](None, gh_repo, issue, classification, config)
    assert result[0] is True, result[1]
    assert len(published) == 1 and len(gh_repo.created_prs) == 1
    if pause_at == "guard":
        assert len(calls) == 1
    if pause_at in ("docs", "correct"):
        assert len(calls) == 3 and calls[-1][1]["step"] == 1


def test_feature_protocol_stall_selects_cloud_only_after_two_failures(tmp_path, journal):
    """Malformed completed inference, unlike a capacity wait, can justify a new coding model."""
    from local_repo_agent import LocalAgentResponseError
    ns = _load_ns()
    root = tmp_path / "source"
    source = git.Repo.init(root, initial_branch="dev")
    (root / "module.py").write_text("value = 1\n")
    source.index.add(["module.py"])
    source.index.commit("base")
    repo, issue = _FakeGhRepo(), _FakeGhIssue()
    repo.clone_url = str(root)
    ns["skills_loader"]._instructions["fixture"] = "Bounded fixture."
    ns["llm_client"].lm_complete = lambda *a, **k: None
    modes = []

    def build(prompt, config, checkout, *args, **kwargs):
        """Return unusable output twice, then let the alternate finish the fixture."""
        from pathlib import Path
        modes.append(kwargs["mode"])
        if kwargs["mode"] == "local_agent":
            raise LocalAgentResponseError("invalid JSON")
        (Path(checkout) / "module.py").write_text("value = 2\n")
        (Path(checkout) / "docs").mkdir()
        (Path(checkout) / "docs" / "fixture.md").write_text("Fixture.\n")
        return '{"pr_body":"Fixture"}'

    ns["_run_build_agent"] = build
    ns["_run_guardrails"] = lambda *a: (True, "passed", "", 0.95)
    ns["_authenticated_remote"] = lambda *a: contextlib.nullcontext()
    ns["push_or_raise"] = lambda remote, *a, **k: setattr(repo, "head_sha", remote.repo.head.commit.hexsha)
    for _ in range(2):
        assert ns["build_feature"](None, repo, issue, {"skill": "fixture"}, {"GITHUB_TOKEN": "fixture"})[0] is False
        assert ns["load_processed"]()["owner/repo:42"]["status"] == "awaiting_local"
    result = ns["build_feature"](None, repo, issue, {"skill": "fixture"}, {"GITHUB_TOKEN": "fixture"})
    assert result[0] is True, result[1]
    assert modes == ["local_agent", "local_agent", "mutating_agent"]
