"""Database manager for Codebase Audit findings, muting, and attack scenarios."""

import datetime
import hashlib
import json
import os
import sqlite3
import sys
from typing import Dict, List, Optional, Tuple

try:
    from .config import DATA_DIR, DEFAULT_DB_PATH, LOCAL_DB_PATH
except (ImportError, ValueError):
    PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
    PARENT_DIR = os.path.dirname(PACKAGE_DIR)
    if PARENT_DIR not in sys.path:
        sys.path.insert(0, PARENT_DIR)
    from codebase_audit.config import DATA_DIR, DEFAULT_DB_PATH, LOCAL_DB_PATH


def compute_code_hash(code_content: str) -> str:
    normalized = "\n".join(line.rstrip() for line in code_content.strip().splitlines() if line.strip())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def get_db(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _create_tables(conn: sqlite3.Connection):
    """Creates tables and indexes if they do not exist."""
    with conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS findings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                repo TEXT NOT NULL,
                file_path TEXT NOT NULL,
                start_line INTEGER NOT NULL,
                end_line INTEGER NOT NULL,
                function_name TEXT,
                panel TEXT NOT NULL,
                severity TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN',
                mute_reason TEXT,
                muted_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                remediated_in_pr INTEGER,
                remediated_at TEXT,
                github_issue_url TEXT
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_findings_repo ON findings(repo);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_findings_status ON findings(status);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_findings_hash ON findings(code_hash);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_findings_panel ON findings(panel);")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS muted_findings (
                code_hash TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                reason TEXT NOT NULL,
                muted_by TEXT NOT NULL,
                muted_at TEXT NOT NULL
            );
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS attack_scenarios (
                scenario_id TEXT PRIMARY KEY,
                vector_id TEXT NOT NULL,
                title TEXT NOT NULL,
                adversary_goal TEXT NOT NULL,
                attack_mechanic TEXT NOT NULL,
                defensive_invariant TEXT NOT NULL,
                target_files TEXT NOT NULL,
                test_command TEXT,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_scenarios_vector ON attack_scenarios(vector_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_scenarios_status ON attack_scenarios(status);")


def init_db(db_path: str = DEFAULT_DB_PATH):
    """Initializes findings, mutes, and attack_scenarios tables, auto-seeding if empty."""
    conn = get_db(db_path)
    _create_tables(conn)
    # Auto-seed if the database is newly created or empty
    seed_db(db_path, force=False)


def seed_db(db_path: str = DEFAULT_DB_PATH, force: bool = False) -> Tuple[int, int]:
    """Seeds the database from bundled JSON data files in data/ if empty or forced."""
    scenarios_file = os.path.join(DATA_DIR, "attack_scenarios.json")
    findings_file = os.path.join(DATA_DIR, "findings.json")

    conn = get_db(db_path)
    _create_tables(conn)
    inserted_scenarios = 0
    inserted_findings = 0

    with conn:
        scenario_count = conn.execute("SELECT COUNT(*) FROM attack_scenarios").fetchone()[0]
        if (scenario_count == 0 or force) and os.path.exists(scenarios_file):
            try:
                with open(scenarios_file, "r") as f:
                    scenarios_data = json.load(f)
                for s in scenarios_data:
                    conn.execute("""
                        INSERT OR REPLACE INTO attack_scenarios (
                            scenario_id, vector_id, title, adversary_goal,
                            attack_mechanic, defensive_invariant, target_files,
                            test_command, status, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        s["scenario_id"], s["vector_id"], s["title"],
                        s["adversary_goal"], s["attack_mechanic"],
                        s["defensive_invariant"], s["target_files"],
                        s.get("test_command"), s["status"],
                        s["created_at"], s["updated_at"]
                    ))
                    inserted_scenarios += 1
            except Exception as e:
                print(f"[seed_db] Warning: failed to seed attack scenarios: {e}", file=sys.stderr)

        finding_count = conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0]
        if (finding_count == 0 or force) and os.path.exists(findings_file):
            try:
                with open(findings_file, "r") as f:
                    findings_data = json.load(f)
                for f_item in findings_data:
                    conn.execute("""
                        INSERT OR REPLACE INTO findings (
                            id, repo, file_path, start_line, end_line, function_name,
                            panel, severity, title, description, code_hash,
                            status, mute_reason, muted_at, created_at, updated_at,
                            remediated_in_pr, remediated_at, github_issue_url
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        f_item.get("id"), f_item["repo"], f_item["file_path"],
                        f_item["start_line"], f_item["end_line"], f_item.get("function_name"),
                        f_item["panel"], f_item["severity"], f_item["title"],
                        f_item["description"], f_item["code_hash"], f_item.get("status", "OPEN"),
                        f_item.get("mute_reason"), f_item.get("muted_at"),
                        f_item["created_at"], f_item["updated_at"],
                        f_item.get("remediated_in_pr"), f_item.get("remediated_at"),
                        f_item.get("github_issue_url")
                    ))
                    inserted_findings += 1
            except Exception as e:
                print(f"[seed_db] Warning: failed to seed findings: {e}", file=sys.stderr)

    return inserted_scenarios, inserted_findings


def export_db(db_path: str = DEFAULT_DB_PATH, target_dir: Optional[str] = None) -> Tuple[int, int]:
    """Exports findings and attack scenarios from the database to JSON files in data/."""
    out_dir = target_dir or DATA_DIR
    os.makedirs(out_dir, exist_ok=True)

    conn = get_db(db_path)
    scenarios = [dict(r) for r in conn.execute("SELECT * FROM attack_scenarios ORDER BY scenario_id").fetchall()]
    findings = [dict(r) for r in conn.execute("SELECT * FROM findings ORDER BY id").fetchall()]

    with open(os.path.join(out_dir, "attack_scenarios.json"), "w") as f:
        json.dump(scenarios, f, indent=2)

    with open(os.path.join(out_dir, "findings.json"), "w") as f:
        json.dump(findings, f, indent=2)

    return len(scenarios), len(findings)


def is_muted(code_hash: str, title: str, db_path: str = DEFAULT_DB_PATH) -> Tuple[bool, Optional[str]]:
    conn = get_db(db_path)
    row = conn.execute(
        "SELECT reason FROM muted_findings WHERE code_hash = ? OR title = ?",
        (code_hash, title)
    ).fetchone()
    if row:
        return True, row["reason"]
    return False, None


def mute_finding(code_hash: str, title: str, reason: str, muted_by: str = "operator", db_path: str = DEFAULT_DB_PATH):
    now = datetime.datetime.now().isoformat()
    conn = get_db(db_path)
    with conn:
        conn.execute("""
            INSERT INTO muted_findings (code_hash, title, reason, muted_by, muted_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(code_hash) DO UPDATE SET
                reason=excluded.reason,
                muted_at=excluded.muted_at;
        """, (code_hash, title, reason, muted_by, now))

        conn.execute("""
            UPDATE findings 
            SET status = 'MUTED', mute_reason = ?, muted_at = ?, updated_at = ?
            WHERE code_hash = ? OR title = ?
        """, (reason, now, now, code_hash, title))


def unmute_finding(code_hash: str, db_path: str = DEFAULT_DB_PATH):
    now = datetime.datetime.now().isoformat()
    conn = get_db(db_path)
    with conn:
        conn.execute("DELETE FROM muted_findings WHERE code_hash = ?", (code_hash,))
        conn.execute("""
            UPDATE findings 
            SET status = 'OPEN', mute_reason = NULL, muted_at = NULL, updated_at = ?
            WHERE code_hash = ?
        """, (now, code_hash))


def record_finding(repo: str, file_path: str, start_line: int, end_line: int,
                   function_name: str, panel: str, severity: str,
                   title: str, description: str, code_content: str,
                   db_path: str = DEFAULT_DB_PATH) -> int:
    init_db(db_path)
    code_hash = compute_code_hash(code_content)
    muted, mute_reason = is_muted(code_hash, title, db_path)

    status = "MUTED" if muted else "OPEN"
    now = datetime.datetime.now().isoformat()

    conn = get_db(db_path)
    with conn:
        existing = conn.execute("""
            SELECT id, status FROM findings 
            WHERE repo = ? AND file_path = ? AND panel = ? AND title = ? AND code_hash = ?
        """, (repo, file_path, panel, title, code_hash)).fetchone()

        if existing:
            if existing["status"] == "MUTED" and not muted:
                pass
            return existing["id"]

        cursor = conn.execute("""
            INSERT INTO findings (
                repo, file_path, start_line, end_line, function_name,
                panel, severity, title, description, code_hash,
                status, mute_reason, muted_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            repo, file_path, start_line, end_line, function_name,
            panel, severity, title, description, code_hash,
            status, mute_reason, now if muted else None, now, now
        ))
        return cursor.lastrowid


def list_findings(repo: Optional[str] = None, status: Optional[str] = None,
                  panel: Optional[str] = None, db_path: str = DEFAULT_DB_PATH) -> List[Dict]:
    init_db(db_path)
    conn = get_db(db_path)
    query = "SELECT * FROM findings WHERE 1=1"
    params = []
    if repo:
        query += " AND repo = ?"
        params.append(repo)
    if status:
        query += " AND status = ?"
        params.append(status)
    if panel:
        query += " AND panel = ?"
        params.append(panel)
    query += " ORDER BY id ASC"

    return [dict(row) for row in conn.execute(query, params).fetchall()]
