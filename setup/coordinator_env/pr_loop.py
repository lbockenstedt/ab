#!/usr/bin/env python3
"""App Builder PR Auto-Fix Loop for Antigravity (AGY).

Scans configured repositories for open PRs, parses App Builder's skeptical review
and state-logic panels for REJECT/DENY verdicts, extracts concrete citations,
penalizes failing models via the router, and generates fix specifications.

IMPORTANT: Only issues and PRs that have been DISPATCHED by the coordinator and have
failed the review process in App Builder are tracked and processed for automated remediation.
"""

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from typing import Optional, Tuple

DB_PATH = os.path.expanduser("~/.gemini/config/registry/reliability.db")
ROUTER_PATH = os.path.expanduser("~/.gemini/config/registry/router.py")
DEFAULT_REPOS = ["dns", "lm", "nw", "pxmx", "cs", "cppm", "netbox", "dhcp", "ab"]
OWNER = "lbockenstedt"


def get_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    with conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dispatched_prs (
                repo TEXT NOT NULL,
                pr_number INTEGER NOT NULL,
                model_name TEXT,
                description TEXT,
                dispatched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status TEXT DEFAULT 'ACTIVE',
                PRIMARY KEY (repo, pr_number)
            )
        """)
    return conn


def is_coordinator_dispatched(repo: str, pr_number: int) -> Tuple[bool, Optional[str]]:
    """Checks if a PR was dispatched/worked on by this coordinator."""
    repo_clean = repo.replace(f"{OWNER}/", "")
    conn = get_db()
    model = None
    found = False
    with conn:
        row = conn.execute("""
            SELECT model_name FROM dispatched_prs
            WHERE (repo = ? OR repo = ?) AND pr_number = ? AND status = 'ACTIVE'
        """, (repo, repo_clean, pr_number)).fetchone()
        if row:
            found = True
            model = row["model_name"]
            
        if not found:
            job_row = conn.execute("""
                SELECT model_name FROM job_history
                WHERE (repo = ? OR repo = ?) AND pr_number = ?
                ORDER BY created_at DESC LIMIT 1
            """, (repo, repo_clean, pr_number)).fetchone()
            if job_row:
                found = True
                model = job_row["model_name"]
    conn.close()
    return found, model


def track_dispatched_pr(repo: str, pr_number: int, model_name: str = None, desc: str = "") -> None:
    """Registers a PR as dispatched by this coordinator."""
    repo_clean = repo.replace(f"{OWNER}/", "")
    conn = get_db()
    with conn:
        conn.execute("""
            INSERT OR REPLACE INTO dispatched_prs (repo, pr_number, model_name, description, status)
            VALUES (?, ?, ?, ?, 'ACTIVE')
        """, (repo_clean, pr_number, model_name, desc))
    conn.close()


def untrack_dispatched_pr(repo: str, pr_number: int) -> None:
    """Removes or closes a tracked PR."""
    repo_clean = repo.replace(f"{OWNER}/", "")
    conn = get_db()
    with conn:
        conn.execute("""
            UPDATE dispatched_prs SET status = 'CLOSED'
            WHERE (repo = ? OR repo = ?) AND pr_number = ?
        """, (repo, repo_clean, pr_number))
    conn.close()


def list_dispatched_prs() -> list:
    """Returns list of all active coordinator-dispatched PRs."""
    conn = get_db()
    with conn:
        rows = conn.execute("""
            SELECT repo, pr_number, model_name, description, dispatched_at, status 
            FROM dispatched_prs WHERE status = 'ACTIVE'
            ORDER BY dispatched_at DESC
        """).fetchall()
        return [dict(r) for r in rows]


def run_cmd(cmd: list) -> Tuple[int, str, str]:
    """Runs a shell command and returns (code, stdout, stderr)."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except Exception as e:
        return 1, "", str(e)


def scan_open_prs(repos: list = None) -> list:
    """Scans repositories for open PRs."""
    if not repos:
        repos = DEFAULT_REPOS
        
    found_prs = []
    for repo in repos:
        repo_full = f"{OWNER}/{repo}" if "/" not in repo else repo
        code, out, _ = run_cmd(["gh", "pr", "list", "--repo", repo_full, "--state", "open", "--json", "number,title,headRefName,url"])
        if code == 0 and out:
            try:
                prs = json.loads(out)
                for p in prs:
                    p["repo"] = repo_full
                    found_prs.append(p)
            except Exception:
                pass
    return found_prs


def parse_pr_feedback(repo: str, pr_number: int) -> dict:
    """Extracts App Builder skeptical review and state-logic panel feedback."""
    repo_full = f"{OWNER}/{repo}" if "/" not in repo else repo
    code, out, err = run_cmd(["gh", "pr", "view", str(pr_number), "--repo", repo_full, "--comments"])
    
    if code != 0:
        return {"error": f"Failed to fetch PR comments: {err}", "rejected": False}
        
    result = {
        "repo": repo_full,
        "pr_number": pr_number,
        "rejected": False,
        "skeptical_verdict": "UNKNOWN",
        "state_logic_verdict": "UNKNOWN",
        "concerns": [],
        "raw_text": ""
    }
    
    has_deny = False
    
    if "### 🧠 Skeptical review (panel)" in out or "### 🔀 State-logic / control-flow review (panel)" in out:
        result["raw_text"] = out
        
        # Check Skeptical Review
        if "### 🧠 Skeptical review (panel)" in out:
            skep_section = out.split("### 🧠 Skeptical review (panel)")[1]
            if "### " in skep_section:
                skep_section = skep_section.split("### ")[0]
                
            if re.search(r'Recommendation:\s*\*{0,2}\s*DENY', skep_section, re.I) or "Reject" in skep_section:
                has_deny = True
                result["skeptical_verdict"] = "DENY"
            elif re.search(r'Recommendation:\s*\*{0,2}\s*APPROVE', skep_section, re.I):
                result["skeptical_verdict"] = "APPROVE"
                
        # Check State-Logic Review
        if "### 🔀 State-logic / control-flow review (panel)" in out:
            state_section = out.split("### 🔀 State-logic / control-flow review (panel)")[1]
            if "### " in state_section:
                state_section = state_section.split("### ")[0]
                
            if re.search(r'Recommendation:\s*\*{0,2}\s*DENY', state_section, re.I) or "Reject" in state_section:
                has_deny = True
                result["state_logic_verdict"] = "DENY"
            elif re.search(r'Recommendation:\s*\*{0,2}\s*APPROVE', state_section, re.I):
                result["state_logic_verdict"] = "APPROVE"
                
        # Extract concrete bullet points / concerns
        lines = out.splitlines()
        capturing = False
        current_concern = []
        
        for line in lines:
            if "#### Reviewer detail" in line or "#### ⚠️ Concerns" in line:
                capturing = True
                continue
            if capturing and line.startswith("### "):
                capturing = False
                if current_concern:
                    result["concerns"].append("\n".join(current_concern).strip())
                    current_concern = []
                continue
                
            if capturing:
                if line.strip().startswith("• ") or line.strip().startswith("- "):
                    if current_concern:
                        result["concerns"].append("\n".join(current_concern).strip())
                        current_concern = []
                if line.strip():
                    current_concern.append(line.strip())
                    
        if current_concern:
            result["concerns"].append("\n".join(current_concern).strip())
            
    result["rejected"] = has_deny
    return result


def generate_fix_spec(repo: str, pr_number: int) -> str:
    """Builds a standalone, cited worker specification to fix a rejected PR."""
    repo_full = f"{OWNER}/{repo}" if "/" not in repo else repo
    feedback = parse_pr_feedback(repo, pr_number)
    
    if not feedback.get("rejected"):
        return f"PR #{pr_number} on {repo_full} is not currently rejected."
        
    code, pr_json, _ = run_cmd(["gh", "pr", "view", str(pr_number), "--repo", repo_full, "--json", "title,headRefName,baseRefName,body"])
    pr_meta = json.loads(pr_json) if code == 0 else {}
    
    spec = []
    spec.append(f"# TASK: Auto-Fix Rejected PR #{pr_number} in {repo_full}")
    spec.append(f"**PR Title**: {pr_meta.get('title', 'Unknown')}")
    spec.append(f"**Head Branch**: `{pr_meta.get('headRefName', 'dev')}`")
    spec.append(f"**Base Branch**: `{pr_meta.get('baseRefName', 'dev')}`")
    spec.append("")
    spec.append("## App Builder Reviewer Verdicts")
    spec.append(f"- **Skeptical Review**: {feedback['skeptical_verdict']}")
    spec.append(f"- **State-Logic Review**: {feedback['state_logic_verdict']}")
    spec.append("")
    spec.append("## Concrete Defects & Concerns")
    for i, c in enumerate(feedback["concerns"], 1):
        spec.append(f"### Defect {i}")
        spec.append(c)
        spec.append("")
        
    spec.append("## Fix Instructions")
    spec.append("1. Read the referenced files and examine the exact lines cited above.")
    spec.append("2. Correct syntax errors, dead/unreachable code, and state conflations.")
    spec.append("3. Verify that changes match the PR requirements and pass tests.")
    spec.append("4. Do not remove documentation or mangle unrelated functions.")
    
    return "\n".join(spec)


def trigger_rework_loop(repo: str, pr_number: int, author_model: str = None) -> dict:
    """Penalizes the previous model if known, selects the next best worker, and outputs spec."""
    dispatched, recorded_model = is_coordinator_dispatched(repo, pr_number)
    effective_model = author_model or recorded_model

    if not dispatched and not author_model:
        return {
            "status": "SKIPPED",
            "message": f"PR #{pr_number} in {repo} was not dispatched by this coordinator. Automated rework skipped."
        }

    feedback = parse_pr_feedback(repo, pr_number)
    if not feedback.get("rejected"):
        return {"status": "NO_ACTION", "message": "PR is clean or approved."}
        
    # 1. Penalize author model if recorded
    if effective_model:
        run_cmd([
            "python3", ROUTER_PATH, "record",
            "--model", effective_model,
            "--provider", "auto",
            "--status", "REWORK_REQUIRED",
            "--repo", repo,
            "--pr", str(pr_number),
            "--rework",
            "--feedback", f"Skeptical: {feedback['skeptical_verdict']}, StateLogic: {feedback['state_logic_verdict']}"
        ])
        
    # 2. Select best replacement worker (automatically escalate to higher tier)
    select_cmd = ["python3", ROUTER_PATH, "select", "--task", "pr_fix"]
    if effective_model:
        select_cmd.extend(["--escalate-from", effective_model])
    code, best_json, _ = run_cmd(select_cmd)
    best_worker = json.loads(best_json) if code == 0 else {"model_name": "gemini-3.8-pro", "provider": "google", "tier": 3}
    
    # 3. Generate spec
    spec = generate_fix_spec(repo, pr_number)
    
    return {
        "status": "REWORK_DISPATCHED",
        "repo": repo,
        "pr_number": pr_number,
        "selected_worker": best_worker,
        "fix_spec": spec
    }


def main():
    parser = argparse.ArgumentParser(description="App Builder PR Auto-Fix Loop")
    sub = parser.add_subparsers(dest="cmd")
    
    scan_p = sub.add_parser("scan", help="Scan open PRs across fleet")
    scan_p.add_argument("--repos", nargs="*", default=DEFAULT_REPOS)
    scan_p.add_argument("--all", action="store_true", help="Show all PRs including external")
    
    review_p = sub.add_parser("review", help="Parse feedback for a specific PR")
    review_p.add_argument("repo")
    review_p.add_argument("pr", type=int)
    
    spec_p = sub.add_parser("spec", help="Generate fix spec for a rejected PR")
    spec_p.add_argument("repo")
    spec_p.add_argument("pr", type=int)
    
    fix_p = sub.add_parser("trigger-rework", help="Penalize model and prepare rework dispatch")
    fix_p.add_argument("repo")
    fix_p.add_argument("pr", type=int)
    fix_p.add_argument("--author-model", default=None)

    track_p = sub.add_parser("track", help="Register a PR as dispatched by coordinator")
    track_p.add_argument("repo")
    track_p.add_argument("pr", type=int)
    track_p.add_argument("--model", default="qwen3.5-35b-a3b-coding-nvfp4-256k-auto")
    track_p.add_argument("--desc", default="")

    untrack_p = sub.add_parser("untrack", help="Unregister a tracked PR")
    untrack_p.add_argument("repo")
    untrack_p.add_argument("pr", type=int)

    sub.add_parser("list-tracked", help="List all coordinator-dispatched PRs")
    
    args = parser.parse_args()
    
    if args.cmd == "scan" or not args.cmd:
        prs = scan_open_prs(args.repos if hasattr(args, "repos") and args.repos else DEFAULT_REPOS)
        print(f"Scanned {len(prs)} open PR(s) across fleet:")
        rejected_list = []
        for p in prs:
            dispatched, author_model = is_coordinator_dispatched(p["repo"], p["number"])
            fb = parse_pr_feedback(p["repo"], p["number"])
            status_icon = "🔴 REJECTED" if fb["rejected"] else "🟢 IN REVIEW / OK"
            
            badge = f"[DISPATCHED by {author_model or 'coordinator'}]" if dispatched else "[EXTERNAL]"
            print(f"  {badge:<32} [{p['repo']} #{p['number']}] {p['title']} ({p['headRefName']}) -> {status_icon}")
            
            if fb["rejected"]:
                if dispatched:
                    print(f"     ⚠️ DISPATCHED PR FAILURE! Skeptical: {fb['skeptical_verdict']} | StateLogic: {fb['state_logic_verdict']}")
                    print(f"     {len(fb['concerns'])} concern(s) extracted.")
                    rejected_list.append(f"⚠️ App Builder Alert: Dispatched [{p['repo']} #{p['number']}] is REJECTED ({len(fb['concerns'])} defects cited). Run pr-fix-loop to remediate.")
                else:
                    print(f"     ℹ️ Ignored: PR not dispatched by coordinator (external author).")
        
        cache_file = os.path.expanduser("~/.gemini/config/skills/pr-fix-loop/active_rejected.txt")
        if rejected_list:
            with open(cache_file, "w") as f:
                f.write("\n".join(rejected_list) + "\n")
        elif os.path.exists(cache_file):
            os.remove(cache_file)

    elif args.cmd == "track":
        track_dispatched_pr(args.repo, args.pr, args.model, args.desc)
        print(f"Tracked {args.repo} #{args.pr} as coordinator-dispatched (model: {args.model}).")

    elif args.cmd == "untrack":
        untrack_dispatched_pr(args.repo, args.pr)
        print(f"Untracked {args.repo} #{args.pr}.")

    elif args.cmd == "list-tracked":
        tracked = list_dispatched_prs()
        print(f"Coordinator-dispatched PRs ({len(tracked)} active):")
        for t in tracked:
            print(f"  - [{t['repo']} #{t['pr_number']}] (Model: {t['model_name']}) Dispatched: {t['dispatched_at']}")

    elif args.cmd == "review":
        fb = parse_pr_feedback(args.repo, args.pr)
        print(json.dumps(fb, indent=2))
    elif args.cmd == "spec":
        print(generate_fix_spec(args.repo, args.pr))
    elif args.cmd == "trigger-rework":
        res = trigger_rework_loop(args.repo, args.pr, args.author_model)
        print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
