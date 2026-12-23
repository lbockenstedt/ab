#!/usr/bin/env python3
"""Standalone AppBuilder (LM-AB) autonomous fix-pipeline monitor & remediator.

Runs outside Antigravity (0 AGY tokens) using serialized Azure run-command
probes, GitHub CLI backlog/PR checks, and remote LLM classification
(`nvidia`, `openrouter`, `lm`, `ollama-remote`).

End Goal: Keep `LM-AB` healthy and unblocked so it autonomously fixes all
open backlog issues (including the 100+ open issues across `lm` and monitored
repos), automatically dispatching scoped `--build --branch` fixes when `BREAKAGE`
or prolonged backlog stagnation occurs.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATE_DIR = Path("/tmp/ab_monitor")
LOCK_PATH = STATE_DIR / "az_probe.lock"
PROBE_SCRIPT_PATH = STATE_DIR / "probe.sh"
PROMPT_PATH = STATE_DIR / "last_prompt.txt"
DIAG_TASK_PATH = STATE_DIR / "diag_task.txt"
LATEST_JSON_PATH = STATE_DIR / "latest.json"
LATEST_MD_PATH = STATE_DIR / "latest.md"
MONITOR_LOG_PATH = STATE_DIR / "monitor.log"
STATE_JSON_PATH = STATE_DIR / "state.json"
PID_PATH = STATE_DIR / "monitor.pid"

PRIMARY_AZ = Path("/Users/lbockenstedt/azure-cli-venv/bin/az")
FALLBACK_AZ = Path("/Users/lbockenstedt/vscode/ab/venv/bin/az")
ROUTER_PY = Path(os.path.expanduser("~/.config/ai-routing/router.py"))
ASK_LOCAL_BIN = Path(os.path.expanduser("~/.config/ai-routing/bin/ask-local"))
AB_REPO_DIR = Path("/Users/lbockenstedt/vscode/ab")

RESOURCE_GROUP = "LM"
VM_NAME = "LM-AB"
DIAG_COOLDOWN_SECONDS = 7200  # 2 hours

REMOTE_PROVIDERS: list[tuple[str, str, str]] = [
    ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b", "scout"),
    ("openrouter", "nvidia/nemotron-3.5-super-vl:free", "scout"),
    ("lm", "task:scout", "scout"),
    ("ollama-remote", "qwen3.8:27b-mlx", "scout"),
]

# Coding-capable models on ollama-remote (172.16.1.103), tried in priority order
# by the remediator. .103's model set changes; a single hardcoded model rots and
# silently breaks every dispatch (qwen3.6:35b-a3b-coding was removed and every
# auto-remediation failed with "model not found"). Try each until one is accepted.
OLLAMA_REMOTE_CODING_MODELS: list[str] = [
    "qwen3.8-27b-64k:latest",
    "qwen3.8:27b-mlx",
    "gemma4:12b",
]

VALID_STATUSES = {"PROGRESS", "HEALTHY_IDLE", "BREAKAGE", "OBSERVABILITY_ERROR"}

DNS_OR_TRANSIENT_PATTERNS = (
    "SERVFAIL",
    "NameResolutionError",
    "Temporary failure in name resolution",
    "Failed to resolve",
    "Max retries exceeded",
    "ConnectionError",
    "ConnectTimeoutError",
    "ReadTimeoutError",
    "timed out",
)

AUTH_ERROR_PATTERNS = (
    "az login",
    "AADSTS",
    "AuthenticationFailed",
    "AuthorizationFailed",
    "does not have authorization",
    "No subscription found",
    "Please run 'az login'",
)

STOP_REQUESTED = False


def _handle_signal(signum: int, _frame: Any) -> None:
    """Handle SIGTERM/SIGINT cleanly so the daemon removes its PID file."""
    global STOP_REQUESTED
    STOP_REQUESTED = True


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S %Z").strip()


def _atomic_write_text(path: Path, content: str) -> None:
    """Write text atomically via a temp sibling file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


def _load_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return dict(default)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else dict(default)
    except Exception:
        return dict(default)


def _sanitize_text(text: str) -> str:
    """Redact accidental secret-like values if any ever appeared in CLI output."""
    redacted = re.sub(
        r"(?i)(token|secret|password|api[_-]?key|authorization)\s*[:=]\s*['\"]?[^\s'\";]+",
        r"\1=<REDACTED>",
        text,
    )
    redacted = re.sub(r"sk-[A-Za-z0-9_-]{16,}", "<REDACTED_KEY>", redacted)
    redacted = re.sub(r"ghp_[A-Za-z0-9]{20,}", "<REDACTED_GH_TOKEN>", redacted)
    return redacted


def _resolve_az_binaries() -> list[Path]:
    bins: list[Path] = []
    for candidate in (PRIMARY_AZ, FALLBACK_AZ):
        if candidate.exists() and os.access(candidate, os.X_OK):
            bins.append(candidate)
    return bins


def _build_probe_script(lookback_minutes: int) -> str:
    """Generate the VM shell probe script based on AB_FIX_PIPELINE_STATUS.md."""
    lookback = max(5, int(lookback_minutes))
    return f"""#!/bin/bash
set +e
LOG=/var/log/ab.log
SINCE=$(date -d '{lookback} minutes ago' '+%Y-%m-%d %H:%M')
echo "SINCE=$SINCE SERVER_NOW=$(date '+%Y-%m-%d %H:%M:%S %Z')"
echo "=== MIRROR ==="
echo "HEAD=$(git -C /opt/ab rev-parse --short HEAD 2>/dev/null || echo unknown) ACTIVE=$(systemctl is-active ab.service 2>/dev/null || echo unknown)"
echo "=== LAST TIMESTAMPED LINE ==="
grep -E '^2026-' "$LOG" 2>/dev/null | tail -1 | cut -c1-200
echo "=== ERRORS ==="
ERR_COUNT=$(grep -E '^2026-' "$LOG" 2>/dev/null | awk -v s="$SINCE" '$0 >= s' | grep -cE ' - ERROR - |Traceback')
echo "ERROR_COUNT=$ERR_COUNT"
grep -E '^2026-' "$LOG" 2>/dev/null | awk -v s="$SINCE" '$0 >= s' | grep -E ' - ERROR - |Traceback' | tail -15 | cut -c1-220
echo "=== FIX / PR / INTEGRATION ACTIVITY ==="
grep -E '^2026-' "$LOG" 2>/dev/null | awk -v s="$SINCE" '$0 >= s' | grep -iE 'Starting fix|Completed fix|Fix Attempt|PR #|Created new PR|Integrated|merged into dev|pushed|fix_engine|verdict|APPROVE|REJECT|DENY|Task started|Task completed' | tail -20 | cut -c1-200
echo "=== POOL OUTCOMES ==="
grep -E '^2026-' "$LOG" 2>/dev/null | awk -v s="$SINCE" '$0 >= s' | grep -oE 'task=[a-z_]+ outcome=[a-z]+' | sort | uniq -c
grep -E '^2026-' "$LOG" 2>/dev/null | awk -v s="$SINCE" '$0 >= s' | grep -E 'Pool |lm_pool|pool task|HELP_ASK|deadline|timed out' | tail -15 | cut -c1-200
echo "=== LAST 10 NON-NOISE LINES ==="
grep -E '^2026-' "$LOG" 2>/dev/null | grep -vE 'Update deferred: fix work is active|Checking for self-updates|Connectivity Check|pool progress|completion diagnostics' | tail -10 | cut -c1-200
"""


def _parse_probe_fields(raw_output: str) -> dict[str, Any]:
    """Extract structured mirror/error fields deterministically from probe text."""
    head = "unknown"
    active = "unknown"
    server_now = ""
    since = ""
    error_count = 0
    last_line = ""

    m_since = re.search(r"SINCE=([0-9-]+ [0-9:]+)\s+SERVER_NOW=(.+)", raw_output)
    if m_since:
        since = m_since.group(1).strip()
        server_now = m_since.group(2).strip()

    m_mirror = re.search(r"HEAD=(\S+)\s+ACTIVE=(\S+)", raw_output)
    if m_mirror:
        head = m_mirror.group(1).strip()
        active = m_mirror.group(2).strip()

    m_err = re.search(r"ERROR_COUNT=(\d+)", raw_output)
    if m_err:
        error_count = int(m_err.group(1))

    last_section = re.search(
        r"=== LAST TIMESTAMPED LINE ===\n(.*?)\n=== ERRORS ===",
        raw_output,
        re.DOTALL,
    )
    if last_section:
        last_line = last_section.group(1).strip()

    return {
        "since": since,
        "server_now": server_now,
        "head": head,
        "service_active": active,
        "error_count": error_count,
        "last_timestamped_line": last_line,
    }


def _extract_az_stdout(tsv_output: str) -> str:
    """Trim Azure RunShellScript wrapper headers while keeping our markers."""
    text = tsv_output.replace("\r\n", "\n").strip()
    m_start = re.search(r"SINCE=\d{4}-\d{2}-\d{2}", text)
    if m_start:
        text = text[m_start.start():]
    m_stderr = re.search(r"\n\[stderr\]\s*$", text)
    if m_stderr:
        text = text[:m_stderr.start()]
    return text.strip()


def run_azure_probe(lookback_minutes: int) -> dict[str, Any]:
    """Serialize via flock and execute one az vm run-command invoke on LM-AB."""
    az_bins = _resolve_az_binaries()
    if not az_bins:
        return {
            "ok": False,
            "error_type": "CONFIG_ERROR",
            "error": f"Neither {PRIMARY_AZ} nor {FALLBACK_AZ} is executable.",
            "raw": "",
            "fields": {},
        }

    probe_text = _build_probe_script(lookback_minutes)
    _atomic_write_text(PROBE_SCRIPT_PATH, probe_text)

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOCK_PATH, "w", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            last_error = ""
            error_type = "OBSERVABILITY_ERROR"
            for az_bin in az_bins:
                cmd = [
                    str(az_bin),
                    "vm",
                    "run-command",
                    "invoke",
                    "-g",
                    RESOURCE_GROUP,
                    "-n",
                    VM_NAME,
                    "--command-id",
                    "RunShellScript",
                    "--scripts",
                    f"@{PROBE_SCRIPT_PATH}",
                    "--query",
                    "value[].message",
                    "-o",
                    "tsv",
                ]
                try:
                    proc = subprocess.run(
                        cmd,
                        capture_output=True,
                        text=True,
                        timeout=180,
                        check=False,
                    )
                except subprocess.TimeoutExpired:
                    last_error = f"az timed out after 180s ({az_bin})"
                    error_type = "OBSERVABILITY_ERROR"
                    continue
                except Exception as exc:
                    last_error = f"az execution error ({az_bin}): {exc}"
                    error_type = "OBSERVABILITY_ERROR"
                    continue

                combined = _sanitize_text(
                    f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
                )
                if proc.returncode == 0 and "=== MIRROR ===" in combined:
                    cleaned = _extract_az_stdout(combined)
                    return {
                        "ok": True,
                        "az_bin": str(az_bin),
                        "error_type": None,
                        "error": None,
                        "raw": cleaned,
                        "fields": _parse_probe_fields(cleaned),
                    }

                last_error = combined[-1500:] if combined else f"rc={proc.returncode}"
                if any(p in combined for p in AUTH_ERROR_PATTERNS):
                    error_type = "AUTH_ERROR"
                    break
                if any(p in combined for p in DNS_OR_TRANSIENT_PATTERNS):
                    error_type = "OBSERVABILITY_ERROR"
                    continue

            return {
                "ok": False,
                "error_type": error_type,
                "error": last_error or "Unknown Azure probe failure",
                "raw": "",
                "fields": {},
            }
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


def _run_gh(args: list[str], timeout: int = 30) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        out = _sanitize_text((proc.stdout or "").strip())
        err = _sanitize_text((proc.stderr or "").strip())
        if proc.returncode == 0:
            return True, out
        return False, err or out or f"gh exited {proc.returncode}"
    except Exception as exc:
        return False, str(exc)


def collect_github_snapshot() -> dict[str, Any]:
    """Gather read-only PR, open issue count, and dev HEAD info from GitHub."""
    snap: dict[str, Any] = {"errors": []}

    for key, repo, state, limit, fields in (
        ("ab_open_prs", "lbockenstedt/ab", "open", "15", "number,title,headRefName,updatedAt"),
        ("lm_open_prs", "lbockenstedt/lm", "open", "15", "number,title,headRefName,updatedAt"),
        ("lm_merged_prs", "lbockenstedt/lm", "merged", "5", "number,title,mergedAt"),
    ):
        ok, res = _run_gh(
            ["pr", "list", "-R", repo, "--state", state, "--limit", limit, "--json", fields]
        )
        if ok:
            try:
                snap[key] = json.loads(res or "[]")
            except json.JSONDecodeError:
                snap[key] = []
                snap["errors"].append(f"{key}: invalid JSON")
        else:
            snap[key] = None
            snap["errors"].append(f"{key}: {res[:180]}")

    ok, count_str = _run_gh(
        ["api", "search/issues?q=repo:lbockenstedt/lm+type:issue+state:open", "--jq", ".total_count"]
    )
    if ok and count_str.isdigit():
        snap["lm_open_issues_count"] = int(count_str)
    else:
        snap["lm_open_issues_count"] = None
        if not ok:
            snap["errors"].append(f"lm_open_issues_count: {count_str[:180]}")

    ok_all, all_count_str = _run_gh(
        ["api", "search/issues?q=user:lbockenstedt+type:issue+state:open", "--jq", ".total_count"]
    )
    if ok_all and all_count_str.isdigit():
        snap["total_open_issues_count"] = int(all_count_str)
    else:
        snap["total_open_issues_count"] = None
        if not ok_all:
            snap["errors"].append(f"total_open_issues_count: {all_count_str[:180]}")

    for repo_key, repo in (("lm_dev_head", "lbockenstedt/lm"), ("ab_dev_head", "lbockenstedt/ab")):
        ok, head_line = _run_gh(
            [
                "api",
                f"repos/{repo}/commits/dev",
                "--jq",
                r'"\(.sha[0:7]) \(.commit.committer.date) \(.commit.message | split("\n")[0])"',
            ]
        )
        snap[repo_key] = head_line if ok else None
        if not ok:
            snap["errors"].append(f"{repo_key}: {head_line[:180]}")

    return snap


def _build_llm_prompt(probe: dict[str, Any], github: dict[str, Any]) -> str:
    """Build compact prompt embedding AB_FIX_PIPELINE_STATUS.md noise/classification rules."""
    gh_summary = json.dumps(github, indent=2)[:2800]
    probe_text = (probe.get("raw") or probe.get("error") or "")[:5500]
    return f"""You are monitoring the AppBuilder (LM-AB) autonomous issue-fixing pipeline.
End Goal: AppBuilder must autonomously resolve all backlog issues (including 100+ open issues across `lm` and monitored repos) without stalls, deadlocks, or broken self-updates.
Classify the current tick strictly using the telemetry below and return ONLY valid JSON.

Classification rules:
- PROGRESS: Active fix work, PRs opened/pushed/merged, review-panel verdicts, tasks starting/completing, or recent `dev` commits/merges with healthy `ab.service` (active) and no sustained blocking errors.
- HEALTHY_IDLE: `ab.service` is `active`, no real breakage errors, idle/waiting or polling between fixes.
- BREAKAGE: `ab.service` is NOT `active` (inactive/failed/unknown when probe succeeded), sustained blocking errors/tracebacks, proxy/LLM deadline loops stopping all fixes, or repeated crashes.
- OBSERVABILITY_ERROR: Azure run-command / DNS (`172.16.1.1` SERVFAIL) / network timeout prevented reading `LM-AB` cleanly (not proven AB breakage).

Expected/ignorable noise (do NOT count as BREAKAGE):
- `"Update deferred: fix work is active"`
- `_review_ladder: no candidate found for frontier model...`
- Occasional `HELP_ASK failed`
- Known pre-existing stuck issue `lm:2509` (`test_json_recursion_bomb_handling`) unless it loops endlessly blocking everything else.

Probe succeeded: {probe.get("ok")}
Probe error_type: {probe.get("error_type")}
Parsed fields: {json.dumps(probe.get("fields", {}))}

=== VM PROBE OUTPUT ===
{probe_text}

=== GITHUB SNAPSHOT ===
{gh_summary}

Respond with ONLY one compact JSON object (no markdown commentary outside JSON, under 1500 chars) matching this exact schema:
{{
  "status": "PROGRESS" | "HEALTHY_IDLE" | "BREAKAGE" | "OBSERVABILITY_ERROR",
  "headline": "concise 1-sentence summary",
  "bullets": ["short fact 1", "short fact 2", "short fact 3"],
  "action_needed": "none" or short description of problem
}}
"""


def _parse_router_output(stdout: str) -> tuple[bool, str, str]:
    """Extract body from router.py dispatch output and detect transport/provider failures."""
    text = (stdout or "").strip()
    if not text:
        return False, "empty output", ""

    lines = text.splitlines()
    if lines and lines[0].startswith("=== JOB "):
        body = "\n".join(lines[1:]).strip()
    else:
        body = text

    if not body or body == "None":
        return False, "no response body", ""

    lower = body.lower()
    failure_prefixes = (
        "error:",
        "http ",
        "traceback",
        "connectionerror",
        "readtimeout",
        "router dispatch failed",
    )
    if any(lower.startswith(prefix) for prefix in failure_prefixes):
        return False, body[:300], ""

    return True, "", body


def _parse_llm_json(raw_body: str) -> dict[str, Any] | None:
    """Strip optional code fences and extract the first JSON object from LLM text."""
    cleaned = raw_body.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    for candidate in (cleaned,):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict) and obj.get("status") in VALID_STATUSES:
                return obj
        except json.JSONDecodeError:
            pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(cleaned[start : end + 1])
            if isinstance(obj, dict) and obj.get("status") in VALID_STATUSES:
                return obj
        except json.JSONDecodeError:
            return None
    return None


def _deterministic_fallback_classification(
    probe: dict[str, Any], github: dict[str, Any], llm_error: str
) -> dict[str, Any]:
    """Fallback classifier used only if remote LLM JSON parsing fails."""
    if not probe.get("ok"):
        err_type = probe.get("error_type") or "OBSERVABILITY_ERROR"
        status = "BREAKAGE" if err_type == "CONFIG_ERROR" else "OBSERVABILITY_ERROR"
        return {
            "status": status,
            "headline": f"Azure probe failed ({err_type}); remote LLM fallback unavailable ({llm_error[:80]}).",
            "bullets": [f"Probe error: {(probe.get('error') or '')[:180]}"],
            "action_needed": "Verify Azure CLI / DNS / remote LLM connectivity.",
        }

    fields = probe.get("fields") or {}
    active = fields.get("service_active", "unknown")
    err_count = int(fields.get("error_count", 0) or 0)
    raw = probe.get("raw") or ""

    if active != "active":
        status = "BREAKAGE"
        headline = f"ab.service is {active} on LM-AB (HEAD {fields.get('head', 'unknown')})."
        action = f"Inspect ab.service on LM-AB ({active})."
    elif err_count > 5:
        status = "BREAKAGE"
        headline = f"ab.service active (HEAD {fields.get('head')}) with {err_count} errors in window."
        action = "Inspect recent ERROR lines in /var/log/ab.log."
    elif any(k in raw for k in ("Starting fix", "Completed fix", "Created new PR", "PR #", "Task completed")):
        status = "PROGRESS"
        headline = f"ab.service active (HEAD {fields.get('head')}) with recent fix/task activity."
        action = "none"
    else:
        status = "HEALTHY_IDLE"
        headline = f"ab.service active (HEAD {fields.get('head')}) with {err_count} errors."
        action = "none"

    return {
        "status": status,
        "headline": headline,
        "bullets": [
            f"HEAD={fields.get('head')} ACTIVE={active} ERROR_COUNT={err_count}",
            f"lm open issues={github.get('lm_open_issues_count')}, ab open PRs={len(github.get('ab_open_prs') or [])}, lm open PRs={len(github.get('lm_open_prs') or [])}",
        ],
        "action_needed": action,
    }


def classify_with_remote_llm(
    probe: dict[str, Any], github: dict[str, Any]
) -> tuple[dict[str, Any], str, str, list[str]]:
    """Dispatch classification strictly to remote providers via router.py."""
    prompt = _build_llm_prompt(probe, github)
    _atomic_write_text(PROMPT_PATH, prompt)

    attempts_errors: list[str] = []
    if not ROUTER_PY.exists():
        err = f"Missing router at {ROUTER_PY}"
        return _deterministic_fallback_classification(probe, github, err), "deterministic-fallback", "none", [err]

    for provider, model, task_type in REMOTE_PROVIDERS:
        cmd = [
            sys.executable,
            str(ROUTER_PY),
            "dispatch",
            "--provider",
            provider,
            "--model",
            model,
            "--task-type",
            task_type,
            "--task-file",
            str(PROMPT_PATH),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired:
            attempts_errors.append(f"{provider}/{model}: timed out after 120s")
            continue
        except Exception as exc:
            attempts_errors.append(f"{provider}/{model}: {exc}")
            continue

        if proc.returncode != 0:
            attempts_errors.append(
                f"{provider}/{model}: rc={proc.returncode} {(proc.stderr or proc.stdout or '')[:160]}"
            )
            continue

        ok, parse_err, body = _parse_router_output(proc.stdout)
        if not ok:
            attempts_errors.append(f"{provider}/{model}: {parse_err}")
            continue

        parsed = _parse_llm_json(body)
        if parsed is not None:
            return parsed, provider, model, attempts_errors

        attempts_errors.append(f"{provider}/{model}: non-JSON LLM reply ({body[:140]})")

    joined = "; ".join(attempts_errors)
    return _deterministic_fallback_classification(probe, github, joined), "deterministic-fallback", "none", attempts_errors


def _notify_macos(title: str, message: str) -> None:
    try:
        safe_title = title.replace('"', "'")[:80]
        safe_msg = message.replace('"', "'")[:200]
        subprocess.run(
            ["osascript", "-e", f'display notification "{safe_msg}" with title "{safe_title}"'],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception:
        pass


def _is_job_active(job_id: str) -> bool:
    """Return True if an ask-local job is still queued or running."""
    if not job_id or not ASK_LOCAL_BIN.exists():
        return False
    try:
        proc = subprocess.run(
            [str(ASK_LOCAL_BIN), "status", job_id],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        out = (proc.stdout or "").lower()
        return any(tok in out for tok in ("running", "queued", "pending"))
    except Exception:
        return False


def _update_backlog_state(
    classification: dict[str, Any], github: dict[str, Any]
) -> tuple[dict[str, Any], bool]:
    """Track net open-issue reduction across ticks and detect stalls when issues aren't closing."""
    state = _load_json(
        STATE_JSON_PATH,
        {
            "last_diag_epoch": 0,
            "stagnant_ticks": 0,
            "last_lm_open_issues": None,
            "last_total_open_issues": None,
            "last_lm_merged_pr": None,
            "active_remediation_job": "",
        },
    )
    status = classification.get("status")
    lm_open = github.get("lm_open_issues_count")
    total_open = github.get("total_open_issues_count")
    backlog = total_open if total_open is not None else (lm_open or 0)

    merged_prs = github.get("lm_merged_prs") or []
    latest_merged_pr = merged_prs[0].get("number") if merged_prs else None
    prev_merged_pr = state.get("last_lm_merged_pr")
    pr_merged = (
        latest_merged_pr is not None
        and prev_merged_pr is not None
        and latest_merged_pr != prev_merged_pr
    )

    prev_lm = state.get("last_lm_open_issues")
    prev_total = state.get("last_total_open_issues")
    issue_dropped = (
        (prev_lm is not None and lm_open is not None and lm_open < prev_lm)
        or (prev_total is not None and total_open is not None and total_open < prev_total)
        or pr_merged
    )

    if issue_dropped:
        state["stagnant_ticks"] = 0
    elif backlog >= 10 and status in ("PROGRESS", "HEALTHY_IDLE", "BREAKAGE"):
        # RepoScan/LogAnalysis alone must not mask failure to close open issues.
        state["stagnant_ticks"] = int(state.get("stagnant_ticks", 0) or 0) + 1

    if lm_open is not None:
        state["last_lm_open_issues"] = lm_open
    if total_open is not None:
        state["last_total_open_issues"] = total_open
    if latest_merged_pr is not None:
        state["last_lm_merged_pr"] = latest_merged_pr

    _atomic_write_text(STATE_JSON_PATH, json.dumps(state, indent=2))
    stalled = int(state.get("stagnant_ticks", 0) or 0) >= 3 and backlog >= 10
    return state, stalled


def _maybe_trigger_autonomous_remediation(
    classification: dict[str, Any],
    probe: dict[str, Any],
    github: dict[str, Any],
    state: dict[str, Any],
    stalled: bool,
    no_auto_fix: bool,
) -> str | None:
    """On BREAKAGE or prolonged backlog stall, dispatch a scoped --build --branch fix job."""
    status = classification.get("status")
    if no_auto_fix or (status != "BREAKAGE" and not stalled):
        return None
    if not ASK_LOCAL_BIN.exists() or not AB_REPO_DIR.exists():
        return None

    active_job = str(state.get("active_remediation_job") or "").strip()
    if active_job and _is_job_active(active_job):
        return f"in_flight:{active_job}"

    now_epoch = int(time.time())
    last_diag = int(state.get("last_diag_epoch", 0) or 0)
    if now_epoch - last_diag < DIAG_COOLDOWN_SECONDS:
        return f"skipped (cooldown {DIAG_COOLDOWN_SECONDS - (now_epoch - last_diag)}s remaining)"

    trigger_reason = (
        "BREAKAGE"
        if status == "BREAKAGE"
        else f"BACKLOG_NOT_CLOSING (stagnant_ticks={state.get('stagnant_ticks')}, lm_open={github.get('lm_open_issues_count')}, total_open={github.get('total_open_issues_count')})"
    )
    lm_open = github.get("lm_open_issues_count")
    total_open = github.get("total_open_issues_count")

    diag_spec = f"""Autonomous AppBuilder (LM-AB) remediation triggered ({trigger_reason}) at {_local_now_str()}.

END GOAL:
AppBuilder (`LM-AB`) must autonomously fix and CLOSE ALL open backlog issues — including the 100+ open issues across `lm` (open={lm_open}) and all `lbockenstedt/*` repos (total open={total_open}) — without stalling, getting stuck on unmerged PRs, or failing to close resolved issues.

CURRENT SYMPTOM:
- Status: {status}
- Headline: {classification.get('headline')}
- Action Needed: {classification.get('action_needed')}
- Open AB PRs: {json.dumps(github.get('ab_open_prs') or [])[:1200]}
- Open LM PRs: {json.dumps(github.get('lm_open_prs') or [])[:800]}

PROBE EXCERPT:
{(probe.get('raw') or probe.get('error') or '')[:3500]}

YOUR TASK IN /Users/lbockenstedt/vscode/ab:
1. Diagnose WHY AppBuilder cannot close the open issues (check issue-selection/skip logic, PR merge/close blockers, review-panel deadlocks, `Update deferred`, `HELP_ASK` timeouts, or missing AB capabilities/tools).
2. Enhance or update AppBuilder's code/abilities in `/Users/lbockenstedt/vscode/ab` on your branch so AB can autonomously resolve and close these blocked issues (never hand-edit `VERSION`, never touch `.env`/secrets).
3. Verify your changes with `python3 -m py_compile` and targeted `pytest` tests in `/Users/lbockenstedt/vscode/ab`.
4. If tests pass and `git diff` is clean and minimal, commit your enhancement on the feature branch, push it, and open a PR against `dev` (`gh pr create --base dev ...`).
5. Return a concise summary of root cause, enhanced AB capabilities, test results, and PR URL.
"""
    _atomic_write_text(DIAG_TASK_PATH, diag_spec)

    # Try each coding-capable .103 model in priority order; skip any that is no
    # longer present ("not found") instead of failing the whole dispatch on one
    # rotting hardcoded model.
    last_err = ""
    for model in OLLAMA_REMOTE_CODING_MODELS:
        try:
            proc = subprocess.run(
                [
                    str(ASK_LOCAL_BIN),
                    "submit",
                    "--provider",
                    "ollama-remote",
                    "--model",
                    model,
                    "--build",
                    "--branch",
                    "--dir",
                    str(AB_REPO_DIR),
                    "--task-file",
                    str(DIAG_TASK_PATH),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except Exception as exc:
            last_err = f"{model}: {exc}"
            continue
        output = _sanitize_text((proc.stdout or proc.stderr or "").strip())
        low = output.lower()
        if proc.returncode != 0 or "not found" in low or "no model" in low:
            last_err = f"{model}: rc={proc.returncode} {output[:160]}"
            continue
        m_id = re.search(r"(job[_-]?[A-Za-z0-9_-]+|[a-f0-9]{8,})", output)
        job_info = m_id.group(1) if m_id else output.splitlines()[0][:120]
        state["last_diag_epoch"] = now_epoch
        state["last_diag_job"] = job_info
        state["active_remediation_job"] = job_info
        state["last_remediation_reason"] = trigger_reason
        _atomic_write_text(STATE_JSON_PATH, json.dumps(state, indent=2))
        return job_info
    return f"submit_failed: no coding model available on ollama-remote ({last_err[:200]})"


def _render_markdown(record: dict[str, Any]) -> str:
    cls = record["classification"]
    fields = record.get("probe_fields") or {}
    gh = record.get("github") or {}
    lines = [
        f"# AB Pipeline Monitor — {cls.get('status')}",
        "",
        f"- **Checked (Local):** {record['checked_at_local']} ({record['checked_at_utc']})",
        f"- **Remote Classifier:** `{record['llm_provider']}` / `{record['llm_model']}` (0 AGY tokens)",
        f"- **LM-AB Mirror:** `HEAD={fields.get('head', 'unknown')}` | `ab.service={fields.get('service_active', 'unknown')}` | `SERVER_NOW={fields.get('server_now', 'n/a')}`",
        f"- **Window Errors (`>= {fields.get('since', 'n/a')}`):** `{fields.get('error_count', 'n/a')}`",
        f"- **GitHub Snapshot:** `total_open_issues={gh.get('total_open_issues_count')}`, `lm_open_issues={gh.get('lm_open_issues_count')}`, `ab_open_prs={len(gh.get('ab_open_prs') or [])}`, `lm_open_prs={len(gh.get('lm_open_prs') or [])}`",
        f"- **Stagnant Ticks:** `{record.get('stagnant_ticks', 0)}` (stalled=`{record.get('stalled', False)}`)",
        f"- **lm dev HEAD:** `{gh.get('lm_dev_head')}`",
        f"- **ab dev HEAD:** `{gh.get('ab_dev_head')}`",
        "",
        f"## Headline",
        f"{cls.get('headline', '')}",
        "",
        "## Key Findings",
    ]
    for bullet in cls.get("bullets") or []:
        lines.append(f"- {bullet}")
    lines.extend(["", f"**Action Needed:** {cls.get('action_needed', 'none')}"])

    if record.get("diagnosis_job"):
        lines.append(f"**Auto-Diagnosis (read-only ollama-remote):** `{record['diagnosis_job']}`")
    if record.get("llm_fallback_notes"):
        lines.append(f"**Fallback Notes:** {'; '.join(record['llm_fallback_notes'])}")

    lines.extend(
        [
            "",
            "## Raw Probe Output",
            "```text",
            record.get("probe_raw") or record.get("probe_error") or "(empty)",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def run_tick(lookback_minutes: int, no_auto_diagnose: bool) -> dict[str, Any]:
    """Execute one complete monitor tick and persist latest.json, latest.md, monitor.log."""
    probe = run_azure_probe(lookback_minutes)
    github = collect_github_snapshot()
    cls, provider, model, fallback_notes = classify_with_remote_llm(probe, github)
    state, stalled = _update_backlog_state(cls, github)

    diag_job = _maybe_trigger_autonomous_remediation(
        cls, probe, github, state, stalled, no_auto_diagnose
    )
    if cls.get("status") == "BREAKAGE":
        _notify_macos("AB Pipeline Breakage", cls.get("headline", "Breakage detected on LM-AB"))
    elif stalled:
        _notify_macos(
            "AB Pipeline Stalled",
            f"Backlog stalled ({state.get('stagnant_ticks')} ticks, open={github.get('total_open_issues_count')})",
        )

    record = {
        "checked_at_utc": _utc_now_iso(),
        "checked_at_local": _local_now_str(),
        "lookback_minutes": lookback_minutes,
        "probe_ok": probe.get("ok"),
        "probe_error_type": probe.get("error_type"),
        "probe_error": _sanitize_text(probe.get("error") or ""),
        "probe_fields": probe.get("fields") or {},
        "probe_raw": _sanitize_text(probe.get("raw") or ""),
        "github": github,
        "classification": cls,
        "stagnant_ticks": state.get("stagnant_ticks", 0),
        "stalled": stalled,
        "llm_provider": provider,
        "llm_model": model,
        "llm_fallback_notes": fallback_notes,
        "diagnosis_job": diag_job,
    }

    _atomic_write_text(LATEST_JSON_PATH, json.dumps(record, indent=2))
    _atomic_write_text(LATEST_MD_PATH, _render_markdown(record))

    fields = probe.get("fields") or {}
    log_line = (
        f"[{record['checked_at_local']}] status={cls.get('status')} "
        f"provider={provider}/{model} head={fields.get('head', 'unknown')} "
        f"active={fields.get('service_active', 'unknown')} "
        f"errors={fields.get('error_count', 'n/a')} "
        f"headline={cls.get('headline', '').replace(chr(10), ' ')}"
    )
    if diag_job:
        log_line += f" diag={diag_job}"
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(MONITOR_LOG_PATH, "a", encoding="utf-8") as log_fh:
        log_fh.write(log_line + "\n")

    return record


def _check_and_write_pid() -> None:
    """Prevent duplicate daemons by inspecting monitor.pid."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if PID_PATH.exists():
        try:
            old_pid = int(PID_PATH.read_text(encoding="utf-8").strip())
            if old_pid != os.getpid():
                os.kill(old_pid, 0)
                raise SystemExit(
                    f"AB pipeline monitor daemon already running with PID {old_pid}. "
                    f"Stop it first via: kill {old_pid}"
                )
        except ProcessLookupError:
            pass
        except ValueError:
            pass
    _atomic_write_text(PID_PATH, str(os.getpid()) + "\n")


def _cleanup_pid() -> None:
    try:
        if PID_PATH.exists() and PID_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PID_PATH.unlink()
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Remote-LLM AppBuilder (LM-AB) pipeline monitor.")
    parser.add_argument("--once", action="store_true", help="Run one tick and exit.")
    parser.add_argument("--interval", type=int, default=1800, help="Loop interval in seconds (default: 1800).")
    parser.add_argument("--lookback-minutes", type=int, default=45, help="Server log lookback window (default: 45).")
    parser.add_argument("--skip-initial", action="store_true", help="Sleep --interval before first daemon tick.")
    parser.add_argument("--no-auto-diagnose", action="store_true", help="Disable read-only ask-local diagnosis on BREAKAGE.")
    args = parser.parse_args()

    if not _resolve_az_binaries():
        print(f"Fatal: Azure CLI not found at {PRIMARY_AZ} or {FALLBACK_AZ}", file=sys.stderr)
        return 1

    if args.once:
        record = run_tick(args.lookback_minutes, args.no_auto_diagnose)
        print(
            f"{record['classification']['status']} | "
            f"{record['llm_provider']}/{record['llm_model']} | "
            f"{record['classification']['headline']}"
        )
        return 1 if record.get("probe_error_type") == "CONFIG_ERROR" else 0

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    _check_and_write_pid()

    try:
        first_iter = True
        while not STOP_REQUESTED:
            if first_iter and args.skip_initial:
                first_iter = False
            else:
                first_iter = False
                try:
                    record = run_tick(args.lookback_minutes, args.no_auto_diagnose)
                    print(
                        f"[{_local_now_str()}] {record['classification']['status']} "
                        f"via {record['llm_provider']}",
                        flush=True,
                    )
                except Exception as exc:
                    with open(MONITOR_LOG_PATH, "a", encoding="utf-8") as log_fh:
                        log_fh.write(f"[{_local_now_str()}] status=MONITOR_EXCEPTION err={exc}\n")

            slept = 0
            interval = max(60, int(args.interval))
            while slept < interval and not STOP_REQUESTED:
                step = min(5, interval - slept)
                time.sleep(step)
                slept += step
    finally:
        _cleanup_pid()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
