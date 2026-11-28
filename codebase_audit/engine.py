"""Core Audit Engine for App Builder.

Coordinates AST slicing, multi-node dispatch, finding recording, and report generation.
"""

import datetime
import json
import logging
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional

try:
    from .audit_db import init_db, record_finding
    from .config import DEFAULT_DB_PATH, DEFAULT_MODEL, DEFAULT_NODES, DEFAULT_REPORTS_DIR
    from .dispatcher import MultiNodeDispatcher
    from .panels import security, security_av2, skeptical, state_logic
    from .slicer import CodeSlice, slice_repository
except (ImportError, ValueError):
    PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
    PARENT_DIR = os.path.dirname(PACKAGE_DIR)
    if PARENT_DIR not in sys.path:
        sys.path.insert(0, PARENT_DIR)
    from codebase_audit.audit_db import init_db, record_finding
    from codebase_audit.config import DEFAULT_DB_PATH, DEFAULT_MODEL, DEFAULT_NODES, DEFAULT_REPORTS_DIR
    from codebase_audit.dispatcher import MultiNodeDispatcher
    from codebase_audit.panels import security, security_av2, skeptical, state_logic
    from codebase_audit.slicer import CodeSlice, slice_repository

logger = logging.getLogger("codebase_audit.engine")

PANEL_REGISTRY = {
    "security": security,
    "security_av2": security_av2,
    "skeptical": skeptical,
    "state_logic": state_logic,
}


def parse_json_response(raw_resp: str) -> Dict[str, Any]:
    text = raw_resp.strip()
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        text = match.group(1).strip()
    try:
        return json.loads(text)
    except Exception:
        first = text.find("{")
        last = text.rfind("}")
        if first != -1 and last != -1 and last > first:
            try:
                return json.loads(text[first:last + 1])
            except Exception:
                pass
    return {"verdict": "CLEAN", "findings": []}


def audit_repository(repo_path: str,
                     panels: Optional[List[str]] = None,
                     nodes: Optional[List[str]] = None,
                     model: str = DEFAULT_MODEL,
                     db_path: str = DEFAULT_DB_PATH,
                     reports_dir: str = DEFAULT_REPORTS_DIR) -> Dict[str, Any]:
    """Runs a distributed multi-panel audit on a repository."""
    init_db(db_path)
    os.makedirs(reports_dir, exist_ok=True)
    if panels is None:
        panels = ["security", "security_av2"]
    if nodes is None:
        nodes = DEFAULT_NODES

    repo_name = os.path.basename(os.path.abspath(repo_path))
    dispatcher = MultiNodeDispatcher(nodes=nodes, model=model)

    print(f"\n=== App Builder Codebase Audit: {repo_name} ===")
    print(f"Target Nodes: {', '.join(nodes)}")
    print(f"Model: {model}")
    print(f"Panels: {', '.join(panels)}")

    slices = slice_repository(repo_path)
    print(f"Extracted {len(slices)} AST slices from {repo_name}\n")

    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    report_file = os.path.join(reports_dir, f"audit_{repo_name}_{timestamp}.md")

    all_findings = []
    clean_count = 0
    flagged_count = 0

    t_start = time.time()
    for p_name in panels:
        p_module = PANEL_REGISTRY.get(p_name)
        if not p_module:
            print(f"Warning: Unknown panel {p_name}")
            continue

        print(f"--- Running Panel: {p_name} ---")
        for idx, s in enumerate(slices, 1):
            user_prompt = p_module.build_user_prompt(s)
            t0 = time.time()
            try:
                raw_resp = dispatcher.query(p_module.SYSTEM_PROMPT, user_prompt)
                parsed = parse_json_response(raw_resp)
                elapsed = time.time() - t0
                findings = parsed.get("findings", [])

                if parsed.get("verdict") == "FLAGGED" and findings:
                    flagged_count += 1
                    print(f"[{idx}/{len(slices)}] {s.slice_id} ... FLAGGED ({len(findings)} findings) in {elapsed:.1f}s")
                    for f in findings:
                        f["panel"] = p_name
                        f["repo"] = s.repo
                        f["file_path"] = s.file_path
                        all_findings.append(f)

                        record_finding(
                            repo=s.repo,
                            file_path=s.file_path,
                            start_line=int(f.get("line_start") or s.start_line),
                            end_line=int(f.get("line_end") or s.end_line),
                            function_name=f.get("function_name") or s.name,
                            panel=p_name,
                            severity=f.get("severity", "MEDIUM"),
                            title=f.get("title", f"{p_name} Finding"),
                            description=f.get("description", ""),
                            code_content=s.content,
                            db_path=db_path
                        )
                else:
                    clean_count += 1
                    print(f"[{idx}/{len(slices)}] {s.slice_id} ... CLEAN in {elapsed:.1f}s")
            except Exception as e:
                print(f"[{idx}/{len(slices)}] {s.slice_id} ... ERROR ({str(e)[:40]})")

    total_time = time.time() - t_start

    # Generate Markdown Report
    with open(report_file, "w", encoding="utf-8") as f:
        f.write(f"# Codebase Audit Report: {repo_name}\n\n")
        f.write(f"- **Generated:** {datetime.datetime.now().isoformat()}\n")
        f.write(f"- **Model:** `{model}` on `{len(nodes)}` node(s)\n")
        f.write(f"- **Slices:** {len(slices)} | **Clean:** {clean_count} | **Flagged:** {flagged_count}\n")
        f.write(f"- **Total Findings:** {len(all_findings)}\n\n")

        if all_findings:
            f.write(f"## Findings Summary\n\n")
            f.write(f"| Severity | Panel | Location | Title |\n")
            f.write(f"| :--- | :--- | :--- | :--- |\n")
            for fnd in all_findings:
                sev = fnd.get("severity", "MEDIUM")
                p = fnd.get("panel", "")
                loc = f"{fnd.get('file_path')}:{fnd.get('line_start')}-{fnd.get('line_end')}"
                title = fnd.get("title", "")
                f.write(f"| **{sev}** | `{p}` | `{loc}` | {title} |\n")

    print(f"\nAudit complete in {total_time:.1f}s. Report: {report_file}")
    return {"total_slices": len(slices), "findings": len(all_findings), "report": report_file}
