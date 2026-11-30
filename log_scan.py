"""Hub log ingestion and scanning: error/heartbeat/bug detection and production-fix verification (extracted from main.py)."""
import json, os, re, requests, textwrap, time
from datetime import datetime
from github import Github, GithubException

from main import (
    _apply_closed_label,
    _get_hub_agent_client,
    call_llm,
    clean_repo_name,
    create_automated_issue,
    get_monitored_repos,
    is_llm_cooldown_error,
    load_config,
    logger,
    redact_identity,
    resolve_module_repo,
    resolve_self_diagnosis_repo,
    update_processed,
    ProcessedStoreError,
    state,
    update_task_state,
    CONFIG_DIR,
)

# ── Local hub-log sync (keep pulled logs on disk instead of a live pull) ─────
# AppBuilder used to do a fresh GET_LOGS WebSocket pull on every consumer call
# (scan, verify, chat, logs page) — a "live pull" that discarded the data each
# cycle. This is now a SYNC model: pull ONCE per cycle, PERSIST the logs to
# local per-module files (a bounded, deduped archive that survives restarts
# and is greppable offline), and have every reader read from local.
#   sync_hub_logs()  — the one live pull+write per cycle; returns the fresh
#                      list (or None when the Hub is unreachable, preserving
#                      the suppression contract scan_hub_logs relies on).
#   get_hub_logs()   — reads the LOCAL mirror only (no pull); used by on-demand
#                      readers (chat, logs page, verify_production_fixes).
HUB_LOG_DIR = os.path.join(CONFIG_DIR, "hub_logs")
HUB_LOG_MAX_LINES = 20000   # per-module cap; oldest trimmed when exceeded
HUB_LOG_DEDUP_TAIL = 500    # skip incoming lines already in this many recent locals
HUB_LOG_STALE_DAYS = 7      # delete mirror files untouched this long
CHAT_HUB_LOG_LINES_PER_MODULE = 2000  # chat/analysis readers only need recent lines

# Matches a leading timestamp on a log line.
_TS_PAT = re.compile(r'^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})')


def _log_ts(entry):
    """The leading timestamp of a log entry's line, or "" if it has none (used to sort newest-first)."""
    # Return the timestamp text, if any.
    m = _TS_PAT.match((entry.get('log') or '').strip())
    return m.group(1) if m else ''


def _module_log_path(module):
    """Path of the mirror file for a module, with the name made filesystem-safe."""
    # module is a spoke/agent id or a /var/log/lm file basename — keep the
    # filename safe and bounded.
    safe = re.sub(r'[^A-Za-z0-9._-]', '_', str(module or "unknown"))[:120] or "unknown"
    # One .log file per module in HUB_LOG_DIR.
    return os.path.join(HUB_LOG_DIR, safe + ".log")


def _persist_hub_logs(raw_logs):
    """Append each pulled line to ``<HUB_LOG_DIR>/<module>.log``, skipping
    lines already in the file's recent tail (dedup), and trimming the head
    when a file exceeds HUB_LOG_MAX_LINES. The Hub returns per-module lines
    in oldest→newest order, so appends preserve chronological order.
    Best-effort; never raises into the scan path."""
    # Make sure the mirror directory exists.
    try:
        os.makedirs(HUB_LOG_DIR, exist_ok=True)
    except Exception as e:
        logger.warning(f"hub_log_sync: could not create {HUB_LOG_DIR}: {e}")
        return
    # Group pulled lines by module (preserve order within a module).
    by_module = {}
    for entry in raw_logs:
        if not isinstance(entry, dict):
            continue
        line = (entry.get("log") or "").rstrip("\n")
        if not line:
            continue
        by_module.setdefault(entry.get("module") or "unknown", []).append(line)
    # For each module, load the recent tail of its file for dedup.
    for mod, lines in by_module.items():
        path = _module_log_path(mod)
        try:
            existing = _tail_lines(path, HUB_LOG_DEDUP_TAIL)
        except FileNotFoundError:
            existing = []
        except Exception as e:
            logger.debug(f"hub_log_sync: could not read {path}: {e}")
            existing = []
        # Dedup against the recent tail (and within this batch).
        tail = set(existing)
        appended = 0
        # Append new lines, skipping duplicates.
        try:
            with open(path, "a") as f:
                for line in lines:
                    if line in tail:
                        continue
                    tail.add(line)
                    f.write(line + "\n")
                    appended += 1
        except Exception as e:
            logger.warning(f"hub_log_sync: could not append to {path}: {e}")
            continue
        # Cap: if the file grew past the limit, rewrite keeping the newest N.
        # Count newlines in binary chunks first so files under the cap are
        # never decoded and split into lines.
        if appended:
            try:
                if _count_lines(path) > HUB_LOG_MAX_LINES:
                    with open(path, "r", errors="replace") as f:
                        all_lines = f.read().splitlines()
                    if len(all_lines) > HUB_LOG_MAX_LINES:
                        with open(path, "w") as f:
                            f.write("\n".join(all_lines[-HUB_LOG_MAX_LINES:]) + "\n")
            except Exception as e:
                logger.debug(f"hub_log_sync: cap trim failed for {path}: {e}")
    # Remove mirror files that are no longer written.
    _prune_stale_hub_logs()


def _count_lines(path):
    """Count the lines in a file by reading it in 1 MB binary chunks."""
    # Sum the newlines in each chunk.
    with open(path, "rb") as f:
        return sum(chunk.count(b"\n") for chunk in iter(lambda: f.read(1024 * 1024), b""))


def _tail_lines(path, n):
    """Last n lines of path, reading only the end of the file."""
    # Read blocks backwards from the end until we have more than n lines.
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        block = 64 * 1024
        data = b""
        while size > 0 and data.count(b"\n") <= n:
            step = min(block, size)
            size -= step
            f.seek(size)
            data = f.read(step) + data
    # Decode, drop the trailing empty piece, and keep the last n.
    lines = data.decode("utf-8", errors="replace").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines[-n:]


def _prune_stale_hub_logs(now=None):
    """Delete mirror files not written for HUB_LOG_STALE_DAYS (spokes that were
    renamed or removed), so the mirror doesn't grow without bound."""
    # Files older than this are deleted.
    cutoff = (now or time.time()) - HUB_LOG_STALE_DAYS * 86400
    # List the mirror directory; give up if it's missing.
    try:
        names = os.listdir(HUB_LOG_DIR)
    except Exception:
        return
    # Delete stale .log files.
    for name in names:
        path = os.path.join(HUB_LOG_DIR, name)
        try:
            if name.endswith(".log") and os.path.getmtime(path) < cutoff:
                os.remove(path)
                logger.info(f"hub_log_sync: pruned stale mirror file {name}")
        except Exception as e:
            logger.debug(f"hub_log_sync: could not prune {path}: {e}")


def _mirror_contains(snippet):
    """Whether snippet (case-insensitive) appears in any hub-log mirror file.
    Returns None when the mirror is empty, so callers can tell "absent" from
    "nothing to search". Reads one file at a time instead of loading the
    whole mirror into memory."""
    # Case-insensitive search; track whether any file was read.
    needle = snippet.lower()
    searched = False
    # No mirror directory: nothing to search.
    try:
        names = os.listdir(HUB_LOG_DIR)
    except Exception:
        return None
    # Search each .log file in turn.
    for name in names:
        if not name.endswith(".log"):
            continue
        try:
            with open(os.path.join(HUB_LOG_DIR, name), "r", errors="replace") as f:
                text = f.read()
        except Exception:
            continue
        searched = True
        if needle in text.lower():
            return True
    return False if searched else None


def sync_hub_logs():
    """Pull hub logs once via GET_LOGS, PERSIST them to local per-module files
    (append + dedup + cap), and return the freshly-pulled list of
    {"module","log"} entries sorted newest-first — or None when the agent
    isn't approved/connected yet (preserving the "unreachable → None" contract
    scan_hub_logs relies on to suppress connectivity triage). This is the ONE
    live pull per cycle; every other reader reads the local mirror via
    get_hub_logs()."""
    # Need a connected hub agent.
    client = _get_hub_agent_client()
    if not client:
        return None
    # Ask the hub for its logs.
    result = client.request_sync("GET_LOGS", {}, timeout=20)
    if not isinstance(result, dict):
        return None
    # Use the list of entries, or an empty list.
    raw_logs = result.get("logs", [])
    if not isinstance(raw_logs, list):
        raw_logs = []
    # Persist to local per-module files (best-effort; never blocks the scan).
    if raw_logs:
        try:
            _persist_hub_logs(raw_logs)
        except Exception as e:
            logger.warning(f"hub_log_sync: persist failed ({e}); returning in-memory list only")
    # Return newest first.
    return sorted(raw_logs, key=_log_ts, reverse=True)


def get_hub_logs(max_per_module=None, fold=False):
    """Read hub logs from the LOCAL sync mirror
    (``<HUB_LOG_DIR>/<module>.log``) instead of a live GET_LOGS pull. Returns a
    list of {"module","log"} entries sorted newest-first, or [] when the
    mirror is empty (first run / wiped). The mirror is refreshed once per
    cycle by sync_hub_logs(); on-demand readers (chat, logs page) read this
    snapshot. To force a fresh pull+write, call sync_hub_logs() directly.
    Returns [] (NOT None) — a local read is never "unreachable"; the None
    contract belongs to sync_hub_logs(). max_per_module reads only the newest
    N lines of each file (files are oldest→newest), which is all a
    "newest N rows" reader needs and avoids loading the whole mirror.
    fold=True joins lines without a timestamp (tracebacks, banners) to the line
    above them in the same file, so the newest-first sort cannot separate them."""
    # No mirror directory yet: no logs.
    try:
        if not os.path.isdir(HUB_LOG_DIR):
            return []
    except Exception:
        return []
    # Read each module's .log file, or just its last max_per_module lines.
    out = []
    try:
        for name in os.listdir(HUB_LOG_DIR):
            if not name.endswith(".log"):
                continue
            mod = name[:-4]
            path = os.path.join(HUB_LOG_DIR, name)
            try:
                if max_per_module:
                    lines = _tail_lines(path, max_per_module)
                else:
                    with open(path, "r") as f:
                        lines = [line.rstrip("\n") for line in f]
                rows = []
                for line in lines:
                    if not line:
                        continue
                    # Fold only under a timestamped line: a file with no ISO
                    # timestamps (syslog style) keeps one row per line.
                    if (fold and rows and not _TS_PAT.match(line.strip())
                            and _TS_PAT.match(rows[-1]["log"])):
                        rows[-1]["log"] += "\n" + line
                    else:
                        rows.append({"module": mod, "log": line})
                out.extend(rows)
            except Exception as e:
                logger.debug(f"hub_log_sync: could not read {path}: {e}")
    except Exception as e:
        logger.debug(f"hub_log_sync: listing {HUB_LOG_DIR} failed: {e}")
    # Return newest first.
    return sorted(out, key=_log_ts, reverse=True)


def hub_log_line_count():
    """Total lines across the mirror, without decoding them."""
    # Add up line counts of every .log file, ignoring errors.
    total = 0
    try:
        for name in os.listdir(HUB_LOG_DIR):
            if name.endswith(".log"):
                try:
                    total += _count_lines(os.path.join(HUB_LOG_DIR, name))
                except Exception:
                    pass
    except Exception:
        pass
    return total


def get_hub_state():
    """Fetches the current state of the hub for verification."""
    # Hub query URL; skip if unset or still the placeholder.
    config = load_config()
    url = config.get("HUB_QUERY_URL") or os.getenv("HUB_QUERY_URL")
    if not url or "your-netbox" in url: return None
    # Fetch it; any failure returns None.
    try:
        resp = requests.get(url.rstrip('/'), timeout=15)
        if resp.status_code == 200:
            return resp.text
        return None
    except Exception as e:
        logger.error(f"Hub State Fetch Error: {e}")
        return None


# AppBuilder's own operational self-reporting that carries an [ERROR] tag but is
# NOT a product defect the code-fixing LLM can act on. Two families:
#
#  1. Fix-engine attempt mechanics, logged at ERROR so a within-run retry can
#     still see the failing snippet — a non-matching edit anchor, an unparseable
#     model reply, a rejected rewrite, giving up after N attempts. These are
#     handled, expected control flow, not bugs. The self-log scanner used to
#     hand them to the LLM and file phantom issues about AppBuilder fixing its own
#     fix attempts (e.g. ab#834, created verbatim from a single "Edit
#     search snippet not found ... skipping this edit" line). There is no code
#     to fix, so the issue burns its retry budget and fails "AI generated
#     invalid JSON format", then recurs the next edit anchor miss.
#
#  2. Config/state file write errors ("Could not save to persistent storage",
#     "Critical failure saving config"). These are environment/ops
#     conditions — a full disk, a read-only mount — that save_config already
#     falls back from. The scanner filed them as issues too, but their own
#     triage can only ever conclude "non-actionable" (e.g. ab#806); a code
#     edit cannot fix a full disk. An UNREADABLE config.json is deliberately
#     not in this family: it empties AB's LLM endpoints, an outage the operator
#     must see, so "Persistent config is unreadable" is not filtered.
#
#  3. Reviewer-panel verdict-parsing chatter. A reviewer reply that isn't
#     parseable JSON is logged at ERROR/WARNING and then RECOVERED from in the
#     same call: _review_one retries once against the same candidate with an
#     explicit re-prompt, and a raised parse error escalates the seat to a
#     cloud frontier fallback (or the next panel candidate). The panel's
#     verdict is unaffected. Models answering a "return JSON" prompt in prose
#     is routine, so each occurrence filed a near-identical issue — ab#191,
#     #202, #213, #214, #215 and #216 are all the same non-fact.
#
#  4. Terminal fix-pipeline OUTCOMES, logged at ERROR by the manual-retry
#     route. "Reviewers rejected the fix after 3 attempt(s)", "Held for human
#     review (no model meets this fix's requirements)" and "AI returned no
#     edits after 3 attempt(s)" are _FAILURE_LABELS values — the pipeline
#     deciding, correctly and by design, not to ship a fix. The decision is
#     already recorded on the issue and shown in the status table; filing a
#     NEW issue about it (ab#198, #199, #203, #210) asks the fixer to fix the
#     fact that it declined to fix something.
#
# The lines are still logged (humans and the Diagnostics view see them); they
# just no longer seed an auto-fix issue.
_SELF_SCAN_NOISE = re.compile(
    r'search snippet not found'
    r'|No fixes could be applied'
    r'|Error parsing or applying JSON fix'
    r'|AI generated invalid JSON format'
    r'|ABORTING fix'
    # The targeted-edit syntax guard left the file untouched: a rejected
    # candidate, not a deployed syntax error or a new AppBuilder defect.
    r'|REJECTING edit to [^\n]+: the file parsed before the edit and does not parse after it'
    # An unsafe model-supplied path is a successful containment refusal, not
    # a defect in AppBuilder. Keep the guard; only suppress its own log line.
    r'|Refusing to apply fix with unsafe path:'
    r'|No verified fix found after'
    # The coder's rejected edits ("Skipping edit: target file does not exist", "Skipping
    # malformed edit"): a bad model reply that was refused, not a defect in AppBuilder.
    r'|Skipping (?:malformed )?edit'
    r'|Could not save to persistent storage'
    r'|Critical failure saving config'
    # (3) reviewer-panel chatter — retried and/or escalated in the same call.
    r'|Reviewer \([^)]*\) JSON parse failed'
    r'|returned no parseable verdict'
    r'|reply had no parseable verdict'
    r'|deferred — LLM providers cooling down'
    # (4) terminal pipeline outcomes — already surfaced on the issue and in the
    # status table. Anchored to AppBuilder's own "<repo>:<issue-number>:"
    # manual-retry format and to the exact _FAILURE_LABELS wording, NOT to the
    # bare phrase: a spoke legitimately logs things like "Manual retry failed
    # for the SNMP walk on 10.0.0.5: timeout", and swallowing that would hide a
    # real product error. test_self_scan_noise.py pins exactly that case.
    r'|Manual retry failed for \S+:\d+:'
    r'|Reviewers rejected the fix'
    r'|Held for human review'
    r'|AI returned no edits after'
    # A candidate fix failing the smoke test is the verifier rejecting it, not a
    # new fault (ab#503, #507 asked the fixer to fix its own rejected attempt).
    r'|Smoke test failed for [\w.-]+/[\w.-]+:'
    # Fleet WebUI ratchet feedback describes a rejected candidate in LM, not
    # an AppBuilder runtime fault. Keep the blocking check unchanged; only
    # prevent its diagnostic from recursively seeding an issue against AB.
    r'|WebUI ratchet: \d+ new (?:escapeHtml\(\) calls|inline event handlers|window globals):'
    # (5) provider rate-limiting that the LLM client already fully absorbs.
    # On the final 429 the client honours Retry-After (_parse_retry_after),
    # trips the global breaker (_llm_cb_trip, _RATELIMIT_COOLDOWN_SECONDS),
    # marks the entry unhealthy with a retry_after so _entry_is_unhealthy
    # excludes it, and fails over to the next candidate. The ERROR line is
    # operator visibility for an EXTERNAL condition, not a defect -- ten
    # duplicate issues were filed off it. Anchored to the client's own
    # "at <endpoint> after N attempts" wording so an unrelated message that
    # merely contains "429" is still reported.
    r'|LLM 429 at \S+ after \d+ attempts'
    r'|LLM HTTPError 429 at \S+'
    # (6) transient GitHub server errors (500/502/503/504). An external outage
    # that the next poll simply retries; triage can only ever ask the reporter
    # for "timestamps and endpoints", so these ended up non-actionable.
    r'|Git[Hh]ub(?:Exception)?\b[^\n]{0,80}\b(?:500|502|503|504)\b'
    # (7) a candidate fix failing a fleet repo's tests during QA. The fixer
    # records that failure on the fleet issue itself; filed again here it
    # landed in ab as a fake ab test failure (ab#555).
    r'|Per-repo tests for [\w.-]+/[\w.-]+ failed:',
    re.IGNORECASE,
)


# Level names we recognise.
_LOG_LEVEL_NAMES = ("CRITICAL", "FATAL", "ERROR", "WARNING", "WARN",
                    "NOTICE", "INFO", "DEBUG", "TRACE")
#: Bracketed (``[ERROR]``) or python-logging dash style (``- AppBuilder - ERROR -``).
#: The alternation is built from the level names ONLY, so a logger/module name
#: such as ``AppBuilder`` can never be read as a level -- it is the first
#: ``- WORD -`` group on a standard line, and a bare ``- ([A-Z]+) -`` pattern
#: reports it as the severity.
_LOG_LEVEL_RE = re.compile(
    r"\[(" + "|".join(_LOG_LEVEL_NAMES) + r")\]"
    r"|(?:^|\s)-\s(" + "|".join(_LOG_LEVEL_NAMES) + r")\s-",
    re.IGNORECASE,
)
#: Only the line PREFIX is inspected. This is the crux: the level tag always
#: appears early, and scanning the whole line is exactly what lets prose such as
#: "...the reported error originates from..." masquerade as a severity.
_LOG_LEVEL_PREFIX_CHARS = 120


def _explicit_log_level(text):
    """Return the severity a log line explicitly declares, or None if it declares none.

    filter_error_logs documents that "WARNINGs are excluded: the LLM task is to
    find actionable *errors*, not routine warnings" -- but nothing implemented
    that. Its inclusion regex searched the ENTIRE line for ``Error[: ]``/
    ``Failed``/``Exception``, so a WARNING or even INFO line whose message text
    happened to contain the word "error" was scooped up as an error. Reviewer
    rejections are the worst case, because the reviewer's explanation is prose
    that routinely says things like "the reported error originates from...":
    ab#137, #138, #173 and #174 are all WARNING lines filed as faults.

    Normalizes WARN -> WARNING and FATAL -> CRITICAL. Returns the FIRST level tag
    found in the prefix, so the line's own level wins over any later mention.
    """
    # Look for a level tag near the start of the line.
    if not text:
        return None
    m = _LOG_LEVEL_RE.search(text[:_LOG_LEVEL_PREFIX_CHARS])
    if not m:
        return None
    # Normalise WARN and FATAL.
    level = (m.group(1) or m.group(2) or "").upper()
    if level == "WARN":
        return "WARNING"
    if level == "FATAL":
        return "CRITICAL"
    return level or None


def filter_error_logs(logs):
    """Scrubs raw logs down to error-relevant entries before sending to the LLM.

    Why: HubScan previously JSON-dumped the *entire* Hub log set (every INFO line,
    last-500-lines-per-module file logs, recurring duplicates) into the LLM
    prompt. That both bloated the prompt toward the model's context limit
    (a likely cause of upstream HTTP 500s) and buried actionable errors in noise.

    This keeps only entries whose 'log' text carries an error signature
    ([ERROR]/[CRITICAL]/Traceback/Exception/Error/Failed), dedupes identical
    lines per module (recurring errors appear dozens/hundreds of times in file
    logs), and caps the total to bounded entry/character budgets so the prompt
    can never overflow context regardless of log volume.

    Schema-agnostic: handles the Hub shape {"module":..., "log":...} and the
    SelfScan shape {"module":..., "timestamp":..., "log":...} equally, since it
    only inspects the 'log' field (falling back to the stringified entry).
    """
    # Nothing to filter.
    import re
    if not logs:
        return []

    # ERROR/CRITICAL level tags plus common error signatures (tracebacks,
    # raised exceptions, explicit "Error:"/"Failed"). WARNINGs are excluded:
    # the LLM task is to find actionable *errors*, not routine warnings.
    error_pattern = re.compile(
        r'\[(ERROR|CRITICAL)\]|Traceback|Exception|Error[: ]|Failed|Traceback \(most recent call last\)',
        re.IGNORECASE
    )

    # Limits on how many entries and characters to keep.
    cfg = load_config()
    max_entries = int(cfg.get("LLM_LOG_MAX_ENTRIES", 200))
    max_chars = int(cfg.get("LLM_LOG_MAX_CHARS", 60000))

    # Walk the logs, deduping and keeping errors within the limits.
    seen = set()
    kept = []
    total_chars = 0
    for entry in logs:
        # Get the module and log text from the entry.
        if isinstance(entry, dict):
            module = str(entry.get('module', '') or '')
            text = entry.get('log')
            text = str(text) if text is not None else json.dumps(entry)
        else:
            module = ''
            text = str(entry)

        # Honour an explicitly-declared level before falling back to signature
        # matching. Without this the signature scan reads the whole line --
        # including a reviewer's prose explanation -- so a WARNING saying "the
        # reported error originates from ..." was filed as a fault (ab#137,
        # #138, #173, #174). Lines with NO level tag still fall through to the
        # signature test, so a bare traceback is unaffected.
        level = _explicit_log_level(text)
        if level is not None:
            if level not in ("ERROR", "CRITICAL"):
                continue
        elif not error_pattern.search(text):
            continue

        # Skip AppBuilder's own operational chatter (fix-engine mechanics + config
        # I/O errors) so it can't seed phantom issues (see _SELF_SCAN_NOISE).
        if _SELF_SCAN_NOISE.search(text):
            continue

        # Skip exact duplicates per module.
        key = (module, text.strip())
        if key in seen:
            continue
        seen.add(key)

        # Stop once the character budget is reached.
        line_len = len(text) + len(module) + 16
        if total_chars + line_len > max_chars:
            logger.info(
                f"filter_error_logs: reached {max_chars}-char budget after "
                f"{len(kept)} entries; stopping."
            )
            break
        # Keep the entry; stop at the entry cap.
        kept.append(entry if isinstance(entry, dict) else {"module": "", "log": text})
        total_chars += line_len
        if len(kept) >= max_entries:
            logger.info(f"filter_error_logs: reached {max_entries}-entry cap; stopping.")
            break

    return kept


def _json_string_spans(text):
    """(start, end) index pairs of every JSON string literal in *text*."""
    # Scan for quotes, skipping escaped characters, and record each string's span.
    spans, i, n = [], 0, len(text)
    while i < n:
        if text[i] == '"':
            j = i + 1
            while j < n:
                if text[j] == '\\':
                    j += 2
                    continue
                if text[j] == '"':
                    break
                j += 1
            spans.append((i, j))
            i = j + 1
            continue
        i += 1
    return spans

def _first_json_array_of_objects(text):
    """Find the first JSON array in *text* where all elements are dicts.
    
    Replaces a greedy `\[.*\]` DOTALL match which spanned from the first `[`
    anywhere in the reply to the LAST `]` anywhere in it, producing "Expecting
    value: line 1 column 2 (char 1)" and "Extra data: line 23 column 1".
    
    Returns the list if found, or None if no valid candidate is found.
    """
    # Map each string's start to its end so brackets inside strings are ignored.
    spans = _json_string_spans(text)
    ends = {s: e for s, e in spans}
    i, n = 0, len(text)
    # Scan for each "[" outside strings.
    while i < n:
        if i in ends:
            i = ends[i] + 1
            continue
        if text[i] == '[':
            # Find its matching close bracket by tracking depth.
            depth, j = 0, i
            while j < n:
                if j in ends:
                    j = ends[j] + 1
                    continue
                if text[j] in '[{':
                    depth += 1
                elif text[j] in ']}':
                    depth -= 1
                    if depth == 0:
                        # Parse that slice; return it if it's a list of dicts, else try the next
                        # "[".
                        try:
                            val = json.loads(text[i:j + 1])
                        except Exception:
                            val = None
                        if isinstance(val, list) and all(isinstance(x, dict) for x in val):
                            return val
                        break
                j += 1
        i += 1
    return None


def analyze_logs_for_errors(logs):
    """Uses LLM to identify actionable errors in aggregated logs.

    Robustly validates the LLM's JSON response: every entry must be a dict with
    non-empty 'module', 'title', and 'body' fields. Malformed entries are dropped
    so they never reach create_automated_issue(), preventing the 'body' KeyError.

    The 'module' field (carried through from the source log entry) is the
    authoritative key for routing an issue to the correct repository — see
    resolve_module_repo(). The LLM may also suggest a 'repo', but it is treated
    as a hint only and is not required.

    Routed via requirements=LlmRequirements(complexity="small",
    needs_structured_output=True, prefer_capable_within_tier=True) (LLM
    Selection Redesign Phase 5, site #14) rather than the old
    task_kind="log_review" pool pin -- i.e. the most capable FREE model, since
    this runs unattended and triage quality matters more than latency.
    """
    # Nothing to analyse.
    if not logs: return []

    # Build the prompt with the logs as JSON.
    log_text = json.dumps(logs, indent=2)
    prompt = (
        f"Logs from Hub:\n{log_text}\n\n"
        "Analyze these logs for critical, recurring, or actionable errors that can be fixed in code. "
        "Ignore heartbeat messages or routine status updates. "
        "For each actionable error found, provide: \n"
        "1. The exact 'module' value from the source log entry the error came from.\n"
        "2. A concise summary of the bug ('title').\n"
        "3. The specific log snippet that proves the error ('body').\n\n"
        "Return ONLY a JSON array of objects: [{\"module\": \"module-name\", \"title\": \"Error Summary\", \"body\": \"Log snippet and description\"}]. "
        "Every object MUST include non-empty 'module', 'title', and 'body' fields. "
        "The 'module' MUST be copied verbatim from the source log entry's module field."
    )
    try:
        from model_selection import LlmRequirements
        # prefer_capable_within_tier, NOT prefer_capable: log analysis runs
        # constantly and unattended, so it must stay in the cheapest tier that
        # qualifies -- but within that tier it wants the STRONGEST model, not the
        # fastest weakest one. Triage quality is the whole point of the call, and
        # nobody is waiting on the latency.
        reqs = LlmRequirements(complexity="small", needs_structured_output=True,
                               deprioritize_local=True,
                               prefer_capable_within_tier=True,
                               min_context_tokens=len(prompt) // 4)
        # Ask the LLM and pull out the JSON array.
        res = call_llm(prompt, system_prompt="You are a log analysis expert. Return only a JSON array.",
                       requirements=reqs, lm_task="log_review")
        parsed = _first_json_array_of_objects(res or "")
        if parsed is None:
            logger.warning(
                "Log analysis produced no parseable JSON array of objects; discarding this "
                f"sweep. Response head: {str(res)[:300]!r}"
            )
            return []
        # Keep only entries with module, title and body.
        # _first_json_array_of_objects already guarantees a list whose entries are
        # all dicts, so the old isinstance(parsed, dict) / non-list guards here are
        # gone: they existed only because the greedy regex could hand back anything.
        cleaned = []
        for entry in parsed:
            if not isinstance(entry, dict):
                logger.debug(f"Dropping malformed log-analysis entry (not a dict): {entry}")
                continue
            module_val = entry.get('module')
            title_val = entry.get('title')
            body_val = entry.get('body')
            if not module_val or not str(module_val).strip():
                logger.warning(f"Hub log analysis found an actionable error but it's missing a module identifier. Log snippet: {body_val[:200]!r}")
                continue
            if not title_val or not str(title_val).strip():
                logger.debug(f"Dropping malformed log-analysis entry (missing/empty title): {entry}")
                continue
            if not body_val or not str(body_val).strip():
                logger.debug(f"Dropping malformed log-analysis entry (missing/empty body): {entry}")
                continue

            # Try to find the original source entry to preserve full context (host, path, etc.)
            source_entry = next((log for log in logs if isinstance(log, dict)
                               and str(log.get('module')) == str(module_val)
                               and str(body_val) in str(log.get('log', ''))), {})

            # Normalise all fields to strings so downstream code never receives None.
            cleaned.append({
                'module': str(module_val),
                'title': str(title_val),
                'body': str(body_val),
                'repo': str(entry.get('repo')) if entry.get('repo') and str(entry.get('repo')).strip() else '',
                'source_data': source_entry
            })
        return cleaned
    except Exception as e:
        # LLM failures return no issues.
        if is_llm_cooldown_error(e):
            logger.warning(f"Log analysis deferred — LLM providers cooling down: {e}")
        else:
            logger.error(f"Error analyzing logs: {e}")
        return []


def verify_production_fixes(gh_current, processed):
    """Verify issues that were 'fixed' but are awaiting log confirmation.
    Now implements a configurable 'cooling period' (PROD_VERIFICATION_DAYS).
    The issue is only closed if the error snippet has been absent for the full period.
    """
    # Issues waiting for production verification.
    awaiting = [(k, v) for k, v in processed.items()
                if v.get("status") == "awaiting_prod_verification"]
    if not awaiting:
        return
    # How many clean days are required.
    config = load_config()
    days_required = int(config.get("PROD_VERIFICATION_DAYS", 7))

    # Searches the LOCAL log mirror (refreshed once per cycle by scan_hub_logs →
    # sync_hub_logs). This is one cycle behind the live pull by design — the
    # 7-day PROD_VERIFICATION_DAYS gate bounds that staleness so a one-cycle
    # lag can't flip a not-yet-clean issue to closed.
    for issue_id, _info in awaiting:
        # Check each one.
        repo_name, issue_num = issue_id.split(":")
        logger.info(f"Verifying production fix for {issue_id} (Required clean period: {days_required} days)...")
        closed_on_github = False
        try:
            # Load the issue.
            repo_obj = gh_current.get_repo(repo_name)
            issue = repo_obj.get_issue(int(issue_num))

            # Find the log snippet recorded on the issue and look for it in the mirror.
            match = re.search(r"### Log Evidence:\n```\n(.*?)\n```", issue.body or "", re.DOTALL)
            if match:
                found = _mirror_contains(match.group(1).strip())
                if found is None:
                    continue
                now = datetime.now()

                def check_timer(current, issue_id=issue_id, found=found, now=now):
                    """Use the current cooling timer; stale verification cannot restore rows."""
                    rec = current.get(issue_id)
                    if not rec or rec.get("status") != "awaiting_prod_verification":
                        return dict(rec) if rec is not None else None, None
                    if found:
                        if rec.get("clean_since"):
                            rec["clean_since"] = None
                        return dict(rec), None
                    clean_since = rec.get("clean_since")
                    if not clean_since:
                        rec["clean_since"] = now.isoformat()
                        return dict(rec), None
                    if (now - datetime.fromisoformat(clean_since)).days >= days_required:
                        return dict(rec), clean_since
                    return dict(rec), None

                rec, timer = update_processed(check_timer)
                if rec is None:
                    processed.pop(issue_id, None)
                else:
                    processed[issue_id] = rec
                if timer is None:
                    continue
                # External work is deliberately outside the transaction. A successful
                # GitHub close and failed local publication are logged as a partial outcome.
                try:
                    issue.create_comment(f"🤖 **AppBuilder AI Verification**\n\nProduction logs have been scanned and the error is no longer detected. The issue has remained clean for {days_required} days. Closing issue.")
                except Exception as ce:
                    logger.warning(f"Could not post verification comment to {issue_id}: {ce}")
                issue.edit(state='closed')
                closed_on_github = True
                _apply_closed_label(repo_obj, issue, issue_id)

                def close_verified(current, issue_id=issue_id, timer=timer):
                    """Only finalize the still-applicable timer, never a new/deleted row."""
                    rec = current.get(issue_id)
                    if (rec and rec.get("status") == "awaiting_prod_verification"
                            and rec.get("clean_since") == timer):
                        rec["status"] = "closed"
                        return dict(rec)
                    return None

                rec = update_processed(close_verified)
                if rec is not None:
                    processed[issue_id] = rec
        except ProcessedStoreError as e:
            logger.error(f"History persistence failed verifying {issue_id}"
                         f"{' after GitHub closure' if closed_on_github else ''}: {e}")
        except Exception as e:
            logger.error(f"Error verifying {issue_id}: {e}")


# Canonical module_type -> repo map. The KEY is the module_type a spoke DECLARES
# (see each spoke's source), NOT the repo basename. Several differ — "certificates"
# -> le and "storage" -> truenas — and those previously matched NOTHING (not the
# static map, not a repo basename), so le/truenas errors fell through every resolver
# and were silently dropped (no issue filed). module_types that DO equal their repo
# basename (nw, ab) are listed explicitly too, so this map is authoritative
# rather than relying on basename auto-match.
MODULE_TYPE_REPO = {
    "firewall": "lbockenstedt/opnsense",
    "hypervisor": "lbockenstedt/pxmx",
    "nac": "lbockenstedt/cppm",
    "ipam": "lbockenstedt/netbox",
    "directory": "lbockenstedt/ldap",
    "simulation": "lbockenstedt/cs",
    "certificates": "lbockenstedt/le",
    "storage": "lbockenstedt/truenas",
    "nw": "lbockenstedt/nw",
    "ab": "lbockenstedt/ab",
    # dns/dhcp roles ship in the lm repo (standalone repos retired).
    "dhcp": "lbockenstedt/lm",
    "dns": "lbockenstedt/lm",
    "hub": "lbockenstedt/lm",
}


# How old a heartbeat may be before it counts as stale.
HEARTBEAT_STALE_S_DEFAULT = 300
# After a reinstall (Hub or AppBuilder), the agent reconnects and the Hub's
# telemetry pipeline takes a minute or two to come back up: spokes reconnect
# and the Hub's own [heartbeat] loop resumes. Triage fired in that window
# files a false "missing heartbeat" issue for EVERY expected module — a flood
# of bugs for the LLM to "fix" that are really just bootup transient. The
# warm-up gate below suppresses per-spoke triage until the Hub's own heartbeat
# is observed (the pipeline is flowing) or this many seconds elapse since
# (re)approval, whichever comes first.
HEARTBEAT_WARMUP_S = 300


def _approved_at_epoch():
    """Epoch seconds of the agent's last (re)approval, or None if never
    approved/unknown. Drives the heartbeat warm-up backstop."""
    # No approval time recorded: None.
    s = state.get("hub_agent_approved_at")
    if not s:
        return None
    # Parse the saved timestamp.
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").timestamp()
    except Exception:
        return None


def _record_hb_suppression(reason):
    """Stash the current heartbeat-triage suppression reason in state so the
    Diagnostics UI can show WHY no issues are being filed (vs. silently
    dropping them). Pass None to clear it when triage is active again."""
    try:
        # Clear the reason, or save it with the current time.
        if reason is None:
            state.pop("heartbeat_suppression", None)
        else:
            state["heartbeat_suppression"] = {
                "reason": reason,
                "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
    except Exception:
        pass


def scan_heartbeats(gh_current, config, hub_logs):
    """Triage modules whose per-module heartbeat log line is missing or stale.

    Every spoke (via BaseControlPlane._health_heartbeat_task) and the Hub (via
    run_hub_heartbeat_loop) emit a greppable ``[heartbeat] ok module=...`` line
    through the telemetry pipeline every ~60s, which the Hub stamps with a
    receive timestamp and stores in agent_logs[spoke_id] / self.logs. This reads
    the RAW hub_logs (before filter_error_logs drops heartbeat lines) and, for
    every approved spoke (minus agent monitors and heartbeat_exclude) plus the
    Hub, checks that a fresh heartbeat line exists. Missing/stale -> file or
    reopen a GitHub issue via create_automated_issue, which automatically applies
    the post-update cooldown guard (so a spoke restarting after a fix push does
    not immediately trip) and the global dedup/reopen logic (a recurring missing
    heartbeat reopens the closed prior issue instead of spamming duplicates).
    """
    # Staleness limit from config, with a default.
    try:
        stale_s = int(config.get("HEARTBEAT_STALE_S", HEARTBEAT_STALE_S_DEFAULT) or HEARTBEAT_STALE_S_DEFAULT)
    except Exception:
        stale_s = HEARTBEAT_STALE_S_DEFAULT
    # Modules to skip; a string is split on commas and newlines.
    exclude_raw = config.get("heartbeat_exclude") or []
    if isinstance(exclude_raw, str):
        exclude_raw = [s.strip() for s in exclude_raw.replace(",", "\n").splitlines() if s.strip()]
    exclude = {str(x).strip().lower() for x in (exclude_raw or []) if str(x).strip()}

    # Approved spokes + their module_types. Agents (module_type "agent") are the
    # monitors, not monitored modules — they do not emit the BaseControlPlane
    # heartbeat, and self-triage is a chicken-and-egg — so they are excluded by
    # default. heartbeat_exclude adds intentional opt-outs (e.g. an undeployed
    # spoke whose approval lingers).
    client = _get_hub_agent_client()
    spoke_status = None
    if client:
        try:
            spoke_status = client.request_sync("GET_SPOKE_STATUS", {}, timeout=10)
        except Exception as e:
            logger.warning(f"scan_heartbeats: GET_SPOKE_STATUS failed: {e}")
    # GATE 1 — fully connected? After a reinstall the agent may be configured
    # but not yet approved/connected, or the Hub may still be booting. In that
    # state GET_SPOKE_STATUS returns None (request_sync short-circuits when not
    # approved), which used to be coerced to {} and treated as "0 approved
    # spokes" — followed by a "missing heartbeat — hub" issue every cycle. More
    # broadly, triaging before the link is genuinely up files false issues for
    # every expected module. Suppress until a signed request actually round-
    # trips to the Hub.
    if not isinstance(spoke_status, dict):
        reason = ("agent not approved/connected" if not client
                  else "GET_SPOKE_STATUS failed (hub not reachable)")
        _record_hb_suppression(f"not fully connected to hub ({reason})")
        logger.info(f"scan_heartbeats: not fully connected to hub yet ({reason}); "
                    f"suppressing heartbeat triage to avoid a false-positive flood.")
        return
    # Approved spokes and their module types.
    approved = spoke_status.get("approved") or {}
    module_types = spoke_status.get("module_types") or {}

    # Expect a heartbeat from each approved, non-agent, non-excluded spoke, plus the hub.
    expected = {}  # spoke_id -> module_type
    for sid, is_approved in approved.items():
        if not is_approved:
            continue
        mtype = (module_types.get(sid) or "").strip().lower()
        if mtype == "agent":
            continue
        if sid.lower() in exclude or mtype in exclude:
            continue
        expected[sid] = module_types.get(sid) or ""
    if "hub" not in exclude:
        expected["hub"] = "hub"

    # Nothing to check.
    if not expected:
        logger.info("scan_heartbeats: no expected modules to check this cycle.")
        return

    # Group raw hub_logs by module; capture the latest [heartbeat] line's
    # Hub-stamped timestamp per module. hub_logs are newest-first, so the first
    # heartbeat line encountered per module is the latest.
    latest_hb = {}  # module -> timestamp_str
    ts_pat = re.compile(r'^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})')
    # Record the newest heartbeat timestamp per module.
    for entry in hub_logs or []:
        if not isinstance(entry, dict):
            continue
        mod = entry.get("module") or ""
        log = entry.get("log") or ""
        if "[heartbeat]" not in log:
            continue
        if mod in latest_hb:
            continue
        m = ts_pat.match(log.strip())
        latest_hb[mod] = m.group(1) if m else ""

    # Remember whether we have ever seen the hub's own heartbeat.
    # GATE 2 — telemetry pipeline warm-up. The Hub emits its own
    # `[heartbeat] ok module=hub` line every ~60s. Until we have observed it
    # at least once since this process started, the pipeline is still warming
    # up (Hub just restarted after a reinstall, spokes reconnecting, no
    # heartbeats collected yet) and EVERY spoke would show "missing" → flood.
    # Once the Hub's own heartbeat appears the pipeline is confirmed flowing
    # and spoke misses are real. A WARMUP_S backstop (since (re)approval)
    # ensures a genuinely-broken Hub heartbeat loop is eventually triaged
    # instead of suppressed forever — but only the Hub itself, never the
    # spokes, so a dead pipeline still can't flood.
    if not hasattr(scan_heartbeats, "_hub_hb_observed"):
        scan_heartbeats._hub_hb_observed = False
    if latest_hb.get("hub"):
        scan_heartbeats._hub_hb_observed = True
    if not scan_heartbeats._hub_hb_observed:
        # Hub heartbeat not seen yet: time since approval.
        approved_at = _approved_at_epoch()
        elapsed = (time.time() - approved_at) if approved_at else None
        # Still within the warm-up window: hold off.
        elapsed_s = int(elapsed) if elapsed is not None else 0
        if elapsed is None or elapsed < HEARTBEAT_WARMUP_S:
            _record_hb_suppression(
                f"warm-up: waiting for hub's own heartbeat "
                f"({elapsed_s}s/{HEARTBEAT_WARMUP_S}s since approval)")
            logger.info(f"scan_heartbeats: hub heartbeat not yet observed "
                        f"(warm-up {elapsed_s}s/{HEARTBEAT_WARMUP_S}s); "
                        f"suppressing spoke triage to avoid a false-positive flood.")
            return
        # Warm-up elapsed with no Hub heartbeat ever observed — the Hub's own
        # heartbeat loop may be broken. Triaging ONLY the Hub (single dedup'd
        # issue) and never the spokes, so a dead pipeline still can't flood.
        logger.warning("scan_heartbeats: warm-up elapsed but no hub heartbeat ever "
                       "observed; triaging hub-only as potentially down.")
        expected = {"hub": "hub"}

    # Pipeline is flowing (or warm-up backstop tripped for hub-only) — clear
    # any prior suppression note so the UI shows triage is active again.
    _record_hb_suppression(None)

    # Repos we watch, and a counter of issues filed.
    monitored_repos = get_monitored_repos(config)
    now = time.time()
    triaged = 0
    # Check each expected module's newest heartbeat.
    for sid, mtype in expected.items():
        hb = latest_hb.get(sid)
        age_s = None
        if hb:
            try:
                dt = datetime.strptime(hb, "%Y-%m-%d %H:%M:%S")
                age_s = now - dt.timestamp()
            except Exception:
                age_s = None
        # Fresh heartbeat: nothing to do.
        missing = not hb
        stale = (age_s is not None and age_s > stale_s)
        if not (missing or stale):
            continue

        # Read the hub's recovery state for this spoke.
        # Hub-side recovery handoff. The Hub watchdog (run_spoke_recovery_loop)
        # already restarts stranded spoke units with backoff and exposes per-
        # spoke recovery state via GET_SPOKE_STATUS (included in the payload
        # fetched above). Don't double-act:
        #   - manual_pause : admin paused recovery from the WebUI -> suppress.
        #   - in_progress  : hub is actively recovering (attempt n/3) -> suppress
        #                    so ab doesn't file a "missing heartbeat" while
        #                    the hub is bringing the spoke back.
        #   - gave_up      : hub tried and couldn't (a restart structurally can't
        #                    fix it — e.g. venv/interpreter missing, broken
        #                    installer) -> escalate ONCE per down-period with a
        #                    "Recovery exhausted" issue naming the cause, which is
        #                    far more actionable than a generic missing-heartbeat.
        # The Hub itself (sid == "hub") is not recovered by the watchdog, so it
        # falls through to the normal missing/stale triage below.
        recovery = {}
        if sid != "hub":
            recovery = (spoke_status.get("recovery") or {}).get(sid, {}) or {}
        rec_paused = bool(recovery.get("manual_pause"))
        rec_in_progress = bool(recovery.get("in_progress")) and not bool(recovery.get("gave_up"))
        rec_gave_up = bool(recovery.get("gave_up"))
        # Paused or already recovering: don't file.
        if rec_paused:
            logger.info(f"scan_heartbeats: {sid} recovery paused by admin; not triaging.")
            continue
        if rec_in_progress:
            logger.info(f"scan_heartbeats: {sid} hub recovery in progress "
                         f"(attempt {recovery.get('attempts', 0)}/3); suppressing triage to avoid double-action.")
            continue
        # Escalate a gave_up at most once per down-period: track the last gave_up
        # state per sid so we file on the transition, not every poll cycle (which
        # would otherwise reopen/comment the issue every ~5 min while the spoke is
        # still down). Clear when the spoke recovers (no longer gave_up).
        if not hasattr(scan_heartbeats, "_gave_up_filed"):
            scan_heartbeats._gave_up_filed = {}
        if rec_gave_up:
            if scan_heartbeats._gave_up_filed.get(sid):
                logger.debug(f"scan_heartbeats: {sid} already escalated (gave_up); skipping re-file.")
                continue
        else:
            scan_heartbeats._gave_up_filed.pop(sid, None)

        # Map module -> repo: static type map, then explicit module_repo_map
        # (keyed by spoke_id or module_type), then auto-match, then self-diagnosis.
        repo_name = MODULE_TYPE_REPO.get((mtype or "").lower()) if sid != "hub" else MODULE_TYPE_REPO.get("hub")
        if not repo_name:
            module_map = config.get("module_repo_map") or {}
            if isinstance(module_map, dict):
                for k, v in module_map.items():
                    if str(k).strip().lower() in (sid.lower(), (mtype or "").lower()) and v and str(v).strip():
                        repo_name = clean_repo_name(str(v).strip())
                        break
        if not repo_name:
            repo_name = resolve_module_repo(sid, monitored_repos, config)
        if not repo_name:
            repo_name = resolve_self_diagnosis_repo(config)
        # No repo found: skip.
        if not repo_name:
            logger.warning(f"scan_heartbeats: no repo maps to {sid} (module_type={mtype!r}); skipping triage. Add a 'module_repo_map' entry if this module should be tracked.")
            continue

        # Pick the title and body: recovery gave up, missing, or stale.
        if rec_gave_up:
            last_err = recovery.get("last_error") or "unknown"
            crash_sig = recovery.get("last_crash_sig") or "unknown"
            title = f"Recovery exhausted — {sid}"
            body = (f"**Automated Recovery Escalation**\n\nThe Hub watchdog attempted to recover module "
                    f"**{sid}** (type={mtype or 'unknown'}) by restarting its systemd unit, but gave up. "
                    f"A restart structurally cannot fix this — the cause is most likely a missing venv / "
                    f"interpreter, a broken installer path, or a configuration error (the same class of "
                    f"failure as the cs status=203/EXEC venv-wipe strand).\n\n"
                    f"**Give-up reason:** {last_err}\n**Last crash signature:** {crash_sig}\n\n"
                    f"Action needed: re-run the spoke's installer (`install_all.sh`, or the spoke's own "
                    f"installer, e.g. `/opt/lm/cs/install_cs.sh`) to recreate the venv / repair the unit, "
                    f"then restart the spoke. The Hub watchdog will clear its recovery state and resume "
                    f"monitoring once the spoke reconnects.")
            logger.info(f"scan_heartbeats: {sid} hub recovery GAVE_UP ({last_err}); escalating once.")
        elif missing:
            title = f"Missing heartbeat — {sid}"
            body = (f"**Automated Heartbeat Triage**\n\nNo `[heartbeat]` log line was found for module "
                    f"**{sid}** (type={mtype or 'unknown'}) in the latest Hub logs. The module may be "
                    f"stopped or its telemetry relay to the Hub is broken.\n\nThis issue was automatically created for triage.")
        else:
            title = f"Stale heartbeat — {sid}"
            body = (f"**Automated Heartbeat Triage**\n\nThe latest `[heartbeat]` log line for module "
                    f"**{sid}** (type={mtype or 'unknown'}) is {int(age_s)}s old (stale threshold {stale_s}s). "
                    f"Last heartbeat timestamp: {hb}.\n\nThe module may be hung or its telemetry relay is delayed. "
                    f"This issue was automatically created for triage.")
        # File (or reopen) the issue.
        error_data = {"module": sid, "title": title, "body": body, "repo": repo_name}
        try:
            repo_obj = gh_current.get_repo(repo_name)
            issue = create_automated_issue(gh_current, monitored_repos, repo_obj, error_data)
            if rec_gave_up:
                scan_heartbeats._gave_up_filed[sid] = True
            if issue is None:
                continue
            triaged += 1
            logger.info(f"scan_heartbeats: triaged {sid} (missing={missing}, age_s={age_s}) -> {repo_name}")
        # Log failures and move on.
        except GithubException as ge:
            if ge.status == 404:
                logger.error(f"scan_heartbeats: repo {repo_name} not found (404) for {sid}; skipping.")
            else:
                logger.error(f"scan_heartbeats: failed to create issue for {sid} in {repo_name}: {ge}")
        except Exception as e:
            logger.error(f"scan_heartbeats: failed to triage {sid}: {e}")
    # Summary for this cycle.
    if triaged:
        logger.info(f"scan_heartbeats: triaged {triaged} module(s) with missing/stale heartbeats.")
    else:
        logger.debug("scan_heartbeats: all expected modules have fresh heartbeats.")


def scan_bugs(gh_current, config, hub_logs):
    """File GitHub issues for user-submitted "File a Bug" reports.

    The WebUI footer button POSTs an explanation + console + HTML + screenshot
    to the hub's /api/bug-report; the hub stores the full artifacts under
    data_dir/bugs/<id>/ and logs a short ``[bug-report] id=<id> ...`` marker
    line. This scans the RAW hub_logs (before filter_error_logs drops it) for
    those markers, pulls each report's metadata from the hub (GET_BUG_REPORTS),
    and for any not-yet-filed report:
      - fetches the full artifacts (GET_BUG_REPORT) — used ONLY to build a
        concise context block; the raw console/HTML/screenshot are kept out of
        the public issue body (they live on the hub and are pulled back by
        process_single_issue as AI-fix context via the bug-report-id marker).
      - files a clean-body GitHub issue (raw=True, labels automated-fix+bug)
        carrying the user's explanation + context + a hidden
        ``<!-- bug-report-id: <id> -->`` reference.
      - marks the report filed on the hub (MARK_BUG_FILED) so it isn't re-filed.

    The issue carries 'automated-fix', so scan_repo_issues -> process_single_issue
    will then attempt a fix (once lbockenstedt/lm is in monitored_repos).
    """
    # Ingestion status for the Diagnostics page (bug reports flow over the mTLS-gated
    # HUB_REQUEST channel — GET_LOGS to find markers, GET_BUG_REPORTS/REPORT to
    # fetch — so this makes "is the LM bug pipeline working" visible). Mutated in
    # place; state holds the reference.
    _bi = {"last_run": time.time(), "enabled": bool(config.get("bug_report_enabled", True)),
           "hub_logs_seen": len(hub_logs or []), "markers_seen": 0,
           "reports_total": None, "filed_this_cycle": 0, "note": "", "error": ""}
    # Feature requests are a parallel pipeline: same markers/fetch path, but each
    # feature is GATED on admin approval in LM before ab may file/work it.
    # This surfaces "how many features are waiting on approval vs approved+filed"
    # on the Diagnostics page (the "LM Feature Request Ingestion" card).
    _fi = {"last_run": time.time(), "features_total": None, "awaiting_approval": 0,
           "approved": 0, "filed_this_cycle": 0, "note": "", "error": ""}
    # Publish the status dicts so the Diagnostics page can read them.
    try:
        state["bug_ingest"] = _bi
        state["feature_ingest"] = _fi
    except Exception:  # noqa: BLE001
        pass
    # Disabled, or no logs: nothing to do.
    if not config.get("bug_report_enabled", True):
        _bi["note"] = _fi["note"] = "bug_report_enabled is OFF (Settings)"
        return
    if not hub_logs:
        _bi["note"] = _fi["note"] = "no hub logs this cycle (GET_LOGS empty — mTLS/HUB_REQUEST access?)"
        return

    # Parse [bug-report] id=... markers out of the raw hub logs (newest-first).
    # The marker line format (hub api.py): "[bug-report] id=<rid> severity=...
    # view=... summary=...". Only the id is needed here; the full report is
    # fetched from the hub.
    id_pat = re.compile(r'\[bug-report\][^\n]*?\bid=([0-9a-fA-F]+)')
    # Collect unique report ids from the markers.
    seen_ids = []
    seen_set = set()
    for entry in hub_logs or []:
        if not isinstance(entry, dict):
            continue
        log = entry.get("log") or ""
        if "[bug-report]" not in log:
            continue
        m = id_pat.search(log)
        if not m:
            continue
        rid = m.group(1)
        if rid in seen_set:
            continue
        seen_set.add(rid)
        seen_ids.append(rid)
    _bi["markers_seen"] = len(seen_ids)
    # NO early return when there are no markers. The marker is a NOTIFICATION, not
    # the source of truth: it is one logger.info line in the hub's 500-entry ring
    # (lm core/src/main.py `self.logs = deque(maxlen=500)`), while this scan runs on
    # the ~30-minute HubScan cycle. The chatty hub routinely emits 500 lines in that
    # gap, so a report filed just after a scan has its marker rotated away before the
    # next one and was orphaned FOREVER — the hub still listed it unfiled, but
    # nothing ever looked. Discovery now also enumerates the hub's own report index
    # (GET_BUG_REPORTS below), which is durable and was already being fetched purely
    # for dedup. Markers stay as a fast path for same-cycle pickup.

    # Need a hub agent client.
    client = _get_hub_agent_client()
    if not client:
        _bi["note"] = "no hub agent client"
        logger.warning("scan_bugs: no hub agent client; skipping bug-report filing.")
        return

    # Reconcile against the hub's filed flag so a ab restart (which
    # clears the in-memory _filed set) does not re-file reports already filed
    # in a prior process lifetime. _filed is the per-process dedup fast-path.
    if not hasattr(scan_bugs, "_filed"):
        scan_bugs._filed = set()
    # Reports the hub still LISTS but can no longer serve the full body for (its
    # artifacts were evicted): remember them (rid -> last-probe ts) so we skip
    # silently instead of GET_BUG_REPORT-ing + warning every single cycle. Re-probed
    # occasionally in case the body ever comes back.
    if not hasattr(scan_bugs, "_evicted"):
        scan_bugs._evicted = {}
    # Reports the hub says are already filed.
    filed_on_hub = set()
    # Ids of feature requests still awaiting admin approval — the hub annotates
    # each report gated_pending_approval; we must NOT file these until approved.
    gated_ids = set()
    # Unfiled, ungated reports the hub itself lists — the durable discovery set.
    listed_unfiled = []
    # Fetch the hub's report list, count bugs and features, and sort ids into filed, gated and
    # unfiled.
    try:
        reports = client.request_sync("GET_BUG_REPORTS", {}, timeout=10)
        _rlist = (reports.get("reports") if isinstance(reports, dict) else []) or []
        _bi["reports_total"] = len(_rlist)
        _feat = [r for r in _rlist if isinstance(r, dict) and (r.get("type") or "bug") == "feature"]
        _fi["features_total"] = len(_feat)
        for r in _rlist:
            if not isinstance(r, dict):
                continue
            if r.get("filed"):
                filed_on_hub.add(r.get("id"))
            if r.get("gated_pending_approval"):
                gated_ids.add(r.get("id"))
            elif r.get("id") and not r.get("filed"):
                # Durable discovery: anything the hub still holds as unfiled and
                # ungated is a candidate, marker or no marker. The per-report gates
                # below (already-filed, gated, evicted body, per-type toggles) are
                # unchanged and still decide whether it is actually filed.
                listed_unfiled.append(r["id"])
        _fi["awaiting_approval"] = len(gated_ids)
        _fi["approved"] = sum(1 for r in _feat
                              if not r.get("gated_pending_approval") and not r.get("filed"))
    # List failed: record the error and rely on markers alone.
    except Exception as e:
        _bi["error"] = f"GET_BUG_REPORTS failed: {e}"
        _fi["error"] = f"GET_BUG_REPORTS failed: {e}"
        logger.warning(f"scan_bugs: GET_BUG_REPORTS failed: {e}")
    # Remember filed reports.
    scan_bugs._filed |= filed_on_hub

    # Candidates = markers (fast path, newest-first) ∪ the hub's unfiled index
    # (durable). Markers lead so same-cycle reports keep their current ordering.
    _recovered = [rid for rid in listed_unfiled if rid not in seen_set]
    candidate_ids = seen_ids + _recovered
    _bi["listed_unfiled"] = len(listed_unfiled)
    _bi["recovered_no_marker"] = len(_recovered)
    if _recovered:
        # Visible proof the rotation gap is being closed — these are reports that
        # the marker-only scan would have dropped on the floor.
        logger.info("scan_bugs: %d unfiled report(s) found via the hub index with no "
                    "surviving log marker: %s", len(_recovered), ", ".join(_recovered[:10]))
    # Nothing to file.
    if not candidate_ids:
        _bi["note"] = ("no unfiled bug reports on the hub"
                       if _bi.get("reports_total") is not None
                       else "no [bug-report] markers and the hub report list was unavailable")
        return

    # Repo to file bug reports in: config, then the hub repo, then self-diagnosis.
    monitored_repos = get_monitored_repos(config)
    repo_name = (config.get("bug_report_repo") or "").strip()
    if not repo_name:
        repo_name = MODULE_TYPE_REPO.get("hub") or resolve_self_diagnosis_repo(config)
    # No repo: give up.
    if not repo_name:
        _bi["note"] = "no bug_report_repo configured (Settings) and no hub repo resolved"
        logger.warning("scan_bugs: no bug_report_repo/hub repo resolved; skipping.")
        return

    # File each candidate report.
    _bi["repo"] = repo_name
    filed_this_cycle = 0
    feat_filed_this_cycle = 0
    for rid in candidate_ids:
        # Skip ones already filed.
        if rid in scan_bugs._filed:
            continue
        # A feature awaiting admin approval is off-limits until approved. The hub
        # also denies the full GET_BUG_REPORT for it, but skip early to avoid the
        # round-trip and keep the "awaiting approval" count honest.
        if rid in gated_ids:
            continue
        # Known-evicted (hub lists it but can't serve the body): skip silently until
        # the re-probe window elapses, so we don't warn every cycle for a report
        # that will never return.
        _EVICTED_RETRY_SECONDS = 6 * 3600
        _ev_ts = scan_bugs._evicted.get(rid)
        if _ev_ts is not None and (time.time() - _ev_ts) < _EVICTED_RETRY_SECONDS:
            continue
        # Pull the full report from the hub. The body we file is clean; the
        # raw console/HTML/screenshot stay on the hub for fix context.
        try:
            report = client.request_sync("GET_BUG_REPORT", {"id": rid}, timeout=15)
        except Exception as e:
            logger.warning(f"scan_bugs: GET_BUG_REPORT {rid} failed: {e}")
            continue
        # Missing on the hub: remember as evicted and skip.
        if not isinstance(report, dict) or not report.get("id"):
            if rid not in scan_bugs._evicted:
                logger.warning(f"scan_bugs: report {rid} not found on hub (may have been evicted); "
                               f"remembering + skipping (re-check in ~{_EVICTED_RETRY_SECONDS // 3600}h).")
            scan_bugs._evicted[rid] = time.time()
            continue
        # Recovered — the hub can serve it again; forget the eviction so it's handled normally.
        scan_bugs._evicted.pop(rid, None)
        if report.get("gated_pending_approval"):
            # Feature awaiting admin approval — hub withheld the full report.
            gated_ids.add(rid)
            continue
        # Already filed: remember and skip.
        if report.get("filed"):
            scan_bugs._filed.add(rid)
            continue

        # Explanation, severity and type, preferring the report's JSON fields.
        explanation = (report.get("report_json") and _safe_json_field(report.get("report_json"), "explanation")) \
            or report.get("summary") or ""
        severity = (report.get("report_json") and _safe_json_field(report.get("report_json"), "severity")) \
            or report.get("severity") or "medium"
        rtype = (report.get("report_json") and _safe_json_field(report.get("report_json"), "type")) \
            or report.get("type") or "bug"
        is_feature = str(rtype).strip().lower() == "feature"
        # Reports captured by the Request Assistant carry a short structured title
        # (their explanation is a long rendered report). Absent on one-shot reports.
        _title_hint = " ".join(str((report.get("report_json") and _safe_json_field(
            report.get("report_json"), "title")) or "").split())
        # Per-type ingest knobs (Settings): "BugFixes from LM" and "Feature
        # Requests from LM" toggle independently. Bug reports default ON (keep the
        # bug-fix pipeline working); a disabled type is skipped (not filed).
        if is_feature and not config.get("feature_requests_enabled", True):
            _fi["note"] = "feature_requests_enabled is OFF (Settings)"
            continue
        if not is_feature and not config.get("bug_reports_enabled", True):
            _bi["note"] = "bug_reports_enabled is OFF (Settings)"
            continue
        # Context fields to include in the issue.
        ctx = report.get("context") or {}
        # Build a clean, public-safe issue body (no LM username: GitHub is outside LM).
        ctx_lines = []
        if isinstance(ctx, dict):
            for k in ("currentView", "currentSubView", "currentTenant", "url",
                      "hubVersion", "webuiVersion", "userAgent"):
                v = ctx.get(k)
                if v:
                    ctx_lines.append(f"- **{k}**: {v}")
        if is_feature:
            # Feature request: file as an enhancement for human triage. NO
            # ``automated-fix`` label → scan_repo_issues/process_single_issue
            # will NOT attempt to auto-implement it (a feature is a product
            # decision, not a fix). Severity/context still captured.
            _feat_src = _title_hint or explanation
            title = f"💡 Feature Request: {textwrap.shorten(str(_feat_src), width=80, placeholder=' …').strip()}"
            body = (
                f'**Filed via the LM WebUI "Bug/Feature Request" button**\n\n'
                f"### The request\n{explanation}\n\n"
                f"### Context\n" + ("\n".join(ctx_lines) if ctx_lines else "_no context captured_") + "\n\n"
                f"**Severity:** {severity}\n\n"
                f"---\n"
                f"<!-- bug-report-id: {rid} -->\n"
                f"<!-- report-type: feature -->\n"
            )
            file_labels = ["enhancement"]
        else:
            # Title is "🤖 Bug Report - <short error summary>" so the issue is
            # scannable at a glance; the FULL error text still leads the body on
            # its own line (not crammed into the title). _normalize_for_dedup
            # strips the "Bug Report" boilerplate, so title dedup compares just the
            # error summary — two reports of the SAME error share a title (match),
            # two DISTINCT errors don't (no false match); the body error signature
            # is the backup signal.
            _err = next((ln.strip() for ln in str(explanation).splitlines()
                         if ln.strip().lower().startswith("error:") and len(ln.strip()) > 6), "")
            # Fallback (no "Error:"-prefixed line in explanation, the common WebUI
            # case): per this block's own intent above ("the FULL error text still
            # leads the body"), this must NOT truncate — a raw [:200] here used to
            # cut the **Error:** line off mid-word (found on lm#444: "...continues
            # to show data f"). Collapsed to one line (join/split), not capped.
            _msg = _err[6:].strip() if _err.lower().startswith("error:") else \
                (_err or " ".join(str(explanation).split()).strip())
            # Prefer the assistant's title when there is no Error: line.
            if _title_hint and not _err:
                _msg = _title_hint
            _err_line = f"**Error:** {_msg}\n\n" if _msg else ""
            # single-line, word-boundary-truncated for the title (never cuts mid-word)
            _summary = textwrap.shorten(_msg, width=80, placeholder=" …").strip()
            title = f"🤖 Bug Report - {_summary}" if _summary else "🤖 Bug Report"
            body = (
                f'**Filed via the LM WebUI "Bug/Feature Request" button**\n\n'
                f"{_err_line}"
                f"### What's wrong\n{explanation}\n\n"
                f"### Context\n" + ("\n".join(ctx_lines) if ctx_lines else "_no context captured_") + "\n\n"
                f"**Severity:** {severity}\n\n"
                f"---\n"
                f"<!-- bug-report-id: {rid} -->\n"
                f"_Full console log, raw DOM, and screenshot are stored on the hub "
                f"(report id `{rid}`) and are NOT included in this public issue. "
                f"AppBuilder pulls them from the hub as fix context._\n"
            )
            file_labels = ["automated-fix", (config.get("SCHEDULER_BUG_LABEL") or "bug").strip()]
        # File the issue (dedup may return an existing one).
        error_data = {"module": "hub", "title": title, "body": body, "repo": repo_name}
        try:
            gh_repo = gh_current.get_repo(repo_name)
            issue = create_automated_issue(gh_current, monitored_repos, gh_repo, error_data,
                                           labels=file_labels, raw=True)
            # Nothing filed this time.
            if issue is None:
                logger.info(f"scan_bugs: {rid} not filed this cycle (cooldown/dedup/no-op).")
                continue
            # Link to the issue.
            issue_url = getattr(issue, "html_url", "") or ""
            # Dedup: this report matched an EXISTING issue (recurrence / same error)
            # rather than filing a fresh one. Mark it "duplicate" (→ links the same
            # issue) instead of "filed" so the LM UI is honest about it. The hub's
            # MARK_BUG_FIXED cascade later flips every report on this issue_url to
            # fixed once ab closes it, so the issue_url must be recorded here.
            was_dup = bool(getattr(issue, "_bf_was_duplicate", False))
            mark_msg = "MARK_BUG_DUPLICATE" if was_dup else "MARK_BUG_FILED"
            # Tell the hub it's filed (or a duplicate).
            try:
                ack_resp = client.request_sync(mark_msg, {"id": rid, "issue_url": issue_url},
                                              timeout=10)
            except Exception as me:
                logger.warning(f"scan_bugs: {mark_msg} {rid} failed: {me}")
                ack_resp = None
            if not isinstance(ack_resp, dict) or ack_resp.get("status") != "ok":
                ack_status = (ack_resp.get("status") if isinstance(ack_resp, dict)
                              else type(ack_resp).__name__)
                _warn = (f"scan_bugs: {mark_msg} {rid} not confirmed "
                         f"(status={ack_status!r})")
                logger.warning(_warn)
                _bi["error"] = _warn
                if is_feature:
                    _fi["error"] = _warn
                continue
            # Record it and update the counts.
            scan_bugs._filed.add(rid)
            filed_this_cycle += 1
            if is_feature:
                feat_filed_this_cycle += 1
            _kind = "feature request" if is_feature else "bug report"
            _verb = "matched existing (duplicate)" if was_dup else "filed"
            logger.info(f"scan_bugs: {_verb} {_kind} {rid} -> {repo_name}#{getattr(issue, 'number', '?')} ({issue_url})")
        except Exception as e:
            logger.error(f"scan_bugs: failed to file bug report {rid} in {repo_name}: {e}")
    # Save this cycle's counts and pick a status note for features.
    _bi["filed_this_cycle"] = filed_this_cycle
    _fi["filed_this_cycle"] = feat_filed_this_cycle
    _fi["repo"] = repo_name
    if not _fi["note"]:
        if _fi.get("awaiting_approval"):
            _fi["note"] = f"{_fi['awaiting_approval']} feature(s) awaiting admin approval in LM"
        elif _fi.get("features_total"):
            _fi["note"] = "all feature requests approved/filed"
        else:
            _fi["note"] = "no feature requests"
    # Summary log line.
    if filed_this_cycle:
        logger.info(f"scan_bugs: filed {filed_this_cycle} new report(s) "
                    f"({feat_filed_this_cycle} feature(s)).")
    else:
        logger.debug("scan_bugs: no new unfilled bug/feature reports this cycle.")


def _safe_json_field(json_str, field):
    """Parse a JSON string and return one field, or '' on any failure.

    Used by scan_bugs to pull explanation/severity out of the report.json blob
    the hub returns via GET_BUG_REPORT without crashing on a malformed string.
    """
    try:
        # Parse and return the field; anything else gives "".
        obj = json.loads(json_str) if isinstance(json_str, str) else None
        if isinstance(obj, dict):
            v = obj.get(field)
            return v if v is not None else ""
    except Exception:
        pass
    return ""


def _bug_report_fix_context(issue_body):
    """Pull a "File a Bug" report's full artifacts from the hub as fix context.

    The public GitHub issue body for a user-filed bug carries only the user's
    explanation + a hidden ``<!-- bug-report-id: <id> -->`` reference; the raw
    console/HTML/screenshot live on the hub. This detects that marker in the
    issue body, fetches GET_BUG_REPORT from the hub, and returns a context
    section (console errors + DOM excerpt + screenshot note) to append to the
    issue body fed to apply_ai_fix / review_fix — so the AI gets the rich
    artifacts WITHOUT them ever landing in the public issue. Returns "" if no
    marker is present or anything fails (never blocks the fix).
    """
    # Find the report id marker in the issue body.
    if not isinstance(issue_body, str) or not issue_body:
        return ""
    m = re.search(r'<!--\s*bug-report-id:\s*([0-9a-fA-F]+)\s*-->', issue_body)
    if not m:
        return ""
    rid = m.group(1)
    # Fetch the report from the hub; any failure gives "".
    client = _get_hub_agent_client()
    if not client:
        return ""
    try:
        report = client.request_sync("GET_BUG_REPORT", {"id": rid}, timeout=15)
    except Exception as e:
        logger.warning(f"fix-context: GET_BUG_REPORT {rid} failed: {e}")
        return ""
    if not isinstance(report, dict) or not report.get("id"):
        return ""

    # Console error lines (last 40).
    console = str(report.get("console") or "")
    # Surface only the error/exception lines from the console — the most useful
    # signal for a UI bug — capped to keep the prompt bounded.
    err_lines = [ln for ln in console.splitlines()
                 if re.search(r'\b(error|exception|failed|uncaught|traceback)\b', ln, re.IGNORECASE)]
    console_excerpt = "\n".join(err_lines[-40:]) if err_lines else "(no error-level console lines)"

    # First 4 KB of the page HTML.
    dom = str(report.get("dom") or "")
    dom_excerpt = dom[:4096] if dom else "(not captured)"
    if len(dom) > 4096:
        dom_excerpt += "\n…[DOM truncated]"

    # Note whether a screenshot exists.
    has_shot = "present (stored on hub, not inlined)" if report.get("screenshot_b64") else "not captured"

    # Build the context section.
    return (
        f"\n\n--- Additional fix context from File-a-Bug report `{rid}` ---\n"
        f"The user filed this bug from the LM WebUI. The captured browser state "
        f"(kept on the hub, not in this public issue) is below — use it to localize "
        f"the fault in the WebUI / hub code.\n\n"
        f"### Browser console (error/exception lines)\n```\n{console_excerpt}\n```\n\n"
        f"### DOM excerpt (first 4 KB)\n```html\n{dom_excerpt}\n```\n\n"
        f"### Screenshot: {has_shot}\n"
    )


# Size limits for the excerpt and the pattern for error lines.
# Bounded excerpt of the source module's local hub-log mirror appended to the
# fix prompt so the LLM sees the surrounding log context for an auto-filed
# error issue — not just the single error snippet in the issue body.
_MODULE_LOG_FIX_MAX_CHARS = 8000
_MODULE_LOG_CTX_LINES = 6   # context lines each side of a matched error line
_MODULE_LOG_FALLBACK_TAIL = 40
_mod_log_err_pat = re.compile(
    r'\[(ERROR|CRITICAL)\]|Traceback|Exception|Error[: ]|Failed',
    re.IGNORECASE,
)


def _module_log_fix_context(issue_body):
    """Append the source module's related logs to an auto-filed error issue's
    fix context.

    Auto-filed error issues (from analyze_logs_for_errors) carry a hidden
    ``<!-- bf-module: <module> -->`` marker (see github_ops.create_automated_issue).
    This reads that module's local hub-log mirror
    (``<HUB_LOG_DIR>/<module>.log``, the one sync_hub_logs persists each cycle)
    and returns a bounded excerpt — error-signature lines with a small context
    window around each, capped to _MODULE_LOG_FIX_MAX_CHARS — so apply_ai_fix /
    review_fix get the surrounding log data, not just the one error line in the
    public issue body. Mirrors _bug_report_fix_context: best-effort, returns ""
    on any miss/failure (never blocks the fix).

    Reusing the local mirror (not a live GET_LOGS pull) keeps the fix step
    offline-safe and bounded; the mirror is refreshed once per scan cycle.
    """
    # Find the module marker in the issue body.
    if not isinstance(issue_body, str) or not issue_body:
        return ""
    m = re.search(r'<!--\s*bf-module:\s*([^\s>]+)\s*-->', issue_body)
    if not m:
        return ""
    module = m.group(1)
    # Need the module's mirror file.
    path = _module_log_path(module)
    if not path or not os.path.exists(path):
        logger.debug(f"fix-context: no local log mirror for module={module!r}")
        return ""
    # Read it.
    try:
        with open(path, "r", errors="replace") as f:
            lines = f.read().splitlines()
    except Exception as e:
        logger.warning(f"fix-context: could not read {path}: {e}")
        return ""
    if not lines:
        return ""

    # Build an excerpt: indices of error-signature lines, each with a context
    # window, merged + deduped in file order. Falls back to the last N lines if
    # no error line is present (the issue's error may have already rotated out).
    err_idx = [i for i, ln in enumerate(lines) if _mod_log_err_pat.search(ln)]
    if err_idx:
        # Keep the most recent error lines (tail of err_idx) with context.
        keep = set()
        for i in err_idx[-12:]:
            lo = max(0, i - _MODULE_LOG_CTX_LINES)
            hi = min(len(lines), i + _MODULE_LOG_CTX_LINES + 1)
            keep.update(range(lo, hi))
        excerpt = [ln for i, ln in enumerate(lines) if i in keep]
    else:
        excerpt = lines[-_MODULE_LOG_FALLBACK_TAIL:]

    # Hard cap by character budget (truncate at the cap, oldest-first dropped).
    out = []
    total = 0
    for ln in excerpt:
        if total + len(ln) + 1 > _MODULE_LOG_FIX_MAX_CHARS:
            out.append("…[log excerpt truncated]")
            break
        out.append(ln)
        total += len(ln) + 1
    # Return the excerpt as a context section.
    if not out:
        return ""
    excerpt_text = "\n".join(out)
    return (
        f"\n\n--- Related logs for module `{module}` (local hub-log mirror) ---\n"
        f"These are the surrounding log lines from the module that raised the "
        f"error (kept locally, not in the public issue). Use them to localize "
        f"and fix the fault; focus on the [ERROR]/Traceback lines.\n\n"
        f"```\n{excerpt_text}\n```\n"
    )


# Matches the analysis's standard heading lines.
_ESCALATION_HEADER = re.compile(
    r"^(\d+\.\s*)?\*\*(is there a problem|what is going wrong|what to check)[^*]*\*\*[\s:.]*(yes|no)?\.?$",
    re.IGNORECASE)


def _escalation_summary_line(analysis):
    """First line of the hub sentinel's analysis that describes the actual
    problem. The analysis always opens with "1. **Is there a problem?** Yes.",
    so titling on the first line gave every hub escalation the same title and
    dedup folded unrelated problems into one issue (lm#1228, 172 comments)."""
    # Skip blank and heading lines; return the first real line without markdown.
    for ln in (analysis or "").splitlines():
        ln = ln.strip().lstrip("*->#").strip()
        if not ln or _ESCALATION_HEADER.match(ln):
            continue
        return re.sub(r"[*`]", "", ln)
    return ""


def _mask_ids(text):
    """Text with UUIDs, hex ids, IPs and numbers replaced by '#', so two
    occurrences of the same fault compare equal."""
    text = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "#", text, flags=re.I)
    text = re.sub(r"\b(?=[0-9a-f]*\d)[0-9a-f]{6,}\b", "#", text, flags=re.I)
    return re.sub(r"\d+(?:\.\d+)*", "#", text)


def _slice_signature(log_slice):
    """The most frequent ERROR/CRITICAL message in the log slice, with the
    timestamp, logger name and ids stripped. The sentinel's prose analysis is
    worded differently on every run, so titling on it filed the same NetBox
    timeout as seven separate issues (lm#1800, #1802, #1809, ...); the log
    line itself is stable, so dedup can fold repeats into one issue."""
    counts = {}
    for ln in (log_slice or "").splitlines():
        m = re.search(r"\b(?:ERROR|CRITICAL)\b\s*-?\s*(.+)", ln)
        if m:
            sig = " ".join(_mask_ids(m.group(1)).split())
            counts[sig] = counts.get(sig, 0) + 1
    return max(counts, key=counts.get) if counts else ""


# Faults in the environment, not the code: a device that does not answer, a
# rejected credential, a certificate, a full disk. The code fixer cannot fix
# these (it ends in "no edits", "non-actionable" or a rejected guess), so they
# are filed once with the ops-alert label, which the fixer skips.
_OPERATIONAL_FAULT = re.compile(
    r"time[sd]?[ -]?out|timing out|connection (?:refused|reset)|unreachable|no route to host"
    r"|name resolution|could not resolve|\b40[13]\b|forbidden|unauthori[sz]ed|oauth"
    r"|certificate|let'?s encrypt|renew(?:al)? failed|curl: \(28\)"
    r"|ssh connection|ssh: connect|\bssh\b.{0,60}\bfailed|authentication failed"
    r"|disk is nearly full|memory is nearly full|out of contact",
    re.I)
OPS_ALERT_LABEL = "ops-alert"

# Health-check performance findings the code can fix: a hub page that is slow, or a
# command called too often (the hub is the over-caller; parallelise, cache, reuse rows).
_PERFORMANCE_FINDING = re.compile(
    r"Health check: (?:slow page |\S+ is called very often)", re.I)

# A command that is slow or keeps timing out is a slow remote agent or device, not a
# hub defect (owner rule, Nov 2026): it is filed once as ops-alert, and a recurrence
# shows up there instead of as a fixer bug. A call-rate breach is not covered.
_SLOW_RESPONSE = re.compile(r"Health check: (?:slow command |\S+ keeps timing out)", re.I)


# Commands and pages that are slow by design (a model install or load, a self-update,
# a backup): a slow-command finding on one is not a code bug, so it is ops, not a fix.
_BY_DESIGN_SLOW = re.compile(
    r"Health check: slow (?:command (?:LLM_(?:PREPARE|ACTIVATE|INSTALL|DOWNLOAD|LOAD)\b"
    r"|\S*_(?:UPDATE|UPGRADE|INSTALL|BACKUP|RESTORE)\b)|page \S+ /setup/update\b)", re.I)

_SLOWNESS = re.compile(r"time[sd]?[ -]?out|timing out|curl: \(28\)", re.I)


def is_performance_finding(title, slow_to_ops=True):
    """True when an escalation's title is a health-check performance finding. With
    ``slow_to_ops`` off (config ``slow_findings_to_ops``), a slow or timing-out
    command is one too, as it was before the slow-response rule."""
    hit = _PERFORMANCE_FINDING.search(title or "") or (not slow_to_ops and _SLOW_RESPONSE.search(title or ""))
    return bool(hit) and not _BY_DESIGN_SLOW.search(title or "")


def is_operational_fault(title, slow_to_ops=True):
    """True when an escalation's title names an environment fault (see
    _OPERATIONAL_FAULT) and is not a performance finding. ``slow_to_ops`` (config
    ``slow_findings_to_ops``) also counts a slow or timing-out command as one."""
    return (not is_performance_finding(title, slow_to_ops)
            and bool(_OPERATIONAL_FAULT.search(title or "") or _BY_DESIGN_SLOW.search(title or "")
                     or (slow_to_ops and _SLOW_RESPONSE.search(title or ""))))


def escalation_is_operational(summary, log_slice, analysis, verdict, slow_to_ops=True):
    """True when the title, the first raw ERROR/CRITICAL log line, or (for
    health-check findings only) the analysis names an environment fault. The
    title alone misses most: its numbers are masked ("HTTP error #") and it is
    cut at 90 chars. Sentinel analysis is LLM prose that mentions timeouts
    loosely, so it is not used; health-check analysis is fixed text.
    A performance finding is operational only when its first ERROR line names
    a fault other than slowness (a refused credential, an unreachable host)."""
    first_error = next((ln for ln in (log_slice or "").splitlines()
                        if re.search(r"\b(?:ERROR|CRITICAL)\b", ln)), "")
    if is_performance_finding(summary, slow_to_ops):
        # Its log quotes the timeouts it measured; only another fault counts.
        return bool(_OPERATIONAL_FAULT.search(_SLOWNESS.sub("", first_error)))
    texts = [summary, first_error]
    if verdict == "health-check":
        texts.append(analysis)
    return any(is_operational_fault(t, slow_to_ops) for t in texts)


# Evidence of an LLM availability alert (outage, no provider, no model); it is stale once an endpoint is online.
_LLM_AVAILABILITY_RE = re.compile(
    r"LLM outage|No LLM providers configured", re.IGNORECASE)
# The fix engine's own refused-edit lines; only these make a ghost, not the rest of _SELF_SCAN_NOISE.
_REFUSED_EDIT_RE = re.compile(r"Skipping (?:malformed )?edit|search snippet not found")
_AB_CORE_MARK = "<!-- bf-module: ab-core -->"  # the module marker AB puts on issues about itself


def ghost_reason(body, any_llm_online):
    """Why an open log-detected issue is a ghost, or "" when it is not one.

    Two classes, both about AppBuilder itself: the evidence is the fix engine's own refusal
    of a bad model edit (it should never have been filed), or an LLM outage or no-provider alert whose
    outage is over because an endpoint is online now (`any_llm_online` is True, never None)."""
    body = body or ""
    if "**Automated Error Detection**" not in body:
        return ""  # only issues AB filed from its logs; a person's report is never a ghost
    if _AB_CORE_MARK not in body:
        return ""  # a ghost is about AppBuilder itself; other modules' issues are real
    # Judge only the quoted log evidence, never the surrounding text; a traceback is a real fault.
    m = re.search(r"### Log Evidence:\n```\n(.*?)\n```", body, re.DOTALL)
    evidence = m.group(1) if m else ""
    if not evidence or "Traceback" in evidence:
        return ""
    body = evidence
    if _REFUSED_EDIT_RE.search(body):
        return "the log line is AppBuilder's own fix-engine message (a refused model edit), not a defect"
    if any_llm_online is True and _LLM_AVAILABILITY_RE.search(body):
        return "the LLM outage this alert reported is over: an LLM endpoint is online now"
    return ""


_OPS_SECTION = "### Operational fault"  # in the body of every issue AB files as ops-alert
_OPS_MARK = "<!-- ab-ops-alert -->"  # added to the body when AB relabels an older issue


def _mark_ops_alert(issue):
    """Put an existing issue in the ops-alert lane: add the label, drop
    automated-fix so the fixer stops retrying it. Best effort."""
    try:
        names = [lbl.name for lbl in (issue.labels or [])]
        if OPS_ALERT_LABEL not in names:
            issue.add_to_labels(OPS_ALERT_LABEL)
        if "automated-fix" in names:
            issue.remove_from_labels("automated-fix")
        body = issue.body or ""
        if _OPS_HANDED_MARK in body:
            # AB moves it back to ops itself, so the earlier hand-off marker no longer shields it.
            # (_OPS_DISMISSED_MARK, a person's reopen, is kept.)
            issue.edit(body=body.replace(_OPS_HANDED_MARK, "").rstrip())
        elif _OPS_SECTION not in body and _OPS_MARK not in body:
            issue.edit(body=body + "\n\n" + _OPS_MARK)
    except Exception as e:  # noqa: BLE001 - labelling must not break filing
        logger.warning(f"Could not mark #{getattr(issue, 'number', '?')} {OPS_ALERT_LABEL}: {e}")




_NO_CHANGE_MARK = "<!-- ab-no-code-change -->"  # the coder found no code cause; reclassify_ops_alerts keeps it


def mark_no_code_change(issue):
    """Put an issue the coder judged to have no code cause in the ops lane. The ops-alert
    label alone decides the lane (the scanner skips any issue that carries it), so the
    result is True exactly when a reread shows both the marker and that label. There is no rollback:
    the other writes are idempotent and best effort. The body marker goes first (without
    it nothing else is written), so a
    repeat or the performance reclassification never sends the issue back to the fixer;
    dropping automated-fix goes last and only tidies the lane (a leftover one is harmless
    while ops-alert is on). A write that landed but raised is caught by rereading."""
    try:
        getattr(issue, "update", lambda: None)()  # the cached body may predate an operator's edit
    except Exception as e:  # noqa: BLE001 - never write a stale body over a newer one
        logger.warning(f"Could not refresh #{getattr(issue, 'number', '?')} before the handoff: {e}")
        return False
    body = issue.body or ""
    try:
        if _NO_CHANGE_MARK not in body:
            issue.edit(body=body + "\n" + _NO_CHANGE_MARK)
    except Exception as e:  # noqa: BLE001 - without the marker the lane is not protected: stop here
        logger.warning(f"Could not mark #{getattr(issue, 'number', '?')} no-code-change: {e}")
        return False
    try:
        if OPS_ALERT_LABEL not in [lbl.name for lbl in (issue.labels or [])]:
            repo = getattr(issue, "repository", None)
            if repo is not None:
                from github_ops import _ensure_label
                if not _ensure_label(repo, OPS_ALERT_LABEL):  # a repo that never had one
                    raise RuntimeError("the ops-alert label does not exist and could not be created")
            issue.add_to_labels(OPS_ALERT_LABEL)
    except Exception as e:  # noqa: BLE001 - the write may still have landed: reread below
        logger.warning(f"Could not hand #{getattr(issue, 'number', '?')} to ops: {e}")
    try:
        getattr(issue, "update", lambda: None)()
        names = [lbl.name for lbl in (issue.labels or [])]
    except Exception:  # noqa: BLE001 - cannot confirm the lane
        return False
    if OPS_ALERT_LABEL not in names or _NO_CHANGE_MARK not in (issue.body or ""):
        return False
    if "automated-fix" in names:
        try:
            issue.remove_from_labels("automated-fix")
        except Exception as e:  # noqa: BLE001 - harmless: the scanner skips ops-alert issues
            logger.warning(f"Could not drop automated-fix on #{getattr(issue, 'number', '?')}: {e}")
    return True


DISMISSED_LABEL = "ab-dismissed"


def dismiss_no_code_change(issue):
    """Close an issue the coder judged to have no code cause and label it ab-dismissed, so the
    same report coming in again is matched to it and suppressed (create_automated_issue) instead
    of being filed and attempted again. Best effort: the ops-alert handoff already keeps the
    fixer off it, so a failed write only leaves the issue open in that lane. The result is read
    back from GitHub, because an API error does not prove a write did not land."""
    num = getattr(issue, "number", "?")
    if getattr(issue, "state", "open") == "closed":
        return False  # a person closed it: that is their call, not a dismissal AB should label
    try:
        repo = getattr(issue, "repository", None)
        if repo is not None:
            from github_ops import _ensure_label
            _ensure_label(repo, DISMISSED_LABEL)
    except Exception as e:  # noqa: BLE001 - judged by the re-read below
        logger.warning(f"Could not ensure the {DISMISSED_LABEL} label for #{num}: {e}")
    def labelled():
        """Re-read the issue and say whether ab-dismissed is on it (an API error proves nothing)."""
        issue.update()
        return DISMISSED_LABEL in [lbl.name for lbl in (issue.labels or [])]

    done = False  # True: confirmed closed; False: not closed (no close was sent yet); None: close sent, state unread
    try:
        try:
            issue.add_to_labels(DISMISSED_LABEL)
        except Exception as e:  # noqa: BLE001 - the label may still have landed; the re-read decides
            logger.warning(f"Label write for #{num} reported an error: {e}")
        if not labelled():
            return False  # never close without the label: a closed, unlabelled issue is reopened by a repeat
        done = None
        try:
            if getattr(issue, "state", "open") != "closed":
                issue.edit(state="closed", state_reason="not_planned")
        except Exception as e:  # noqa: BLE001 - the re-read below decides
            logger.warning(f"Close write for #{num} reported an error: {e}")
        issue.update()
        done = issue.state == "closed"
    except Exception as e:  # noqa: BLE001 - the ops-alert lane still holds
        logger.warning(f"Could not confirm the dismissal of #{num}: {e}")
    if done is False:
        # Confirmed still open: take the label back so the label and state stay a consistent
        # pair. Retried once. An unreadable state keeps the label: the close may have landed,
        # and a closed, unlabelled issue would be reopened by a repeat.
        for _ in range(2):
            try:
                issue.remove_from_labels(DISMISSED_LABEL)
                break
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Could not undo the {DISMISSED_LABEL} label on #{num}: {e}")
    return done is True


_OPS_HANDED_MARK = "<!-- ab-ops-handed-off -->"  # AB moved it to the fixer; a later ops-alert label is a person's
_OPS_DISMISSED_MARK = "<!-- ab-ops-dismissed -->"  # AB closed this ops-alert once; a reopen keeps it open


def dismiss_ops_alert(issue):
    """Close an ops-alert issue AB filed (an environment fault, not a code bug) with the
    ab-dismissed label, so a repeat is matched to it and suppressed instead of refiling
    (config ``ops_alerts_auto_dismiss``). An ops-alert label a person added stays: only
    issues carrying AB's own ops marks are closed. True when it is closed."""
    try:
        issue.update()  # a failed refresh raises: never write a stale body over a person's edit
        body = issue.body or ""
        if OPS_ALERT_LABEL not in [lbl.name for lbl in (issue.labels or [])]:
            return False
        # Only AB's own ops section counts as provenance: the ops marks are also added to
        # a person's issue and to no-code-change handoffs, which stay open. A reopened
        # issue keeps _OPS_DISMISSED_MARK, so a person's reopen is not undone.
        # An issue still carrying ab-dismissed was dismissed before and reopened by a person
        # (older dismissals have no marker); leave it open.
        if DISMISSED_LABEL in [lbl.name for lbl in (issue.labels or [])]:
            return False
        if (_OPS_SECTION not in body or _OPS_DISMISSED_MARK in body or _OPS_HANDED_MARK in body
                or _NO_CHANGE_MARK in body):
            return False
        # Slow-response findings stay open: closing them with ab-dismissed would stop the
        # slow_findings_to_ops switch from moving them back to the fixer when it is turned off.
        # Slow-by-design pages are not environment faults either.
        if _SLOW_RESPONSE.search(issue.title or "") or _BY_DESIGN_SLOW.search(issue.title or ""):
            return False
        # Marker first: if it cannot be written nothing is closed, so a reopen is always protected.
        issue.edit(body=body + "\n\n" + _OPS_DISMISSED_MARK)
        if not dismiss_no_code_change(issue):
            # Take the marker back so the next scan retries, but only when a re-read confirms
            # the dismissal did not land. If it landed (closed or ab-dismissed) or cannot be
            # read, the marker stays: a person's later reopen must not be undone.
            try:
                issue.update()
                landed = (getattr(issue, "state", "open") == "closed"
                          or DISMISSED_LABEL in [lbl.name for lbl in (issue.labels or [])])
                if not landed:
                    issue.edit(body=body)
            except Exception:  # noqa: BLE001 - unreadable: keep the marker (fails safe)
                pass
            return False
        issue.create_comment(
            "🤖 **AppBuilder** closed this as an environment fault, not a code bug (a device, "
            "service or credential outside the code). A repeat of the same report is suppressed. "
            "Reopen it and remove the `ab-dismissed` label to have AppBuilder track it again.")
        return True
    except Exception as e:  # noqa: BLE001 - the ops-alert lane still holds
        logger.warning(f"Could not dismiss ops-alert #{getattr(issue, 'number', '?')}: {e}")
        return False


def _unmark_ops_alert(issue):
    """Send an issue back to the fixer: drop ops-alert, add automated-fix. An
    ops-alert label on an issue AB did not file that way is a person's call
    and stays. Best effort; True when the issue is in the fixer lane."""
    try:
        names = [lbl.name for lbl in (issue.labels or [])]
        body = issue.body or ""
        if _NO_CHANGE_MARK in body:
            return False  # the coder judged it has no code cause; a repeat does not change that
        if OPS_ALERT_LABEL in names and _OPS_SECTION not in body and _OPS_MARK not in body:
            return False
        if _OPS_HANDED_MARK not in body:
            # AB has handled this one: an ops-alert label added later is a person's, so the
            # auto-dismiss sweep must not close it (the section above would say otherwise).
            issue.edit(body=body + "\n\n" + _OPS_HANDED_MARK)
        if "automated-fix" not in names:
            issue.add_to_labels("automated-fix")
        if OPS_ALERT_LABEL in names:
            issue.remove_from_labels(OPS_ALERT_LABEL)
        return True
    except Exception as e:  # noqa: BLE001 - labelling must not break filing
        logger.warning(f"Could not move #{getattr(issue, 'number', '?')} to the fixer: {e}")
        return False


def reclassify_ops_alerts(repo_obj, slow_to_ops=True, dismiss_ops=False):
    """Move open ops-alert issues that are performance findings to the fixer.
    They were filed as ops-alert before performance findings went to the
    fixer, and some never recur. With ``dismiss_ops`` the ones that stay in
    ops-alert are closed (dismiss_ops_alert). Returns the moved issue numbers."""
    moved = []
    for issue in repo_obj.get_issues(labels=[OPS_ALERT_LABEL], state="open"):
        # Keep findings whose log names another fault (escalation_is_operational).
        movable = (is_performance_finding(issue.title, slow_to_ops)
                   and not escalation_is_operational(issue.title, issue.body, "", "", slow_to_ops))
        if movable:
            # A failed relabel leaves it for the next sweep; it is never dismissed instead.
            if _unmark_ops_alert(issue):
                moved.append(issue.number)
        elif dismiss_ops and OPS_ALERT_LABEL in [lbl.name for lbl in (issue.labels or [])]:
            dismiss_ops_alert(issue)
    if moved:
        logger.info(f"{repo_obj.full_name}: performance findings moved from {OPS_ALERT_LABEL} "
                    f"to the fixer: {moved}")
    # The other way: issues filed before these patterns existed sit in the fixer lane
    # for findings that are slow by design or a spoke that is offline.
    # Only AB's own log-detected issues: a person's issue stays in the fixer.
    for issue in repo_obj.get_issues(labels=["automated-fix", "log-detected"], state="open"):
        body = issue.body or ""
        # Also covers an issue the slow_findings_to_ops switch sent to the fixer: it stays there until it recurs.
        if _OPS_MARK in body or _OPS_SECTION in body or _NO_CHANGE_MARK in body:
            continue  # already moved once: a person who sent it back keeps it in the fixer
        if (_BY_DESIGN_SLOW.search(issue.title or "")
                or (slow_to_ops and _SLOW_RESPONSE.search(issue.title or ""))
                or re.search(r"\[spoke-alert\].* out of contact", issue.title or "")):
            _mark_ops_alert(issue)
    return moved


def recent_deploy_changes(repo_obj, config=None, now=None):
    """Post-deploy watch: commits that reached the deployed branch in the last
    ``post_deploy_window_h`` hours (default 6), newest first, as markdown lines.
    A new error right after a deploy most likely comes from one of these."""
    from datetime import timedelta, timezone
    cfg = config or {}
    hours = float(cfg.get("post_deploy_window_h", 6) or 0)
    if hours <= 0:
        return []
    branch = cfg.get("post_deploy_branch") or getattr(repo_obj, "default_branch", None) or "main"
    since = (now or datetime.now(timezone.utc)) - timedelta(hours=hours)
    lines = []
    try:
        for c in repo_obj.get_commits(sha=branch, since=since)[:15]:
            title = ((c.commit.message or "").splitlines() or [""])[0][:100]
            lines.append("- `%s` %s" % (c.sha[:8], title))
    except Exception as e:  # noqa: BLE001 - attribution is best effort
        logger.debug(f"recent_deploy_changes skipped for {getattr(repo_obj, 'full_name', '?')}: {e}")
    return lines


def file_escalated_issue(module, log_slice, analysis, verdict="escalate", config=None):
    """Tier-2 deep-triage entry point. The LM hub's per-module log sentinel flagged a
    real problem and shipped {module, offending log slice, its analysis} down to us.
    File a GitHub issue in the module's repo (deduped via create_automated_issue) so the
    normal RepoScan -> process_single_issue fix pipeline engages; AppBuilder's fix step can
    then pull ALL logs as needed. Returns (ok: bool, detail: str)."""
    # Load config and default the module to "hub".
    config = config or load_config()
    module = (module or "hub").strip()
    try:
        # Need a GitHub token.
        token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")
        if not token:
            return False, "no GITHUB_TOKEN configured"
        gh = Github(token)
        # Find the module's repo.
        monitored_repos = get_monitored_repos(config)
        repo_name = (MODULE_TYPE_REPO.get(module.lower())
                     or resolve_module_repo(module, monitored_repos, config))
        if not repo_name:
            return False, f"no repo maps to module {module!r} (add a module_repo_map entry)"
        # Title summary from the analysis. On by default: the analysis always
        # opens with boilerplate, and titling on it folded unrelated problems
        # into one issue (lm#1027, lm#1228). False restores the old title.
        first_line = next((ln.strip() for ln in (analysis or "").splitlines() if ln.strip()), "")
        if config.get("escalation_specific_titles", True):
            first_line = _escalation_summary_line(analysis)
            # Health-check titles are already fixed text; sentinel prose is not,
            # so title those on the stable log line instead (see _slice_signature).
            if not first_line.startswith("Health check:"):
                first_line = _slice_signature(log_slice) or first_line
        # Redact before cutting, so a cut UUID cannot escape the pattern.
        summary = " ".join(redact_identity(first_line).split())[:90] or f"{module} log problem"
        # Build the issue title and body.
        title = f"Hub log alert ({module}): {summary}"
        body = (
            f"**Escalated by the LM hub log sentinel** (verdict: `{verdict}`, module: `{module}`).\n\n"
            f"### Analysis\n{analysis or '(none)'}\n\n"
            f"### Offending log lines\n```\n{(log_slice or '')[:6000]}\n```\n"
        )
        slow_to_ops = bool((config or {}).get("slow_findings_to_ops", True))
        operational = escalation_is_operational(summary, log_slice, analysis, verdict, slow_to_ops)
        if operational:
            body += ("\n" + _OPS_SECTION + "\nThis looks like an environment problem (a device or "
                     "service not answering, a rejected credential, a certificate), not a code bug, "
                     f"so the code fixer skips it (`{OPS_ALERT_LABEL}` label). Repeats update one "
                     "recurrence comment. Remove the label to send it to the fixer.\n")
        # File it (or match an existing issue).
        repo_obj = gh.get_repo(repo_name)
        # Post-deploy watch: a fresh error right after a deploy points at what changed.
        recent = recent_deploy_changes(repo_obj, config)
        labels = None
        if recent:
            body += ("\n### Recent changes (possible cause)\nDeployed to `%s` in the last %sh; "
                     "start the trace here:\n%s\n" % (config.get("post_deploy_branch")
                                                        or getattr(repo_obj, "default_branch", "main"),
                                                        config.get("post_deploy_window_h", 6),
                                                        "\n".join(recent)))
            labels = ["automated-fix", "log-detected", "regression-suspect"]
        if operational:
            labels = [OPS_ALERT_LABEL, "log-detected"]
        error_data = {"module": module, "title": title, "body": body, "repo": repo_name}
        issue = create_automated_issue(gh, monitored_repos, repo_obj, error_data, labels=labels)
        if issue is None:
            return True, f"deduped/no-op in {repo_name}"
        # A match on an older issue keeps its old labels; move it to the right lane.
        if getattr(issue, "_bf_was_duplicate", False):
            if operational:
                _mark_ops_alert(issue)
            elif is_performance_finding(summary, slow_to_ops):
                _unmark_ops_alert(issue)
        if operational and config.get("ops_alerts_auto_dismiss", True):
            dismiss_ops_alert(issue)
        return True, f"{repo_name}#{getattr(issue, 'number', '?')}"
    # Any failure is reported back to the caller.
    except Exception as e:  # noqa: BLE001
        logger.error(f"file_escalated_issue failed for module={module!r}: {e}")
        return False, str(e)


def scan_hub_logs(gh_current, config):
    """Phase: Scan Hub for new errors and create GitHub issues."""
    # Mark the task as started.
    global state
    # With hub_gated_triage on (default), the LM hub sentinel owns hub-log analysis, so
    # this phase no longer SCANS hub logs for errors — it just syncs the local mirror
    # (fix context) + files File-a-Bug reports. Name the task honestly so it doesn't
    # read as a redundant "scan".
    _gated = config.get("hub_gated_triage", True)
    update_task_state(task_id="HubScan",
                      task_name="Syncing Hub Logs" if _gated else "Scanning Hub Logs",
                      action="start")
    logger.info("Syncing Hub logs (mirror + bug reports)…" if _gated else "Scanning Hub for new errors...")
    try:
        # One live pull per cycle: sync_hub_logs() GET_LOGS the Hub, persists
        # the logs to local per-module files (the local mirror every other
        # reader uses via get_hub_logs()), and returns the fresh list — or None
        # when the Hub is unreachable (preserving the suppression contract
        # below: do NOT file connectivity bugs while the Hub is down).
        hub_logs = sync_hub_logs()
        if hub_logs:
            # Heartbeat triage runs on the RAW hub_logs (before filter_error_logs
            # drops heartbeat lines): if an expected module's [heartbeat] line is
            # missing or stale, file/reopen an issue so a dead or hung module is
            # caught even when it is emitting no errors.
            #
            # GATED behind `heartbeat_triage_enabled` (default OFF) per the
            # "error log only" directive: heartbeat triage files issues with NO
            # error in the logs (pure heartbeat absence), which is not an
            # error-log trigger. Automatic issue filing should come only from
            # the LLM error-analysis path below. Opt-in via Settings so a dead
            # module still surfaces if an admin explicitly wants heartbeat triage.
            if config.get("heartbeat_triage_enabled"):
                try:
                    scan_heartbeats(gh_current, config, hub_logs)
                except Exception as hb_err:
                    logger.error(f"Heartbeat scan failed: {hb_err}")
            else:
                # Surface WHY no heartbeat issues are filed (disabled, not
                # suppressed by connectivity) so the Diagnostics UI is honest.
                _record_hb_suppression("heartbeat triage disabled (error-log-only mode)")
            # File-a-Bug triage: the WebUI footer button logs a short
            # [bug-report] marker line; scan_bugs filters the RAW hub_logs for
            # those markers (before filter_error_logs drops them), pulls the
            # full artifacts from the hub, files a clean-body GitHub issue, and
            # marks it filed so it isn't re-filed. The issue carries
            # 'automated-fix' so scan_repo_issues -> process_single_issue then
            # attempts a fix, pulling the same artifacts back as fix context.
            try:
                scan_bugs(gh_current, config, hub_logs)
            except Exception as bug_err:
                logger.error(f"Bug-report scan failed: {bug_err}")
            actionable_errors = []
            # Hub-gated triage (default ON): the LM hub's per-module log sentinel now
            # owns first-pass hub-log analysis and escalates real problems back to us
            # via file_escalated_issue. So AppBuilder no longer scrubs+LLM-analyzes hub
            # logs itself every cycle (the redundant "always processing logs" pass) —
            # it still syncs the mirror (fix context) and runs scan_bugs above. Skip the
            # scrub entirely when gated (no point). Set hub_gated_triage=false to restore
            # AppBuilder's standalone hub-log triage.
            if config.get("hub_gated_triage", True):
                logger.debug("Hub-log triage delegated to the LM hub sentinel "
                             "(hub_gated_triage on); AppBuilder only synced the mirror + bug reports.")
            else:
                # Scrub to error-relevant entries only before paying for an LLM call:
                # keeps the prompt small (avoids context-overflow 500s) and focuses the
                # model on actionable errors instead of INFO noise.
                error_logs = filter_error_logs(hub_logs)
                logger.info(
                    f"Hub logs scrubbed: {len(hub_logs)} entries -> {len(error_logs)} "
                    f"error-relevant entries for LLM analysis."
                )
                if not error_logs:
                    logger.info("No error-level Hub log entries this cycle. Skipping LLM analysis.")
                else:
                    actionable_errors = analyze_logs_for_errors(error_logs)
            # File an issue for each actionable error.
            monitored_repos = get_monitored_repos(config)
            for error in actionable_errors:
                # Defensive: ensure error is a dict (analyze_logs_for_errors already
                # guarantees this, but we double-check to be absolutely safe).
                if not isinstance(error, dict):
                    logger.warning(f"Skipping non-dict actionable error: {error!r}")
                    continue
                if not error.get('body') or not str(error.get('body')).strip():
                    logger.warning(f"Skipping actionable error with no body specified: {error.get('title')}")
                    continue

                # Route the issue to the module's own repo rather than relying on
                # the LLM's repo guess (which previously dumped everything into the
                # self-diagnosis repo). The module is authoritative.
                module = error.get('module')
                # Per-module log-filing knob (Settings → enabled_log_modules).
                # DEFAULT EMPTY = OFF for every module, so hub-log auto-filing files
                # nothing until the operator enables modules ONE AT A TIME — this is
                # the switch that kills the false-issue noise. Bug/feature reports
                # (scan_bugs) and heartbeat triage are separate paths, unaffected.
                _enabled_mods = config.get("enabled_log_modules", []) or []
                if str(module) not in _enabled_mods:
                    logger.debug(
                        f"Log auto-file skipped: module {module!r} not in "
                        f"enabled_log_modules {_enabled_mods!r}"
                    )
                    continue
                repo_name = resolve_module_repo(module, monitored_repos, config)
                if not repo_name:
                    # Fall back to the LLM's repo hint only if it is itself a
                    # monitored repo (so we never file into an arbitrary repo).
                    llm_repo = error.get('repo') or ''
                    if llm_repo and llm_repo in monitored_repos:
                        repo_name = llm_repo
                    else:
                        source_info = error.get('source_data', {})
                        host_info = source_info.get('host', 'unknown host') if isinstance(source_info, dict) else 'unknown source'
                        logger.warning(
                            f"Skipping actionable error for module={module!r} (source host: {host_info}): no monitored repo "
                            f"maps to this module (LLM repo hint={llm_repo!r}). Add a "
                            f"'module_repo_map' entry in Settings if this module should be tracked."
                        )
                        continue
                # Make the resolved repo authoritative for downstream code.
                error['repo'] = repo_name
                # Create (or reopen) the issue; log failures.
                try:
                    repo_obj = gh_current.get_repo(repo_name)
                    create_automated_issue(gh_current, monitored_repos, repo_obj, error)
                    logger.info(f"Handled automated issue for log error in {repo_name} (module={module})")
                except GithubException as ge:
                    if ge.status == 404:
                        logger.error(
                            f"Cannot create automated issue for '{repo_name}': repository not found (404). "
                            f"Verify that '{repo_name}' exists and the configured GITHUB_TOKEN has access. "
                            f"Skipping this error."
                        )
                    else:
                        logger.error(f"Failed to create auto-issue for {repo_name}: {ge}")
                except Exception as e:
                    logger.error(f"Failed to create auto-issue for {repo_name}: {e}")
        else:
            # Record why nothing was filed.
            # Hub unreachable: sync_hub_logs() returned None — AppBuilder cannot
            # read Hub logs this cycle (it did not pull, so the local mirror was
            # not refreshed either; scan does NOT fall back to stale local data,
            # which would risk re-filing already-handled errors). That IS "not connected to the Hub",
            # regardless of the last-known agent status. The WS layer
            # (hub_agent.py) only logs+reconnects on a dropped link without
            # flipping hub_agent_status, so that state can be stale ("approved")
            # while the connection is actually down — and filing a "Missing
            # heartbeat — hub" issue here every cycle produced a false flood of
            # connectivity bugs in GitHub. Per the standing directive: do NOT
            # generate connectivity/heartbeat errors while the Hub is
            # unreachable. Record the reason for the Diagnostics UI and skip;
            # a real outage surfaces there (hub status dot + suppression card),
            # not as a GitHub issue for the LLM to "fix".
            agent_status = state.get("hub_agent_status")
            _record_hb_suppression(
                f"cannot read hub logs (GET_LOGS returned no data; "
                f"agent status={agent_status}); connectivity triage suppressed")
            logger.info(f"Hub log scan skipped — cannot read hub logs this cycle "
                        f"(agent status={agent_status}); suppressing connectivity "
                        f"triage to avoid a false flood.")
    # Always mark the task as finished.
    except Exception as e:
        logger.error(f"Hub log scan failed: {e}")
    finally:
        update_task_state(task_id="HubScan", action="end")


# Public names of this module.
__all__ = [
    'get_hub_logs',
    'hub_log_line_count',
    'CHAT_HUB_LOG_LINES_PER_MODULE',
    'sync_hub_logs',
    'get_hub_state',
    'filter_error_logs',
    'analyze_logs_for_errors',
    'scan_hub_logs',
    'scan_heartbeats',
    'scan_bugs',
    'file_escalated_issue',
    'reclassify_ops_alerts',
    'ghost_reason',
    '_safe_json_field',
    '_bug_report_fix_context',
    '_module_log_fix_context',
    'verify_production_fixes',
    'MODULE_TYPE_REPO',
    'HEARTBEAT_STALE_S_DEFAULT',
]
