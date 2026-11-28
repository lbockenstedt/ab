"""Unified CLI interface for App Builder Codebase Audit Engine."""

import argparse
import json
import os
import subprocess
import sys

# Support running directly as script or as imported module
try:
    from .audit_db import export_db, init_db, list_findings, mute_finding, seed_db, unmute_finding
    from .config import DEFAULT_DB_PATH, DEFAULT_MODEL, DEFAULT_NODES, SIZING_METRICS_PATH
    from .engine import audit_repository
    from .scenarios import ALL_SCENARIOS
except (ImportError, ValueError):
    PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
    PARENT_DIR = os.path.dirname(PACKAGE_DIR)
    if PARENT_DIR not in sys.path:
        sys.path.insert(0, PARENT_DIR)
    from codebase_audit.audit_db import export_db, init_db, list_findings, mute_finding, seed_db, unmute_finding
    from codebase_audit.config import DEFAULT_DB_PATH, DEFAULT_MODEL, DEFAULT_NODES, SIZING_METRICS_PATH
    from codebase_audit.engine import audit_repository
    from codebase_audit.scenarios import ALL_SCENARIOS


def cmd_run(args):
    repo_path = os.path.abspath(args.repo)
    panels = [p.strip() for p in args.panels.split(",")] if args.panels else None
    nodes = [n.strip() for n in args.nodes.split(",")] if args.nodes else None
    audit_repository(
        repo_path=repo_path,
        panels=panels,
        nodes=nodes,
        model=args.model or DEFAULT_MODEL,
        db_path=args.db or DEFAULT_DB_PATH
    )


def cmd_test(args):
    """Runs the deterministic 0ms boundary test suite."""
    test_dir = os.path.join(os.path.dirname(__file__), "boundary_tests")
    cmd = [sys.executable, "-m", "pytest", test_dir, "-v"]
    if args.filter:
        cmd.extend(["-k", args.filter])
    sys.exit(subprocess.call(cmd))


def cmd_scenarios(args):
    """Lists registered attack scenarios."""
    if getattr(args, "json", False):
        print(json.dumps([s.__dict__ for s in ALL_SCENARIOS], indent=2))
        return

    print("\n=== Registered Repeatable Attack Scenarios ===")
    print(f"{'ID':<8} | {'Vector':<6} | {'Status':<14} | {'Title'}")
    print("-" * 75)
    for s in ALL_SCENARIOS:
        print(f"{s.scenario_id:<8} | {s.vector_id:<6} | {s.status:<14} | {s.title}")
    print()


def cmd_findings(args):
    """Lists findings from audit.db."""
    findings = list_findings(repo=args.repo, status=args.status, db_path=args.db or DEFAULT_DB_PATH)
    if getattr(args, "json", False):
        print(json.dumps(findings, indent=2))
        return

    print(f"\n=== Audit Database Findings ({len(findings)}) ===")
    print(f"{'ID':<5} | {'Sev':<8} | {'Repo':<8} | {'Status':<8} | {'Title'}")
    print("-" * 75)
    for f in findings:
        print(f"{f['id']:<5} | {f['severity']:<8} | {f['repo']:<8} | {f['status']:<8} | {f['title']}")
    print()


def cmd_seed(args):
    """Seeds the database from bundled data files."""
    scenarios, findings = seed_db(db_path=args.db or DEFAULT_DB_PATH, force=args.force)
    print(f"Database seeded: {scenarios} scenarios, {findings} findings.")


def cmd_export(args):
    """Exports the database to bundled JSON data files."""
    scenarios, findings = export_db(db_path=args.db or DEFAULT_DB_PATH, target_dir=args.target_dir)
    print(f"Database exported: {scenarios} scenarios, {findings} findings.")


def cmd_sizing(args):
    """Displays fleet slice sizing metrics and context headroom rules."""
    if os.path.exists(SIZING_METRICS_PATH):
        with open(SIZING_METRICS_PATH, "r") as f:
            data = json.load(f)
        if getattr(args, "json", False):
            print(json.dumps(data, indent=2))
            return

        print("\n=== Measured Fleet Slice Sizing Distribution ===")
        print(f"{'Percentile':<12} | {'Lines':<8} | {'Chars':<10} | {'Tokens':<10} | {'Content'}")
        print("-" * 75)
        for p in data["slice_percentiles"]:
            print(f"{p['percentile'] + ' (' + p['label'] + ')':<12} | {str(p['source_lines']) + ' lines':<8} | {str(p['total_characters']) + ' chars':<10} | {'~' + str(p['approximate_tokens']) + ' tok':<10} | {p['typical_content']}")

        lim = data["slice_generation_limits"]
        print(f"\n• Slice Line Cap: {lim['max_lines_per_slice']} lines | System Prompt Overhead: ~{lim['system_prompt_overhead_chars']} chars (~{lim['system_prompt_overhead_tokens']} tokens)")
        print(f"• Total Avg Payload: ~{lim['total_average_payload_chars']} chars (~{lim['total_average_payload_tokens']} tokens) | Output Cap: {lim['model_output_limit_tokens']} tokens")

        bud = data["pr_review_panel_budgets"]
        print(f"\n=== App Builder PR Review Panel Budgets (ab/pr_review.py) ===")
        print(f"• Per-File Patch Cap: {bud['panel_patch_chars']} chars (~{bud['panel_patch_tokens_approx']} tokens) | PR Diff Budget: {bud['panel_diff_chars']} chars (~{bud['panel_diff_tokens_approx']} tokens)")
        print(f"• Max Files: {bud['panel_max_files']} | Metadata Body Context: {bud['pr_body_metadata_chars']} chars")

        ctx = data["local_model_context_window"]
        inv = ctx["context_headroom_invariant"]
        print(f"\n=== Local Model Context Window (num_ctx) & Headroom Invariant ===")
        print(f"• num_ctx: {ctx['num_ctx']} tokens (~{ctx['num_ctx_chars_approx']}+ chars) [Ollama default: {ctx['default_ollama_unconfigured']}]")
        print(f"• Average Slice Utilization: {inv['average_slice_utilization_percent']}% | PR Diff Max Utilization: {inv['max_pr_diff_utilization_percent']}%")
        print(f"• Invariant: All payloads utilize <{inv['max_allowed_utilization_percent']}% of context window -> {inv['target_prompt_recall']} prompt recall.\n")
    else:
        print(f"Sizing metrics file not found at {SIZING_METRICS_PATH}")


def cmd_mute(args):
    mute_finding(code_hash=args.hash, title=args.title, reason=args.reason, db_path=args.db or DEFAULT_DB_PATH)
    print(f"Muted finding {args.hash} ({args.title}): {args.reason}")


def cmd_unmute(args):
    unmute_finding(code_hash=args.hash, db_path=args.db or DEFAULT_DB_PATH)
    print(f"Unmuted finding {args.hash}")


def main():
    parser = argparse.ArgumentParser(prog="codebase-audit", description="App Builder Codebase Audit Engine")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # run
    p_run = subparsers.add_parser("run", help="Run AST audit against a repository")
    p_run.add_argument("--repo", required=True, help="Path to repository")
    p_run.add_argument("--panels", help="Comma-separated panel names (security, security_av2, skeptical, state_logic)")
    p_run.add_argument("--nodes", help="Comma-separated Ollama node endpoints")
    p_run.add_argument("--model", help="Model name on Ollama nodes")
    p_run.add_argument("--db", help="Path to audit.db")
    p_run.set_defaults(func=cmd_run)

    # test
    p_test = subparsers.add_parser("test", help="Run deterministic boundary tests")
    p_test.add_argument("-k", "--filter", help="Pytest filter expression")
    p_test.set_defaults(func=cmd_test)

    # scenarios
    p_scenarios = subparsers.add_parser("scenarios", help="List registered attack scenarios")
    p_scenarios.add_argument("--json", action="store_true", help="Output as JSON")
    p_scenarios.set_defaults(func=cmd_scenarios)

    # findings
    p_findings = subparsers.add_parser("findings", help="List findings from database")
    p_findings.add_argument("--repo", help="Filter by repository")
    p_findings.add_argument("--status", help="Filter by status (OPEN, MUTED, RESOLVED)")
    p_findings.add_argument("--db", help="Path to audit.db")
    p_findings.add_argument("--json", action="store_true", help="Output as JSON")
    p_findings.set_defaults(func=cmd_findings)

    # seed
    p_seed = subparsers.add_parser("seed", help="Seed database from data/ JSON files")
    p_seed.add_argument("--db", help="Path to audit.db")
    p_seed.add_argument("--force", action="store_true", help="Force overwrite existing records")
    p_seed.set_defaults(func=cmd_seed)

    # export
    p_export = subparsers.add_parser("export", help="Export database to data/ JSON files")
    p_export.add_argument("--db", help="Path to audit.db")
    p_export.add_argument("--target-dir", help="Target directory for JSON exports")
    p_export.set_defaults(func=cmd_export)

    # sizing
    p_sizing = subparsers.add_parser("sizing", help="Display fleet slice sizing and context headroom rules")
    p_sizing.add_argument("--json", action="store_true", help="Output as JSON")
    p_sizing.set_defaults(func=cmd_sizing)

    # mute / unmute
    p_mute = subparsers.add_parser("mute", help="Mute a finding by code hash")
    p_mute.add_argument("--hash", required=True, help="Code hash")
    p_mute.add_argument("--title", required=True, help="Finding title")
    p_mute.add_argument("--reason", required=True, help="Mute justification")
    p_mute.add_argument("--db", help="Path to audit.db")
    p_mute.set_defaults(func=cmd_mute)

    p_unmute = subparsers.add_parser("unmute", help="Unmute a finding by code hash")
    p_unmute.add_argument("--hash", required=True, help="Code hash")
    p_unmute.add_argument("--db", help="Path to audit.db")
    p_unmute.set_defaults(func=cmd_unmute)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
