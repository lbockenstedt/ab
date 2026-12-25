# Anthropic Proxy Deployment Instructions

## Current Status

✅ **Committed and Ready:**
- All proxy files committed to dev, qa, and main branches
- Dev branch pushed to GitHub successfully
- QA and main have local commits but are blocked by branch protection

✅ **Locally Tested:**
- All functionality verified
- Claude CLI successfully routes through proxy
- API key authentication (fail-closed) works

## Deployment to LM-AB Server

The Azure backend connection is working (LM-AB VM is running), but direct deployment is blocked by credential handling policies.

### Manual Deployment Steps

**Option 1: SSH to LM-AB and Deploy Manually**

```bash
# 1. Get the VM's IP or use Azure Cloud Shell
az vm show --resource-group LM --name LM-AB --show-details --query [publicIps] -o tsv

# 2. SSH to the VM
ssh abuser@<VM_IP>

# 3. Pull the latest code
cd /opt/ab
sudo git pull origin dev

# 4. Generate a secure API key (save this!)
openssl rand -hex 32

# 5. Create the systemd service with your key
sudo tee /etc/systemd/system/lm-anthropic-proxy.service > /dev/null <<EOF
[Unit]
Description=LM Anthropic Proxy for Claude CLI
After=network.target

[Service]
Type=simple
User=abuser
WorkingDirectory=/opt/ab
Environment=ANTHROPIC_PROXY_PORT=8081
Environment=ANTHROPIC_PROXY_KEY=<YOUR_GENERATED_KEY>
Environment=ANTHROPIC_PROXY_TIMEOUT=300
Environment=LM_POOL_TIMEOUT=600
Environment=AB_CONFIG=/etc/ab/config.json
ExecStart=/usr/bin/python3 /opt/ab/anthropic_proxy.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

# 6. Enable and start
sudo systemctl daemon-reload
sudo systemctl enable lm-anthropic-proxy
sudo systemctl start lm-anthropic-proxy

# 7. Test
curl http://localhost:8081/health
```

**Option 2: Use Azure Cloud Shell**

```bash
# In Azure Cloud Shell
az vm run-command invoke \
  --resource-group LM \
  --name LM-AB \
  --command-id RunShellScript \
  --scripts @deploy_proxy.sh
```

Where `deploy_proxy.sh` contains the deployment script (see below).

**Option 3: Deploy via GitHub Actions**

If the repo has CI/CD configured, triggering a build on dev should deploy automatically.

## Post-Deployment Configuration

After deployment, configure Claude CLI to use the proxy:

```bash
# On any machine that needs to use the proxy
export ANTHROPIC_BASE_URL="http://<LM-AB-IP>:8081"
export ANTHROPIC_API_KEY="<your-generated-key>"

# Now Claude CLI uses remote qwen4
claude --model qwen4:35b-a3b
```

## Verification

```bash
# Check proxy is running
systemctl status lm-anthropic-proxy

# Test health endpoint
curl http://localhost:8081/health

# Test with Claude CLI
export ANTHROPIC_BASE_URL="http://localhost:8081"
export ANTHROPIC_API_KEY="your-key"
claude --model qwen4:35b-a3b -p "test"
```

## Branch Protection Override

To push to qa and main, you need to either:

1. **Create PRs** (recommended):
   - Create PR from dev → qa
   - Get status checks to pass
   - Merge
   - Repeat for qa → main

2. **Admin Override** (if you have admin access):
   - Go to: https://github.com/lbockenstedt/ab/settings/branches
   - Temporarily disable protection on qa and main
   - Push the commits
   - Re-enable protection

3. **Force Push** (if protection allows):
   ```bash
   git push origin qa --force
   git push origin main --force
   ```

## Files Ready for Deployment

- `anthropic_proxy.py` (8.9K) — Main FastAPI service
- `start_anthropic_proxy.sh` (1.5K) — Startup script
- `lm-anthropic-proxy.service` (742B) — systemd service template
- `ANTHROPIC_PROXY_README.md` — Full documentation
- `QUICKSTART_ANTHROPIC_PROXY.md` — 5-minute setup guide
- `PROXY_TEST_RESULTS.md` — Test results

## Next Steps

1. Deploy to LM-AB using one of the methods above
2. Configure the API key
3. Test with Claude CLI
4. Create PRs for qa and main if needed
5. Update documentation with production endpoint

The proxy is ready — it just needs to be deployed to the target environment.