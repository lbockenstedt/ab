#!/bin/bash
# Start the Anthropic proxy for LM worker pool
#
# Prerequisites:
#   - AB config at /etc/ab/config.json (or AB_CONFIG env var)
#   - Hub agent running and connected
#   - qwen4-coding worker provisioned in the pool
#
# Usage:
#   ./start_anthropic_proxy.sh
#
# Environment variables:
#   ANTHROPIC_PROXY_PORT      - listen port (default: 8081)
#   ANTHROPIC_PROXY_KEY       - required API key (fail-closed if unset)
#   ANTHROPIC_PROXY_TIMEOUT   - per-request timeout (default: 300)
#   LM_POOL_TIMEOUT           - hub request timeout (default: 600)

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Load config if AB_CONFIG is set
if [ -n "$AB_CONFIG" ] && [ -f "$AB_CONFIG" ]; then
    echo "Loading config from $AB_CONFIG"
    # Extract any env vars from config if needed
fi

# Check for API key
if [ -z "$ANTHROPIC_PROXY_KEY" ]; then
    echo "⚠️  WARNING: ANTHROPIC_PROXY_KEY not set"
    echo "   The proxy will refuse all requests until you set one:"
    echo "   export ANTHROPIC_PROXY_KEY='your-secret-key-here'"
    echo ""
fi

# Check for AB config
AB_CONFIG_PATH="${AB_CONFIG:-/etc/ab/config.json}"
if [ ! -f "$AB_CONFIG_PATH" ]; then
    echo "⚠️  WARNING: AB config not found at $AB_CONFIG_PATH"
    echo "   Set AB_CONFIG environment variable to point to your config"
fi

echo "Starting Anthropic proxy for LM worker pool..."
echo "  Port: ${ANTHROPIC_PROXY_PORT:-8081}"
echo "  Config: $AB_CONFIG_PATH"
echo ""

# Run the proxy
python3 anthropic_proxy.py