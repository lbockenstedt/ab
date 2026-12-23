"""Real disk history/publication helpers for isolated AST and imported-module tests."""
import ast
import contextlib
import copy
import json
import logging
import os
import sys
from pathlib import Path
import tempfile
import threading
import state_lock
from collections.abc import MutableMapping
from datetime import datetime


class DiskHistory(MutableMapping):
    """Dictionary-shaped test fixture backed by the actual JSON transaction."""

    def __init__(self, ns):
        self.ns = ns

    def __getitem__(self, key):
        return self.ns["load_processed"]()[key]

    def __setitem__(self, key, value):
        self.ns["update_processed"](lambda current: current.__setitem__(key, value))

    def __delitem__(self, key):
        self.ns["update_processed"](lambda current: current.__delitem__(key))

    def __iter__(self):
        return iter(self.ns["load_processed"]())

    def __len__(self):
        return len(self.ns["load_processed"]())

    def __deepcopy__(self, memo):
        return copy.deepcopy(self.ns["load_processed"](), memo)


def bind_history(ns=None, state_file=None):
    """Install actual storage and ordered publication functions into a test namespace.

    ``state_file`` lets the isolated store share the real modules' lock root; by default
    it gets a private canonical temp directory (macOS temp paths are symlinks)."""
    ns = ns if ns is not None else {}
    root = Path(__file__).resolve().parents[1]
    names = {
        "config_store.py": {
            "ProcessedStoreError", "AtomicDurabilityUncertain", "ProcessedUnreadableError",
            "ProcessedFallbackUncoordinated", "_state_root", "shared_store_transaction",
            "_release_shared", "_fallback_coordinated",
            "_atomic_write_json",
            "_read_processed_file", "_validate_processed", "_read_processed_authority",
            "load_processed", "_write_processed", "_update_processed", "save_processed",
        },
        "app_state.py": {"update_processed", "recompute_issue_counters", "_publish_issue_counters"},
    }
    tmp = tempfile.TemporaryDirectory(prefix="ab-history-test-")
    ns.update(os=os, json=json, contextlib=contextlib, state_lock=state_lock, copy=copy, threading=threading, datetime=datetime,
              STATE_FILE=state_file or str(Path(os.path.realpath(tmp.name)) / "processed_issues.json"),
              _processed_lock=threading.RLock(), _history_tmp=tmp,
              _RESOLVED_STATUSES=("fixed", "verified", "awaiting_prod_verification", "resolved"))
    ns.setdefault("state", {})
    ns.setdefault("logger", logging.getLogger("history-test"))
    for filename, wanted in names.items():
        src = (root / filename).read_text()
        nodes = [node for node in ast.parse(src).body
                 if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in wanted]
        exec(compile(ast.Module(body=nodes, type_ignores=[]), filename, "exec"), ns)
    # Ensure cwd fallback can never see a developer's real history during these tests.
    Path(ns["STATE_FILE"]).write_text("{}")
    ns["_store"] = DiskHistory(ns)
    return ns


def patch_history(monkeypatch, module, initial):
    """Bind production callers to a real isolated store and its actual view publisher."""
    # Share the imported store's lock root so the isolated store and the real receipt
    # journal use one directory, as in production.
    store = sys.modules.get("config_store")
    ns = bind_history(state_file=getattr(store, "STATE_FILE", None))
    ns["save_processed"](initial)
    for name in ("load_processed", "update_processed"):
        monkeypatch.setattr(module, name, ns[name], raising=False)
    if hasattr(module, "ProcessedStoreError"):
        monkeypatch.setattr(module, "ProcessedStoreError", ns["ProcessedStoreError"])
    return ns


def bind_issue_actions(ns):
    """Load real claim/admission helpers and publication guards without importing the application or workers."""
    root = Path(__file__).resolve().parents[1]
    ns.update(_inflight_lock=threading.Lock(), _inflight_issues=set(),
              _shared_claim_managers={}, _shared_claim_handles={})
    names = {
        # The publication guard, its exception and the evidence key are the production
        # objects, so the isolated routes keep refusing a recorded publication.
        "fix_engine.py": {"_issue_claim_key", "_claim_issues", "_claim_issue",
                          "_release_issues", "_release_issue", "_shared_claim_manager", "PUBLICATION_EVIDENCE",
                          "PublicationBlocked", "guard_publication_evidence"},
        "routes.py": {"_IssueActionBusy", "_issue_busy_response", "_run_issue_action",
                      "_clear_issue_history", "_delete_issue_and_close", "_history_failure",
                      "_publication_blocked_response", "_HistoryChanged", "_history_changed_response"},
    }
    for filename, wanted in names.items():
        nodes = []
        for node in ast.parse((root / filename).read_text()).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in wanted:
                nodes.append(node)
            elif isinstance(node, ast.Assign) and any(getattr(t, "id", "") in wanted for t in node.targets):
                nodes.append(node)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), filename, "exec"), ns)
    # Claims use a private temp root, not the real state root.
    import issue_claims
    import tempfile
    manager = issue_claims.ClaimManager(os.path.realpath(tempfile.mkdtemp()))
    ns["_shared_claim_manager"] = lambda: manager
    return ns
