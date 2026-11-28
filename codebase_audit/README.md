# App Builder Codebase Audit Engine

Distributed, AST-sliced codebase security and structural audit system for Lab Manager.

## Features

- **Granular AST Decomposition:** Slices codebases into bounded units (`max_lines_per_slice = 250`) with full module context.
- **Multi-Node Work-Stealing Dispatcher:** Distributes slice evaluations concurrently across multiple Ollama instances (e.g. across 3 dedicated AB CPU servers) at **$0 operational token cost**.
- **16 Registered Attack Scenarios:** Codified catalog of verified and remediated threat vectors across Attack Vector 1 (lateral pivoting, zombie sockets, mTLS bypass) and Attack Vector 2 (framing, partial packets, command injection, path traversal, SQLi).
- **Deterministic Boundary Test Suite:** Pure Python pytest suite verifying framing, metacharacter sanitization, and input regexes in `<1 second` without requiring LLMs.
- **Portable Seed Data & Auto-Seeding:** Ships with bundled datasets (`data/attack_scenarios.json`, `data/findings.json`) that auto-seed SQLite `audit.db` on first execution on any node or CI container.
- **Threat Model Catalogue & Reports:** Committed threat model documentation (`docs/threat_model_attack_catalogue.md`) and local GPU audit reports (`reports/audit_report_av2_20261128.md`).

## Package Layout

```
codebase_audit/
├── cli.py                  # Unified CLI for audit runs, tests, scenarios, findings, muting
├── engine.py               # AST slice evaluation engine and review panel pipeline
├── dispatcher.py           # Multi-node HTTP work-stealing pool across CPU servers
├── slicer.py               # AST function and block partitioner
├── audit_db.py             # SQLite manager with code hashing and auto-seeding
├── scenarios.py            # Codified Python dataclasses for all 16 attack scenarios
├── config.py               # Cluster node endpoints, model names, and DB paths
├── boundary_tests/         # Zero-token deterministic pytest suites (<1s runtime)
├── panels/                 # Review panels (security, security_av2, skeptical, state_logic)
├── data/                   # Bundled JSON seed datasets (16 scenarios, 337 findings)
├── docs/                   # Full Threat Model Attack Catalogue
└── reports/                # Local GPU audit findings reports
```

## Quickstart

### 1. Run Deterministic Boundary Tests (<1s runtime)
```bash
python3 -m ab.codebase_audit.cli test
```

### 2. List Registered Attack Scenarios
```bash
# Formatted table
python3 -m ab.codebase_audit.cli scenarios

# Raw JSON (for automation / subagents)
python3 -m ab.codebase_audit.cli scenarios --json
```

### 3. Query Findings Database
```bash
# Formatted table
python3 -m ab.codebase_audit.cli findings --status OPEN

# Raw JSON (for automated remediation / subagents)
python3 -m ab.codebase_audit.cli findings --status OPEN --json
```

### 4. Inspect Fleet Sizing Metrics & Context Rules
```bash
# Formatted table
python3 -m ab.codebase_audit.cli sizing

# Raw JSON (for automation / subagents)
python3 -m ab.codebase_audit.cli sizing --json
```

### 5. Run a Distributed Multi-Node Audit Across 3 Servers
```bash
python3 -m ab.codebase_audit.cli run \
  --repo /path/to/repo \
  --nodes http://ab-srv1:11434,http://ab-srv2:11434,http://ab-srv3:11434 \
  --model qwen3.5:35b-coding \
  --panels security,security_av2
```

### 5. Seed or Export Audit Datasets
```bash
# Re-seed active database from bundled data/ JSON files
python3 -m ab.codebase_audit.cli seed --force

# Export database back to bundled data/ JSON files
python3 -m ab.codebase_audit.cli export
```
