# App Builder Codebase Audit Engine

Distributed, AST-sliced codebase security and structural audit system for Lab Manager.

## Features

- **Granular AST Decomposition:** Slices codebases into bounded units (`max_lines_per_slice = 250`) with full module context.
- **Multi-Node Work-Stealing Dispatcher:** Distributes slice evaluations concurrently across multiple Ollama instances (e.g. across 3 dedicated AB CPU servers) at **$0 operational token cost**.
- **16 Registered Attack Scenarios:** Codified catalog of verified and remediated threat vectors across Attack Vector 1 (lateral pivoting, zombie sockets, mTLS bypass) and Attack Vector 2 (framing, partial packets, command injection, path traversal, SQLi).
- **Deterministic Boundary Test Suite:** Pure Python pytest suite verifying framing, metacharacter sanitization, and input regexes in `<1 second` without requiring LLMs.
- **Finding Tracking & Muting:** Backed by `audit.db` SQLite store with SHA256 code hashing for persistent muting of verified fleet conventions.

## Quickstart

### 1. Run Deterministic Boundary Tests (<1s runtime)
```bash
python3 -m ab.codebase_audit.cli test
```

### 2. List Registered Attack Scenarios
```bash
python3 -m ab.codebase_audit.cli scenarios
```

### 3. Run a Distributed Multi-Node Audit Across 3 Servers
```bash
python3 -m ab.codebase_audit.cli run \
  --repo /path/to/repo \
  --nodes http://ab-srv1:11434,http://ab-srv2:11434,http://ab-srv3:11434 \
  --model qwen3.5:35b-coding \
  --panels security,security_av2
```

### 4. Query Findings Database
```bash
python3 -m ab.codebase_audit.cli findings --status OPEN
```
