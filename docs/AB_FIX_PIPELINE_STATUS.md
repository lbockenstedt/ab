# AppBuilder Autonomous Fix Pipeline — Status & Resume Runbook

> **Purpose:** Durable handoff so the AB autonomous issue-fixing effort can resume after
> this monitoring loop stops or the session is lost. Snapshot taken **2026-12-23 ~05:30
> local (Central) / 11:30 UTC**. Last verified good state: `ab.service` `active`, zero
> errors across all monitor ticks since 2026-12-22 23:03 local, classifier status
> PROGRESS, monitor dispatch verified end-to-end after the .103 model rotation;
> stale-issue reaper PR #1027 open awaiting merge-gate authorization.

---

## 1. The goal (standing directive)

AB should autonomously **triage, diagnose, and fix the ~79–80 open issues** in
GitHub (lbockenstedt/lm and related repos), **including building features**, using the
LabManager (LM) LLM pool. qwen4 was deployed to the pool and verified working. The
pipeline must be able to fix all of these issues **with enough retries**, without human
intervention per-issue, gated only by the review panel and the human-reviewed boundary
path.

Supporting goals already met:
- **Orchestrator replication guide** for a 48 GB MacBook Pro — `docs/ORCHESTRATOR_REPLICATION_48GB.md` (PR #858, open).
- **Deploy directive** satisfied: the three reviewer/pipeline fixes (#846–#848) are deployed and verified on the VM.

---

## 2. Current status (snapshot 2026-12-23 ~05:30 local)

### System health
- **ab.service (LM-AB):** `active`; every monitor tick since 2026-12-22 23:03 local
  reports `errors=0` and classifier status `PROGRESS` (nvidia
  `nemotron-3.5-super-vl-120b-a12b`): service healthy, pool tasks succeeding,
  fix PRs open.
- **Monitor daemon (this Mac):** running from branch `fix/monitor-resilient-remote-model`
  (**PR #1026** open), ~31-minute ticks; probe → classify → auto-remediate. Dispatch
  verified end-to-end twice on 2026-12-23 (manual `--once` tick and the daemon's own
  04:45:30 local tick).
- **Backlog stagnation** (`BACKLOG_NOT_CLOSING`, stagnant_ticks ≥ 20) root-caused,
  two parts:
  1. **15 open AB PRs** (14 AI-fix + #1026) all have green CI (`ab/review`,
     `checks/rules`, `test`) but no review decisions — held at the **human merge
     gate** by design (`pr_review` skips AB's own PRs; `feature_automerge_enabled`
     off). Not a pipeline fault.
  2. **Stale tail no sweep drains:** issues handed to a human that nobody acted on,
     and issues whose fix PR was closed unmerged, never close through any sweep →
     open count flat → stagnation alarm never clears. **PR #1027** adds the reaper
     that drains this tail (independent review: two rounds, both APPROVE; awaiting
     merge-gate authorization).

### .103 model rotation (2026-12-22) and the monitor fix
- `qwen4:35b-a3b` and `qwen3.6:35b-a3b-coding` are **gone** from
  `http://172.16.1.103:11434`. Current models include: `qwen3.8-27b-64k:latest`,
  `qwen3.8:27b-mlx`, `gemma4:12b`, `qwen3.8-27b-64k`, `muse-glimmer:30b-mlx`,
  `mimo-v2.6:9b-nvfp4`, `qwen3.8:27b-dflash2-nvfp4`, `gemma4-12b-64k:latest`.
- The monitor's dispatch loop (PR #1026) now tries the current coding-capable models
  in priority order and skips "not found"/cooldown failures, falling through to the
  next.
- **Stale default remains:** `providers.json` still names `qwen4:35b-a3b` as the
  ollama-remote default *agent* model — an agentic `claude -p` worker dispatched there
  runs partially then dies with api_error 404 (observed: job `db6b26ea5a59`, 31 turns).
  Fixing means editing `providers.json` (a secrets file) — **requires explicit user
  approval**.

### Pending user decisions (as of this snapshot)
1. **Merge gate:** 14 green AI-fix PRs (#975, #974, #929, #925, #921, #905, #904,
   #892, #891, #881, #874, #858, #856, #854) + #1026 (monitor fix) + #1027
   (stale-issue reaper). *#854 was flagged "needs rework" in the historical snapshot
   below — re-verify before merging.*
2. **providers.json** stale ollama-remote default agent model (above).
3. **claude seat:** non-interactive `claude -p` fails with "Not logged in · Please run
   /login" (job `5052e0b624d4`) — the seat is unavailable for delegated review until
   re-authenticated.

### Pre-existing environmental test failures (unrelated to any current change)
- `tests/test_self_undefined_names.py::test_ruff_is_actually_available` — ruff binary
  absent from the system-python env; fails identically on clean `origin/dev`.
- `tests/test_script_selftests.py::test_script_selftest[test_backmerge_covers_promotions.py]`
  — fails identically on clean `origin/dev`.

---

## 2h. Historical snapshot (superseded 2026-12-23; kept for context)

### Original status (snapshot 2026-12-15 ~21:04 server)

### System health
- **VM mirror:** `/opt/ab` at HEAD `e725911` (main branch), `ab.service` = `active`.
- **Errors:** zero unexpected ERRORs. The only recurring ERROR is the lm:2509 test-gate
  failure (see §5) — a known dead-end, not a system fault.
- **Pool:** 100% success across coding / scout / summary / review / review_deep. No
  proxy-deadline or pool failures observed in this run.
- **Self-update:** defers indefinitely while "fix work is active" — this is expected
  during a fix burst and is NOT a stuck service.

### What has actually landed (merged)
| PR | What | Merged |
|----|------|--------|
| #848 | fix(review): cap assistant-message accumulation in reviewer | 2026-12-14 12:45 |
| #847 | fix(workers): retry lane resumes review-queued fixes | 2026-12-14 12:45 |
| #846 | fix(review): bound the total reviewer prompt (stub-zone bound) | via #855/#857 promote, 2026-12-14 19:32 |
| **#862** | **AI Fix #851** — pr_review.py records kind `partial_edit_rejected` (not `edit_anchor_miss`) | **2026-12-15 12:06** |
| **#863** | **AI Fix #852** — fix_progress.py ranks `partial_edit_rejected` at stagnation rank 1 | **2026-12-15 12:06** |

**#862/#863 are the milestone:** AB's autonomous pipeline triaged → generated →
panel-reviewed (93%/96% confidence) → opened PR → merged, end to end, for the review
follow-ups on #786. They were merged with explicit user authorization ("yes").

### Open PRs (awaiting human merge / rework)
| PR | Title | State / next action |
|----|-------|---------------------|
| **#858** | docs: 48GB orchestrator replication guide | Open. Auto-merge **held** (`feature_automerge_enabled is off`). Merge manually if desired. |
| **#856** | fix(dashboard): count landed fixes the way the fix flow records them | Open. **Reviewed: 0 findings** — clean, ready to merge. |
| **#854** | AI Fix #786 (pr_review rework) | Open. pr_review **skips AB's own fix PRs by design**. Reviewer concerns: partial fix, hard-coded knob `pr_remediate_rework_defer_max_s` missing from defaults/docs, stale rework stamp, unsafe policy for shared-/32. **Needs rework** before merge. |

### In-flight work at snapshot
- **lm backlog march:** issues lm:2493–2513 triaged and fix-attempted.
  - **lm:2509 = STUCK / exhausted.** Five fix attempts (1–5) all failed sandbox
    verification on the same test:
    `core/tests/test_attack_vector_2_boundary.py::test_json_recursion_bomb_handling`.
    Task completed 17:58 with **no PR**. The reviewer filed a follow-up suggesting a
    `pytest.mark.skipif` to route around the test, but it never converted to a passing
    diff. **This is the one genuine dead-end** — the test itself is the blocker. See §6.
- **cs:319 = REVIEW LOOP PROVEN WORKING.** Fix Attempt 1 generated edits to
    `lm-spoke/tests/test_windows_adapter_media.py` and `clients/windows/common.ps1`
    (Windows-adapter/sim issue). Entered Reviewer Panel 18:16; the multi-round deep
    review ran ~2h51m and emitted its verdict at **21:07:14 — REJECTED** (lm/lm:review).
    The loop immediately re-triaged into **Fix Attempt 2** (21:07:14), re-targeting
    `clients/windows/common.ps1`, and apply_ai_fix re-applied windowed edits at 21:08:28.
    **This confirms the full review→verdict→retry cycle works end-to-end.** The long
    "no verdict" gap was the slow deep-review pass, not a stuck path. Watch Attempt 2 for
    the next verdict / PR.
- **Dedup/recurrence tracking** is working: #2307 (hub timeouts, recurrences #136–144),
    #2291 / #2448 / #1910 (all correctly suppressed via `ab-dismissed` label).

---

## 3. How to check on the system (monitoring)

### The probe (run ONE at a time)
All monitoring goes through Azure run-command against the VM. **One invocation at a
time** — never parallel.

```bash
# 1. Write the probe script (see /tmp/ab_probe69.sh for the current workhorse)
# 2. Invoke:
/Users/lbockenstedt/vscode/ab/venv/bin/az vm run-command invoke \
  -g LM -n LM-AB --command-id RunShellScript \
  --scripts @/tmp/ab_probe69.sh \
  --query "value[].message" -o tsv 2>&1 | tail -55
```

The latest probe is **`/tmp/ab_probe69.sh`**. Earlier variants (probe43–68) are in /tmp
but probe69 is the current general-purpose one. A probe reports:
- `===MIRROR===` — `HEAD` + `ACTIVE` (service state)
- `===LAST TIMESTAMPED LINE===` — liveness heartbeat
- `===ERROR_COUNT===` / `===ERRORS===` — timestamped ` - ERROR - ` lines only
- `===TASK STARTED/COMPLETED===` — what the loop is doing
- `===POOL===` — `task=<kind> outcome=<success|failed>` tally
- `===LAST N NON-NOISE LINES===` — recent substantive activity

### Probe-script template (recreate if /tmp is wiped)
```bash
#!/bin/bash
LOG=/var/log/ab.log
SINCE=$(date -d '55 minutes ago' '+%Y-%m-%d %H:%M')
echo "SINCE=$SINCE (server: $(date '+%Y-%m-%d %H:%M'))"
echo "===MIRROR==="
echo "HEAD=$(git -C /opt/ab rev-parse --short HEAD 2>/dev/null) ACTIVE=$(systemctl is-active ab.service 2>/dev/null)"
echo "===LAST TIMESTAMPED LINE==="
grep -E '^2026-' "$LOG" | tail -1 | cut -c1-185
echo "===ERROR_COUNT==="
awk -v s="$SINCE" '$0 >= s' "$LOG" 2>/dev/null | grep -cE ' - ERROR - '
echo "===ERRORS==="
awk -v s="$SINCE" '$0 >= s' "$LOG" 2>/dev/null | grep -E ' - ERROR - ' | tail -6 | cut -c1-220
echo "===TASK STARTED/COMPLETED (window)==="
awk -v s="$SINCE" '$0 >= s' "$LOG" 2>/dev/null | grep -E 'Task started|Task completed' | tail -14 | cut -c1-150
echo "===POOL==="
awk -v s="$SINCE" '$0 >= s' "$LOG" 2>/dev/null | grep -oE 'task=[a-z_]+ outcome=[a-z]+' | sort | uniq -c
echo "===LAST 6 NON-NOISE LINES==="
grep -E '^2026-' "$LOG" | grep -vE 'Checking for self-updates|Update deferred|Connectivity Check|pool progress|completion diagnostics' | tail -6 | cut -c1-200
```
Add issue/PR-specific greps as needed (e.g. `grep -iE 'cs:319|Created new PR|verdict'`).

### Cross-check GitHub directly (read-only, cheap, parallel-safe)
Logs can lag; GitHub is the source of truth for what actually landed.
```bash
# Open/merged PRs in a repo
gh pr list --repo lbockenstedt/ab --state open --limit 12 --json number,title,headRefName --jq '.[]|"#\(.number) \(.headRefName)"'
gh pr list --repo lbockenstedt/ab --state merged --limit 6 --json number,title,mergedAt --jq '.[]|"#\(.number) \(.mergedAt)"'
# Dev tip (has a fix actually been pushed?)
gh api "repos/lbockenstedt/lm/commits?sha=dev&per_page=2" --jq '.[]|"\(.sha[0:7]) \(.commit.author.date)"'
# CI + mergeability before merging
gh pr checks <N> --repo lbockenstedt/<repo>
gh pr view <N> --repo lbockenstedt/<repo> --json mergeable,mergeStateStatus
```

### What "healthy" looks like
- `HEAD=e725911 ACTIVE=active`
- `ERROR_COUNT=0` (or only the known lm:2509 test-gate line)
- Pool tally all `outcome=success`
- A recent timestamped heartbeat line (within the last few minutes)

### What "breakage" looks like
- `ACTIVE` != `active`, or HEAD regressed
- New ` - ERROR - ` lines that are NOT the lm:2509 test gate
- Pool `outcome=failed` (proxy deadline, no_capacity that doesn't recover)
- Log silent for >30 min with no heartbeat AND no pool progress

---

## 4. Key facts & log-parsing gotchas (learned the hard way)

These will mislead you if you don't know them:

1. **Server clock runs ~6h ahead** of the local Mac clock. Compute probe windows
   **server-side** with `date -d 'N minutes ago'`, never with local time.
2. **Traceback / verdict / multi-line records carry NO timestamp.** Continuation lines
   sort past `awk` date filters (they start with letters > digits in ASCII) and
   contaminate windowed greps. **Rely on timestamped ` - ERROR - ` lines for real
   errors**, and treat verdict token counts (Approve/Reject via grep -oE) as
   **UNRELIABLE** — use timestamped substantive lines instead.
3. **"Update deferred: fix work is active"** is normal during a fix burst. Self-update
   defers indefinitely while the fix loop runs. Not a stuck service.
4. **AppBuilder's own fix PRs get the standard review** (since the ab#974 fix) — both
   panels on the current head, then the normal merge gate. A boundary hit still needs the
   owner's Approve (an authorization, not a code review). The issue stays open until the PR
   merges. If the PR is closed without merging, the issue returns to the bounded retry lane
   (`pr_closed_unmerged`).
5. **Boundary routing:** diffs touching core-systems paths are blocked from direct push
   and routed to **human-reviewed PRs** ("Decision: Pull Request. Reason: Diff touches
   core-systems boundary path(s)... human-reviewed PR required"). This is how #862/#863
   were produced.
6. **Dedup suppression:** recurrences matching an issue with the `ab-dismissed` label are
   suppressed (no duplicate, no reopen) even when the LLM confirms same root cause.
   Working as designed.
7. **`_review_ladder: no candidate found for frontier model claude-opus-5.5` /
   `gpt-5.6-sol`** — EXPECTED. Cloud/frontier reviewers are disabled per directive.
8. **`HELP_ASK failed: No matching LLM model available (providers cooling down)`** —
   EXPECTED. The ask/realtime route points at Sonnet, which is disabled.
9. **Permission-classifier timeouts** ("qwen4:35b-a3b is temporarily unavailable
   (timed out)") — the classifier backend IS the local qwen4 model, so its instability
   correlates with local GPU load. **Retry the same command** (usually succeeds on
   2nd–3rd attempt). Denials are outcome-based — never route around them.
10. **Local DNS resolver (172.16.1.1)** intermittently SERVFAILs
    `management.azure.com` / `github.com` / `login.microsoftonline.com`, blocking Azure
    CLI auth and gh. **Machine-level, not AB.** AB keeps running; only observability is
    blocked. Wait for recovery; retry next tick.

---

## 5. The lm:2509 dead-end (the one stuck issue)

**Symptom:** every fix attempt (1–5) fails sandbox verification on
`core/tests/test_attack_vector_2_boundary.py::test_json_recursion_bomb_handling`.
Task exhausted and completed with no PR.

**Why it matters:** this is the pattern that will block other issues if the test is
genuinely unpassable in the sandbox. The reviewer itself suggested a
`pytest.mark.skipif` (module-level or shared fixture) to route around it, but that
suggestion never converted into a passing diff.

**Resume action if this is still stuck:**
1. Read the test: `core/tests/test_attack_vector_2_boundary.py::test_json_recursion_bomb_handling`
   in lbockenstedt/lm. Determine whether it is a **real regression** the fix must satisfy,
   or a **test that cannot pass** in the AB sandbox (e.g. needs network, needs a resource
   the sandbox denies, or asserts behavior the issue says should change).
2. If the test is the blocker and is legitimately skippable in-sandbox, the fix is to make
   the verification harness skip/mark it — NOT to loosen the review panel.
3. Do **not** retry lm:2509 forever — it has exhausted its budget. Escalate to a human
   decision on the test, or fix the test/harness.

---

## 6. Watch-items & tripwires (as of 2026-12-23 snapshot)

- **Monitor daemon dispatches** must keep succeeding on the current .103 model set.
  Tripwire: `submit_failed: no coding model available on ollama-remote` in monitor.log /
  state.json → .103 models rotated again; update `OLLAMA_REMOTE_CODING_MODELS` in
  `scripts/ab_pipeline_monitor.py`. Cooldown/missing-model fallthrough is already
  handled (tries each model in priority order, skips failures).
- **Remediation job `74c3c2899e4f`** (dispatched 2026-12-23 04:45:30 local on
  `qwen3.8-27b-64k:latest`): when done, inspect the diff (`ask-local diff 74c3c2899e4f`)
  and decide keep/discard — it may overlap the reaper work (PR #1027).
- **PR #1027** (stale-issue reaper): awaiting merge-gate authorization. Once merged,
  `BACKLOG_NOT_CLOSING` should clear within a few ticks as the stale tail drains
  (cap: 10 issues/cycle, 30-day grace, longest-idle first).
- **claude seat credentials:** non-interactive `claude -p` → "Not logged in". Until
  re-auth, delegated review uses nvidia (verified: two APPROVEs on 2026-12-23) or the
  LM pool (`task:review_deep` timed out once and is in cooldown — per escalate-on-fail,
  do not retry the same prompt on the same model; route elsewhere or wait out cooldown).
- **lm:2509** — exhausted dead-end; see §5. Not retrying.
- **#854** — needs rework (reviewer concerns in the PR thread) before it can merge.
- **#2307 / #2291 / #2448 / #1910** hub-timeout recurrences — correctly deduped/suppressed.
  Root cause (hub request timeouts) is still live in the fleet but tracking is clean.
- **cs:319** — resolved 2026-12-15 (review→verdict→retry loop proven end-to-end); see
  historical snapshot §2h.

---

## 7. Standing instructions & constraints (in force)

These govern how to act on resume. Preserve them.

- **Merge authorization:** the user authorized merging task-related changes to
  dev/qa/main ("any change you make you can assume you can merge to dev, qa, main if the
  fix has to do with our current task"). #862/#863 were merged under this. **The harness
  still denies merging the agent's own PR without explicit per-PR authorization — never
  route around a denial.** Promotion PRs (dev→qa→main) have historically been merged by
  the user.
- **Cloud-model deferral:** ask/realtime chat and cloud/frontier reviewers are **OFF**
  (user will re-enable after the issue pipeline is fixed). Do not re-enable cloud/paid
  LLM services (opus/sonnet from copilot, etc.). **Keep everything local** until the
  models are working correctly. The review panel from the LM pool always runs; the
  frontier model is only a final check.
- **Token discipline:** no seat-token spend (no `claude-escalate`) during troubleshooting.
- **Accuracy over speed:** "speed is not the concern here - accuracy is." "i expect the
  panels to be very very slow." Do NOT loosen or bypass the review gate to go faster.
- **Azure pools are CPU-based** — use long timeouts.
- **File access scope:** can access `/Users/lbockenstedt/vscode` and subdirs. Anything
  outside requires explicit user permission.
- **Secrets:** never output/log/commit secrets (`.env`, `keys.json`, `providers.json`,
  `oauth_creds.json`, `*.key`, `admin_ops_token`, `ANTHROPIC_API_KEY`, `llm_proxy_api_key`).
  On VM scripts, read secret values server-side and never print them. Avoid
  `git remote -v` (echoes tokened URLs). `systemctl cat ab.service` exposes
  `ANTHROPIC_API_KEY` — use `systemctl show -p ExecStart --value` grepping only the
  interpreter path. Never hand-edit VERSION.
- **Honeypot confidentiality:** decoy routes live in the private tm repo — check before
  calling a route a vuln; never mention in public repos/PRs.
- **PRs always target `dev`** unless told otherwise. **Never hand-edit VERSION.**
- **Attribution:** commits end `Co-Authored-By: Claude Code <noreply@anthropic.com>`;
  PR descriptions end `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
- **Azure run-command: ONE at a time.** Keep probe output compact.

---

## 8. How to resume the loop

1. **Probe** (§3) using `/tmp/ab_probe69.sh` (recreate from the template in §3 if /tmp
   was wiped). Run ONE Azure run-command at a time.
2. **Classify** the tick: progress (fixes generated/reviewed/merged, pool success, zero
   ERRORs) vs breakage (new ERROR, pool failure, service down, stuck task).
3. **If a fix lands as a PR** (especially in lm/cs), cross-check GitHub (§3), review the
   diff (`gh pr diff <N>`), check CI (`gh pr checks <N>`), and merge under the standing
   authorization if task-related — or surface it for the user if it needs rework.
4. **If something fails**, investigate immediately (the process directive: "if something
   fails then immediately start looking at the failure, only after these are fixed then go
   to the next issue"). Escalate the worker tier on failure; never retry the same failed
   worker.
5. **Watch the tripwires** in §6 (cs:319 verdict, lm:2509).
6. **Report concisely** — progress or breakage. The user is away for long stretches and
   does not want to be prompted for recommendations they've already approved.
7. **Keep main/qa/dev in sync** after fixes complete (promotion PRs).

### The recurring monitoring prompt (verbatim, for the cron loop)
> Track AppBuilder (LM-AB) autonomous issue-fixing. Probe /var/log/ab.log via Azure
> run-command (ONE at a time...). Check since the last probe: (1) fix activity —
> fix_engine integrating into dev, PRs/branches pushed, review-panel verdicts
> (Approve/Reject), file identification; (2) any ERROR/Traceback lines; (3) LM pool task
> outcomes. Confirm AB is progressing on the ~79 open lbockenstedt/lm issues, or surface
> and fix any problem (config, proxy deadline, pool). Report concisely — progress or
> breakage.

---

## 9. Pool / model config (for reference)

- **Pool serves:** `qwen4:35b-a3b` (coding/scout, 3/3 workers), `deepseek-r1:70b`
  (review_deep — slow), `gemma4:12b` (summary). Reviewer panel allowlist seated
  `['review', 'review_deep']`.
- **claude↔pool proxy** pinned `lm_pool||coding`. `LLM_PROXY_DEADLINE` unset (default
  150s) vs `LLM_TIMEOUT=900`.
- **AB resumed** 2026-12-13 01:13 UTC after clearing `autonomous_paused=true`.
- **Local orchestrator (this Mac):** Ollama 0.40.21, `qwen4:35b-a3b` resident (~35 GB) at
  num_ctx 65536 via launchctl; `providers.json` at `~/.gemini/config/registry/` (0600);
  `ask-local` at `~/.local/bin/ask-local`; `delegation-status` at `~/claude/bin/`.
  Full replication guide: `docs/ORCHESTRATOR_REPLICATION_48GB.md`.

---

*End of runbook. This file is the resume point. Update §2 (status) and §6 (watch-items)
as the pipeline evolves; the rest is stable.*