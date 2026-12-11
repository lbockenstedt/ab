# Anthropic Proxy for LM Worker Pool

This proxy exposes the LM worker pool's qwen4 model as an Anthropic Messages API endpoint, allowing Claude CLI to use remote CPU workers instead of local Ollama.

## Architecture

```
Claude CLI → ANTHROPIC_BASE_URL → Anthropic Proxy → LM Hub → qwen4-coding worker
```

The proxy:
- Accepts Anthropic Messages API format (`POST /v1/messages`)
- Extracts text from system + messages
- Routes to LM hub's `LLM_COMPLETE` endpoint with task="coding"
- Returns Anthropic-formatted response
- Fail-closed: requires API key, refuses all requests if unset

## Prerequisites

1. **AB Configuration**: Config at `/etc/ab/config.json` (or set `AB_CONFIG` env var)
2. **Hub Agent**: Running and connected to LM hub
3. **qwen4-coding Worker**: Provisioned in the pool with digest `13ade7be030c...`

## Quick Start

### 1. Start the Proxy

```bash
cd /Users/lbockenstedt/vscode/ab
export ANTHROPIC_PROXY_KEY="your-secret-key-here"
./start_anthropic_proxy.sh
```

The proxy listens on port 8081 by default.

### 2. Point Claude CLI at the Proxy

```bash
export ANTHROPIC_BASE_URL="http://localhost:8081"
export ANTHROPIC_API_KEY="your-secret-key-here"
claude --model qwen4:35b-a3b
```

### 3. Test the Proxy

```bash
curl -X POST http://localhost:8081/v1/messages \
  -H "Content-Type: application/json" \
  -H "x-api-key: your-secret-key-here" \
  -d '{
    "model": "qwen4:35b-a3b",
    "max_tokens": 100,
    "messages": [{"role": "user", "content": "Hello"}]
  }'
```

## Configuration

Environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `ANTHROPIC_PROXY_PORT` | 8081 | Listen port |
| `ANTHROPIC_PROXY_KEY` | (none) | Required API key (fail-closed) |
| `ANTHROPIC_PROXY_TIMEOUT` | 300 | Per-request timeout (seconds) |
| `LM_POOL_TIMEOUT` | 600 | Hub request timeout (seconds) |
| `AB_CONFIG` | `/etc/ab/config.json` | Path to AB config file |

## Endpoints

### POST /v1/messages

Anthropic Messages API endpoint. Routes to LM pool's qwen4-coding worker.

**Request:**
```json
{
  "model": "qwen4:35b-a3b",
  "max_tokens": 4096,
  "messages": [
    {"role": "user", "content": "Your prompt here"}
  ]
}
```

**Response:**
```json
{
  "id": "msg_...",
  "type": "message",
  "role": "assistant",
  "model": "qwen4:35b-a3b",
  "content": [{"type": "text", "text": "Response text"}],
  "stop_reason": "end_turn",
  "usage": {"input_tokens": 123, "output_tokens": 456}
}
```

### GET /v1/models

Lists available models (Anthropic format).

### GET /health

Health check endpoint.

## Error Handling

- **401 Unauthorized**: Missing or invalid API key
- **400 Bad Request**: Invalid JSON body or empty messages
- **502 Bad Gateway**: Hub request failed or returned error
- **504 Gateway Timeout**: Request exceeded timeout

All errors are logged with details.

## Security Notes

- **Fail-closed**: No API key configured = all requests rejected
- **No authentication bypass**: Key must match exactly
- **Text extraction**: Only plain text is extracted from Anthropic messages (tool use not supported in this proxy)
- **Local network**: Bind to 0.0.0.0 by default; restrict with firewall if needed

## Troubleshooting

### "Hub request failed: no hub connection"

The hub agent is not running or not connected. Check:
1. AB config has `HUB_WS_URL` set
2. Hub agent is running (`ps aux | grep hub_agent`)
3. Hub agent shows as connected in AB logs

### "Hub error: no_capacity"

No qwen4-coding worker is available. Check:
1. Worker VM is provisioned with qwen4 model
2. Worker has sufficient RAM (≥40 GiB for qwen4-coding)
3. Worker is online in the hub inventory

### "Request timed out after 300s"

The worker is taking too long. Options:
1. Increase `ANTHROPIC_PROXY_TIMEOUT` (e.g., 600)
2. Check worker CPU load
3. Verify qwen4 model is loaded and not still downloading

### Proxy refuses all requests

Set an API key:
```bash
export ANTHROPIC_PROXY_KEY="your-secret-key"
```

Without a key, the proxy is fail-closed by design.

## Integration with Coordinator Rules

This proxy allows the coordinator to use remote qwen4 workers without loading models locally, freeing the 128 GB MacBook GPU for other tasks.

To route Claude Code sessions through the proxy:

```bash
# In your shell profile or session setup
export ANTHROPIC_BASE_URL="http://localhost:8081"
export ANTHROPIC_API_KEY="coordinator-proxy-key"
export ANTHROPIC_DEFAULT_OPUS_MODEL="qwen4:35b-a3b"
export ANTHROPIC_DEFAULT_SONNET_MODEL="qwen4:35b-a3b"
export ANTHROPIC_DEFAULT_HAIKU_MODEL="qwen4:35b-a3b"
```

## Files

- `anthropic_proxy.py` — Main proxy service
- `start_anthropic_proxy.sh` — Startup script
- `ANTHROPIC_PROXY_README.md` — This documentation

## Related

- LM worker pool: `/Users/lbockenstedt/vscode/lm/core/src/llm_pool.py`
- qwen4 candidate: `/Users/lbockenstedt/vscode/lm/core/src/llm_candidates.py`
- AB LLM client: `/Users/lbockenstedt/vscode/ab/llm_client.py`
- Hub agent: `/Users/lbockenstedt/vscode/ab/hub_agent.py`