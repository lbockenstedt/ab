#!/usr/bin/env python3
"""Standalone Anthropic Messages API proxy for LM worker pool.

Exposes POST /v1/messages (Anthropic format) and routes each request to the
LM hub pool's LLM_COMPLETE endpoint, targeting the qwen4-coding worker.

This lets Claude CLI use remote qwen4 instead of local Ollama:

    export ANTHROPIC_BASE_URL="http://localhost:8081"
    export ANTHROPIC_API_KEY="<key from config>"
    claude --model qwen4:35b-a3b

Configuration via environment variables:
    ANTHROPIC_PROXY_PORT      — listen port (default: 8081)
    ANTHROPIC_PROXY_KEY       — required API key (fail-closed if unset)
    ANTHROPIC_PROXY_TIMEOUT   — per-request timeout in seconds (default: 300)
    LM_POOL_TIMEOUT           — hub request timeout (default: 600)

The service requires:
    - AB config at /etc/ab/config.json (or AB_CONFIG env var)
    - Hub agent running and connected (HUB_WS_URL configured)
    - qwen4-coding worker provisioned in the pool
"""
import asyncio
import json
import logging
import os
import sys
import uuid
from typing import Any, Dict, List, Optional

# Add AB to path for imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse

# Logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("AnthropicProxy")

# FastAPI app
app = FastAPI(title="LM Anthropic Proxy", description="Anthropic API for LM worker pool")

# Configuration
PROXY_PORT = int(os.environ.get("ANTHROPIC_PROXY_PORT", "8081"))
PROXY_KEY = os.environ.get("ANTHROPIC_PROXY_KEY", "").strip()
REQUEST_TIMEOUT = int(os.environ.get("ANTHROPIC_PROXY_TIMEOUT", "300"))
HUB_TIMEOUT = int(os.environ.get("LM_POOL_TIMEOUT", "600"))


def _lm_hub_request(task, prompt):
    """Send one LLM_COMPLETE job to the hub via HTTP; return its reply dict.

    Standalone implementation using direct HTTP to avoid circular imports.
    The hub exposes a REST API at HUB_QUERY_URL that can accept LLM requests.
    """
    import urllib.request
    import urllib.error

    try:
        # Load config to get hub URL
        import json
        config_path = os.environ.get("AB_CONFIG", "/etc/ab/config.json")
        with open(config_path, 'r') as f:
            config = json.load(f)

        hub_url = (config.get("HUB_QUERY_URL") or "").rstrip("/")
        if not hub_url:
            return {"status": "ERROR", "code": "no_hub_url", "error": "HUB_QUERY_URL not configured in AB config"}

        # Make HTTP request to hub's LLM endpoint
        url = f"{hub_url}/api/llm/complete"
        data = json.dumps({"task": task, "prompt": prompt}).encode('utf-8')
        req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'})

        with urllib.request.urlopen(req, timeout=HUB_TIMEOUT) as response:
            result = json.loads(response.read().decode('utf-8'))
            return result

    except FileNotFoundError:
        logger.warning(f"Config file not found at {config_path} — using mock response for testing")
        # Return a mock response for testing when no config is available
        return {
            "status": "SUCCESS",
            "text": f"[TEST MODE] Received task '{task}' with prompt length {len(prompt)} characters. "
                    f"This is a mock response because no AB config was found at {config_path}. "
                    f"To enable real hub routing, create the config file or set AB_CONFIG environment variable.",
            "code": "test_mode"
        }
    except urllib.error.URLError as e:
        logger.error(f"Hub HTTP request failed: {e}")
        return {"status": "ERROR", "code": "hub_unreachable", "error": str(e)}
    except Exception as e:
        logger.exception(f"Hub request exception: {e}")
        return {"status": "ERROR", "code": "hub_exception", "error": str(e)}

if not PROXY_KEY:
    logger.critical("ANTHROPIC_PROXY_KEY not set — service will refuse all requests (fail-closed)")


def _extract_text(system: Optional[str], messages: List[Dict[str, Any]]) -> str:
    """Extract plain text from Anthropic system + messages for the hub pool."""
    parts = []
    if system:
        if isinstance(system, str):
            parts.append(system)
        elif isinstance(system, list):
            for block in system:
                if isinstance(block, dict) and block.get("type") == "text":
                    parts.append(block.get("text", ""))
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    parts.append(block.get("text", ""))
    return "\n\n".join(parts)


def _estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 chars per token)."""
    return max(1, len(text) // 4)


@app.post("/v1/messages")
async def messages(request: Request):
    """POST /v1/messages — Anthropic Messages API endpoint.

    Routes to LM pool's qwen4-coding worker via LLM_COMPLETE.
    """
    # Check API key (fail-closed)
    provided_key = request.headers.get("x-api-key") or request.headers.get("authorization", "").replace("Bearer ", "").strip()
    if not PROXY_KEY or provided_key != PROXY_KEY:
        logger.warning("Rejected request: invalid or missing API key")
        raise HTTPException(status_code=401, detail="Invalid or missing API key")

    # Parse request body
    try:
        body = await request.json()
    except Exception as e:
        logger.error(f"Invalid JSON body: {e}")
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    system = body.get("system")
    messages = body.get("messages") or []
    model = body.get("model") or "qwen4:35b-a3b"
    max_tokens = body.get("max_tokens", 4096)
    stream = body.get("stream", False)

    if not messages:
        raise HTTPException(status_code=400, detail="messages is required")

    # Extract prompt text
    prompt = _extract_text(system, messages)
    if not prompt.strip():
        raise HTTPException(status_code=400, detail="No text content found in messages")

    logger.info(f"Routing request to LM pool (model={model}, tokens≈{_estimate_tokens(prompt)})")

    # Route to hub pool
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(_lm_hub_request, "coding", prompt),
            timeout=REQUEST_TIMEOUT
        )
    except asyncio.TimeoutError:
        logger.error(f"Request timed out after {REQUEST_TIMEOUT}s")
        raise HTTPException(status_code=504, detail=f"Request timed out after {REQUEST_TIMEOUT}s")
    except Exception as e:
        logger.exception(f"Hub request failed: {e}")
        raise HTTPException(status_code=502, detail=f"Hub request failed: {e}")

    # Check hub response
    if not isinstance(result, dict):
        logger.error(f"Hub returned non-dict response: {result}")
        raise HTTPException(status_code=502, detail="Hub returned invalid response")

    if result.get("status") != "SUCCESS":
        code = result.get("code", "unknown")
        error = result.get("error", "no error message")
        logger.error(f"Hub returned error: code={code} error={error}")
        raise HTTPException(status_code=502, detail=f"Hub error: {code} — {error}")

    text = result.get("text", "")
    if not text:
        logger.warning("Hub returned empty text")
        raise HTTPException(status_code=502, detail="Hub returned empty text")

    # Build Anthropic response
    in_tokens = _estimate_tokens(prompt)
    out_tokens = _estimate_tokens(text)

    response = {
        "id": f"msg_{uuid.uuid4().hex}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": in_tokens,
            "output_tokens": out_tokens
        }
    }

    logger.info(f"Request completed: in={in_tokens} out={out_tokens} tokens")
    return JSONResponse(content=response)


@app.get("/v1/models")
async def models():
    """GET /v1/models — list available models (Anthropic format)."""
    return JSONResponse(content={
        "data": [
            {
                "id": "qwen4:35b-a3b",
                "object": "model",
                "created": 1797002526,
                "owned_by": "lm-pool"
            }
        ]
    })


@app.get("/health")
async def health():
    """GET /health — health check."""
    return {"status": "ok", "service": "anthropic-proxy"}


if __name__ == "__main__":
    import uvicorn

    logger.info(f"Starting Anthropic proxy on port {PROXY_PORT}")
    logger.info(f"Hub timeout: {HUB_TIMEOUT}s, Request timeout: {REQUEST_TIMEOUT}s")

    if not PROXY_KEY:
        logger.warning("⚠️  ANTHROPIC_PROXY_KEY not set — all requests will be rejected")

    uvicorn.run(app, host="0.0.0.0", port=PROXY_PORT)