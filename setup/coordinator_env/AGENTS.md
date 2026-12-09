# Machine-Local AI Tooling Bootstrap

All engineering, workflow, local-first routing, safety-exception, and pre-push
review rules live in each repository's **`AGENTS.md`** and
**`.github/ai-rules.md`** (synced from `lm`). Never override or duplicate
repository rules here.

This machine-local guide covers only the optional CLI helper tools installed
under `~/.gemini/config/`.

## 1. Local & Remote GPU Model Router (`~/.gemini/config/registry/router.py`)

- **Local & remote Ollama + provider config:** All machine-local options
  (local/remote Ollama GPU hosts under `ollama.hosts`, plus optional OpenRouter
  / provider settings under `providers`, with `OPENROUTER_API_KEY` read from
  the environment first) live in one local file:
  `~/.gemini/config/registry/providers.json` (or `OLLAMA_HOSTS` env override).
  Never hardcode workstation or remote GPU IPs or API keys in shared repos.
  Model thinking is disabled (`"think": false`).
- **Per-host GPU locks:** Local and remote Ollama dispatches acquire per-host
  locks (`/tmp/agy_ollama_gpu_<hash>.lock`) to prevent contention on any single
  GPU while allowing local and remote GPUs to run in parallel.
- **Common commands:**
  - `python3 ~/.gemini/config/registry/router.py hosts` — show configured
    local/remote Ollama endpoints, status, and live loaded models.
  - `python3 ~/.gemini/config/registry/router.py stats` — show reliability
    scores and local install status.
  - `python3 ~/.gemini/config/registry/router.py select --task scout|code_generation|review`
    — pick the best installed worker for a task.
  - `python3 ~/.gemini/config/registry/router.py dispatch --task-type code_generation --prompt "..."`
    — dispatch a scoped task to the selected worker and log the outcome.

## 2. PR Auto-Fix Monitor (`~/.gemini/config/skills/pr-fix-loop/pr_loop.py`)

Only process PRs dispatched by this workstation; never mutate unrelated PRs.

- `python3 ~/.gemini/config/skills/pr-fix-loop/pr_loop.py scan` — inspect
  tracked open PRs for AppBuilder review rejections.
- `python3 ~/.gemini/config/skills/pr-fix-loop/pr_loop.py spec <REPO> <PR_NUMBER>`
  — extract the review defect specification for targeted remediation.

## 3. Secrets & Boundaries

- Never output, log, or commit values from `.env`, `.env.lock`, `keys.json`,
  `providers.json`, `oauth_creds.json`, or `*.key`.
- Follow each repository's `AGENTS.md`, `.github/ai-rules.md`, and
  `.github/model-policy.json` for all coding, escalation, and pre-push review
  decisions.
