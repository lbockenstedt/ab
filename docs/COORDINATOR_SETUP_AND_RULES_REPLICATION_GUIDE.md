# Antigravity Coordinator Setup, Architecture & Rules Replication Guide

This guide contains the complete rules, model hierarchy, architectural invariants, and step-by-step instructions to replicate this entire autonomous coordinator and local GPU audit/remediation setup on any workstation or server.

---

## 1. System Architecture Overview

```
                          ┌──────────────────────────────────────┐
                          │   Coordinator Session (Gemini Flash)  │
                          │        gemini-3.8-flash-high         │
                          │   Orchestrates, Formulates, Verifies │
                          └──────────────────┬───────────────────┘
                                             │
               ┌─────────────────────────────┼─────────────────────────────┐
               ▼                             ▼                             ▼
    ┌─────────────────────┐       ┌─────────────────────┐       ┌─────────────────────┐
    │  Tier 1 Local Scout │       │ Tier 2 Local Coder  │       │Tier 3 Local Frontier│
    │      (Ollama)       │       │      (Ollama)       │       │      (Ollama)       │
    │  gemma2:9b (4.9s)   │       │   qwen3.8-27b-mlx   │       │   deepseek-r1:70b   │
    │  $0 Cost / No Limit │       │   $0 Cost Coding    │       │ $0 Frontier Skeptic │
    └─────────────────────┘       └──────────┬──────────┘       └─────────────────────┘
                                             │ (Escalation ONLY on failure / explicit mandate)
                                             ▼
                                  ┌─────────────────────┐
                                  │   Tier 3 Cloud      │
                                  │ Claude / GPT / Gem4 │
                                  │ Single-Shot Fallback│
                                  └─────────────────────┘
```

The ecosystem operates on an **Absolute Local-First Invariant**:
- 100% of scouting, initial implementation, commit drafting, linting, unit tests, and boundary checks run locally on Ollama at **$0 operational token cost**.
- Multi-model inference contention is prevented via an exclusive hardware lock (`/tmp/agy_ollama_gpu.lock`).
- Cloud models (Anthropic Claude, OpenAI, Gemini Pro/Hydrogen) are gated behind explicit failure escalations or user directives, with zero carryover across tasks.

---

## 2. Complete Coordinator Principles & Rules

The rules below are loaded into the Coordinator's session prompt via `~/.gemini/config/AGENTS.md`.

### 1. Coordinator Principles
1. **Gemini Flash Coordinator Invariant:**
   * The interactive Coordinator session is permanently assigned to **Gemini Flash** (`gemini-3.8-flash-high`) for rapid, low-latency orchestration without burning frontier quotas on conversational turns.
2. **Formulate, Dispatch, Verify — Scout Delegation Pattern:**
   * Never drain the coordinator's reasoning context reading dozens of files inline.
   * Dispatches the Tier 1 Local Scout (`gemma2-9b-scout-16k:latest` on Ollama, executing in ~4.9s) to retrieve information and return concise summaries with mandatory `file:line` citations.
   * **Standing Local Scout Exemption (Zero Approval Required):** Dispatches to the Local Scout are purely read-only on local hardware with zero token cost. The Coordinator NEVER needs user approval or a gated stop-turn to run the Local Scout.
3. **Two-Phase Investigation Before Mutation:**
   * Research and comprehension first: locate target files with line citations before dispatching write tasks. Never dispatch blind mutations.
4. **Gated Confirmation Before Dispatch:**
   * **Standing Autonomous Rework Exemption:** Once a task or PR has been initially approved or dispatched, all subsequent rework, bug fixes, test failure remediations, and lint corrections are submitted to the Local GPU automatically without waiting for user approval.
   * **Gated Stop-Turn Requirement:** Gated confirmation with a stop-turn is required ONLY for: (a) initial dispatch of a brand-new task before work begins, (b) escalating coding to a Cloud model, or (c) major changes in architectural scope.
   * **Mandatory Disclosure:** Must state affected files, line ranges, proposed changes, target model name, provider (Local GPU Ollama vs Cloud), capability tier, and reliability score.
   * **Absolute Local-First Coding Invariant:** All code mutations, REST endpoints, UI templates, script logic, refactors, and bug fixes MUST be dispatched to the Local GPU (`qwen3.8-27b` / `qwen3.5:35b`) on the first attempt at $0 cost.
   * **Zero Cloud Carryover Invariant:** Cloud worker authorization is strictly single-shot and immediately expires upon task completion. Every new task resets to Local GPU.
   * **Local GPU Dispatch Invariant:** `invoke_subagent` ONLY runs cloud Gemini models! All Local GPU tasks MUST be dispatched via `python3 ~/.gemini/config/registry/router.py dispatch --model <MODEL> --provider ollama ...` or direct Ollama API requests under `/tmp/agy_ollama_gpu.lock`.
5. **Trust Verification Over Claims ("Code Looks Right But Fails" Prevention):**
   * Generated diffs must be structurally verified.
   * **Backend Logic & Parsers (Python):** Mandatory unit test pairing. Every fix or logic change must execute and pass local `pytest`.
   * **Frontend UI (Vanilla JS/CSS):** Structural validation; ensure shared global containers (e.g. `_lmToastRegion`) are never mutated.
   * **Anti-Ramble Guardrail:** Any worker output exceeding 10 KB on a bounded task or opening with stream-of-consciousness filler is treated as an execution failure and penalized.
6. **Always Update PR Notes & Context:**
   * Update PR body and descriptive comments on GitHub to articulate root causes, functional changes, parity status, and test results.
7. **Direct Coordinator Remediation Exception (The Two-Failure Rule):**
   * The Coordinator is strictly forbidden from executing direct code changes on source files during normal operation.
   * **Exception:** If and only if the build, execution, or review process fails **twice in a row** (verified by `router.py check_guard <FILE>` returning `PERMITTED`), the Coordinator is explicitly permitted to intervene directly using its frontier reasoning resources.
8. **Multi-Model Dispatch Authority:**
   * Authorized to dispatch across **Anthropic** (`claude-opus-5-5-high`, `claude-sonnet-5-5-high`), **OpenAI** (`gpt-oss-120b-medium`), **Local GPU Ollama** (`qwen3.8-27b`, `deepseek-r1:70b`), and **Google Gemini**.
9. **Session Clearing & Stateless Resumption ("Dispatch & Clear"):**
   * All task plans, requirements, and progress are saved to disk (`agy_coordinator_plan.md` or git). Typing `/clear` resets context to 0 tokens without losing work.
10. **Worker Anti-Bloat Guardrail (Max 10 Lines Return):**
    * Dispatched workers write all code and test outputs directly to disk/git, returning only a compact summary (≤ 10 lines) to the coordinator.
11. **Mandatory Local GPU Execution for Commits & Verifications:**
    * Git staging, commit message drafting (with Intent & Problem Statements), deterministic verifications (`node --check`, `fleet_checks.py`), and test runs (`pytest`) MUST be executed locally on Ollama at $0 cost.
12. **Continuous Setup & Replication Synchronization Invariant (GitHub Rule Lock):**
    * Whenever changes, enhancements, or bug fixes are made to this setup (including coordinator rules, router logic in `router.py`, local model configurations, sizing metrics, audit panels, or PR fix loops), once verification confirms that the changes work (all tests pass and behavior is verified/locked), the Coordinator MUST immediately synchronize and commit these updates to GitHub (`ab/setup/coordinator_env/` and replication documentation).
    * This guarantees that any machine replicating the setup via `setup_coordinator.sh` always receives the live, verified, locked-in state.

---

## 3. Multi-Model Routing & Reliability Scoring

Managed via the **Native Model Router** (`~/.gemini/config/registry/router.py`):

1. **Capability Tiers:**
   - **Tier 1 (Scout):** `gemma2:9b` on Ollama (~4.9s execution, 16k context, read-only).
   - **Tier 2 (High-Throughput Coding):** `qwen3.8-27b-mlx-256k-auto` or `qwen3.5:35b-coding` on Ollama.
   - **Tier 3 (Frontier Reasoning & Skeptical Review):** `deepseek-r1:70b` on Ollama.
   - **Tier 3 Cloud Escalation:** `claude-opus-5-5-high` or `gemini-4-hydrogen-high` (only after local failure).
2. **Amplified Rework Penalty:**
   - Output requiring rework or triggering PR rejection logs:
     ```bash
     python3 ~/.gemini/config/registry/router.py record --model <MODEL> --provider <PROV> --status REWORK_REQUIRED --rework
     ```
   - Incurs a **double penalty ($2\times$)** in `reliability.db`. Two consecutive failures trigger a 45-minute cooldown.
3. **Local GPU Process Lock:**
   - Inferences on Ollama serialize under an exclusive flock at `/tmp/agy_ollama_gpu.lock` to prevent Unified Memory / VRAM contention.
4. **Idempotency & Zero-Diff Detection:**
   - Never dispatch duplicate jobs while one is in-flight.
   - A zero-diff completion is treated as an execution failure.

---

## 4. App Builder PR Auto-Fix Loop

Monitors and automatically repairs pull requests reviewed by App Builder:
- **Scope Limitation:** Only PRs dispatched by this coordinator that subsequently receive `🔴 REJECTED` (`Recommendation: DENY`) from the Skeptical Review or State-Logic panels are processed.
- **Execution:**
  ```bash
  # Scheduled scan
  python3 ~/.gemini/config/skills/pr-fix-loop/pr_loop.py scan

  # Generate defect spec from PR comment panels
  python3 ~/.gemini/config/skills/pr-fix-loop/pr_loop.py spec <REPO> <PR_NUMBER>
  ```
- **Post-Push Check:** Schedule a 10-minute check after pushing PR remediation commits to capture immediate reviewer feedback.

---

## 5. Fleet Sizing Metrics & Context Headroom Rules

Full specifications are codified in `codebase_audit/data/sizing_metrics.json`:

### 1. Fleet Slice Sizing Percentiles
| Percentile | Lines | Total Chars | Approx. Tokens | Content Type |
|---|---|---|---|---|
| **p10 (Small)** | 8 lines | 938 chars | ~234 tokens | Small standalone utility |
| **p25 (Low)** | 52 lines | 2,700 chars | ~675 tokens | Helper group |
| **p50 (Median)** | 168 lines | 8,614 chars | ~2,153 tokens | Standard spoke command handler |
| **p75 (High)** | 245 lines | 13,081 chars | ~3,270 tokens | Service manager or protocol parser |
| **p90 (Upper)** | 274 lines | 15,473 chars | ~3,868 tokens | Multi-method dispatch module |
| **p95 (Cap)** | 304 lines | 18,875 chars | ~4,718 tokens | Large multi-role connection adapter |

- **Slice Line Cap:** `max_lines_per_slice = 250` lines.
- **System Prompt Overhead:** ~2,500 chars (~650 tokens).
- **Total Average Payload:** ~11,000 chars (~2,800 tokens).
- **Model Output Limit (`num_predict`):** 4,096 tokens.

### 2. App Builder PR Review Diff Ceilings (`ab/pr_review.py`)
- **Per-File Patch Cap (`_PANEL_PATCH_CHARS`):** 20,000 characters (~5,000 tokens) per modified file.
- **Total PR Diff Budget (`_PANEL_DIFF_CHARS`):** 60,000 characters (~15,000 tokens) combined.
- **File Limit (`_PANEL_MAX_FILES`):** Top 40 changed files per PR.
- **Metadata Context:** PR Title + up to 1,000 chars description body.

### 3. Context Window Headroom Invariant (`num_ctx = 32768`)
- Configured to `32,768` tokens (~131,072 characters) across local Ollama instances.
- **Invariant:** Average audit slice uses 8.5% of context window; upper p95 uses 14.4%; large PR diff uses 45.7%. All payloads utilize **less than 50%** of the active context window, ensuring 100% prompt recall with zero middle-token degradation.

---

## 6. Fleet Invariants & Commit Standards

1. **Branching Model:** `dev -> qa -> main`. Promotion carries code only; direct pushes to `dev` are permitted.
2. **Never Hand-Edit `VERSION`:** Version files are branch-owned and incremented strictly by automation.
3. **Single Repo per PR:** Cross-repo changes must be divided into separate pull requests with backward-compatible wire contracts.
4. **Mandatory Commit Message Structure:**
   ```
   <type>(<scope>): <summary>

   Intent:
   <Why this change is being made and what user/system goal it achieves>

   Problem Statement:
   1. <Defect or gap 1>
   2. <Defect or gap 2>

   Remediation:
   - <Concrete code change 1>
   - <Concrete code change 2>
   - <Verification results and tests run>
   ```

---

## 7. Step-by-Step Machine Setup Runbook

To duplicate this setup on another machine:

### Step 1: Clone Repositories
```bash
mkdir -p ~/vscode
cd ~/vscode
git clone https://github.com/lbockenstedt/ab.git
git clone https://github.com/lbockenstedt/lm.git
```

### Step 2: Run the Setup Automation Script
Execute the pre-packaged setup script from `ab`:
```bash
bash ~/vscode/ab/setup/coordinator_env/setup_coordinator.sh
```
This automatically:
- Creates `~/.gemini/config/registry/`, `~/.gemini/config/skills/pr-fix-loop/`, and `/tmp/audit_reports/`.
- Installs `~/.gemini/config/AGENTS.md` (the global coordinator rules).
- Installs `~/.gemini/config/registry/router.py` (the model router & lock).
- Installs `~/.gemini/config/skills/pr-fix-loop/pr_loop.py` (the PR auto-fix tool).
- Initializes `~/.gemini/config/registry/reliability.db`.

### Step 3: Install & Start Ollama
1. Install Ollama:
   - **macOS:** `brew install ollama` (or download from [ollama.com](https://ollama.com))
   - **Linux:** `curl -fsSL https://ollama.ai/install.sh | sh`
2. Start the Ollama daemon:
   ```bash
   ollama serve
   ```
3. Pull the required model hierarchy:
   ```bash
   # Tier 1 Scout (Fast reconnaissance)
   ollama pull gemma2:9b

   # Tier 2 Coding (Default implementation worker)
   ollama pull qwen2.5:32b   # or qwen3.5:35b-coding / qwen3.8:27b

   # Tier 3 Frontier Reasoning (Local skeptical audit)
   ollama pull deepseek-r1:70b  # (Requires >= 40GB VRAM / Unified Memory)
   ```

### Step 4: Configure Cloud API Keys (Optional)
If using cloud escalation models (Anthropic, OpenAI, OpenRouter):
```bash
cp ~/.gemini/config/registry/providers.json.example ~/.gemini/config/registry/providers.json
# Edit providers.json and insert your API keys
```

### Step 5: Verify the Environment
```bash
# 1. Verify Model Router & Reliability DB
python3 ~/.gemini/config/registry/router.py status

# 2. Verify Deterministic Boundary Tests (<1s)
python3 -m ab.codebase_audit.cli test

# 3. Query Registered Scenarios
python3 -m ab.codebase_audit.cli scenarios

# 4. Query Sizing Rules via CLI
python3 -m ab.codebase_audit.cli sizing
```
When all commands return clean output and tests pass, the machine is 100% configured and operates identically to the primary coordinator.
