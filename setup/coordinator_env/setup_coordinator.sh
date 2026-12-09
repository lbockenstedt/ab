#!/usr/bin/env bash
# ==============================================================================
# Antigravity Coordinator & Local GPU Setup Automation
# Replicates the Coordinator rules, Model Router, PR loop, and Audit environment.
# ==============================================================================
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${HOME}/.gemini/config"
REGISTRY_DIR="${CONFIG_DIR}/registry"
PR_LOOP_DIR="${CONFIG_DIR}/skills/pr-fix-loop"
AUDIT_SKILL_DIR="${CONFIG_DIR}/skills/codebase-audit"
REPORTS_DIR="/tmp/audit_reports"

echo "=== 1. Creating Antigravity Coordinator Directory Layout ==="
mkdir -p "${REGISTRY_DIR}"
mkdir -p "${PR_LOOP_DIR}"
mkdir -p "${AUDIT_SKILL_DIR}"
mkdir -p "${REPORTS_DIR}"
echo "✓ Directories initialized under ${CONFIG_DIR}"

echo "=== 2. Installing Global Coordinator Rules & Registry Tools ==="
cp "${SCRIPT_DIR}/AGENTS.md" "${CONFIG_DIR}/AGENTS.md"
cp "${SCRIPT_DIR}/router.py" "${REGISTRY_DIR}/router.py"
chmod +x "${REGISTRY_DIR}/router.py"

cp "${SCRIPT_DIR}/settings-local-models.json" "${REGISTRY_DIR}/settings-local-models.json"
cp "${SCRIPT_DIR}/pr_loop.py" "${PR_LOOP_DIR}/pr_loop.py"
chmod +x "${PR_LOOP_DIR}/pr_loop.py"

if [ ! -f "${REGISTRY_DIR}/providers.json" ]; then
    cp "${SCRIPT_DIR}/providers.json.example" "${REGISTRY_DIR}/providers.json"
    echo "✓ Created template ${REGISTRY_DIR}/providers.json (configure local/remote Ollama hosts and optional provider keys here)"
fi

echo "=== 3. Initializing SQLite Databases ==="
python3 -c "
import sqlite3, os

# Initialize reliability.db
rel_db = os.path.expanduser('~/.gemini/config/registry/reliability.db')
conn = sqlite3.connect(rel_db)
with conn:
    conn.execute('''
        CREATE TABLE IF NOT EXISTS model_scores (
            model TEXT NOT NULL,
            provider TEXT NOT NULL,
            score REAL DEFAULT 100.0,
            successes INTEGER DEFAULT 0,
            failures INTEGER DEFAULT 0,
            reworks INTEGER DEFAULT 0,
            last_used REAL DEFAULT 0,
            cooldown_until REAL DEFAULT 0,
            PRIMARY KEY (model, provider)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS dispatched_prs (
            repo TEXT NOT NULL,
            pr_number INTEGER NOT NULL,
            model_name TEXT,
            description TEXT,
            dispatched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            status TEXT DEFAULT 'ACTIVE',
            PRIMARY KEY (repo, pr_number)
        )
    ''')
print('✓ Initialized reliability.db')
"

echo "=== 4. Verifying Router & Environment ==="
python3 "${REGISTRY_DIR}/router.py" stats

echo ""
echo "=============================================================================="
echo "🎉 Coordinator Setup Complete!"
echo "=============================================================================="
echo "Next Steps:"
echo "1. If using Local GPU Ollama, pull recommended models:"
echo "   - Tier 1 Scout:   ollama pull gemma2:9b"
echo "   - Tier 2 Coding:  ollama pull qwen2.5:32b (or qwen3.5:35b-coding)"
echo "   - Tier 3 Reason:  ollama pull deepseek-r1:70b"
echo ""
echo "2. If using Cloud Models (Anthropic / OpenRouter):"
echo "   Edit ${REGISTRY_DIR}/providers.json and add your API keys."
echo ""
echo "3. Run boundary unit tests to verify audit engine:"
echo "   python3 -m ab.codebase_audit.cli test"
echo "=============================================================================="
