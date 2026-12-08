"""Cloud coding requires measured local stagnation, not an attempt number."""
import hashlib
import json
import re


class FixProgress:
    """Track reached gates and shrinking test failures without retaining source or prompts."""

    def __init__(self, identity, saved=None):
        """Invalidate stale evidence when the request or base tree changes."""
        key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        self.data = dict(saved) if saved and saved.get("identity") == key else {
            "identity": key, "best": None, "stagnant": 0, "events": [],
        }

    def record(self, failure, provider="lm"):
        """Count completed model failures only; capacity, dispatch and infrastructure are not progress."""
        kind = failure.get("kind")
        ranks = {
            "no_json": 0, "invalid_json": 0, "truncated_json": 0, "empty_response": 0,
            "no_edits": 1, "edit_anchor_miss": 1, "unsafe_rewrite": 1, "fleet_owned_file": 1,
            "syntax": 1, "fleet_rules": 1, "review_rejected": 2,
            "tests_failed": 3, "qa_failed": 3, "low_confidence": 4,
        }
        if kind not in ranks:
            return False
        receipts = sorted(failure.get("receipt_ids") or [])
        if receipts and any(event.get("receipt_ids") == receipts for event in self.data["events"]):
            return False
        # A higher reached gate wins; within failed tests, fewer failures wins.
        detail = str(failure.get("detail") or "")
        failed = re.search(r"\b(\d+)\s+failed\b", detail)
        quality = -int(failed[1]) if failed and ranks[kind] == 3 else -1_000_000
        score = [ranks[kind], quality]
        best = self.data["best"]
        improved = best is not None and score > best
        self.data["stagnant"] = 0 if improved else self.data["stagnant"] + 1
        if best is None or score > best:
            self.data["best"] = score
        self.data["last_provider"] = provider
        event = {"kind": kind, "provider": provider,
                 "signature": hashlib.sha256(detail.encode()).hexdigest(), "improved": improved,
                 "receipt_ids": receipts}
        self.data["events"] = (self.data["events"] + [event])[-8:]
        return True

    def cloud_allowed(self, config):
        """Permit a different coding model only after two local non-improving failures."""
        enabled = config.get("fix_frontier_last_attempt", True)
        local_failures = 0
        for event in reversed(self.data["events"]):
            if event["improved"]:
                break
            local_failures += event["provider"] == "lm"
        return bool(enabled and local_failures >= 2)
