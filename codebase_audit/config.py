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

# Database path for storing findings, code hashes, and attack scenarios
DEFAULT_DB_PATH = os.environ.get(
    "AB_AUDIT_DB",
    os.path.expanduser("~/.gemini/config/registry/audit.db")
)

# Output directory for markdown audit reports
DEFAULT_REPORTS_DIR = os.environ.get(
    "AB_AUDIT_REPORTS_DIR",
    "/tmp/audit_reports"
)

# Execution tuning
DEFAULT_TIMEOUT_S = int(os.environ.get("AB_AUDIT_TIMEOUT_S", "300"))
DEFAULT_MAX_LINES_PER_SLICE = int(os.environ.get("AB_AUDIT_MAX_LINES", "250"))
