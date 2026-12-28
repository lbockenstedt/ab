#!/usr/bin/env python3
"""Resolve generic tasks (coder, reviewer, scout, ...) via shared routing_policy.json + local providers.json."""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

CONFIG_DIR = Path.home() / ".config" / "ai-routing"
POLICY_PATH = CONFIG_DIR / "routing_policy.json"
PROVIDERS_PATH = CONFIG_DIR / "providers.json"


def load_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_task_ladder(
    task: str,
    policy_path: Path = POLICY_PATH,
    providers_path: Path = PROVIDERS_PATH,
) -> List[Dict[str, str]]:
    """Return ordered list of {provider, model, tag} available locally for `task`."""
    policy = load_json(policy_path)
    providers_cfg = load_json(providers_path).get("providers", {})
    ladder = policy.get("task_ladders", {}).get(task, [])
    provider_order = policy.get("default_provider_order", list(providers_cfg.keys()))

    results: List[Dict[str, str]] = []
    seen = set()
    for tag in ladder:
        for prov in provider_order:
            pdata = providers_cfg.get(prov)
            if not pdata or pdata.get("disabled"):
                continue
            model_tags = pdata.get("model_tags", {})
            for model, tags in model_tags.items():
                if tag in tags and (prov, model) not in seen:
                    seen.add((prov, model))
                    results.append({"provider": prov, "model": model, "tag": tag})
    return results


if __name__ == "__main__":
    import sys
    t = sys.argv[1] if len(sys.argv) > 1 else "coder"
    print(json.dumps(resolve_task_ladder(t), indent=2))
