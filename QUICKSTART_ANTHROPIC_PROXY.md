# Quick Start: Anthropic Proxy for Remote qwen4

## What This Does

Exposes the LM worker pool's qwen4 model as an Anthropic API, so Claude CLI can use remote CPU workers instead of loading models locally.

**Before:** `claude` → local Ollama (128 GB GPU)
**After:** `claude` → proxy → LM hub → qwen4 on remote CPU VM

## 5-Minute Setup

### 1. Generate a Secret Key

```bash
openssl rand -hex 32
```

Save this key — you'll need it in step 2 and 3.

### 2. Start the Proxy

```bash
cd /Users/lbockenstedt/vscode/ab

# Set your key (generate one in step 1)
export ANTHROPIC_PROXY_KEY="paste-your-key-here"

# Start the proxy (runs in foreground, port 8081)
./start_anthropic_proxy.sh
```

Keep this terminal open. The proxy is now listening on `http://localhost:8081`.

### 3. Test It

In a **new terminal**:

```bash
curl -X POST http://localhost:8081/v1/messages \
  -H "Content-Type: application/json" \
  -H "x-api-key: paste-your-key-here" \
  -d '{
    "model": "qwen4:35b-a3b",
    "max_tokens": 100,
    "messages": [{"role": "user", "content": "Say hello in one word"}]
  }'
```

Expected: JSON response with `"content": [{"type": "text", "text": "..."}]`

### 4. Point Claude CLI at the Proxy

In the same terminal:

```bash
export ANTHROPIC_BASE_URL="http://localhost:8081"
export ANTHROPIC_API_KEY="paste-your-key-here"

# Now claude uses remote qwen4
claude --model qwen4:35b-a3b
```

## Troubleshooting

**"Hub request failed: no hub connection"**
→ Hub agent not running. Check AB logs: `tail -f /var/log/ab.log`

**"Hub error: no_capacity"**
→ No qwen4 worker available. Check worker VM is provisioned with ≥40 GiB RAM.

**"Request timed out"**
→ Worker is slow. Increase timeout: `export ANTHROPIC_PROXY_TIMEOUT=600`

**Proxy refuses all requests**
→ You didn't set `ANTHROPIC_PROXY_KEY`. The proxy is fail-closed by design.

## Production Deployment

### systemd Service

```bash
# Edit the service file first
sudo nano /Users/lbockenstedt/vscode/ab/lm-anthropic-proxy.service
# Change ANTHROPIC_PROXY_KEY to your secure key

# Install and start
sudo cp /Users/lbockenstedt/vscode/ab/lm-anthropic-proxy.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable lm-anthropic-proxy
sudo systemctl start lm-anthropic-proxy

# Check status
sudo systemctl status lm-anthropic-proxy
```

### Environment Persistence

Add to `~/.zprofile` or `~/.bashrc`:

```bash
export ANTHROPIC_BASE_URL="http://localhost:8081"
export ANTHROPIC_API_KEY="your-key-here"
export ANTHROPIC_DEFAULT_OPUS_MODEL="qwen4:35b-a3b"
export ANTHROPIC_DEFAULT_SONNET_MODEL="qwen4:35b-a3b"
export ANTHROPIC_DEFAULT_HAIKU_MODEL="qwen4:35b-a3b"
```

## Architecture Notes

- **No local model loading**: The proxy routes to remote workers, freeing your 128 GB GPU
- **Text-only**: Tool use (function calls) is not supported in this proxy — text extraction only
- **Fail-closed**: No API key = all requests rejected (security by default)
- **Timeout control**: 300s per request, 600s for hub operations (configurable)

## Full Documentation

See `ANTHROPIC_PROXY_README.md` for:
- Complete configuration options
- API endpoint details
- Error handling
- Security considerations
- Integration with coordinator rules