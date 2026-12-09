#!/usr/bin/env python3
"""Antigravity Model Router & Reliability Registry.

Tracks model accuracy, latency, and rework frequency across providers:
- Local GPU (Ollama)
- Google (Gemini)
- Anthropic (Claude)
- OpenRouter

Applies amplified penalties for rework requests and manages cooldowns when models
fail or generate rejected PR diffs.
"""

import argparse
import datetime
import fcntl
import hashlib
import json
import math
import os
import sqlite3
import ssl
import subprocess
import sys
import time
import urllib.request
import urllib.error

DB_PATH = os.path.expanduser("~/.gemini/config/registry/reliability.db")
CONFIG_DIR = os.path.expanduser("~/.gemini/config/registry")
PROVIDERS_PATH = os.path.expanduser("~/.gemini/config/registry/providers.json")
ACTIVE_JOB_PATH = "/tmp/agy_job.active"
COORDINATOR_STATE_PATH = "/tmp/agy_coordinator_state.json"
DEFAULT_LLM_TIMEOUT_S = 1800  # 30 minutes (accommodates CPU-backed remote LLMs)


def _normalize_ollama_url(raw: str) -> str:
    """Normalize an Ollama endpoint string into an http(s) base URL without trailing slash."""
    # Prepend http:// for bare host:port entries and trim trailing slashes.
    url = (raw or "").strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        url = f"http://{url}"
    return url


def get_ollama_hosts() -> list:
    """Return configured Ollama hosts ordered by priority (local default plus any remote GPU hosts).

    Reads OLLAMA_HOSTS env var (comma-separated URLs or name=url), then the single
    machine-local ~/.gemini/config/registry/providers.json ('ollama.hosts'), falling
    back to OLLAMA_HOST / localhost:11434.
    """
    # 1. Environment override (comma-separated list of URLs or name=url pairs).
    env_hosts = os.environ.get("OLLAMA_HOSTS", "").strip()
    if env_hosts:
        out = []
        for idx, item in enumerate(env_hosts.split(","), start=1):
            part = item.strip()
            if not part:
                continue
            if "=" in part and not part.startswith(("http://", "https://")):
                name, raw_url = part.split("=", 1)
            else:
                name, raw_url = f"host-{idx}", part
            url = _normalize_ollama_url(raw_url)
            if url:
                out.append({"name": name.strip() or f"host-{idx}", "url": url, "priority": idx})
        if out:
            return out

    # 2. Single machine-local config file (~/.gemini/config/registry/providers.json -> ollama.hosts).
    if os.path.exists(PROVIDERS_PATH):
        try:
            with open(PROVIDERS_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            raw_hosts = data.get("ollama", {}).get("hosts", [])
            hosts = []
            for idx, entry in enumerate(raw_hosts, start=1):
                if isinstance(entry, str):
                    url = _normalize_ollama_url(entry)
                    name, prio = f"host-{idx}", idx
                elif isinstance(entry, dict):
                    url = _normalize_ollama_url(entry.get("url", ""))
                    name = (entry.get("name") or f"host-{idx}").strip()
                    prio = int(entry.get("priority", idx))
                else:
                    continue
                if url:
                    hosts.append({"name": name, "url": url, "priority": prio})
            if hosts:
                hosts.sort(key=lambda h: h["priority"])
                return hosts
        except Exception:
            pass

    # 3. Default single local Ollama endpoint.
    default_url = _normalize_ollama_url(os.environ.get("OLLAMA_HOST", "http://localhost:11434"))
    return [{"name": "local", "url": default_url, "priority": 1}]


def probe_ollama_hosts(timeout: float = 2.0) -> dict:
    """Probe every configured Ollama host and return discovered models plus online/offline host lists.

    Returns {'discovered': {model_name: host_url}, 'online_hosts': [...], 'offline_hosts': [...]}.
    Preserves partial-outage state so callers never conflate an unreachable host with NOT_INSTALLED.
    """
    # Query configured hosts in priority order so higher-priority hosts win on ties.
    discovered = {}
    online_hosts = []
    offline_hosts = []
    for host in get_ollama_hosts():
        url = f"{host['url']}/api/tags"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            online_hosts.append(host["url"])
            for model in data.get("models", []):
                name = model.get("name", "")
                if name and name not in discovered:
                    discovered[name] = host["url"]
        except Exception:
            offline_hosts.append(host["url"])
    return {
        "discovered": discovered,
        "online_hosts": online_hosts,
        "offline_hosts": offline_hosts,
    }


def discover_ollama_models(timeout: float = 2.0):
    """Query GET /api/tags on every configured Ollama host and map model_name -> host_url.

    Returns None when no configured host is reachable (fail-open), or a dict (possibly empty)
    mapping each discovered model name to the highest-priority host advertising it.
    """
    # Delegate to probe_ollama_hosts and return None only when all hosts are unreachable.
    probe = probe_ollama_hosts(timeout=timeout)
    return probe["discovered"] if probe["online_hosts"] else None


def resolve_ollama_host_for_model(model_name: str, discovered=None) -> str:
    """Resolve the best Ollama base URL serving model_name across configured hosts."""
    # Query live discovery if not already provided, normalizing :latest suffixes.
    if discovered is None:
        discovered = discover_ollama_models()
    if discovered:
        for candidate in (
            model_name,
            f"{model_name}:latest" if ":" not in model_name else model_name,
            model_name[:-7] if model_name.endswith(":latest") else model_name,
        ):
            if candidate in discovered:
                return discovered[candidate]
    hosts = get_ollama_hosts()
    return hosts[0]["url"]


def _ollama_model_installed(model_name: str, installed) -> bool:
    """Return True if model_name matches an entry in the live Ollama installed set (fail-open if None)."""
    # Normalize untagged names against :latest tags.
    if installed is None:
        return True
    if model_name in installed:
        return True
    if ":" not in model_name and f"{model_name}:latest" in installed:
        return True
    if model_name.endswith(":latest") and model_name[:-7] in installed:
        return True
    return False


def print_ollama_hosts(timeout: float = 2.0):
    """Print each configured Ollama host, reachability, and discovered models."""
    # Probe every configured endpoint and print its live inventory.
    for host in get_ollama_hosts():
        url = f"{host['url']}/api/tags"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            models = sorted(m.get("name", "") for m in data.get("models", []) if m.get("name"))
            print(f"[{host['name']}] {host['url']} (priority {host['priority']}): ONLINE ({len(models)} model(s))")
            for m in models:
                print(f"  - {m} (tier {get_model_tier(m)})")
        except Exception as exc:
            print(f"[{host['name']}] {host['url']} (priority {host['priority']}): OFFLINE ({exc})")


def _https_ssl_context():
    """Build a verifying TLS context compatible with corporate root CAs on OpenSSL 3.4+."""
    # Keep full certificate and hostname verification enabled; only clear strict X.509 keyUsage check.
    ctx = ssl.create_default_context()
    if hasattr(ssl, "VERIFY_X509_STRICT"):
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return ctx


def _clean_secret(val: str) -> str:
    """Return stripped credential value, or empty string for blank or YOUR_* template placeholders."""
    # Treat template placeholders as unset regardless of whether they came from env or providers.json.
    cleaned = (val or "").strip()
    if not cleaned or cleaned.startswith("YOUR_"):
        return ""
    return cleaned


def get_openrouter_credentials() -> dict:
    """Return OpenRouter API key (env OPENROUTER_API_KEY first, then providers.json) and base URL."""
    # Prefer environment variable (e.g. ~/.zshenv) and ignore template placeholder values everywhere.
    api_key = _clean_secret(os.environ.get("OPENROUTER_API_KEY", ""))
    base_url = os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    if os.path.exists(PROVIDERS_PATH):
        try:
            with open(PROVIDERS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                or_conf = data.get("providers", {}).get("openrouter", {})
                if not api_key:
                    api_key = _clean_secret(or_conf.get("api_key", ""))
                if not base_url or base_url == "https://openrouter.ai/api/v1":
                    base_url = or_conf.get("base_url", "https://openrouter.ai/api/v1")
        except Exception:
            pass
    return {"api_key": api_key, "base_url": base_url}


def _parse_timeout_s(raw):
    """Parse a positive timeout in seconds (minimum 30s), returning None when invalid."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val):
        return None
    return max(30, int(val))


def get_lm_gateway_credentials() -> dict:
    """Return Lab Manager OpenAI-gateway API key (LM_API_KEY), base URL, and timeout from env or providers.json."""
    # 1. Read credentials and optional timeout override from environment variables first.
    api_key = _clean_secret(os.environ.get("LM_API_KEY", ""))
    base_url = (os.environ.get("LM_LLM_BASE_URL", "") or "").strip().rstrip("/")
    timeout_s = _parse_timeout_s(os.environ.get("LM_LLM_TIMEOUT_S"))
    # 2. Fall back to providers.lm_gateway in providers.json for any unset or unparsed field.
    if os.path.exists(PROVIDERS_PATH):
        try:
            with open(PROVIDERS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                lm_conf = data.get("providers", {}).get("lm_gateway", {})
                if not api_key:
                    api_key = _clean_secret(lm_conf.get("api_key", ""))
                if not base_url:
                    base_url = (lm_conf.get("base_url") or "").strip().rstrip("/")
                if timeout_s is None:
                    timeout_s = _parse_timeout_s(lm_conf.get("timeout_s"))
        except Exception:
            pass
    # 3. Default to 30 minutes so CPU-backed Lab Manager LLM workers do not time out prematurely.
    return {
        "api_key": api_key,
        "base_url": base_url,
        "timeout_s": timeout_s if timeout_s is not None else DEFAULT_LLM_TIMEOUT_S,
    }


def get_coordinator_state() -> dict:
    if os.path.exists(COORDINATOR_STATE_PATH):
        try:
            with open(COORDINATOR_STATE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"consecutive_failures": 0, "last_updated": time.time(), "remediation_unlocked": False}


def set_coordinator_state(state: dict):
    try:
        with open(COORDINATOR_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception:
        pass


def update_coordinator_state(status: str):
    state = get_coordinator_state()
    if status == "SUCCESS":
        state["consecutive_failures"] = 0
        state["remediation_unlocked"] = False
    elif status in ("FAILED", "REJECTED", "REWORK_REQUIRED"):
        state["consecutive_failures"] = state.get("consecutive_failures", 0) + 1
        if state["consecutive_failures"] >= 2:
            state["remediation_unlocked"] = True
    state["last_updated"] = time.time()
    try:
        with open(COORDINATOR_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception:
        pass


def check_guard(target_path: str = None) -> tuple:
    """Evaluates whether an inline mutation is permitted under Coordinator / Worker rules.
    Returns (permitted: bool, message: str).
    """
    state = get_coordinator_state()
    failures = state.get("consecutive_failures", 0)

    # 1. Two-Failure Exception: Coordinator direct remediation is explicitly authorized
    if failures >= 2 or state.get("remediation_unlocked"):
        return True, f"PERMITTED (Two-Failure Exception): {failures} consecutive failures recorded across process. Coordinator direct remediation is UNLOCKED."

    # 2. Check if a worker job is currently active
    if os.path.exists(ACTIVE_JOB_PATH):
        try:
            with open(ACTIVE_JOB_PATH, "r", encoding="utf-8") as f:
                active = json.load(f)
            return True, f"PERMITTED: Active dispatched worker job '{active.get('job_id')}' ({active.get('model')})."
        except Exception:
            pass

    # 3. If target_path is specified, evaluate path
    if target_path:
        norm = os.path.abspath(target_path)
        if "/scratch/" in norm or norm.endswith(".md") or "/.system_generated/" in norm:
            return True, f"PERMITTED: Path '{norm}' is scratch/artifact."

        if any(part in norm for part in ["/src/", "/agent/", "/core/src/", "/WebUI/"]):
            return False, (
                f"[GUARDRAIL BLOCKED] Coordinator Invariant Violation: "
                f"Direct inline mutation to '{norm}' is forbidden under normal operation. "
                f"Consecutive failures: {failures} (2 required for Coordinator Takeover Exception). "
                f"Task must be formulated and dispatched to a worker model via: python3 ~/.gemini/config/registry/router.py dispatch"
            )

    return True, "PERMITTED"


def get_db():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    with conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS model_stats (
                model_name TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                total_jobs INTEGER DEFAULT 0,
                successes INTEGER DEFAULT 0,
                reworks INTEGER DEFAULT 0,
                rejects INTEGER DEFAULT 0,
                consecutive_failures INTEGER DEFAULT 0,
                median_latency_s REAL DEFAULT 0.0,
                cooldown_until TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS job_history (
                job_id TEXT PRIMARY KEY,
                model_name TEXT NOT NULL,
                provider TEXT NOT NULL,
                task_type TEXT,
                task_summary TEXT,
                repo TEXT,
                pr_number INTEGER,
                status TEXT, -- 'SUCCESS', 'REJECTED', 'REWORK_REQUIRED', 'FAILED'
                is_rework INTEGER DEFAULT 0,
                reviewer_feedback TEXT,
                latency_s REAL DEFAULT 0.0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
    return conn


def seed_baseline_data():
    """Seed baseline statistics from verified historical performance."""
    conn = get_db()
    with conn:
        baselines = [
            ("nemotron-3.5-lightning-a3b:latest", "ollama", 20, 20, 0, 0, 16.3),
            ("deepseek-r1:70b", "ollama", 20, 20, 0, 0, 60.0),
            ("qwen3.8-27b-mlx-256k-auto", "ollama", 20, 20, 0, 0, 25.0),
            ("qwen3.5-35b-a3b-coding-nvfp4-256k-auto", "ollama", 20, 20, 0, 0, 30.0),
            ("gemma2-9b-scout-16k:latest", "ollama", 20, 20, 0, 0, 16.3),
            ("qwen2.5-coder-14b-scout-32k:latest", "ollama", 15, 15, 0, 0, 8.6),
            ("gemini-4-hydrogen-high", "google", 10, 10, 0, 0, 3.1),
            ("gemini-4-hydrogen-xhigh", "google", 5, 5, 0, 0, 5.0),
            ("gemini-4-hydrogen-medium", "google", 10, 10, 0, 0, 2.5),
            ("gemini-4-hydrogen-low", "google", 10, 10, 0, 0, 1.5),
            ("gemini-pro-orchestrator-g1-pro", "google", 5, 5, 0, 0, 6.2),
            ("gemini-4-argon-medium", "google", 6, 6, 0, 0, 308.9),
            ("gemini-4-argon-high", "google", 5, 4, 0, 0, 184.2),
            ("gemini-3.8-flash-high", "google", 20, 20, 0, 0, 2.0),
            ("claude-opus-5-5-high", "anthropic", 10, 9, 1, 0, 35.0),
            ("claude-sonnet-5-5-high", "anthropic", 20, 18, 2, 0, 24.9),
            ("gpt-oss-120b-medium", "openai", 31, 31, 0, 0, 20.0),
            ("gemma4:cloud", "ollama-cloud", 15, 15, 0, 0, 16.0),
            ("nemotron-3-super:cloud", "ollama-cloud", 6, 6, 0, 0, 1.9),
            # OpenRouter Benchmark Verified Baseline Models
            ("particle-ai/particle-1:free", "openrouter", 20, 20, 0, 0, 1.6),
            ("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", "openrouter", 20, 20, 0, 0, 2.9),
            ("baidu/ernie-5.5-flash-preview:free", "openrouter", 15, 15, 0, 0, 3.5),
            ("nvidia/nemotron-3-ultra-550b-a55b:free", "openrouter", 15, 15, 0, 0, 6.2),
            ("nvidia/nemotron-3.5-lightning:free", "openrouter", 15, 15, 0, 0, 7.0),
            ("nvidia/nemotron-3.5-super-vl:free", "openrouter", 10, 10, 0, 0, 8.9),
            ("liquid/lfm-3-1.7b:free", "openrouter", 10, 10, 0, 0, 6.4),
            ("recursive/flint-v1.0:free", "openrouter", 10, 10, 0, 0, 2.6),
        ]
        for model, prov, total, succ, rew, rej, lat in baselines:
            conn.execute("""
                INSERT OR IGNORE INTO model_stats 
                (model_name, provider, total_jobs, successes, reworks, rejects, consecutive_failures, median_latency_s)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
            """, (model, prov, total, succ, rew, rej, lat))
    conn.close()


def reset_database(local_only: bool = False) -> str:
    """Back up reliability.db and reset scores to clean verified baselines."""
    import shutil
    backup_path = f"{DB_PATH}.bak-{int(time.time())}"
    if os.path.exists(DB_PATH):
        shutil.copy2(DB_PATH, backup_path)
    conn = get_db()
    with conn:
        if local_only:
            conn.execute("DELETE FROM job_history WHERE provider = 'ollama'")
            conn.execute("DELETE FROM model_stats WHERE provider = 'ollama'")
        else:
            conn.execute("DELETE FROM job_history")
            conn.execute("DELETE FROM model_stats")
    conn.close()
    seed_baseline_data()
    return backup_path


def calculate_reliability_score(row) -> float:
    """Calculates reliability score (0-100 scale) with double penalty for rework."""
    total = row["total_jobs"]
    if total == 0:
        return 75.0  # Default initial score for unrated models
    
    succ = row["successes"]
    reworks = row["reworks"]
    rejects = row["rejects"]
    
    # 2x penalty for reworks (failed first try), 3x for fatal rejects
    penalty = (reworks * 2.0) + (rejects * 3.0)
    effective_succ = max(0.0, succ - penalty)
    
    base_score = (effective_succ / total) * 100.0
    
    # Check cooldown
    if row["cooldown_until"]:
        try:
            cooldown_time = datetime.datetime.fromisoformat(row["cooldown_until"])
            if cooldown_time > datetime.datetime.now():
                base_score *= 0.25  # Severe temporary penalty while in cooldown
        except Exception:
            pass
            
    return round(base_score, 1)


def update_stats_from_history(conn, model_name: str, window_size: int = 50):
    """Recomputes model_stats for a given model from its recent job_history window."""
    rows = conn.execute("""
        SELECT status, is_rework, latency_s 
        FROM job_history 
        WHERE model_name = ? 
        ORDER BY created_at DESC 
        LIMIT ?
    """, (model_name, window_size)).fetchall()
    
    if not rows:
        return
        
    total = len(rows)
    succ = sum(1 for r in rows if r["status"] == "SUCCESS")
    reworks = sum(1 for r in rows if r["is_rework"] == 1)
    rejects = sum(1 for r in rows if r["status"] == "REJECTED")
    latencies = sorted([r["latency_s"] for r in rows if r["latency_s"] and r["latency_s"] > 0])
    med_lat = latencies[len(latencies) // 2] if latencies else 0.0
    
    conn.execute("""
        UPDATE model_stats 
        SET total_jobs = ?, successes = ?, reworks = ?, rejects = ?, median_latency_s = ?, updated_at = CURRENT_TIMESTAMP
        WHERE model_name = ?
    """, (total, succ, reworks, rejects, round(med_lat, 1), model_name))


def recalibrate_all_models(window_size: int = 50):
    """Recalibrates all model stats based on a rolling window of recent jobs."""
    conn = get_db()
    with conn:
        models = [r[0] for r in conn.execute("SELECT DISTINCT model_name FROM model_stats").fetchall()]
        for m in models:
            update_stats_from_history(conn, m, window_size=window_size)
    conn.close()
    print(f"Recalibrated {len(models)} model(s) using a {window_size}-job rolling window.")

def record_outcome(model_name: str, provider: str, status: str, 
                   job_id: str = None, task_type: str = "general",
                   repo: str = None, pr_number: int = None,
                   is_rework: bool = False, reviewer_feedback: str = "",
                   latency_s: float = 0.0):
    """Records a task outcome and updates reliability and cooldown metrics."""
    conn = get_db()
    now = datetime.datetime.now()
    
    if not job_id:
        job_id = f"job-{int(time.time()*1000)}"
        
    with conn:
        # 1. Insert into job history
        conn.execute("""
            INSERT INTO job_history 
            (job_id, model_name, provider, task_type, repo, pr_number, status, is_rework, reviewer_feedback, latency_s, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (job_id, model_name, provider, task_type, repo, pr_number, status, 1 if is_rework else 0, reviewer_feedback, latency_s, now.isoformat()))
        
        # 2. Get or create model stats
        curr = conn.execute("SELECT * FROM model_stats WHERE model_name = ?", (model_name,)).fetchone()
        if not curr:
            conn.execute("""
                INSERT INTO model_stats (model_name, provider, total_jobs, successes, reworks, rejects, consecutive_failures, median_latency_s)
                VALUES (?, ?, 0, 0, 0, 0, 0, ?)
            """, (model_name, provider, latency_s))
            curr = conn.execute("SELECT * FROM model_stats WHERE model_name = ?", (model_name,)).fetchone()
            
        total = curr["total_jobs"] + 1
        succ = curr["successes"]
        reworks = curr["reworks"]
        rejects = curr["rejects"]
        consec_fails = curr["consecutive_failures"]
        cooldown_until = curr["cooldown_until"]
        
        if status == "SUCCESS":
            succ += 1
            consec_fails = 0
            if is_rework:
                reworks += 1  # Still log that rework was needed to reach success
        elif status in ("REWORK_REQUIRED", "REJECTED"):
            reworks += 1
            consec_fails += 1
            if status == "REJECTED":
                rejects += 1
        else:  # FAILED
            consec_fails += 1
            
        # Cooldown trigger: 2 consecutive failures or reworks triggers 45-minute cooldown
        if consec_fails >= 2:
            cooldown_until = (now + datetime.timedelta(minutes=45)).isoformat()
            
        # Running latency estimate
        old_lat = curr["median_latency_s"]
        new_lat = latency_s if old_lat == 0.0 else round((old_lat * 0.7) + (latency_s * 0.3), 2)
        
        conn.execute("""
            UPDATE model_stats
            SET total_jobs = ?, successes = ?, reworks = ?, rejects = ?, 
                consecutive_failures = ?, median_latency_s = ?, cooldown_until = ?, updated_at = ?
            WHERE model_name = ?
        """, (total, succ, reworks, rejects, consec_fails, new_lat, cooldown_until, now.isoformat(), model_name))

        # Maintain rolling window of recent performance (50 jobs)
        update_stats_from_history(conn, model_name, window_size=50)
        
    conn.close()
    update_coordinator_state(status)


MODEL_TIERS = {
    # Tier 1: Fast / Low Complexity / Triage / Quick Lookups / Scouts
    "gemma4-12b-64k:latest": 1,
    "gemma4-12b-64k": 1,
    "gemma4:12b": 1,
    "mimo-v2.6:9b-nvfp4": 1,
    "gemma2-9b-scout-16k:latest": 1,
    "gemma2-9b-scout-16k": 1,
    "gemma2:9b": 1,
    "qwen2.5-coder-14b-scout-32k:latest": 1,
    "qwen2.5-coder-14b-scout-32k": 1,
    "qwen2.5-coder:14b": 1,
    "gemini-3.8-flash-high": 1,
    "gemini-3.8-flash-medium": 1,
    "gemini-3.8-flash-low": 1,
    "gemini-4-hydrogen-low": 1,
    "gemma4:cloud": 1,
    "nemotron-3-super:cloud": 1,
    "qwen3-4b-16k-auto": 1,
    "qwen3:4b": 1,
    # OpenRouter Verified Tier 1: Fast Filtering, Triage, Scouts, Log Processing
    "particle-ai/particle-1:free": 1,
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free": 1,
    "baidu/ernie-5.5-flash-preview:free": 1,
    "liquid/lfm-3-1.7b:free": 1,
    "recursive/flint-v1.0:free": 1,

    # Tier 2: Standard Implementation / Local GPU Coding / High-Throughput
    "qwen3.6-35b-coding-64k:latest": 2,
    "qwen3.6-35b-coding-64k": 2,
    "qwen3.6:35b-a3b-coding": 2,
    "qwen3.8-27b-64k:latest": 2,
    "qwen3.8-27b-64k": 2,
    "qwen3.8:27b-mlx": 2,
    "qwen3.8:27b-dflash2-nvfp4": 2,
    "muse-glimmer:30b-mlx": 2,
    "nemotron-3.5-lightning-a3b:latest": 2,
    "nemotron-3.5-lightning-a3b": 2,
    "nemotron-3.5-lightning": 2,
    "qwen3.5-35b-a3b-coding-nvfp4-256k-auto": 2,
    "qwen3.8-27b-mlx-256k-auto": 2,
    "qwen3.5-35b-coding-192k": 2,
    "gemini-4-hydrogen-medium": 2,
    "gemini-4-argon-low": 2,
    "gpt-oss-120b-medium": 2,
    "claude-sonnet-5-5-low": 2,
    "claude-opus-5-5-low": 2,
    # OpenRouter Verified Tier 2: Heavy Coding, 1M Context Synthesis
    "nvidia/nemotron-3-ultra-550b-a55b:free": 2,
    "nvidia/nemotron-3.5-lightning:free": 2,
    "nvidia/nemotron-3.5-super-vl:free": 2,

    # Tier 3: Complex Reasoning / Escalation / Hard Refactoring / Frontier
    "flint:40b": 3,
    "deepseek-r1:70b": 3,
    "deepseek-r1": 3,
    "gemini-4-hydrogen-high": 3,
    "gemini-4-hydrogen-xhigh": 3,
    "gemini-pro-orchestrator-g1-pro": 3,
    "gemini-4-argon-high": 3,
    "gemini-4-argon-medium": 3,
    "claude-opus-5-5-high": 3,
    "claude-opus-5-5-medium": 3,
    "claude-sonnet-5-5-high": 3,
    "claude-sonnet-5-5-medium": 3,
    "claude-3-7-sonnet": 3,
    "claude-3-5-sonnet": 3,
}


def get_model_tier(model_name: str) -> int:
    m_lower = model_name.lower()
    for key, tier in MODEL_TIERS.items():
        if key in m_lower or m_lower in key:
            return tier
    if any(k in m_lower for k in ("xhigh", "high", "opus", "sonnet", "argon", "orchestrator", "hydrogen-high", "70b", "40b")):
        return 3
    if any(k in m_lower for k in ("medium", "35b", "30b", "27b", "coding", "hydrogen-medium")):
        return 2
    return 1


def _provider_cost_rank(provider: str, model_name: str, task_type: str = "", preferred_provider: str = None) -> int:
    """Rank provider by operational cost so paid models are selected strictly last.

    Returns -1 when explicitly requested via preferred_provider, 0 for zero-cost GPU Ollama
    (or free OpenRouter on filter tasks), 1 for other zero-cost models, and 2 for paid cloud.
    """
    # Honor explicit provider override when requested by caller.
    if preferred_provider and provider == preferred_provider:
        return -1
    m_lower = (model_name or "").lower()
    is_filter = task_type in ("log_filter", "message_filter", "filter", "classifier", "text_triage", "catalyst_filter")
    if provider == "ollama":
        return 1 if is_filter else 0
    if provider == "lm_gateway" or (provider == "openrouter" and ":free" in m_lower) or provider == "ollama-cloud":
        return 0 if (is_filter and provider == "openrouter") else 1
    return 2


def select_best_worker(task_type: str, preferred_provider: str = None,
                       target_tier: int = None, escalate_from: str = None,
                       exclude_model: str = None) -> dict:
    """Selects the best available model based on task requirements, complexity tier, and reliability.
    
    If escalate_from is specified, ensures the selected model is in a higher capability tier
    and excludes the failing model.
    If exclude_model is specified, excludes that model while staying within the target tier.
    """
    conn = get_db()
    now = datetime.datetime.now().isoformat()
    probe = probe_ollama_hosts()
    installed_ollama = set(probe["discovered"].keys()) if probe["online_hosts"] else None
    offline_hosts = probe["offline_hosts"]
    has_openrouter = bool(get_openrouter_credentials().get("api_key"))
    lm_creds = get_lm_gateway_credentials()
    has_lm_gateway = bool(lm_creds.get("api_key") and lm_creds.get("base_url"))
    if installed_ollama:
        with conn:
            for inst_name in sorted(installed_ollama):
                conn.execute("""
                    INSERT OR IGNORE INTO model_stats
                    (model_name, provider, total_jobs, successes, reworks, rejects, consecutive_failures, median_latency_s)
                    VALUES (?, 'ollama', 10, 10, 0, 0, 0, 20.0)
                """, (inst_name,))
    rows = conn.execute("SELECT * FROM model_stats").fetchall()
    conn.close()
    
    min_tier = 1
    to_exclude = []
    if escalate_from:
        curr_tier = get_model_tier(escalate_from)
        min_tier = min(3, curr_tier + 1)
        to_exclude.append(escalate_from.lower())
    if exclude_model:
        to_exclude.append(exclude_model.lower())

    scored_candidates = []
    for r in rows:
        m_name = r["model_name"]
        m_lower = m_name.lower()

        # Filter Ollama candidates to models actually installed on reachable hosts
        if r["provider"] == "ollama" and not _ollama_model_installed(m_name, installed_ollama):
            continue

        # Exclude specified failing/excluded models
        if any(exc in m_lower or m_lower in exc for exc in to_exclude):
            continue

        # Hard Invariant: Strictly FREE models only for OpenRouter, and only when an API key is configured
        if r["provider"] == "openrouter" and (":free" not in m_lower or not has_openrouter):
            continue

        # Only select lm_gateway when both LM_API_KEY and base_url are configured
        if r["provider"] == "lm_gateway" and not has_lm_gateway:
            continue

        # Check active cooldown
        if r["cooldown_until"] and r["cooldown_until"] > now:
            continue

        m_tier = get_model_tier(m_name)

        # Enforce tier requirements
        if target_tier is not None and m_tier != target_tier:
            continue
        if escalate_from and m_tier < min_tier:
            continue
            
        score = calculate_reliability_score(r)
        
        # Capability affinities
        affinity_bonus = 0.0
        
        if task_type in ("pr_fix", "code_generation"):
            if m_tier >= 2:
                affinity_bonus += 15.0
            if m_tier == 3:
                affinity_bonus += 10.0  # Extra weight for frontier models on fixes
            if r["provider"] == "ollama":
                if "qwen3.6" in m_lower and "coding" in m_lower:
                    affinity_bonus += 32.0  # Primary verified local coding workhorse
                elif "nemotron-3.5-lightning" in m_lower or "lightning" in m_lower:
                    affinity_bonus += 30.0  # Primary Tier 2 workhorse (~100 tok/s on Apple MLX)
                elif "qwen3.8" in m_lower:
                    affinity_bonus += 25.0  # Strong local coding/review backup
                elif "deepseek-r1" in m_lower and (m_tier == 3 or target_tier == 3):
                    affinity_bonus += 35.0  # Local Tier 3 Frontier Reasoning Workhorse
            if r["provider"] == "openrouter":
                if "ultra" in m_lower or "lightning" in m_lower:
                    affinity_bonus += 20.0  # Nemotron 550B & Lightning heavy coding models
                elif "particle" in m_lower:
                    affinity_bonus += 15.0  # Fast coding model
        elif task_type in ("review", "bug_hunt", "skeptical"):
            if "27b" in m_lower or "pro" in m_lower or "reviewer" in m_lower:
                affinity_bonus += 20.0
            if r["provider"] == "ollama" and "deepseek-r1" in m_lower:
                affinity_bonus += 35.0  # Top Local Tier 3 Skeptical / Reasoning Model
            if r["provider"] == "openrouter" and ("reasoning" in m_lower or "ultra" in m_lower):
                affinity_bonus += 20.0  # Nemotron Nano Omni reasoning / Ultra
        elif task_type in ("log_filter", "message_filter", "filter", "classifier", "text_triage", "catalyst_filter"):
            if r["provider"] == "openrouter" and ":free" in m_lower:
                affinity_bonus += 40.0  # Priority for OpenRouter free models on asymmetric, basic background filtering
                if "particle" in m_lower or "ernie" in m_lower:
                    affinity_bonus += 10.0  # Sub-2s verified JSON extractors
            elif m_tier == 1:
                affinity_bonus += 20.0
        elif task_type in ("gather", "triage", "summary", "scout"):
            if m_tier == 1:
                affinity_bonus += 25.0
            if "gemma" in m_lower and r["provider"] == "ollama":
                affinity_bonus += 20.0  # Primary local scout model
            if r["provider"] == "openrouter" and ("particle" in m_lower or "ernie" in m_lower):
                affinity_bonus += 15.0

        # Local GPU Priority: Always prefer local GPU (Ollama) to conserve cloud credits
        # and keep data private, unless task is an asymmetric filter intended for OpenRouter free models,
        # or escalating from a failed Tier 3 model.
        if r["provider"] == "ollama":
            if any(ctx in m_lower for ctx in ("-64k", "-128k", "-192k", "-256k", "-32k")):
                affinity_bonus += 5.0  # Prefer configured extended-context aliases over base tags
            if task_type not in ("log_filter", "message_filter", "filter", "classifier", "text_triage", "catalyst_filter"):
                if not escalate_from or get_model_tier(escalate_from) < 3:
                    affinity_bonus += 25.0
                
        if preferred_provider and r["provider"] == preferred_provider:
            affinity_bonus += 15.0
            
        final_score = score + affinity_bonus
        cost_rank = _provider_cost_rank(r["provider"], r["model_name"], task_type=task_type, preferred_provider=preferred_provider)
        scored_candidates.append({
            "model_name": r["model_name"],
            "provider": r["provider"],
            "tier": m_tier,
            "cost_rank": cost_rank,
            "reliability": score,
            "final_score": final_score,
            "latency": r["median_latency_s"],
            "reworks": r["reworks"],
            "total_jobs": r["total_jobs"]
        })
        
    if not scored_candidates:
        # Never bypass exclusion, cooldown, or tier filters with an ineligible or hardcoded model.
        if installed_ollama is None:
            reason = "No eligible worker available (Ollama hosts unreachable and no other candidate matched)"
        elif not installed_ollama and offline_hosts:
            reason = "No Ollama models found on online host(s); other configured Ollama host(s) are offline"
        elif not installed_ollama:
            reason = "No Ollama models installed on current host"
        elif offline_hosts:
            reason = "No eligible worker matched on online host(s); other configured Ollama host(s) are offline"
        else:
            reason = "No eligible worker matches requested tier, exclusion, or cooldown constraints"
        return {
            "model_name": None,
            "provider": preferred_provider or "ollama",
            "tier": target_tier or min_tier,
            "reliability": 0.0,
            "final_score": 0.0,
            "latency": 0.0,
            "reworks": 0,
            "total_jobs": 0,
            "status": "UNAVAILABLE",
            "error": reason,
        }
        
    # Zero-cost models (local/remote Ollama GPU, then free OpenRouter) always beat paid models.
    scored_candidates.sort(key=lambda x: (-x["cost_rank"], x["final_score"], -x.get("latency", 999.0)), reverse=True)
    return scored_candidates[0]


def print_stats(by_task: bool = False, provider: str = None):
    """Prints a formatted reliability leaderboard or task-breakdown."""
    conn = get_db()
    now = datetime.datetime.now().isoformat()
    
    if by_task:
        query = """
            SELECT model_name, provider, task_type,
                   COUNT(*) as jobs,
                   SUM(CASE WHEN status = 'SUCCESS' THEN 1 ELSE 0 END) as succ,
                   SUM(CASE WHEN is_rework = 1 THEN 1 ELSE 0 END) as reworks,
                   SUM(CASE WHEN status IN ('FAILED', 'REJECTED') THEN 1 ELSE 0 END) as fails,
                   ROUND(AVG(latency_s), 1) as avg_lat
            FROM job_history
        """
        params = []
        if provider:
            query += " WHERE provider = ?"
            params.append(provider)
        query += " GROUP BY model_name, task_type ORDER BY jobs DESC"
        rows = conn.execute(query, params).fetchall()
        header = f"{'MODEL':<42} {'PROVIDER':<12} {'TASK':<16} {'JOBS':<6} {'SUCCESS %':<10} {'REWORKS':<8} {'FAILS':<6} {'AVG LAT'}"
        print(header)
        print("-" * len(header))
        for r in rows:
            rate = round((r['succ'] / r['jobs']) * 100.0, 1) if r['jobs'] > 0 else 0.0
            print(f"{r['model_name']:<42} {r['provider']:<12} {r['task_type'] or 'general':<16} {r['jobs']:<6} {rate:<9.1f}% {r['reworks']:<8} {r['fails']:<6} {r['avg_lat']}s")
    else:
        query = "SELECT * FROM model_stats"
        params = []
        if provider:
            query += " WHERE provider = ?"
            params.append(provider)
        query += " ORDER BY total_jobs DESC"
        rows = conn.execute(query, params).fetchall()
        
        header = f"{'MODEL':<42} {'PROVIDER':<14} {'JOBS':<6} {'SCORE':<8} {'REWORKS':<8} {'REJECTS':<8} {'MED LAT':<9} {'STATUS'}"
        print(header)
        print("-" * len(header))
        
        probe = probe_ollama_hosts()
        installed_ollama = set(probe["discovered"].keys()) if probe["online_hosts"] else None
        offline_hosts = probe["offline_hosts"]
        has_openrouter = bool(get_openrouter_credentials().get("api_key"))
        lm_creds = get_lm_gateway_credentials()
        has_lm_gateway = bool(lm_creds.get("api_key") and lm_creds.get("base_url"))
        for r in rows:
            score = calculate_reliability_score(r)
            if r["provider"] == "ollama" and installed_ollama is None:
                status = "OFFLINE"
            elif r["provider"] == "ollama" and not _ollama_model_installed(r["model_name"], installed_ollama):
                status = "UNKNOWN_OFFLINE_HOST" if offline_hosts else "NOT_INSTALLED"
            elif r["provider"] == "openrouter" and not has_openrouter:
                status = "UNCONFIGURED"
            elif r["provider"] == "lm_gateway" and not has_lm_gateway:
                status = "UNCONFIGURED"
            elif r["cooldown_until"] and r["cooldown_until"] > now:
                status = "COOLING"
            else:
                status = "READY"
            print(f"{r['model_name']:<42} {r['provider']:<14} {r['total_jobs']:<6} {score:<7.1f}% {r['reworks']:<8} {r['rejects']:<8} {r['median_latency_s']:<8.1f}s {status}")
    conn.close()


def clear_cooldown(model_name: str = None):
    conn = get_db()
    with conn:
        if model_name and model_name != "all":
            conn.execute("UPDATE model_stats SET cooldown_until = NULL, consecutive_failures = 0 WHERE model_name = ?", (model_name,))
            print(f"Cleared cooldown for {model_name}")
        else:
            conn.execute("UPDATE model_stats SET cooldown_until = NULL, consecutive_failures = 0")
            print("Cleared cooldown for all models")
    conn.close()


DEFAULT_LOCAL_CODING_SYSTEM = (
    "You are an expert systems software engineer working on the Lab Manager fleet.\n"
    "CRITICAL CONSTRAINTS:\n"
    "1. SURGICAL DIFFS ONLY: Never output an entire multi-thousand line file. Never drop existing methods with placeholders like '... # rest of code'. Provide only the targeted replacement block or exact diff.\n"
    "2. STANDARD LIBRARY FIRST: Use only Python standard library modules unless external dependencies are explicitly verified in the prompt context. Never hallucinate uninstalled third-party libraries (e.g. httpx, pytesseract, pdf2image, sqlalchemy).\n"
    "3. EXACT SIGNATURES: Preserve all existing function and method signatures, kwargs, and return types precisely.\n"
    "4. NO PREAMBLE: Output only valid code/diffs directly without conversational filler or stream-of-consciousness explanation."
)

def dispatch_task(task_text: str, model_name: str = None, provider: str = None,
                  task_type: str = "general", system_prompt: str = None,
                  target_tier: int = None, escalate_from: str = None) -> dict:
    """Dispatches a task to the selected worker (Ollama GPU, Google, OpenRouter)."""
    if not model_name or not provider:
        best = select_best_worker(task_type, preferred_provider=provider, target_tier=target_tier, escalate_from=escalate_from)
        model_name = best["model_name"]
        provider = best["provider"]
        if not model_name:
            return {
                "job_id": f"job-{int(time.time()*1000)}",
                "model": None,
                "provider": provider,
                "duration_s": 0.0,
                "error": best.get("error", "No available worker model"),
                "status": "FAILED",
            }
        
    if not system_prompt:
        if task_type == "code_generation" and provider == "ollama":
            system = DEFAULT_LOCAL_CODING_SYSTEM
        else:
            system = "You are an expert systems software engineer. Provide exact, production-quality code diffs or solutions."
    else:
        system = system_prompt

    # Pre-flight guardrail against 600s timeout on local GPU
    if provider == "ollama" and task_type == "code_generation":
        if len(task_text) > 2500 and "SURGICAL" not in task_text.upper():
            task_text = (
                "[LOCAL GPU GUARD: SURGICAL DIFF MANDATE]\n"
                "Do NOT output the full file. Output ONLY the modified function(s) or replacement snippet.\n\n"
                + task_text
            )
    start = time.time()
    job_id = f"job-{int(start*1000)}"
    
    if provider == "ollama":
        base_host = resolve_ollama_host_for_model(model_name).rstrip("/")
        url = f"{base_host}/api/chat"
        # Make sure tag matches
        actual_model = model_name if ":" in model_name else f"{model_name}:latest"
        payload = {
            "model": actual_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": task_text}
            ],
            "stream": False,
            "think": False,
            "options": {"temperature": 0.1}
        }
        host_key = hashlib.sha1(base_host.encode("utf-8")).hexdigest()[:8]
        lock_file_path = f"/tmp/agy_ollama_gpu_{host_key}.lock"
        try:
            with open(ACTIVE_JOB_PATH, "w", encoding="utf-8") as f:
                json.dump({"job_id": job_id, "model": model_name, "provider": provider, "task_type": task_type, "timestamp": start}, f)
        except Exception:
            pass

        with open(lock_file_path, "w") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            try:
                req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=DEFAULT_LLM_TIMEOUT_S) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                    output = res.get("message", {}).get("content", "")
                    dur = round(time.time() - start, 2)
                    record_outcome(model_name, provider, "SUCCESS", job_id=job_id, task_type=task_type, latency_s=dur)
                    return {"job_id": job_id, "model": model_name, "provider": provider, "duration_s": dur, "output": output, "status": "SUCCESS"}
            except Exception as e:
                dur = round(time.time() - start, 2)
                record_outcome(model_name, provider, "FAILED", job_id=job_id, task_type=task_type, latency_s=dur, reviewer_feedback=str(e))
                return {"job_id": job_id, "model": model_name, "provider": provider, "duration_s": dur, "error": str(e), "status": "FAILED"}
            finally:
                fcntl.flock(lock_file, fcntl.LOCK_UN)
                try:
                    if os.path.exists(ACTIVE_JOB_PATH):
                        os.remove(ACTIVE_JOB_PATH)
                except Exception:
                    pass
    elif provider == "lm_gateway":
        creds = get_lm_gateway_credentials()
        api_key = creds.get("api_key")
        base_url = creds.get("base_url")
        if not api_key or not base_url:
            return {
                "job_id": job_id,
                "model": model_name,
                "provider": provider,
                "duration_s": 0.0,
                "error": f"Missing LM_API_KEY or lm_gateway base_url in env/{PROVIDERS_PATH}",
                "status": "FAILED",
            }
        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": task_text},
            ],
        }
        timeout_s = creds.get("timeout_s", DEFAULT_LLM_TIMEOUT_S)
        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
            with urllib.request.urlopen(req, timeout=timeout_s, context=_https_ssl_context()) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                output = res.get("choices", [{}])[0].get("message", {}).get("content", "")
                dur = round(time.time() - start, 2)
                record_outcome(model_name, provider, "SUCCESS", job_id=job_id, task_type=task_type, latency_s=dur)
                return {"job_id": job_id, "model": model_name, "provider": provider, "duration_s": dur, "output": output, "status": "SUCCESS"}
        except Exception as e:
            dur = round(time.time() - start, 2)
            record_outcome(model_name, provider, "FAILED", job_id=job_id, task_type=task_type, latency_s=dur, reviewer_feedback=str(e)[:500])
            return {"job_id": job_id, "model": model_name, "provider": provider, "duration_s": dur, "error": str(e), "status": "FAILED"}
    elif provider == "openrouter" or ":free" in model_name.lower():
        # Hard Invariant: Strictly FREE models only on OpenRouter (zero paid models)
        if ":free" not in model_name.lower():
            return {
                "job_id": job_id,
                "model": model_name,
                "provider": provider,
                "duration_s": 0.0,
                "error": f"[POLICY GUARD BLOCKED] Paid OpenRouter models are strictly forbidden. Only ':free' models may be dispatched. (Attempted: '{model_name}')",
                "status": "FAILED"
            }
        creds = get_openrouter_credentials()
        api_key = creds.get("api_key")
        base_url = creds.get("base_url", "https://openrouter.ai/api/v1")
        if not api_key:
            return {"job_id": job_id, "model": model_name, "provider": provider, "duration_s": 0.0, "error": f"Missing OpenRouter API key in {PROVIDERS_PATH}", "status": "FAILED"}

        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/lbockenstedt",
            "X-Title": "agy-router",
        }
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": task_text}
            ],
            "temperature": 0.1
        }
        try:
            with open(ACTIVE_JOB_PATH, "w", encoding="utf-8") as f:
                json.dump({"job_id": job_id, "model": model_name, "provider": provider, "task_type": task_type, "timestamp": start}, f)
        except Exception:
            pass

        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
            with urllib.request.urlopen(req, timeout=DEFAULT_LLM_TIMEOUT_S, context=_https_ssl_context()) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                output = res.get("choices", [{}])[0].get("message", {}).get("content", "")
                dur = round(time.time() - start, 2)
                record_outcome(model_name, provider, "SUCCESS", job_id=job_id, task_type=task_type, latency_s=dur)
                return {"job_id": job_id, "model": model_name, "provider": provider, "duration_s": dur, "output": output, "status": "SUCCESS"}
        except Exception as e:
            dur = round(time.time() - start, 2)
            err_str = str(e)
            record_outcome(model_name, provider, "FAILED", job_id=job_id, task_type=task_type, latency_s=dur, reviewer_feedback=err_str[:500])
            
            # Dynamic Fallback: if OpenRouter model hit rate limit (429), 5xx, 404, or timeout,
            # swap to the next best worker for this task type
            if any(code in err_str for code in ("429", "503", "502", "500", "404", "timed out", "timeout")):
                fallback = select_best_worker(task_type, preferred_provider="openrouter", target_tier=target_tier, exclude_model=model_name)
                fallback_model = fallback.get("model_name")
                if fallback_model and fallback_model != model_name and fallback.get("provider") == "openrouter" and ":free" in fallback_model.lower():
                    print(f"[OpenRouter Fallback] Model '{model_name}' failed ({err_str[:35]}...). Swapping to fallback model '{fallback_model}' for task '{task_type}'...")
                    payload["model"] = fallback_model
                    start_swap = time.time()
                    try:
                        req_swap = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
                        with urllib.request.urlopen(req_swap, timeout=DEFAULT_LLM_TIMEOUT_S, context=_https_ssl_context()) as resp_swap:
                            res_swap = json.loads(resp_swap.read().decode("utf-8"))
                            output_swap = res_swap.get("choices", [{}])[0].get("message", {}).get("content", "")
                            dur_swap = round(time.time() - start_swap, 2)
                            job_swap = f"{job_id}-swap"
                            record_outcome(fallback_model, provider, "SUCCESS", job_id=job_swap, task_type=task_type, latency_s=dur_swap)
                            return {
                                "job_id": job_swap,
                                "model": fallback_model,
                                "provider": provider,
                                "duration_s": dur_swap,
                                "output": output_swap,
                                "status": "SUCCESS",
                                "swapped_from": model_name
                            }
                    except Exception as e_swap:
                        dur_swap = round(time.time() - start_swap, 2)
                        record_outcome(fallback_model, provider, "FAILED", job_id=f"{job_id}-swap", task_type=task_type, latency_s=dur_swap, reviewer_feedback=str(e_swap)[:500])
            return {"job_id": job_id, "model": model_name, "provider": provider, "duration_s": dur, "error": str(e), "status": "FAILED"}
        finally:
            try:
                if os.path.exists(ACTIVE_JOB_PATH):
                    os.remove(ACTIVE_JOB_PATH)
            except Exception:
                pass
    elif provider in ("anthropic", "openai", "google", "agy") or any(k in model_name.lower() for k in ("claude", "opus", "sonnet", "gpt-oss", "gemini", "argon")):
        prompt = f"{system}\n\nTask:\n{task_text}"
        try:
            with open(ACTIVE_JOB_PATH, "w", encoding="utf-8") as f:
                json.dump({"job_id": job_id, "model": model_name, "provider": provider, "task_type": task_type, "timestamp": start}, f)
        except Exception:
            pass
        try:
            cmd = ["agy", "--dangerously-skip-permissions", "--model", model_name, "-p", prompt]
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=DEFAULT_LLM_TIMEOUT_S
            )
            dur = round(time.time() - start, 2)
            if res.returncode == 0:
                output = res.stdout.strip()
                record_outcome(model_name, provider, "SUCCESS", job_id=job_id, task_type=task_type, latency_s=dur)
                return {"job_id": job_id, "model": model_name, "provider": provider, "duration_s": dur, "output": output, "status": "SUCCESS"}
            else:
                err = (res.stderr or res.stdout).strip()
                record_outcome(model_name, provider, "FAILED", job_id=job_id, task_type=task_type, latency_s=dur, reviewer_feedback=err[:500])
                return {"job_id": job_id, "model": model_name, "provider": provider, "duration_s": dur, "error": err, "status": "FAILED"}
        except Exception as e:
            dur = round(time.time() - start, 2)
            record_outcome(model_name, provider, "FAILED", job_id=job_id, task_type=task_type, latency_s=dur, reviewer_feedback=str(e))
            return {"job_id": job_id, "model": model_name, "provider": provider, "duration_s": dur, "error": str(e), "status": "FAILED"}
        finally:
            try:
                if os.path.exists(ACTIVE_JOB_PATH):
                    os.remove(ACTIVE_JOB_PATH)
            except Exception:
                pass
    else:
        return {"error": f"Provider {provider} dispatch not implemented yet", "status": "FAILED"}


def main():
    parser = argparse.ArgumentParser(description="AGY Model Router & Reliability Registry")
    sub = parser.add_subparsers(dest="cmd")
    
    stats_p = sub.add_parser("stats", aliases=["status"], help="Print model reliability leaderboard")
    stats_p.add_argument("--by-task", action="store_true", help="Break down statistics by task type")
    stats_p.add_argument("--provider", default=None, help="Filter statistics by provider")
    
    select_p = sub.add_parser("select", help="Select best worker for a task")
    select_p.add_argument("--task", default="general", choices=["pr_fix", "code_generation", "review", "bug_hunt", "gather", "triage", "scout", "general", "log_filter", "message_filter", "filter", "classifier"])
    select_p.add_argument("--provider", default=None, help="Preferred provider")
    select_p.add_argument("--tier", type=int, choices=[1, 2, 3], default=None, help="Complexity tier (1=Fast/Lite, 2=Coding/GPU, 3=Frontier)")
    select_p.add_argument("--escalate-from", default=None, help="Model to escalate from (forces next tier and excludes model)")
    
    dispatch_p = sub.add_parser("dispatch", help="Dispatch task to worker")
    dispatch_p.add_argument("--task-file", default=None, help="Path to prompt/task spec file")
    dispatch_p.add_argument("--prompt", default=None, help="Inline prompt string")
    dispatch_p.add_argument("--model", default=None)
    dispatch_p.add_argument("--provider", default=None)
    dispatch_p.add_argument("--task-type", default="code_generation")
    dispatch_p.add_argument("--tier", type=int, choices=[1, 2, 3], default=None)
    dispatch_p.add_argument("--escalate-from", default=None)
    dispatch_p.add_argument("--system", default=None)
    
    record_p = sub.add_parser("record", help="Record task outcome")
    record_p.add_argument("--model", required=True)
    record_p.add_argument("--provider", required=True)
    record_p.add_argument("--status", required=True, choices=["SUCCESS", "REJECTED", "REWORK_REQUIRED", "FAILED"])
    record_p.add_argument("--job-id", default=None)
    record_p.add_argument("--task-type", default="general")
    record_p.add_argument("--repo", default=None)
    record_p.add_argument("--pr", type=int, default=None)
    record_p.add_argument("--rework", action="store_true", help="Flag if this run was a rework")
    record_p.add_argument("--feedback", default="")
    record_p.add_argument("--latency", type=float, default=0.0)
    
    cool_p = sub.add_parser("cooldown", help="Manage cooldowns")
    cool_p.add_argument("--clear", default="all", help="Model name or 'all'")
    
    guard_p = sub.add_parser("guard", help="Evaluate Coordinator guardrails and Two-Failure Rule")
    guard_p.add_argument("action", choices=["check", "status", "unlock", "reset"])
    guard_p.add_argument("--file", default=None, help="Target file path to check")

    sub.add_parser("hosts", help="List configured local/remote Ollama hosts and live models")
    sub.add_parser("seed", help="Seed baseline historical data")
    reset_p = sub.add_parser("reset", help="Reset reliability database and restore baseline scores")
    reset_p.add_argument("--local-only", action="store_true", help="Reset only local Ollama models")
    reset_p.add_argument("--all", action="store_true", help="Reset all models to baseline")
    recal_p = sub.add_parser("recalibrate", help="Recalibrate model statistics using a rolling window of recent jobs")
    recal_p.add_argument("--window", type=int, default=50, help="Window size of recent jobs to evaluate (default: 50)")
    
    args = parser.parse_args()
    seed_baseline_data()
    
    if args.cmd in ("stats", "status") or not args.cmd:
        print_stats(by_task=getattr(args, "by_task", False), provider=getattr(args, "provider", None))
    elif args.cmd == "select":
        best = select_best_worker(args.task, args.provider, target_tier=args.tier, escalate_from=args.escalate_from)
        print(json.dumps(best, indent=2))
    elif args.cmd == "dispatch":
        task_text = ""
        if args.task_file:
            with open(os.path.expanduser(args.task_file), "r", encoding="utf-8") as fh:
                task_text = fh.read()
        elif args.prompt:
            task_text = args.prompt
        else:
            print("Error: either --task-file or --prompt is required")
            sys.exit(1)
            
        res = dispatch_task(task_text, model_name=args.model, provider=args.provider,
                            task_type=args.task_type, system_prompt=args.system,
                            target_tier=args.tier, escalate_from=args.escalate_from)
        print(f"=== JOB {res.get('job_id')} ({res.get('model')} via {res.get('provider')} - {res.get('duration_s')}s) ===")
        print(res.get("output") or res.get("error"))
    elif args.cmd == "recalibrate":
        recalibrate_all_models(window_size=args.window)
        print_stats()
    elif args.cmd == "record":
        record_outcome(
            model_name=args.model,
            provider=args.provider,
            status=args.status,
            job_id=args.job_id,
            task_type=args.task_type,
            repo=args.repo,
            pr_number=args.pr,
            is_rework=args.rework,
            reviewer_feedback=args.feedback,
            latency_s=args.latency
        )
        print(f"Recorded outcome for {args.model}: status={args.status}")
    elif args.cmd == "guard":
        if args.action == "check":
            permitted, msg = check_guard(args.file)
            print(msg)
            if not permitted:
                sys.exit(1)
        elif args.action == "status":
            state = get_coordinator_state()
            active = os.path.exists(ACTIVE_JOB_PATH)
            print("Coordinator Guardrail Status:")
            print(f"  Consecutive Failures: {state.get('consecutive_failures', 0)}")
            print(f"  Remediation Unlocked (Two-Failure Rule): {state.get('remediation_unlocked', False)}")
            print(f"  Dispatched Worker Active: {active}")
        elif args.action == "unlock":
            state = get_coordinator_state()
            state["remediation_unlocked"] = True
            state["consecutive_failures"] = max(2, state.get("consecutive_failures", 0))
            set_coordinator_state(state)
            print("Coordinator Direct Remediation explicitly unlocked.")
        elif args.action == "reset":
            set_coordinator_state({"consecutive_failures": 0, "remediation_unlocked": False, "last_updated": time.time()})
            print("Coordinator guardrail reset to normal dispatched operation.")
    elif args.cmd == "cooldown":
        clear_cooldown(args.clear)
    elif args.cmd == "hosts":
        print_ollama_hosts()
    elif args.cmd == "seed":
        print("Database seeded successfully.")
    elif args.cmd == "reset":
        local_only = getattr(args, "local_only", False) and not getattr(args, "all", False)
        bak = reset_database(local_only=local_only)
        scope = "Local Ollama models" if local_only else "All models"
        print(f"Reliability database reset successfully ({scope}). Backup created at: {bak}")


if __name__ == "__main__":
    main()
