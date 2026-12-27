"""Free/local progress tracking and strict cloud turn gating."""
import hashlib
import json
import re
import threading

FREE_STALL_LIMIT = 2   # consecutive non-improving free/local rounds before escalating or stopping
FREE_MAX_ROUNDS = 20   # unconditional safety fuse on free/local rounds per head (applies even when cloud escalation is unlocked) so oscillation cannot spin forever

#: Hard cap on the failure-kind rank vocabulary (issue #1164). record() rejects
#: kinds outside the vocabulary instead of memoizing them, so this cap is
#: defense-in-depth: even a future write path cannot grow the dict without
#: bound when a bug emits high-cardinality kind strings (timestamps/UUIDs).
MAX_FAILURE_KIND_RANKS = 64


class _CappedKindRanks(dict):
    """Rank vocabulary that refuses new entries past ``MAX_FAILURE_KIND_RANKS``.

    Existing entries stay writable; overflow attempts are ignored so the dict
    cannot grow without bound. Refusal is behaviorally neutral: ``record()``
    scores only vocabulary kinds, so an ignored kind is unscored either way
    (the exclusion guarantee of issue #1158 is unchanged).

    The cap check and the write are serialized under ``_cap_lock`` so two
    concurrent writers cannot both pass the check and exceed the cap (issue
    #1178). The lock is a class attribute: the vocabulary is a single hoisted
    instance, and keeping the lock off the instance keeps copies picklable.
    """

    _cap_lock = threading.Lock()

    def __setitem__(self, key, value):
        with self._cap_lock:
            if key not in self and len(self) >= MAX_FAILURE_KIND_RANKS:
                return
            super().__setitem__(key, value)


#: Failure-kind severity ranks for FixProgress.record() (hoisted; issue #849).
#: The process lifetime is intentional (issue #1176): one vocabulary is built
#: at import and shared by every FixProgress, never evicted or rebuilt. The
#: kind set is small and fixed — record() rejects unknown kinds instead of
#: memoizing them (issue #1158) — so the cap above is defense-in-depth, not a
#: limit normal scoring reaches (issue #1164).
_FAILURE_KIND_RANKS = _CappedKindRanks({
    "no_json": 0, "invalid_json": 0, "truncated_json": 0, "empty_response": 0,
    "no_edits": 1, "edit_anchor_miss": 1, "partial_edit_rejected": 1, "unsafe_rewrite": 1, "fleet_owned_file": 1,
    "syntax": 1, "fleet_rules": 1, "review_rejected": 2,
    "tests_failed": 3, "qa_failed": 3, "low_confidence": 4,
})


def is_free_provider(provider, model=None, cost_tier=None):
    """True for zero-cost providers: OpenRouter :free, LM workers, local Ollama/LM Studio."""
    if (cost_tier or "").lower().strip() == "free":
        return True
    p = (provider or "").lower().strip()
    if p in ("lm", "lm_pool", "lmstudio"):
        return True
    if p.startswith("ollama") and p != "ollama_cloud":
        return True
    m = (model or "").lower().strip()
    if p == "openrouter" and (m.endswith(":free") or m == "openrouter/free"):
        return True
    return False


class FixProgress:
    """Track reached gates and shrinking test failures without retaining source or prompts."""

    def __init__(self, identity, saved=None):
        """Invalidate stale evidence when the request or base tree changes."""
        key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        if saved and saved.get("identity") == key:
            self.data = dict(saved)
            self.data.setdefault("free_attempts", 0)
            self.data.setdefault("cloud_attempts", 0)
        else:
            self.data = {
                "identity": key, "best": None, "stagnant": 0, "events": [],
                "free_attempts": 0, "cloud_attempts": 0,
            }

    def record(self, failure, provider="lm", model=None, cost_tier=None):
        """Count completed model failures only; capacity, dispatch and infrastructure are not progress.

        Malformed records degrade into the unknown-kind path instead of crashing
        (issue #1177): a non-dict failure has no ``.get``, and an unhashable kind
        cannot be looked up in the vocabulary at all. Both are rejected like any
        out-of-vocabulary kind — unscored, no evidence.
        """
        record = failure if isinstance(failure, dict) else {}
        kind = record.get("kind")
        ranks = _FAILURE_KIND_RANKS
        if not isinstance(kind, str) or kind not in ranks:
            return False
        receipts = sorted(record.get("receipt_ids") or [])
        if receipts and any(event.get("receipt_ids") == receipts for event in self.data["events"]):
            return False
        # A higher reached gate wins; within failed tests, fewer failures wins.
        detail = str(record.get("detail") or "")
        failed = re.search(r"\b(\d+)\s+failed\b", detail)
        quality = -int(failed[1]) if failed and ranks[kind] == 3 else -1_000_000
        score = [ranks[kind], quality]
        best = self.data["best"]
        improved = best is not None and score > best
        self.data["stagnant"] = 0 if improved else self.data["stagnant"] + 1
        if best is None or score > best:
            self.data["best"] = score
        is_free = is_free_provider(provider, model, cost_tier)
        if is_free:
            self.data["free_attempts"] = int(self.data.get("free_attempts") or 0) + 1
        else:
            self.data["cloud_attempts"] = int(self.data.get("cloud_attempts") or 0) + 1
        prev_stagnant_free = self._trailing_stagnant_free()
        if improved:
            self.data["stagnant_free"] = 0
        elif is_free:
            self.data["stagnant_free"] = prev_stagnant_free + 1
        else:
            self.data["stagnant_free"] = prev_stagnant_free
        self.data["last_provider"] = provider
        event = {"kind": kind, "provider": provider, "free": is_free,
                 "signature": hashlib.sha256(detail.encode()).hexdigest(), "improved": improved,
                 "receipt_ids": receipts}
        self.data["events"] = (self.data["events"] + [event])[-8:]
        return True

    @staticmethod
    def _stall_limit(config=None):
        """Consecutive non-improving free/local failures before escalating or stopping."""
        cfg = config or {}
        try:
            return max(1, int(cfg.get("free_stall_limit", FREE_STALL_LIMIT)))
        except (TypeError, ValueError):
            return FREE_STALL_LIMIT

    @staticmethod
    def _max_free_rounds(config=None):
        """Hard safety fuse on total free/local rounds per head."""
        cfg = config or {}
        try:
            return max(1, int(cfg.get("free_max_rounds", FREE_MAX_ROUNDS)))
        except (TypeError, ValueError):
            return FREE_MAX_ROUNDS

    def _trailing_stagnant_free(self):
        """Count consecutive trailing non-improving free/local failures."""
        if "stagnant_free" in self.data:
            return int(self.data.get("stagnant_free") or 0)
        count = 0
        for event in reversed(self.data["events"]):
            if event["improved"]:
                break
            if event.get("free", event.get("provider") == "lm"):
                count += 1
        return count

    def free_fuse_reached(self, config=None):
        """True once total free/local rounds hit the hard free_max_rounds safety fuse."""
        return int(self.data.get("free_attempts") or 0) >= self._max_free_rounds(config)

    def should_continue_free(self, config=None):
        """True while free/local rounds are making progress and below the runaway fuse."""
        if self.free_fuse_reached(config):
            return False
        return self._trailing_stagnant_free() < self._stall_limit(config)

    def cloud_allowed(self, config):
        """Permit a paid cloud coding model only after free_stall_limit non-improving free failures."""
        cfg = config or {}
        enabled = cfg.get("fix_frontier_last_attempt", True)
        return bool(enabled and self._trailing_stagnant_free() >= self._stall_limit(config))

    def _free_stalled_after_unlock(self, config=None):
        """True when cloud was already unlocked yet the latest attempt still ran on a
        free provider without improving (free-only setup, closed spend gate, or cooling
        paid models), so continuing would spin free rounds without progress."""
        if not self.cloud_allowed(config):
            return False
        events = self.data.get("events") or []
        if not events:
            return False
        last = events[-1]
        if last.get("improved"):
            return False
        if not last.get("free", last.get("provider") == "lm"):
            return False
        return self._trailing_stagnant_free() > self._stall_limit(config)

    def can_continue(self, config, cloud_attempts, max_cloud_attempts):
        """Shared loop gate for issue and PR fix loops.

        Stops when paid cloud attempts reach ``max_cloud_attempts``, when total
        free/local rounds hit ``free_max_rounds`` regardless of ``cloud_allowed``,
        when a post-unlock free fallback fails to improve, or when neither cloud
        nor free continuation is allowed."""
        if cloud_attempts >= max_cloud_attempts:
            return False
        if self.free_fuse_reached(config):
            return False
        if self._free_stalled_after_unlock(config):
            return False
        return bool(self.cloud_allowed(config) or self.should_continue_free(config))
