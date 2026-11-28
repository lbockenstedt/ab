"""Distributed Multi-Node Worker Dispatcher for Codebase Audit.

Spreads slice inference across multiple Ollama instances (e.g. 3 AB CPU servers)
using concurrent HTTP worker pools with automatic failover and retries.
"""

import json
import logging
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("codebase_audit.dispatcher")


class ClusterNode:
    """Represents a single Ollama server node."""
    def __init__(self, endpoint: str):
        self.endpoint = endpoint.rstrip("/")
        self.is_healthy = True
        self.active_jobs = 0
        self.consecutive_errors = 0
        self.last_checked = time.time()

    def check_health(self) -> bool:
        url = f"{self.endpoint}/api/tags"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "codebase-audit-dispatcher"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.is_healthy = (resp.status == 200)
                if self.is_healthy:
                    self.consecutive_errors = 0
                return self.is_healthy
        except Exception as e:
            self.consecutive_errors += 1
            if self.consecutive_errors >= 3:
                self.is_healthy = False
            return False


class MultiNodeDispatcher:
    """Manages a pool of Ollama nodes, distributing inference tasks across them."""

    def __init__(self, nodes: List[str], model: str, timeout_s: int = 300):
        self.nodes = [ClusterNode(n) for n in nodes]
        self.model = model
        self.timeout_s = timeout_s

    def get_available_node(self) -> ClusterNode:
        """Picks the healthiest node with the lowest active jobs."""
        healthy_nodes = [n for n in self.nodes if n.is_healthy]
        if not healthy_nodes:
            # Re-probe all nodes if none marked healthy
            for n in self.nodes:
                n.check_health()
            healthy_nodes = [n for n in self.nodes if n.is_healthy]

        if not healthy_nodes:
            # Fallback to the first node anyway
            return self.nodes[0]

        return min(healthy_nodes, key=lambda n: n.active_jobs)

    def query(self, system_prompt: str, user_prompt: str, retries: int = 3) -> str:
        """Dispatches an inference request to an available cluster node with retries."""
        payload = {
            "model": self.model if ":" in self.model else f"{self.model}:latest",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            "stream": False,
            "options": {
                "temperature": 0.1,
                "num_predict": 4096
            }
        }
        data = json.dumps(payload).encode("utf-8")

        last_err = None
        for attempt in range(1, retries + 1):
            node = self.get_available_node()
            node.active_jobs += 1
            url = f"{node.endpoint}/api/chat"
            try:
                req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=self.timeout_s) as response:
                    result = json.loads(response.read().decode("utf-8"))
                    content = result.get("message", {}).get("content", "")
                    node.consecutive_errors = 0
                    return content
            except Exception as e:
                last_err = e
                node.consecutive_errors += 1
                if node.consecutive_errors >= 3:
                    node.is_healthy = False
                time.sleep(attempt * 2)
            finally:
                node.active_jobs = max(0, node.active_jobs - 1)

        raise last_err if last_err else RuntimeError("Cluster query failed")

    def run_parallel_slices(self, slices: List[Any], system_prompt: str,
                             user_prompt_builder: Callable[[Any], str],
                             max_workers: Optional[int] = None) -> List[Tuple[Any, str]]:
        """Processes slices in parallel across cluster nodes."""
        if max_workers is None:
            max_workers = max(1, len(self.nodes) * 2)

        results = []
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_slice = {
                executor.submit(self.query, system_prompt, user_prompt_builder(s)): s
                for s in slices
            }
            for future in as_completed(future_to_slice):
                s = future_to_slice[future]
                try:
                    raw_resp = future.result()
                    results.append((s, raw_resp))
                except Exception as e:
                    results.append((s, json.dumps({"verdict": "ERROR", "error": str(e)})))

        return results
