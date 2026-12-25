# AppBuilder Autonomous Fix Pipeline — Status & Resume Runbook

> **Purpose:** Durable handoff so the AB autonomous issue-fixing effort can resume after
> this monitoring loop stops or the session is lost. Snapshot taken **2026-12-25 ~09:45
> local (Central) / 15:45 UTC**. Last verified good state: `ab.service` `active` at
> HEAD `f6c4de1`, pool outcomes all success, active fix work on netbox:357, monitor
> daemon ticking PROGRESS; **merge-sweep anomaly root-caused (no code fault — the
> close sweep runs at RepoScan-cycle end and cycles are 14–41 h / restart-killed)**;
> 10 fix PRs await the human merge gate.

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

## 2. Current status (snapshot 2026-12-25 ~09:45 local / 15:45 UTC)

### System health
- **ab.service (LM-AB):** `active`; VM mirror HEAD `f6c4de1` (main; includes the
  merged-PR close starvation fix). Active fix work in progress: netbox:357 (Fix
  Attempt 2 → Reviewer Panel at 15:40 UTC), netbox:358/359 completed; pool outcomes
  all `success` (coding/review/review_deep/scout/summary).
- **Monitor daemon (this Mac):** alive since Dec 23 09:31 (PID 14783,
  `scripts/ab_pipeline_monitor.py --interval 1800`), ~31-minute ticks; latest tick
  2026-12-25 09:11 local = PROGRESS. State: `/tmp/ab_monitor/` (state.json,
  latest.md, monitor.log).
- **Service restarted 4× on Dec 25** (04:43:37, 14:00:42, 14:01:21, 14:03:10 UTC —
  all clean `Deactivated successfully` stops; a `/setup-admin` flow ran ~14:03 from
  136.32.253.34). Cause unconfirmed. Each restart kills the in-flight RepoScan
  cycle, which is what delays the close sweep (below).

### Merge-sweep diagnosis (CLOSED 2026-12-25 — root cause found, no code fault)
The "merged-PR issues never close" anomaly (netbox:350/354, ab:1016) is explained:
- `close_merged_ai_fixes` (workers.py:1573, called at :1996) runs **only at the end
  of a full RepoScan cycle**, after the per-repo loop. Scan cycles take **14–41 h**
  (completions: Dec 19 04:18, Dec 19 17:59, Dec 21 10:34, Dec 22 23:21, Dec 23
  23:04 UTC).
- The last completed cycle was **Dec 23 23:04 UTC — before the fix PRs merged**
  (netbox#360/#355 at Dec 24 13:09, ab#1035 at Dec 24 14:17). The sweep checked the
  records then (`fix_close_checked_at` stamped) and correctly skipped them as
  unmerged. No cycle has completed since — the Dec 25 restarts killed the in-flight
  scans.
- The gate itself is sound: `close_ai_fix_on_dev_merge` is NOT SET in
  `/etc/ab/config.json` → defaults True, and all three PRs have base=dev → the
  `branch_config and pr.base.ref == "dev"` path passes. The previously suspected
  `_pr_on_deployed_branch` compare semantics (:1490-1497) are **not** the blocker —
  the dev-merge path is independent of it.
- The pr_based-first candidate sort (starvation fix, "netbox:350/354, ab:1016 sat at
  idx 53-56 of 57") is deployed (verified in VM `/opt/ab/workers.py`).
- **Expected outcome:** when the current cycle (started 14:09 UTC) completes, the
  sweep closes netbox:350 + netbox:354, reconciles ab:1016 (issue was closed
  Dec 24 23:31 UTC *without* a sweep comment — not by the sweep; record still
  pr_opened), and leaves nw:426 waiting (PR nw#430 unmerged — correct).
- **Probe gotcha:** the authoritative record store is **`/etc/ab/processed_issues.json`**
  (703 records). `/opt/ab/processed_issues.json` (72 records) is the legacy cwd
  fallback and contains none of these records — probing the wrong file shows a
  healthy-looking empty store.

### New observation: pr_url=None records never close
6 records have status `pr_opened`/`fixed` with `pr_url=None` (nw:394, nw:412,
nw:415, nw:423, nw:427, ab:1050). They match neither sweep branch (pr_based
requires a pr_url; zombie requires status `resolved`) → they never close via any
sweep and contribute to BACKLOG_NOT_CLOSING. Needs a human/code decision — do not
retry-fix blindly.

### Delivery blocker (unchanged)
10 open AB fix PRs at the human merge gate (#1027, #1026, #974, #929, #925, #892,
#891, #874, #856, #854) — the close chain cannot drain until these merge.

### Pending user decisions
1. **Merge gate:** the 10 PRs above (*#854 was flagged "needs rework" historically —
   re-verify before merging*).
2. **providers.json** stale ollama-remote default agent model — editing it requires
   explicit user approval (secrets file).
3. **pr_url=None records** (above) — how should they be handled?
4. **Dec 25 restarts** — confirm whether the 04:43 / 14:00-14:03 stops + setup-admin
   flow were intentional maintenance; repeated mid-cycle restarts delay every close.

### Pre-existing environmental test failures (unrelated to any current change)
- `tests/test_self_undefined_names.py::test_ruff_is_actually_available` — ruff binary
  absent from the system-python env; fails identically on clean `origin/dev`.
- `tests/test_script_selftests.py::test_script_selftest[test_backmerge_covers_promotions.py]`
  — fails identically on clean `origin/dev`.
- VM smoke tests: netbox `allocate_ip failed: name 're' is not defined`
  (NetboxEngine:netbox_ipam.py:723) and nw `test_password_reset` failures — the
  pipeline is actively working netbox:357 on the former.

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

## 6. Watch-items & tripwires (as of 2026-12-25 snapshot)

- **Close-sweep verification:** when the current RepoScan cycle (started 2026-12-25
  14:09 UTC) completes, confirm the sweep closed netbox:350 + netbox:354 (expect log
  line `Closed or reconciled N AI Fix issue(s)` and issue-close comments). If the
  cycle completes and they are STILL open, the gate analysis above is wrong — re-open
  the diagnosis from `/etc/ab/processed_issues.json` records (read THAT file, not
  `/opt/ab/`).
- **Restart sensitivity:** any ab.service restart kills the in-flight scan and
  delays every close by a full cycle (14–41 h). Before restarting the service, note
  the running cycle's start time; avoid restarts during an active fix burst unless
  required.
- **Monitor daemon dispatches** must keep succeeding on the current .103 model set.
  Tripwire: `submit_failed: no coding model available on ollama-remote` in monitor.log /
  state.json → .103 models rotated again; update `OLLAMA_REMOTE_CODING_MODELS` in
  `scripts/ab_pipeline_monitor.py`. Cooldown/missing-model fallthrough is already
  handled (tries each model in priority order, skips failures).
- **PR #1027** (stale-issue reaper): awaiting merge-gate authorization. Once merged,
  `BACKLOG_NOT_CLOSING` should clear within a few ticks as the stale tail drains
  (cap: 10 issues/cycle, 30-day grace, longest-idle first).
- **pr_url=None records** (nw:394/412/415/423/427, ab:1050) — never close via any
  sweep; see §2. Needs a decision, not a retry.
- **lm:2509** — exhausted dead-end; see §5. Not retrying.
- **#854** — needs rework (reviewer concerns in the PR thread) before it can merge.
- **netbox:357** — Fix Attempt 2 in Reviewer Panel as of 15:40 UTC; watch for the
  panel verdict and whether the `name 're' is not defined` smoke-test failure clears.
- **GPU lock:** `/tmp/gpu.lock` was found stale (dead PID) on resume and removed
  2026-12-25; the tooling lock is `/tmp/agy_ollama_gpu.lock`. Honor whichever the
  active session enforces; release immediately when done.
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