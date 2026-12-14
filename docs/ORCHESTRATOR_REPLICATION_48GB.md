# Replicating the Orchestrator on a 48 GB MacBook Pro

What to tell another Claude instance running locally so it configures itself the
way this session does: a local-model **coordinator/orchestrator** built on
Ollama + `qwen4:35b-a3b`, with the `ask-local` delegation stack and the
`COORDINATOR_RULES.md` operating discipline.

---

## ⚠️ The 48 GB reality (read this first)

The current coordinator runs `qwen4:35b-a3b`, which is **35 GB on disk and
~41–44 GB resident in RAM**. That does **not** fit in 48 GB of unified memory
alongside macOS, Claude Code, and a browser.

**A 48 GB MacBook Pro cannot run the qwen4 orchestrator as-is.** It needs a
smaller model. The honest options:

| Option | Model | Size | Fits 48 GB? | Notes |
|---|---|---|---|---|
| **A. Small coordinator** | a ~12–21 GB coding model (e.g. `qwen3.5:35b-a3b-coding-nvfp4` 21 GB, or a smaller gemma/nemotron MoE) | 12–21 GB | ✅ | Same stack, smaller brain. Recommended. |
| B. Quantized qwen4 | qwen4 at a lower quant (q4/q3) | ~18–24 GB | ⚠️ maybe | Quality drop; not a clean replication. |
| C. Remote GPU | keep 128 GB machine as the GPU, 48 GB Mac is the coordinator talking to it over the network | — | ✅ | This is what `providers.json` `ollama.hosts` / remote-GPU support is for. |

**Everything else about the setup replicates exactly.** Only the model name and
its `num_ctx` change. The rest of this doc is written so you can substitute your
chosen model for `qwen4:35b-a3b`.

---

## Part 1 — The prompt to paste into the new Claude instance

Paste this into the Claude session running on the 48 GB MacBook Pro. It is
self-contained (the new session has no view of this conversation).

```
You are configuring this machine as a local-model ORCHESTRATOR / COORDINATOR,
replicating a setup that already exists on a 128 GB Mac. Work through these
steps in order. Do NOT skip verification steps. This machine has 48 GB of
unified memory, so we use a SMALL coordinator model, not the 35 GB one.

STEP 0 — Report hardware first.
  Run: system_profiler SPHardwareDataType | grep -E "Chip|Memory"
  Report the chip and RAM back to me before proceeding. Confirm this is a
  48 GB machine.

STEP 1 — Install Ollama if missing.
  Check: which ollama && ollama --version
  If missing: brew install ollama, then start it (ollama serve, or the Ollama
  app). Confirm: curl -s http://localhost:11434/api/version

STEP 2 — Pull the coordinator + worker models that FIT 48 GB.
  Pull a SMALL coding coordinator model (choose one that fits in ~20 GB):
    ollama pull qwen3.5:35b-a3b-coding-nvfp4     # 21 GB, good coding coordinator
  Optionally a small fast scout/triage model:
    ollama pull gemma4:26b-a4b                    # 16 GB (skip if RAM is tight)
  Do NOT pull qwen4:35b-a3b or deepseek-r1:70b — they do not fit 48 GB.

STEP 3 — Set the durable context-window parameter on the coordinator model.
  The coordinator needs a modest context window (32k), NOT the 64k/128k used on
  the 128 GB machine. Create a Modelfile that inherits the model and pins num_ctx:
    printf 'FROM qwen3.5:35b-a3b-coding-nvfp4\nPARAMETER num_ctx 32768\nPARAMETER num_predict 4096\nPARAMETER temperature 0.2\n' > /tmp/Modelfile.coord
    ollama create qwen3.5-coord-32k -f /tmp/Modelfile.coord
  (Name it whatever you like; the point is num_ctx 32768 baked into the tag so
  it survives restarts.)

STEP 4 — Set the launchd environment so Ollama picks it up no matter how it
  starts. Append to ~/.zprofile (idempotently):
    launchctl setenv OLLAMA_CONTEXT_LENGTH 32768
    launchctl setenv OLLAMA_NUM_PARALLEL 2
    launchctl setenv OLLAMA_FLASH_ATTENTION 1
    launchctl setenv OLLAMA_KV_CACHE_TYPE q8_0
    launchctl setenv OLLAMA_KEEP_ALIVE 15m
  Then: source ~/.zprofile   (and restart Ollama so it picks them up)
  Verify each with: launchctl getenv OLLAMA_CONTEXT_LENGTH   (expect 32768)

STEP 5 — Install the ask-local delegation stack.
  The orchestrator needs `ask-local` (dispatches work to local models, makes it
  reviewable) and the `delegation-status` SessionStart hook. Full reference for
  both tools (subcommands, config files, gotchas) is in Part 5 of this guide.
  If this machine already has the `ab` repo cloned, run its setup. Otherwise,
  copy these from a machine that has them, or recreate them:
    - ask-local           -> ~/.local/bin/ask-local   (chmod +x)
    - delegation-status   -> ~/claude/bin/delegation-status (chmod +x)
    - providers.json      -> ~/.gemini/config/registry/providers.json (chmod 600)
  Add ~/.local/bin and ~/claude/bin to PATH in ~/.zprofile.

STEP 6 — Configure providers.json for LOCAL-ONLY.
  Edit ~/.gemini/config/registry/providers.json so the "ollama" provider points
  at http://localhost:11434, mode "agent", and its models map to the models you
  pulled in Step 2 (coordinator/default/gather = your small coord model;
  fast/coding = a small model). Set every cloud provider (openrouter, google,
  nvidia, ollama-cloud) to "enabled": false — this machine is local-first, no
  cloud. Never print or commit the file contents (it may hold keys).

STEP 7 — Install the coordinator rules.
  Place COORDINATOR_RULES.md at the workspace root (~/vscode/COORDINATOR_RULES.md)
  and make sure CLAUDE.md points a reader at it. The rules are the operating
  discipline: coordinator dispatches/verifies and does not write routine code;
  local-first invariant; two-phase investigate-then-act; verification by a
  different model; <50% context headroom.

STEP 8 — Add the SessionStart hook to ~/.claude/settings.json so every session
  sees the live stack. Under "hooks" -> "SessionStart", add a command hook that
  runs: $HOME/claude/bin/delegation-status 2>/dev/null || true

STEP 9 — Verify end to end.
  a) ollama list                     -> your coord model present
  b) launchctl getenv OLLAMA_CONTEXT_LENGTH -> 32768
  c) ollama ps                       -> loads without OOM (watch resident size)
  d) ask-local providers             -> ollama listed, cloud disabled
  e) ask-local gather --dir <a-small-repo> "what does this repo do" \
        --provider ollama --model <your-coord-model>
     -> returns a cited report (proves gather works)
  f) Start a fresh Claude session and confirm the SessionStart hook prints the
     delegation stack.

Report each step's result. If any model fails to load under 48 GB (OOM), STOP and
tell me — do not silently fall back to a bigger model.
```

---

## Part 2 — The runbook, step by step (what the prompt above expands to)

### 2.1 Hardware + Ollama
```bash
system_profiler SPHardwareDataType | grep -E "Chip|Memory"   # confirm 48 GB
which ollama && ollama --version || brew install ollama
ollama serve &                      # or launch the Ollama.app
curl -s http://localhost:11434/api/version
```

### 2.2 Models that fit 48 GB
The 128 GB machine runs `qwen4:35b-a3b` (35 GB) as coordinator. **That will not
fit here.** Pull a smaller coordinator:
```bash
ollama pull qwen3.5:35b-a3b-coding-nvfp4   # 21 GB — good coding coordinator
ollama pull gemma4:26b-a4b                  # 16 GB — optional fast/scout slot
```
Skip `qwen4:35b-a3b` (35 GB) and `deepseek-r1:70b` (42 GB) entirely.

### 2.3 The context-window tuning (the core of "make it work like an orchestrator")
Two layers, both must agree:

**(a) Durable — bake `num_ctx` into the model tag** so it survives launchd/env
resets. This is what actually pins the window:
```bash
printf 'FROM qwen3.5:35b-a3b-coding-nvfp4\nPARAMETER num_ctx 32768\nPARAMETER num_predict 4096\nPARAMETER temperature 0.2\n' > /tmp/Modelfile.coord
ollama create qwen3.5-coord-32k -f /tmp/Modelfile.coord
```
On the 128 GB machine this is `num_ctx 65536`; here use **32768** because the
window has to fit in 48 GB alongside everything else.

**(b) launchd env** so `ollama serve` picks it up regardless of how it starts:
```bash
launchctl setenv OLLAMA_CONTEXT_LENGTH 32768
launchctl setenv OLLAMA_NUM_PARALLEL 2
launchctl setenv OLLAMA_FLASH_ATTENTION 1
launchctl setenv OLLAMA_KV_CACHE_TYPE q8_0
launchctl setenv OLLAMA_KEEP_ALIVE 15m
```
Persist them in `~/.zprofile` (same five lines) so they survive reboots, then
`source ~/.zprofile` and restart Ollama. Verify: `launchctl getenv
OLLAMA_CONTEXT_LENGTH` → `32768`.

Why these five:
- `OLLAMA_FLASH_ATTENTION=1` — speeds long context, cuts memory.
- `OLLAMA_KV_CACHE_TYPE=q8_0` — halves KV-cache memory; makes a 32k window cheap.
- `OLLAMA_NUM_PARALLEL=2` — the GPU flock serialises inference anyway.
- `OLLAMA_KEEP_ALIVE=15m` — survives brief pauses, unloads when truly idle.

### 2.4 The `ask-local` delegation stack
- `~/.local/bin/ask-local` — the dispatcher. Subcommands: `submit run status
  result diff wait cancel providers gather stats verify cooldown`. It uses
  `claude -p` with `ANTHROPIC_BASE_URL` pointed at Ollama so a local model gets
  the full Claude Code tool surface against a scoped directory.
- `~/claude/bin/delegation-status` — the SessionStart health check that prints
  the live stack (ollama up/down, providers, cooldowns).
- `~/.gemini/config/registry/providers.json` (chmod **600**) — the credential +
  capability registry read by `ask-local` and `router.py`.

Add both bins to PATH in `~/.zprofile`:
```bash
export PATH="$HOME/.local/bin:$HOME/claude/bin:$PATH"
```

### 2.5 `providers.json` — local-only shape
The `ollama` provider, local, agent mode:
```json
{
  "providers": {
    "ollama": {
      "enabled": true, "mode": "agent",
      "base_url": "http://localhost:11434", "auth": "none", "api_key": "",
      "cost": "free", "data": "on-device",
      "models": {
        "coordinator": "qwen3.5-coord-32k",
        "default":     "qwen3.5-coord-32k",
        "gather":      "qwen3.5-coord-32k",
        "fast":        "gemma4:26b-a4b",
        "coding":      "gemma4:26b-a4b"
      }
    }
  }
}
```
Set every cloud provider (`openrouter`, `google`, `nvidia`, `ollama-cloud`) to
`"enabled": false`. This machine is **local-first, no cloud** (matches
COORDINATOR_RULES.md §2). **Never print, log, or commit this file's contents.**

### 2.6 Coordinator rules
Place `COORDINATOR_RULES.md` at the workspace root and point `CLAUDE.md` at it.
The rules that make a session behave as an orchestrator:
- Coordinator **dispatches, reviews, verifies** — does not write routine code
  (edits ≤5 lines only).
- **Local-first invariant**: all coding/scout/investigation goes to local Ollama
  at $0; no cloud.
- **Two-phase**: `gather` (read-only, cited) before any write dispatch.
- **Verification is structural**: a different model checks the diff
  (`ask-local verify`); never accept on read-and-nod.
- **<50% headroom**: compact/clear before context exceeds ~50% of `num_ctx`.

### 2.7 SessionStart hook
In `~/.claude/settings.json`, under `hooks` → `SessionStart`, add:
```json
{ "hooks": [ { "type": "command",
  "command": "$HOME/claude/bin/delegation-status 2>/dev/null || true",
  "timeout": 10, "statusMessage": "Checking delegation stack..." } ] }
```

### 2.8 Verification
```bash
ollama list                              # coord model present
launchctl getenv OLLAMA_CONTEXT_LENGTH   # 32768
ollama ps                                # loads, no OOM — watch resident GB
ask-local providers                      # ollama listed, cloud disabled
ask-local gather --dir <small-repo> "what does this repo do" \
  --provider ollama --model qwen3.5-coord-32k   # cited report = gather works
```
Then start a fresh Claude session and confirm the hook prints the delegation
stack.

---

## Part 3 — What changes vs. the 128 GB machine (cheat sheet)

| Setting | 128 GB (this session) | 48 GB (replication) |
|---|---|---|
| Coordinator model | `qwen4:35b-a3b` (35 GB) | a ≤21 GB coding model (e.g. `qwen3.5-coord-32k`) |
| `num_ctx` | 65536 | **32768** |
| `OLLAMA_CONTEXT_LENGTH` | 65536 | **32768** |
| Resident coordinator | ~41–44 GB | ~13–24 GB |
| Reviewer / frontier | `deepseek-r1:70b` (42 GB) + frontier bridge | **drop** — no room; use a second small model or a remote GPU |
| Cloud providers | mostly disabled, AGY bridge | **all disabled** (local-only) |
| `OLLAMA_FLASH_ATTENTION` / `KV_CACHE_TYPE` / `NUM_PARALLEL` / `KEEP_ALIVE` | 1 / q8_0 / 2 / 15m | identical |
| `ask-local`, `delegation-status`, `providers.json`, `COORDINATOR_RULES.md` | present | identical |

---

## Part 4 — If 48 GB is too tight even for the small coordinator

Run the coordinator **remotely**: keep the 128 GB machine as the GPU and point
the 48 GB Mac's `ask-local` / `providers.json` at it over the network. The
`providers.json` `ollama.hosts` mechanism and per-host GPU locks
(`/tmp/agy_ollama_gpu_<hash>.lock`) already support multiple Ollama endpoints —
add the 128 GB box as a remote host and let the Mac dispatch there. This keeps
the Mac's 48 GB free for Claude Code while the heavy inference stays on the big
machine.

---

## Part 5 — Delegation tooling reference (`ask-local` + `delegation-status`)

These are the two tools that make a Claude session an *orchestrator* rather than
a chat loop. Both are small Python scripts; the setup in Parts 1–2 installs
them. This section documents what each one is and how to confirm it works.

### 5.1 `ask-local` — `~/.local/bin/ask-local`

**What it is.** A dispatcher that sends bulk work to a local model and makes the
result reviewable. The pattern is AppBuilder's: a *worker* does the work
unattended, and a *skeptical reviewer* (the Claude session that dispatched it)
decides whether the result is acceptable.

**Mechanism.** `claude -p` is the agent harness; `ANTHROPIC_BASE_URL` decides
which brain runs it. Pointed at Ollama, a local model gets the full Claude Code
tool surface (Read/Edit/Bash/Grep) against a scoped directory, so it can do real
work — not just emit text. Jobs run **detached** so the dispatcher does not
block: submit several, keep working, collect later. For a job that edited a git
repo, `diff` returns the patch it produced — the artifact worth reviewing.

**Subcommands:**

| Command | Purpose |
|---|---|
| `submit --provider P [--dir D] [--build] "<task>"` | dispatch a job in the background |
| `run --provider P "<task>"` | dispatch and wait (synchronous) |
| `status` | list jobs and their state |
| `result <job>` | print a job's answer |
| `diff <job>` | print the patch a job produced |
| `wait <job>` | block until a job finishes |
| `cancel <job>` | kill a running job |
| `providers` | list configured providers (**never prints keys**) |
| `gather --dir D "<symptom>"` | phase 1: read-only investigate, citations required |
| `stats` | per-model success rate and median duration |
| `verify <job> [--reviewer M]` | have a **peer** model skeptically review a finished job |
| `cooldown` | show or clear model cooldowns |

**Config it reads:**
- `~/.gemini/config/registry/providers.json` (chmod 600) — provider registry.
- `~/.gemini/config/registry/state/cooldown.json` — live cooldown state.

**Gotchas to know before relying on it:**
- `total_cost_usd` on a local run is **fabricated** — Claude Code prices an
  unrecognised model name from its own table. Nothing is billed.
- `gather` refuses to return a report with fewer than `--min-citations`
  `file:line` references, because an uncited report means nobody looked.
- `verify` picks a peer reviewer that is **never the author** of the job.

### 5.2 `delegation-status` — `~/claude/bin/delegation-status`

**What it is.** The SessionStart health check for the local-model stack.
`CLAUDE.md` describes the stack *statically*; this supplies the **live** state it
cannot know — so every new session opens knowing what is actually available right
now.

**What it reports** (as a `SessionStart` hook `additionalContext` string):
- `ollama <version> up` — or `ollama DOWN` with the fix (`ollama serve`).
- `resident: <model> (<N>GB)` — models currently loaded in memory.
- `providers ready: <name> -> <default model> [mode]` — usable providers.
- `providers unavailable: <name> (disabled / no key / placeholder key)`.
- `in cooldown, do not select: <model> (<N>m, <N> fails)` — live cooldowns.

**Design constraints:**
- **Fast and fail-open.** It runs before every session, uses 2-second timeouts,
  and never blocks startup on a slow network. A broken health check must never
  block a session — on any exception it prints a one-line "status check failed"
  context and exits 0.
- **Never prints API key values** — only provider names, default models, and
  modes.
- Reads `providers.json` from `~/.gemini/config/registry/` (falling back to the
  legacy `~/claude/` dir) and cooldowns from `state/cooldown.json`.

**Wiring.** It is registered as a `SessionStart` command hook in
`~/.claude/settings.json` (see Part 2.7):

```json
"hooks": { "SessionStart": [ { "hooks": [ {
  "type": "command",
  "command": "$HOME/claude/bin/delegation-status 2>/dev/null || true",
  "timeout": 10,
  "statusMessage": "Checking delegation stack..."
} ] } ] }
```

### 5.3 Confirm both work

```bash
# ask-local sees the providers and never leaks keys:
ask-local providers

# delegation-status prints the live stack as a SessionStart envelope:
~/claude/bin/delegation-status
# expect: {"hookSpecificOutput": {"hookEventName": "SessionStart",
#          "additionalContext": "Delegation stack: ollama 0.x up | resident: ... | providers ready: ..."}}

# end-to-end: a cited gather report proves the whole loop:
ask-local gather --dir <a-small-repo> "what does this repo do" \
  --provider ollama --model <your-coord-model>
```