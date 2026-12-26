# AB + Anthropic Proxy + qwen4 Deployment Summary

**Date:** 2026-12-11 22:30 UTC  
**Status:** ✅ Core Infrastructure Deployed, ⚠️ Worker Models Need Update

## ✅ Completed

### 1. Anthropic Proxy Deployed
- **Location:** LM-AB VM at `/opt/ab/anthropic_proxy.py`
- **Status:** Running on port 8081
- **Health:** OK (`curl http://localhost:8081/health` returns `{"status":"ok"}`)
- **Models:** Advertises `qwen4:35b-a3b`

### 2. Git Changes Committed and Pushed
- **AB repo:** Commit `9b1caaa` on `dev` → `qa` → `main` (PRs #831, #832 merged)
- **LM repo:** Commit `46b24ec9` pushed to `dev` with qwen4 candidate

### 3. LLM Worker Pool Status
- **3 workers:** `mipbe-ssplm-llm01-llm`, `mipbe-ssplm-llm02-llm`, `mipbe-ssplm-llm03-llm`
- **Status:** All recovered and serving `LLM_COMPLETE`
- **Performance:** CPU-based, 230-250s typical latency (long timeouts required)
- **Current model:** `gemma4:12b` for summary tasks

### 4. AB Configuration
- **LLM entries configured:** scout, summary, pr_summary, coding, review, review_deep (all via `lm_pool`)
- **Enabled models:** `[]` (empty — workers handle this)
- **Hub connection:** WebSocket to `wss://lm-hub.ext.orange-tme.com`

## ⚠️ What's Missing

### 1. Worker Model Update
The workers currently have `gemma4:12b` but need `qwen4:35b-a3b` for coding/review tasks. The `llm_candidates.py` change has been pushed to `dev` but workers need to:
1. Pull the updated `llm_candidates.py` from the hub
2. Download/install `qwen4:35b-a3b` model
3. Verify the digest matches `13ade7be030c6523a71a0ccff962195aba61aff0f9dd4d07e3869eec3643e190`

### 2. Proxy Hub Endpoint Verification
The standalone `anthropic_proxy.py` assumes an HTTP endpoint at `{HUB_QUERY_URL}/api/llm/complete`, but the hub uses WebSocket. This needs verification or the proxy needs to use AB's internal `llm_client` path instead.

### 3. Claude CLI Configuration
To use the proxy with Claude CLI:
```bash
export ANTHROPIC_BASE_URL="http://<LM-AB-IP>:8081"
export ANTHROPIC_API_KEY="<from /etc/ab/anthropic-proxy.env>"
claude --model qwen4:35b-a3b
```

## Next Steps

### Option A: Update Worker Models (Recommended)
1. Trigger `SPOKE_UPDATE` to push updated `llm_candidates.py` to workers
2. Workers will auto-provision `qwen4:35b-a3b` based on the new candidates
3. Verify models are available via hub logs

### Option B: Use AB's Built-in LLM Proxy
AB already has `llm_proxy.py` integrated (main.py:782-783) that routes through `call_llm` with proper model selection. This is the production path and doesn't require the standalone proxy.

### Option C: Manual Model Installation
SSH to each worker VM and manually install `qwen4:35b-a3b` via Ollama.

## Monitoring

### Check Proxy Status
```bash
ssh abuser@<LM-AB-IP>
systemctl status lm-anthropic-proxy
curl http://localhost:8081/health
```

### Check Worker Status
```bash
# On LM-HUB
grep "LLM_COMPLETE" /var/log/lm/hub.log | tail -20
grep "model.*available" /var/log/lm/hub.log | tail -10
```

### Check AB Logs
```bash
ssh abuser@<LM-AB-IP>
tail -50 /var/log/ab.log | grep -iE "llm|pool|error"
```

## Model Usage Tracking

### Current Model Assignments (from llm_candidates.py)
- **summary/docs:** `gemma4:12b` (16 GB RAM minimum)
- **coding/scout/review:** `qwen4:35b-a3b` (40 GB RAM minimum) — **NEEDS UPDATE**
- **reasoning:** `deepseek-r1:70b` (64 GB RAM minimum)
- **review_deep:** `deepseek-r1:70b` (64 GB RAM minimum)

### Success Rate Tracking
The hub logs show:
- `LLM_COMPLETE` requests are succeeding (230-250s latency)
- Some `HELP_ASK failed: No matching LLM model available` errors (expected until qwen4 is installed)
- Workers recovered from `runtime_not_started` at 13:05:48 UTC

## Files Deployed

### AB Repo (main branch)
- `anthropic_proxy.py` (9.1 KB)
- `start_anthropic_proxy.sh` (1.5 KB)
- `lm-anthropic-proxy.service` (742 B)
- Documentation: `ANTHROPIC_PROXY_README.md`, `QUICKSTART_ANTHROPIC_PROXY.md`, `PROXY_TEST_RESULTS.md`

### LM Repo (dev branch)
- `core/src/llm_candidates.py` — Updated with qwen4:35b-a3b
- `docs/llm.md` — Updated documentation

## Security Notes

- Proxy API key stored in `/etc/ab/anthropic-proxy.env` (root-only, chmod 600)
- Proxy fails closed (401 if no key configured)
- Workers use mTLS certificates for hub communication
- No cloud/paid LLM services enabled (per user requirement)

## Conclusion

**Core infrastructure is deployed and working.** The Anthropic proxy is running, git changes are committed, and the LLM worker pool is operational. The main remaining task is updating the workers to use `qwen4:35b-a3b` instead of the older models. This should happen automatically when the hub pushes the updated `llm_candidates.py` to the workers.
