"""Durable feature proposals: JSON history plus a patch, never a live shared checkout."""
import hashlib
import json
import re
import subprocess
from datetime import datetime


class FeatureCheckpoint:
    """Keep local edits, bounded agent history and guard position across capacity waits."""

    def __init__(self, issue_id, repo, identity, classify_result, load, update):
        """Bind storage transactions and refuse stale input rather than replaying a proposal."""
        self.issue_id, self.repo, self.update = issue_id, repo, update
        fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        saved = load().get(issue_id, {}).get("feature_checkpoint")
        if saved and saved.get("identity") != fingerprint:
            raise ValueError("Saved feature inputs changed; review or discard the checkpoint before rebuilding")
        self.data = saved or {
            "identity": fingerprint, "base": repo.head.commit.hexsha, "stage": "build",
            "classify_result": classify_result, "round": 0, "guard_history": [],
            "summary": {}, "used_model": {}, "agent_state": None,
        }
        # A patch is applied only to its exact recorded base in this fresh private clone.
        if saved:
            base = saved.get("base", "")
            if not isinstance(base, str) or not re.fullmatch(r"[a-f0-9]{40,64}", base):
                raise ValueError("Invalid feature checkpoint base")
            branch = repo.active_branch.name
            repo.git.checkout(base)
            repo.git.checkout("-B", branch)
            patch = saved.get("patch", "")
            if patch:
                subprocess.run(["git", "-C", repo.working_tree_dir, "apply", "--index", "--binary", "-"],
                               input=patch, text=True, capture_output=True, check=True)

    def save(self, stage=None, *, consume_receipts=True, **fields):
        """Persist the current proposed tree before any inference or verification wait."""
        import local_requests
        self.repo.git.add(A=True)
        patch = self.repo.git.diff("--cached", "--binary", "--full-index", "HEAD")
        if patch and not patch.endswith("\n"):
            # GitPython strips stdout's last newline, but git apply requires it.
            patch += "\n"
        data = {**self.data, **fields, "patch": patch}
        if consume_receipts:
            data["consumed_requests"] = sorted(set(data.get("consumed_requests", []))
                                               | set(local_requests.evidence(self.issue_id)))
        if stage:
            data["stage"] = stage
        # Bound disk growth, but never silently truncate a patch or structured history.
        encoded = json.dumps(data)
        if len(encoded.encode()) > 8 * 1024 * 1024:
            raise ValueError("Feature checkpoint exceeds 8 MiB; split the feature")
        self.data = json.loads(encoded)
        self._record("feature_building", "")
        if consume_receipts:
            local_requests.consume(self.issue_id, self.data["consumed_requests"])

    def save_turn(self, state):
        """Checkpoint the completed host tools before the next local inference turn."""
        self.save(agent_state=state)

    def pause(self, reason, *, uncertain=False):
        """Keep the saved proposal even if the agent rolled its live edits back."""
        self._record("awaiting_human" if uncertain else "awaiting_local", reason)

    def _record(self, status, reason):
        """Merge into fresh history; persistence errors stop dispatch, never look successful."""
        # Imported here: fix_engine imports the feature stack, so a module-level import would cycle.
        from fix_engine import guard_publication_evidence

        def edit(current):
            """Refuse before any write if publication evidence exists; else retain identity and retry bookkeeping."""
            # Raising here aborts the transaction, so a marker written by another run is never overwritten.
            guard_publication_evidence(current, [self.issue_id])
            current[self.issue_id] = {
                **current.get(self.issue_id, {}), "pipeline": "feature_build",
                "status": status, "reason": reason, "feature_checkpoint": self.data,
                "timestamp": datetime.now().isoformat(),
            }
        self.update(edit)
