"""Configuration and cluster topology for App Builder Codebase Audit Engine."""

import os
from typing import List

# Default model on Ollama CPU servers (standard GGUF / non-MLX)
DEFAULT_MODEL = os.environ.get("AB_AUDIT_MODEL", "qwen3.5:35b-coding")

# 3 AB CPU Server endpoints
DEFAULT_NODES: List[str] = [
    endpoint.strip() for endpoint in os.environ.get(
        "AB_AUDIT_NODES",
        "http://localhost:11434"
    ).split(",") if endpoint.strip()
]

# Package filesystem paths
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(PACKAGE_DIR, "data")
LOCAL_DB_PATH = os.path.join(DATA_DIR, "audit.db")
GLOBAL_DB_PATH = os.path.expanduser("~/.gemini/config/registry/audit.db")
SIZING_METRICS_PATH = os.path.join(DATA_DIR, "sizing_metrics.json")

# Database path for storing findings, code hashes, and attack scenarios
DEFAULT_DB_PATH = os.environ.get(
    "AB_AUDIT_DB",
    GLOBAL_DB_PATH if os.path.exists(GLOBAL_DB_PATH) else LOCAL_DB_PATH
)

# Output directory for markdown audit reports
DEFAULT_REPORTS_DIR = os.environ.get(
    "AB_AUDIT_REPORTS_DIR",
    os.path.join(PACKAGE_DIR, "reports")
)

# Execution tuning & Sizing Budgets (matching fleet conventions)
DEFAULT_TIMEOUT_S = int(os.environ.get("AB_AUDIT_TIMEOUT_S", "300"))
DEFAULT_MAX_LINES_PER_SLICE = int(os.environ.get("AB_AUDIT_MAX_LINES", "250"))
DEFAULT_NUM_CTX = int(os.environ.get("AB_AUDIT_NUM_CTX", "32768"))
DEFAULT_NUM_PREDICT = int(os.environ.get("AB_AUDIT_NUM_PREDICT", "4096"))
SYSTEM_PROMPT_OVERHEAD_CHARS = 2500

# App Builder PR Review Panel Safety Ceilings (matching ab/pr_review.py)
PANEL_PATCH_CHARS = 20000   # ~5,000 tokens per modified file
PANEL_DIFF_CHARS = 60000    # ~15,000 tokens across all changed files combined
PANEL_MAX_FILES = 40        # Max changed files included in diff
PR_METADATA_BODY_CHARS = 1000
