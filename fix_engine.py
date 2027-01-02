"""AI fix pipeline: issue analysis, sandboxed fix generation/application, verification, and per-issue orchestration (extracted from main.py)."""
# Standard library and third-party modules used across the pipeline (git = GitPython).
import base64, contextlib, dataclasses, git, json, os, posixpath, re, requests, shutil, tempfile, threading, time, traceback
from datetime import datetime, timedelta
# PyGithub client and its API error type.
from github import Github, GithubException

# Boundary rules, the LLM client, and branch-naming/push policy.
# (model_families is imported function-local inside _model_allowed so that
# matcher stays self-contained for the source-extraction test harnesses.)
import ai_spend
import feature_boundary
import fix_update_guard
import github_ops
import llm_client
from branch_policy import auto_branch_name, integration_branch, may_direct_push, may_force_push

# Shared helpers, config and state from main.
from main import (
    CHAT_CONFIG_DEFAULTS,
    _apply_closed_label,
    _bug_report_fix_context,
    _module_log_fix_context,
    _find_claude_cli_slot,
    _get_provider_config,
    _is_triage_only,
    _trigger_spoke_updates,
    _trunc,
    _wait_for_spokes_online,
    bump_repo_version,
    call_llm,
    find_existing_pull_request,
    is_llm_cooldown_error,
    is_llm_auth_error,
    load_config,
    load_processed,
    recompute_issue_counters,
    logger,
    resolve_self_diagnosis_repo,
    update_processed,
    ProcessedStoreError,
    state,
    update_task_state,
)


def _progress(task_id, step=None, **fields):
    """Report pipeline progress to the Working on now card (app_state.set_task_step)."""
    try:
        from app_state import set_task_step
        set_task_step(task_id, step, **fields)
    except Exception:  # noqa: BLE001 - progress lines are cosmetic
        pass


def _opened_at(issue):
    """The issue's creation time as a naive local ISO string, or None."""
    created = getattr(issue, "created_at", None)
    if not isinstance(created, datetime):
        return None
    if created.tzinfo:
        created = created.astimezone().replace(tzinfo=None)
    return created.isoformat()


class QueueLocalException(Exception):
    """Kept for backward compatibility with persisted 'awaiting_local' issue states."""
    pass


class FixCheckoutResetError(RuntimeError):
    """A failed reset prevents another attempt in the same checkout."""


# `.git` files whose presence makes `git reset`/`git clean` fail with "File
# exists" or a parse error. Each is written under a lock by the git process
# that owns it; one left behind by a killed process is stale forever.
_GIT_STALE_LOCK_FILES = (
    "index.lock",
    "HEAD.lock",
    "config.lock",
    "shallow.lock",
    "packed-refs.lock",
    "gc.lock",
)


def _discard_stale_checkout_state(repo_git, issue_id):
    """Remove stale `.git` locks and the index that block reset/clean (#1296).

    This clone was made for ONE issue inside a temporary directory, and no
    other git process runs against it while the fix loop resets it, so any
    lock present here came from a git process that died mid-write. Deleting
    the index is safe recovery, not data loss: `git reset --hard` rebuilds a
    missing index from HEAD. Returns the names removed (for the log line).
    """
    removed = []
    git_dir = getattr(repo_git, "git_dir", None)
    if not git_dir or not os.path.isdir(git_dir):
        return removed
    for name in _GIT_STALE_LOCK_FILES + ("index",):
        candidate = os.path.join(git_dir, name)
        try:
            if os.path.exists(candidate):
                os.remove(candidate)
                removed.append(name)
        except OSError as oe:  # noqa: PERF203 - best-effort cleanup per file
            logger.warning(f"Could not remove stale checkout state {candidate} "
                           f"for {issue_id}: {oe}")
    if removed:
        logger.info(f"Discarded stale checkout state for {issue_id}: {', '.join(removed)}")
    return removed


def _reset_failed_checkout(repo_git, issue_id, *, attempts=3, delay=1.0, sleep=time.sleep):
    """Reset the disposable fix checkout to HEAD, RECOVERING it if possible (#1296).

    A failed reset used to end the run (or be silently swallowed on the
    best-effort paths) with the next attempt sitting on a dirty tree and no
    diagnosis. Stages:

    1. `git reset --hard HEAD` + `git clean -fd`.
    2. On failure, discard stale `.git` locks and the index (see
       _discard_stale_checkout_state) and retry with bounded backoff — a
       killed git process or a corrupt index, the two persistent-failure
       causes seen in production, are repaired by exactly that.
    3. Still broken after `attempts` tries: raise FixCheckoutResetError so
       the caller stops the run instead of retrying against a corrupt
       checkout. The concrete exception type/message is logged each try so
       a transient lock and a permanently corrupt repo stay distinguishable.
    """
    last = None
    for attempt in range(1, attempts + 1):
        try:
            repo_git.git.reset("--hard", "HEAD")
            repo_git.git.clean("-fd")
            if attempt > 1:
                logger.info(f"Checkout for {issue_id} recovered on reset attempt {attempt}/{attempts}")
            return
        except Exception as e:  # noqa: BLE001 - any git failure lands here
            last = e
            logger.error(
                f"Checkout reset failed for {issue_id} "
                f"(attempt {attempt}/{attempts}) ({type(e).__name__}): {e}")
            if attempt == attempts:
                break
            _discard_stale_checkout_state(repo_git, issue_id)
            sleep(delay * (2 ** (attempt - 1)))
    raise FixCheckoutResetError(
        "Could not reset the failed fix checkout; no retry was run") from last


class CloneDiskSpaceError(RuntimeError):
    """The fix checkout cannot be cloned: the target filesystem is out of space.

    Raised by _clone_fix_repo when the temporary directory's filesystem has
    less free space than the _CLONE_MIN_FREE_MB floor, or when git itself
    reports ENOSPC. Distinguished from a transient clone failure so the caller
    can hold for a human/disk-reclaim instead of retrying against a full disk.
    """


# A clone of the integration branch lands in a fresh tempfile.TemporaryDirectory
# on the same filesystem as /tmp (a size-limited tmpfs on LM-AB). #1196 filled
# that tmpfs with a pip cache and killed whole fix chains with ENOSPC; the fix
# clone itself is the other large writer. A clone that cannot start because the
# disk is full must be told apart from a transient network/404 clone failure so
# the run can be held for a disk reclaim rather than retried into a full disk.
_CLONE_MIN_FREE_MB = 512
_CLONE_ATTEMPTS = 3


def _tmp_dir_free_mb(path):
    """Free megabytes on the filesystem holding `path`, or None if unknown."""
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return usage.free // (1024 * 1024)


def _clone_fix_repo(url, path, branch, issue_id, *, attempts=_CLONE_ATTEMPTS,
                   delay=1.0, sleep=time.sleep, min_free_mb=_CLONE_MIN_FREE_MB):
    """Clone the integration branch into `path`, recovering from ENOSPC and
    transient failures (#1196-class; the dominant fix-pipeline failure mode).

    Stages, mirroring _reset_failed_checkout's bounded-recovery contract:

    1. Disk-capacity guard: before cloning, check free space on the temporary
       directory's filesystem. Below `min_free_mb`, raise CloneDiskSpaceError
       immediately -- a clone started against a full tmpfs fails partway and
       leaves a partial checkout, which is worse than not starting.
    2. Clone with bounded retries and exponential backoff. A transient network
       or auth blip usually clears on the next try; a failed attempt's partial
       directory is removed first (git clone refuses a non-empty destination).
    3. If git itself reports ENOSPC ("No space left on device"), stop retrying
       and raise CloneDiskSpaceError -- the disk is full, another attempt just
       repeats the failure.

    Returns the cloned git.Repo. The caller strips the token from the remote
    URL right after (see the clone site in process_single_issue).
    """
    parent = os.path.dirname(path) or "."
    free_mb = _tmp_dir_free_mb(parent)
    if free_mb is not None and free_mb < min_free_mb:
        raise CloneDiskSpaceError(
            f"only {free_mb} MB free on the fix checkout filesystem "
            f"(need >= {min_free_mb} MB); refusing to clone into a full disk")
    last = None
    for attempt in range(1, attempts + 1):
        try:
            repo_git = git.Repo.clone_from(url, path, branch=branch)
            if attempt > 1:
                logger.info(f"Clone for {issue_id} recovered on attempt {attempt}/{attempts}")
            return repo_git
        except Exception as e:
            # Any clone failure lands here: a transient network/auth blip is
            # retried, ENOSPC is surfaced as CloneDiskSpaceError below.
            last = e
            message = str(e)
            if "No space left on device" in message or "errno 28" in message.lower():
                logger.error(
                    f"Clone for {issue_id} hit ENOSPC on attempt {attempt}/{attempts} "
                    f"({free_mb if free_mb is not None else '?'} MB free at start)")
                raise CloneDiskSpaceError(
                    f"git clone ran out of disk space for {issue_id}") from e
            # A partial clone is left behind on failure; git clone refuses a
            # non-empty destination, so clear it before the next attempt.
            try:
                if os.path.exists(path):
                    shutil.rmtree(path, ignore_errors=True)
            except OSError:
                # Best-effort cleanup: a leftover partial clone only means the
                # next attempt fails again and is surfaced, never a crash.
                pass
            logger.error(
                f"Clone failed for {issue_id} "
                f"(attempt {attempt}/{attempts}) ({type(e).__name__}): {message}")
            if attempt == attempts:
                break
            sleep(delay * (2 ** (attempt - 1)))
    raise RuntimeError(
        f"Could not clone the repository for {issue_id} after {attempts} "
        f"attempts; last error: {type(last).__name__}") from last


# Hidden bug-report id in an issue body, and the commit hash in a fix comment.
_BUG_REPORT_ID_RE = re.compile(r'<!--\s*bug-report-id:\s*([0-9a-fA-F]+)\s*-->')
_FIX_COMMIT_RE = re.compile(r'Commit:\s*`?([0-9a-f]{7,40})`?')

# A backslash that is NOT the start of a valid JSON escape (\" \\ \/ \b \f \n
# \r \t \uXXXX). Used by _robust_json_loads to repair the single most common
# way an LLM's otherwise-valid JSON response breaks.
_JSON_BAD_ESCAPE_RE = re.compile(r'\\(?!["\\/bfnrtu])')


def _fix_pr_body(issue, repo_git, base_branch, confidence):
    """Render a fix PR's body against the fleet template.

    This used to be one sentence -- "Automated fix for issue #123. Avg
    Confidence: 87.50%" -- which left the skeptical panel judging a whole diff
    against no statement of intent at all. It rejected on exactly that ground,
    over and over, with zero code findings. The issue itself is the
    authoritative statement of intent and was sitting right here unused.

    Best-effort: PR creation must never fail because a body could not be
    rendered, so every optional part is guarded and the one-line form remains
    the fallback.
    """
    # Shared PR body template.
    import pr_template

    # Intent section: quote the issue; fall back to a plain "Fixes #N".
    try:
        intent = pr_template.from_issue(
            getattr(issue, "number", None), getattr(issue, "title", "") or "",
            getattr(issue, "body", "") or "", getattr(issue, "html_url", None))
    except Exception:  # noqa: BLE001
        intent = "Fixes #%s." % getattr(issue, "number", "?")

    # List the changed files with added/removed line counts vs the base branch.
    changed = []
    try:
        diff = repo_git.git.diff("--numstat", "origin/%s...HEAD" % base_branch)
        for line in (diff or "").splitlines():
            cols = line.split("\t")
            if len(cols) == 3:
                changed.append("- `%s` (+%s/-%s)" % (cols[2], cols[0], cols[1]))
    except Exception:  # noqa: BLE001
        pass

    # Solution section: up to 40 changed files, then a count of the rest.
    if changed:
        shown = changed[:40]
        solution = "AppBuilder generated this fix. Files changed (%d):\n\n%s" % (
            len(changed), "\n".join(shown))
        if len(changed) > len(shown):
            solution += "\n- _...and %d more._" % (len(changed) - len(shown))
    else:
        solution = "AppBuilder generated this fix for the issue quoted above."

    # Guardrails and verification sections.
    guardrails = (
        "Generated by AppBuilder's fix engine and gated by its guardrail "
        "checks (boundary paths, secrets, force-push policy) before this PR "
        "was opened. Targets `%s`." % base_branch)
    verification = (
        "Reviewed by the cross-provider skeptical panel during generation; "
        "average confidence **%.2f%%**. Repository CI runs on this PR."
        % (float(confidence or 0.0) * 100.0))

    # Render the template; fall back to the old one-line body on error.
    try:
        return pr_template.render(intent=intent, solution=solution,
                                  guardrails=guardrails, verification=verification)
    except Exception:  # noqa: BLE001
        return "Automated fix for issue #%s. Avg Confidence: %.2f%%" % (
            getattr(issue, "number", "?"), float(confidence or 0.0) * 100.0)


def _robust_json_loads(text):
    """json.loads with one repair retry for a recurring, specific failure:
    a free-text field (a reviewer's critique, an error message) containing a
    raw backslash — a Windows path, a regex, LaTeX — that isn't a valid JSON
    escape. json.loads then raises "Invalid \\escape" immediately, discarding
    an otherwise well-formed object (observed repeatedly from claude_cli
    reviewer responses, e.g. 'Invalid \\escape: line 1 column 581').

    On that specific error, doubles every such stray backslash (a safe,
    non-lossy transform for text that was otherwise valid JSON) and retries
    once. Any other JSONDecodeError (missing comma, unmatched brace, ...)
    re-raises immediately — this is a targeted repair, not a generic
    'try harder' pass that could mask a genuinely malformed response."""
    # Plain parse first; only bad-escape errors are repaired.
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        if "escape" not in str(e).lower():
            raise
        # Double the stray backslashes and retry once; on failure raise the original error.
        try:
            return json.loads(_JSON_BAD_ESCAPE_RE.sub(r'\\\\', text))
        except json.JSONDecodeError:
            raise e


# A ```json ... ``` fenced block (the language tag is optional).
_JSON_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n?(.*?)\n?\s*```", re.DOTALL)


def _loads_llm_json_object(text):
    """_robust_json_loads for a single-object LLM answer that may arrive wrapped
    in a ```json fence or surrounded by prose. Some providers (e.g. Copilot-
    routed claude-haiku-4.5) fence their JSON even when a json_schema was
    requested, and a bare json.loads on that fails at char 0 ("Expecting
    value"). Tries the raw text, then the first fenced block, then the
    outermost {...} span; re-raises the ORIGINAL error if none parse, so
    genuinely malformed output still fails loudly."""
    # Try the raw text first.
    text = (text or "").strip()
    try:
        return _robust_json_loads(text)
    except json.JSONDecodeError as first_err:
        # Other candidates: the first fenced block, then the outermost {...} span.
        candidates = []
        m = _JSON_FENCE_RE.search(text)
        if m:
            candidates.append(m.group(1).strip())
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            candidates.append(text[start:end + 1])
        # Return the first candidate that parses.
        for cand in candidates:
            try:
                return _robust_json_loads(cand)
            except json.JSONDecodeError:
                continue
        # Nothing parsed: raise the original error.
        raise first_err


def _extract_raw(content):
    """Locate the raw JSON object span inside an LLM reply.

    Returns the outermost ``{...}`` block when the reply contains a closed
    object. A reply that stopped mid-object still has an opening brace, and
    the truncation repair (_close_truncated_json) exists specifically to
    rescue that case — requiring a closing '}' up front meant a genuinely
    truncated response never reached the repair and was misreported as "no
    JSON at all" — so the span then runs from the first '{' to the end of
    the reply. Returns None only when the reply holds no JSON object at all
    (prose, "None", a refusal)."""
    match = re.search(r'\{.*\}', content, re.DOTALL)
    if match:
        return match.group()
    brace = content.find('{')
    return None if brace == -1 else content[brace:]


def _sanitize_json_string_newlines(raw):
    """Escape raw control characters (newline/CR/tab) found INSIDE a JSON or
    Python-dict string literal — the other recurring, confirmed way an LLM's
    fix response breaks parsing: a multi-line code snippet dropped into a
    "search"/"replace" value with literal newlines instead of \\n, which
    trips json.loads ("Invalid control character") and, after the
    single-quote-dict fallback, ast.literal_eval ("unterminated string
    literal" / "invalid syntax" — a bare newline can't appear inside a
    non-triple-quoted Python string either).

    Walks the text tracking quote state (honoring backslash escapes) and
    rewrites control chars ONLY while inside an open string — structural
    whitespace between tokens is left untouched, so this is a no-op on
    already-valid input."""
    # Output characters and the quote-tracking state.
    out = []
    in_string = False
    quote_char = ''
    escape = False
    for ch in raw:
        # Inside a string: copy escapes as-is, close on the matching quote, escape control chars.
        if in_string:
            if escape:
                out.append(ch)
                escape = False
            elif ch == '\\':
                out.append(ch)
                escape = True
            elif ch == quote_char:
                in_string = False
                out.append(ch)
            elif ch == '\n':
                out.append('\\n')
            elif ch == '\r':
                out.append('\\r')
            elif ch == '\t':
                out.append('\\t')
            else:
                out.append(ch)
        else:
            # Outside a string: a quote opens one.
            if ch in ('"', "'"):
                in_string = True
                quote_char = ch
            out.append(ch)
    return ''.join(out)


# Keys that legitimately appear in a fix-response object. Used by the lenient
# repair below to recognise the ONE token that must follow a real closing quote
# (a comma before the next member) and tell it apart from a quote that merely
# lives inside a code snippet.
_FIX_JSON_KEYS = (
    "file", "search", "replace", "code", "reason", "confidence",
    "edits", "fixes", "path", "content", "description", "title",
)
# A comma followed by the next object member: `, "anykey":`. This — not a bare
# comma — is what reliably marks the end of a code value, because inner code like
# print("a", x) or split(",") has a comma but never `, "…":` after the quote.
# Any quoted key is accepted (not just the known set) so an unfamiliar field
# can't strand the scanner mid-value; a wrong guess still can't corrupt anything
# because the whole repair is only accepted if json.loads then succeeds, and a
# mis-split value simply fails the downstream edit-anchor match.
_JSON_NEXT_MEMBER_RE = re.compile(r'\s*,\s*"[^"\\]{0,80}"\s*:')
# The keys whose VALUES hold real code (and thus unescaped quotes / newlines).
# Only these values are repaired leniently; every other byte of the response is
# copied verbatim, so already-valid JSON is passed through untouched.
_FIX_CODE_KEY_RE = re.compile(r'"(?:search|replace|code)"\s*:\s*"')
# The reviewer schema's one free-text value. A critique quotes the code it is
# reviewing (settings["KEY"], logger.error("…")), so it breaks in exactly the
# same way a fix's code value does — see _review_one's use below.
_REVIEW_TEXT_KEY_RE = re.compile(r'"critique"\s*:\s*"')
# Reviewer objects only ever have these three members, so the "next member"
# anchor can be exact rather than the fix path's generic <=80-char key match.
_REVIEW_NEXT_MEMBER_RE = re.compile(r'\s*,\s*"(?:confidence|verdict|critique)"\s*:')


def _relax_json_fix_strings(raw, key_re=None, next_member_re=None,
                            bracket_closes=True):
    """Repair the single most destructive way an LLM's fix JSON breaks: a
    "search"/"replace"/"code" value holds a real code snippet whose OWN string
    literals contain unescaped double-quotes (e.g. logger.error("…")) — and
    often literal newlines too. json.loads sees the first inner `"` as the end
    of the value, so everything after it (an em-dash, a colon, a paren) is read
    as broken structure and BOTH the newline-repair and the ast.literal_eval
    fallbacks choke ("invalid character '—'", "Expecting ',' delimiter").

    We know the schema, so ONLY the code-bearing values are re-scanned: a value's
    true closing quote is the one immediately followed by structural JSON — `}` /
    `]` / end, or a comma before the next member (`, "replace":`). Any other `"`
    inside the value is an inner code quote and is escaped in place; literal
    control characters are escaped too. Everything outside those values is copied
    byte-for-byte, so this is a no-op on already-valid input and never corrupts
    unrelated fields (other keys, arrays of short strings, etc.). The result is
    only ever used if json.loads accepts it, so a mis-guessed boundary degrades
    to the existing fallbacks rather than to a bad parse.

    key_re/next_member_re/bracket_closes parameterise the schema so the SAME
    repair serves the reviewer's "critique" value (see _review_one), which
    breaks identically because a critique quotes the code it reviews. Defaults
    reproduce the fix-path behaviour exactly. bracket_closes=False is required
    for prose values: a critique legitimately contains `settings["KEY"]`, and
    the `"` before `]` there is an INNER quote, not a structural close — the
    fix path's `]` anchor would mis-cut the value mid-sentence."""
    # Use the fix-schema defaults unless overridden; pick which characters may close a value.
    key_re = key_re or _FIX_CODE_KEY_RE
    next_member_re = next_member_re or _JSON_NEXT_MEMBER_RE
    closers = ('}', ']', '') if bracket_closes else ('}', '')
    # Output pieces, scan position, and input length.
    out = []
    pos = 0
    n = len(raw)
    # Repeat for each code-bearing value in the text.
    while True:
        # No more matching keys: copy the rest and stop.
        m = key_re.search(raw, pos)
        if not m:
            out.append(raw[pos:])
            break
        out.append(raw[pos:m.end()])   # verbatim up to and incl. the opening quote
        j = m.end()
        # Walk the value one character at a time.
        escape = False
        while j < n:
            ch = raw[j]
            # Keep existing escapes as they are.
            if escape:
                out.append(ch); escape = False; j += 1; continue
            if ch == '\\':
                out.append(ch); escape = True; j += 1; continue
            # Escape literal newline, carriage return and tab.
            if ch == '\n':
                out.append('\\n'); j += 1; continue
            if ch == '\r':
                out.append('\\r'); j += 1; continue
            if ch == '\t':
                out.append('\\t'); j += 1; continue
            # A quote followed by structure ends the value; any other quote is escaped.
            if ch == '"':
                rest = raw[j + 1:]
                nxt = rest.lstrip()[:1]
                if nxt in closers or next_member_re.match(rest):
                    break                      # structural close of the value
                out.append('\\"'); j += 1; continue   # inner code quote
            # Ordinary character: copy it.
            out.append(ch); j += 1
        out.append('"')                        # emit the closing quote
        # Continue after the value's closing quote.
        pos = j + 1
    return ''.join(out)


# The members of a single edit object. Used by the omitted-key repair below to
# work out WHICH key a stray bare string was supposed to be labelled with.
_EDIT_OBJECT_KEYS = ("file", "search", "replace")


def _json_string_spans(text):
    """(start, end) index of every JSON string literal in *text*, where `end`
    is the index of the closing quote. Backslash escapes are honoured, so a
    `\\"` inside a value does not terminate the span.

    If the text ends INSIDE a string (a truncated response), the final span's
    `end` is len(text) — i.e. past the last valid index. `_looks_truncated_json`
    keys off exactly that, so don't ""tidy"" it to len(text) - 1."""
    # Collected spans, and the scan position over the text.
    spans = []
    i, n = 0, len(text)
    while i < n:
        # An opening quote: scan to its closing quote, skipping escaped characters.
        if text[i] == '"':
            start = i
            i += 1
            while i < n:
                if text[i] == '\\':
                    i += 2
                    continue
                if text[i] == '"':
                    break
                i += 1
            spans.append((start, i))
            i += 1
        else:
            i += 1
    return spans


def _looks_truncated_json(text):
    """True when *text* was cut off mid-object rather than being malformed.

    Two signatures, both meaning "the model stopped early", neither meaning
    "the model wrote bad JSON": the text ends inside an unterminated string, or
    it ends with containers still open. Telling these apart matters because the
    retry feedback is completely different — a truncated response needs FEWER
    and SMALLER edits, whereas "your JSON was invalid" tells the model to
    re-check syntax that was actually fine as far as it got, which is what made
    lm#452 burn an attempt re-emitting the same oversized edit."""
    # Empty text is not truncated.
    if not text:
        return False
    # Ending inside an unterminated string means truncated.
    spans = _json_string_spans(text)
    if spans and spans[-1][1] >= len(text):
        return True
    # Count bracket depth, skipping over string literals.
    ends = {s: e for s, e in spans}
    depth = 0
    i, n = 0, len(text)
    while i < n:
        if i in ends:
            i = ends[i] + 1
            continue
        if text[i] in '{[':
            depth += 1
        elif text[i] in '}]':
            depth -= 1
        i += 1
    # Brackets still open means truncated.
    return depth > 0


def _close_truncated_json(text):
    """Complete a response that was cut off mid-object so the COMPLETE edits it
    already contains can still be applied.

    A response that simply stopped early is not malformed -- everything before
    the cut is valid JSON. Discarding it threw away fully-formed edits and then
    told the model to "return FEWER and SMALLER edits", which for a response
    that was only ever one closing brace short is advice it cannot act on: the
    retry re-emitted a similar payload and burned all three attempts (lm#440,
    #453, #486 and #487 all died this way -- one of them 659 chars into an
    8192-token budget, so this is NOT the output cap, it is the model simply
    stopping).

    Two passes, cheapest first:

    1. Close whatever is still open (an unterminated string, then every open
       container, innermost first). Rescues the common "missing the final }".
    2. If that will not parse, the tail is a half-written element: rewind to the
       end of the last COMPLETE element of the edits array and close there.

    Either way the salvaged edits are then VALIDATED -- pass 1 happily closes a
    trailing ``{"file": .., "search": ..`` into a well-formed object that is
    missing its ``replace``, which would apply as a deletion. Any edit lacking
    file/search/replace is dropped, and the result is rejected outright if
    nothing complete survives.

    Returns repaired JSON text, or None when nothing is salvageable. Never
    raises -- a repair failure must degrade to the existing error path."""
    # Nothing to repair.
    if not text:
        return None

    def _scan(body):
        """(ends_by_start, open_container_stack, ends_inside_string)."""
        # Map each string's start to its end so strings are skipped.
        spans = _json_string_spans(body)
        ends = {s: e for s, e in spans}
        # Stack of currently open brackets.
        stack = []
        i, n = 0, len(body)
        while i < n:
            if i in ends:
                i = ends[i] + 1
                continue
            ch = body[i]
            if ch in '{[':
                stack.append(ch)
            elif ch in '}]':
                if stack:
                    stack.pop()
            i += 1
        # Also report whether the text ends inside a string.
        return ends, stack, bool(spans) and spans[-1][1] >= len(body)

    def _closed(body, stack, close_string):
        """Return body with any open string closed, then every open bracket closed, innermost first."""
        # Close the string first, then the brackets in reverse order.
        out = body + ('"' if close_string else '')
        for ch in reversed(stack):
            out += '}' if ch == '{' else ']'
        return out

    def _validated(candidate):
        """Parsed + pruned candidate as JSON text, or None if nothing usable.

        An edit is only usable with all three of file/search/replace present --
        a truncated one closed into shape would otherwise replace its search
        anchor with nothing."""
        # Must parse into a JSON object.
        try:
            parsed = _robust_json_loads(candidate)
        except (json.JSONDecodeError, ValueError):
            return None
        if not isinstance(parsed, dict):
            return None
        # Keep only edits that have file, search and replace.
        kept = [e for e in (parsed.get("edits") or [])
                if isinstance(e, dict)
                and e.get("file") and e.get("search") is not None
                and e.get("replace") is not None]
        # Nothing usable at all: give up.
        if not kept and not (parsed.get("fixes") or {}):
            return None
        # Return the pruned object as JSON text.
        parsed["edits"] = kept
        return json.dumps(parsed)

    # Any unexpected error returns None (see the except below).
    try:
        _ends, stack, in_string = _scan(text)
        if not in_string and not stack:
            return None          # not truncated -- a different repair applies

        # Pass 1 -- close what is open.
        out = _validated(_closed(text, stack, in_string))
        if out is not None:
            return out

        # Pass 2 -- rewind to the end of the last COMPLETE element. Track depth
        # so a nested "}" inside an edit's own text is not mistaken for the end
        # of the edit object (depth 2 == an element of the root's edits array).
        ends, _stack, _ins = _scan(text)
        # Find the position just after the last complete element at depth 2, skipping strings.
        depth, cut, i, n = 0, None, 0, len(text)
        while i < n:
            if i in ends:
                i = ends[i] + 1
                continue
            ch = text[i]
            if ch in '{[':
                depth += 1
            elif ch in '}]':
                depth -= 1
                if depth == 2:
                    cut = i + 1
            i += 1
        # No complete element: nothing to salvage.
        if cut is None:
            return None
        # Cut there, close the remaining brackets, and validate.
        head = text[:cut]
        _e2, stack2, _i2 = _scan(head)
        return _validated(_closed(head, stack2, False))
    except Exception:            # noqa: BLE001 -- repair must never raise
        return None


def _enclosing_flat_object(text, spans, idx):
    """(open, close) of the innermost {...} containing *idx*, but ONLY if that
    object is flat — no nested object/array among its members. Returns None
    otherwise. Flatness is required because the omitted-key repair reasons about
    "which of file/search/replace is absent", which is only meaningful for a
    single edit object, never for the envelope that holds the edits array."""
    # Map string starts to ends so strings are skipped.
    ends = {s: e for s, e in spans}
    # Track open braces; best is the innermost object that contains idx.
    stack, best = [], None
    i, n = 0, len(text)
    while i < n:
        if i in ends:
            i = ends[i] + 1
            continue
        if text[i] == '{':
            stack.append(i)
        elif text[i] == '}':
            if stack:
                start = stack.pop()
                if start < idx <= i and (best is None or start > best[0]):
                    best = (start, i)
        i += 1
    # No enclosing object.
    if best is None:
        return None
    # Reject the object if it contains any nested object or array.
    inner = best[0] + 1
    while inner < best[1]:
        if inner in ends:
            inner = ends[inner] + 1
            continue
        if text[inner] in '{[':
            return None
        inner += 1
    return best


def _flat_object_keys(text, spans, open_idx, close_idx):
    """The key names of a flat object — every string inside it that is followed
    by a `:`."""
    # Collect strings inside the object that are followed (after whitespace) by a colon.
    keys = set()
    for start, end in spans:
        if not (open_idx < start and end < close_idx):
            continue
        j = end + 1
        while j < close_idx and text[j] in ' \t\r\n':
            j += 1
        if j < close_idx and text[j] == ':':
            keys.add(text[start + 1:end])
    return keys


def _repair_missing_object_keys(raw, schema_keys=_EDIT_OBJECT_KEYS, max_repairs=8):
    """Re-attach a schema key the model forgot to emit.

    Confirmed live on lm#487, where an otherwise perfect response omitted the
    `"search"` LABEL while still emitting its value:

        {"file": "WebUI/index.html", "class=\\"relative z-[60] …\\">", "replace": …}

    json.loads reports `Expecting ':' delimiter` because it read that bare
    string as a key; the whole (correct) fix was then thrown away. Nothing else
    in the ladder helps — the quotes are already escaped properly and the
    newlines are fine, so this is a purely STRUCTURAL omission.

    The repair is driven by json's own error position and refuses to guess:

      * only on `Expecting ':'`, and only when the char json tripped on is a
        `,` or `}` — proving the string was a VALUE, not a key that merely lost
        its colon;
      * only inside a flat object (a single edit), never the envelope;
      * only when EXACTLY ONE schema key is absent, so the label to insert is
        unambiguous. Two missing keys could be inserted in either order, so we
        decline rather than risk swapping a search with a replace — which would
        silently apply the fix BACKWARDS.

    Bounded to *max_repairs* insertions so a pathological payload can't spin.
    Returns *raw* unchanged whenever it doesn't apply; the caller only uses the
    result if json.loads then succeeds."""
    # Repeat the repair up to max_repairs times.
    text = raw
    for _ in range(max_repairs):
        # Already valid: done.
        try:
            json.loads(text)
            return text
        except json.JSONDecodeError as e:
            # Only "Expecting ':'" errors at a comma or closing brace are repairable.
            if "':'" not in str(e):
                return text
            pos = e.pos
            if pos >= len(text) or text[pos] not in (',', '}'):
                return text
            # Find the last string that ends before the error position (the unlabelled value).
            spans = _json_string_spans(text)
            stray = None
            for start, end in spans:
                if end < pos:
                    stray = (start, end)
                else:
                    break
            # It must sit directly before the error position.
            if stray is None or text[stray[1] + 1:pos].strip():
                return text
            # It must be inside a flat (single edit) object.
            obj = _enclosing_flat_object(text, spans, stray[0])
            if obj is None:
                return text
            # Exactly one schema key must be missing so the label is unambiguous.
            present = _flat_object_keys(text, spans, obj[0], obj[1])
            missing = [k for k in schema_keys if k not in present]
            if len(missing) != 1:
                return text
            # Insert the missing key label in front of the stray value and try again.
            text = text[:stray[0]] + '"' + missing[0] + '": ' + text[stray[0]:]
    # Gave up after max_repairs attempts.
    return text


def _first_json_array_of_strings(text):
    """The first balanced `[...]` in *text* that parses AND is a list of
    strings, or None.

    Replaces a greedy `\\[.*\\]` DOTALL match, which spanned from the first `[`
    anywhere in the response to the LAST `]` anywhere in it — so one mention of
    a Tailwind class like `z-[60]` in the model's preamble swallowed the entire
    reply and produced `Expecting value: line 1 column 2`. Requiring the
    elements to be strings is what stops `z-[60]` itself from being accepted as
    the answer (`[60]` is perfectly valid JSON, just not a file list)."""
    # Map string starts to ends so brackets inside strings are ignored.
    spans = _json_string_spans(text)
    ends = {s: e for s, e in spans}
    # Scan for each opening bracket.
    i, n = 0, len(text)
    while i < n:
        if i in ends:
            i = ends[i] + 1
            continue
        if text[i] == '[':
            # Find its matching closing bracket by tracking depth.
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
                        # Return it if it parses as a non-empty list of strings; otherwise try the
                        # next one.
                        try:
                            val = json.loads(text[i:j + 1])
                        except Exception:  # noqa: BLE001
                            val = None
                        if isinstance(val, list) and val and all(isinstance(x, str) for x in val):
                            return val
                        break
                j += 1
        i += 1
    # No suitable array found.
    return None


def _parse_reviewer_json(raw):
    """Parse a reviewer's {confidence, verdict, critique} object, applying the
    same escalating repairs parse_and_apply already uses for fix JSON.

    A reviewer's critique quotes the code under review, so it hits the exact
    same failure the fix path was hardened against years ago — but the reviewer
    path only ever called _robust_json_loads, so a single unescaped quote threw
    the WHOLE review away (the reviewer was counted as failed, burning a panel
    slot). Confirmed in production: a copilot review of settings["GITHUB_TOKEN_
    configured"] died with "Expecting ',' delimiter: line 1 column 248" despite
    a complete, well-formed answer (confidence 0.93, verdict Approve).

    Raises the ORIGINAL JSONDecodeError if every repair fails, so the caller's
    existing diagnostic logging is unchanged."""
    # Plain parse first.
    try:
        return _robust_json_loads(raw)
    except json.JSONDecodeError as first:
        # Then try the newline repair and the critique-quote repair, in that order.
        for candidate in (
            _sanitize_json_string_newlines(raw),
            _relax_json_fix_strings(raw, key_re=_REVIEW_TEXT_KEY_RE,
                                    next_member_re=_REVIEW_NEXT_MEMBER_RE,
                                    bracket_closes=False),
        ):
            try:
                return _robust_json_loads(candidate)
            except json.JSONDecodeError:
                continue
        # Every repair failed: raise the original error.
        raise first


def _has_verdict_key(obj):
    """True if obj is a dict with a "verdict" key (any letter case)."""
    # Compare key names case-insensitively.
    return isinstance(obj, dict) and any(str(k).lower() == "verdict" for k in obj)


def _canon_verdict_keys(obj):
    """Return a copy of obj with the verdict/confidence/critique keys lower-cased."""
    # Downstream reads .get("verdict") / .get("confidence") / .get("critique").
    return {(k.lower() if str(k).lower() in ("verdict", "confidence", "critique") else k): v
            for k, v in obj.items()}


def _balanced_brace_span(text, start):
    """The `{...}` substring starting at text[start], ending at its matching `}`
    (quoted strings and backslash escapes respected), or None if unbalanced."""
    # Brace depth, whether inside a string, and whether the previous char was a backslash.
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        # Inside a string: skip escapes and watch for the closing quote.
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        # Outside a string: track quotes and brace depth; depth 0 ends the object.
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    # Ran out of text before the braces balanced.
    return None


def _extract_reviewer_verdict(text):
    """Find the reviewer's verdict object anywhere in a reply, or None.

    A greedy `\\{.*\\}` spans the FIRST `{` to the LAST `}`, so a prose reply
    that mentions a `{...}` (or wraps the JSON in commentary) produced garbage
    and discarded a correct verdict. Instead try a strict decode at every `{`
    and take the first object carrying a "verdict" key; only if none decodes,
    fall back to _parse_reviewer_json's repairs on each balanced-brace span.
    Never raises."""
    # No braces means no JSON object.
    if not isinstance(text, str) or "{" not in text:
        return None
    # Remove code-fence markers and note every opening brace position.
    text = re.sub(r"```(?:json)?", "", text)
    starts = [m.start() for m in re.finditer(r"\{", text)]
    # First pass: strict decode at each brace; return the first object with a verdict.
    decoder = json.JSONDecoder()
    for i in starts:
        try:
            obj, _ = decoder.raw_decode(text[i:])
        except ValueError:
            continue
        if _has_verdict_key(obj):
            return _canon_verdict_keys(obj)
    # Second pass: apply the repairs to each balanced brace span.
    for i in starts:
        span = _balanced_brace_span(text, i)
        if span is None:
            continue
        try:
            obj = _parse_reviewer_json(span)
        except Exception:  # noqa: BLE001 — JSONDecodeError or a repair-helper edge case; try the next span
            continue
        if _has_verdict_key(obj):
            return _canon_verdict_keys(obj)
    # No verdict found.
    return None


def _regression_triage_context(repo_git, issue, prior_commit=None, prior_files=None):
    """For a REOPENED, previously-fixed issue: figure out what changed the fix's
    files SINCE our fix landed, so the builder triages from the regression cause
    instead of re-analysing the whole error from scratch.

    Resolves the prior fix sha from the processed record or, failing that, AppBuilder's
    "Commit: `<sha>`" resolved comment on the issue. Then, in the fresh clone, runs
    `git log <sha>..HEAD` and `git diff <sha>..HEAD` scoped to the fix's files.
    Returns a context block to append to fix_body (or "" if there's nothing useful —
    no known fix sha, sha not in history, or the files were untouched since)."""
    # Prior fix commit from the record, else the latest one cited in the issue's comments.
    sha = (prior_commit or "").strip()
    if not sha:
        try:
            # Only AB's (or a maintainer's) comments: anyone can comment on a
            # public repo's issue and name an unrelated commit.
            from pr_review_score import is_trusted_comment
            for c in issue.get_comments():
                m = is_trusted_comment(c) and _FIX_COMMIT_RE.search(c.body or "")
                if m:
                    sha = m.group(1)  # keep the LAST (most recent) fix commit cited
        except Exception:  # noqa: BLE001
            pass
    # No known fix commit.
    if not sha:
        return ""
    # The commit must exist in this clone.
    try:
        repo_git.git.cat_file("-e", f"{sha}^{{commit}}")  # sha present in this clone?
    except Exception:  # noqa: BLE001
        return ""
    # Files the fix touched (from the record, else from the commit), ignoring VERSION.
    files = [f for f in (prior_files or []) if f and "VERSION" not in f]
    if not files:
        try:
            files = [ln.strip() for ln in repo_git.git.show(
                sha, "--name-only", "--pretty=format:").splitlines()
                if ln.strip() and "VERSION" not in ln]
        except Exception:  # noqa: BLE001
            files = []
    # Commits and diff to those files since the fix.
    try:
        rng = f"{sha}..HEAD"
        log = repo_git.git.log(rng, "--oneline", "--", *files) if files else repo_git.git.log(rng, "--oneline")
        diff = repo_git.git.diff(rng, "--", *files) if files else ""
    except Exception:  # noqa: BLE001
        return ""
    # Files untouched since the fix: nothing to report.
    if not log.strip():
        return ""  # our fix's files are untouched since — nothing to trace back to
    # Cap the diff size for the prompt.
    if len(diff) > 8000:
        diff = diff[:8000] + "\n… [diff truncated] …"
    logger.info(f"Regression triage: fix {sha[:10]}, {len(files)} file(s), {len(log.splitlines())} commit(s) since.")
    # Context block telling the builder to trace the regression from these changes.
    return (
        "\n\n--- REGRESSION CONTEXT (issue was previously fixed, then reopened) ---\n"
        f"AppBuilder previously fixed this as commit {sha[:10]}. Since then the file(s) it "
        "touched were changed again — that most likely REINTRODUCED the bug.\n"
        f"Commits to those files since the fix:\n{log}\n\n"
        f"Diff of those files since the fix:\n{diff or '(no line changes captured)'}\n"
        "Trace the regression to the change above and fix from there — do not re-solve "
        "the original error from scratch."
    )


# Terminal failure kinds worth replaying to the builder. "review_rejected" and
# "no_edits" both mean the previous RUN produced something concrete that was
# judged wrong — that judgement is the single most useful input a retry can have.
_REPLAYABLE_FAILURE_KINDS = ("review_rejected", "no_edits", "qa_failed", "error")


def _prior_failure_context(issue_info):
    """For an issue being re-run after a terminal failure: tell the builder WHY
    the last run failed, so a retry does not repeat it.

    error_context (the attempt-to-attempt feedback loop) is reset to None at the
    start of every run, and the stored failure_detail was written to the record
    for the UI but never read back. So a retry began completely blind: the model
    re-derived the same wrong fix and the reviewers re-rejected it for the same
    reason, burning all attempts again.

    Observed on lbockenstedt/lm#452 and #487 — both rejected 3/3 because the fix
    edited the wrong file/function, with the reviewer stating exactly where the
    bug actually lived. That critique is sitting in the record; this feeds it
    back.

    Returns "" for anything not worth replaying (no prior failure, no detail, or
    a failure kind that says nothing about the code), so the prompt is unchanged
    on a first run."""
    # Only failed records with a replayable failure kind and some detail are used.
    if not isinstance(issue_info, dict):
        return ""
    if (issue_info.get("status") or "") != "failed":
        return ""
    detail = str(issue_info.get("failure_detail") or "").strip()
    kind = str(issue_info.get("failure_kind") or "").strip()
    if not detail or kind not in _REPLAYABLE_FAILURE_KINDS:
        return ""
    # Number of attempts used, or 0 if unknown.
    attempts = issue_info.get("attempts")
    try:
        attempts = int(attempts)
    except (TypeError, ValueError):
        attempts = 0
    # Optional reviewer confidence as a percentage.
    conf = issue_info.get("failure_confidence")
    try:
        conf_txt = " (reviewer confidence %.0f%%)" % (float(conf) * 100)
    except (TypeError, ValueError):
        conf_txt = ""
    # Plain-English description of how the run failed.
    lead = {
        "review_rejected": "the skeptical reviewer panel REJECTED the fix",
        "no_edits": "the builder returned JSON containing no applicable edits",
        "qa_failed": "the fix failed QA verification",
        "error": "the run errored out",
    }.get(kind, "the run failed")
    # Context block telling the builder why the last run failed.
    return (
        "\n\n--- WHY THE PREVIOUS RUN FAILED (read this before proposing a fix) ---\n"
        f"A previous AppBuilder run on this issue used {attempts or 'several'} attempt(s) "
        f"and ended because {lead}{conf_txt}:\n"
        f"{detail[:1000]}\n\n"
        "Treat the above as a verified finding about the CODE, not as style feedback. "
        "If it says the wrong file or function was changed, locate the one it names "
        "before editing anything. Do not re-propose the same change."
    )


def _notify_bug_fixed(issue):
    """If a GitHub issue came from an LM 'File a Bug' report (hidden bug-report-id
    marker in the body), tell the hub the issue is fixed so the LM bug-reports UI
    shows 'Fixed' + the issue link. Best-effort + non-fatal."""
    # Best-effort; any error is only logged at debug level.
    try:
        # Only issues with a hidden bug-report id are reported.
        m = _BUG_REPORT_ID_RE.search(getattr(issue, "body", "") or "")
        if not m:
            return
        # Need a connected hub client.
        from hub_agent import hub_agent_client
        if not hub_agent_client:
            return
        # Tell the hub the bug is fixed, with the issue link.
        hub_agent_client.request_sync(
            "MARK_BUG_FIXED",
            {"id": m.group(1), "issue_url": getattr(issue, "html_url", "") or ""},
            timeout=10)
        logger.info(f"MARK_BUG_FIXED sent for bug-report {m.group(1)} "
                    f"({getattr(issue, 'html_url', '')})")
    except Exception as e:  # noqa: BLE001
        logger.debug(f"_notify_bug_fixed skipped: {e}")


def _notify_bug_in_progress(issue):
    """If a GitHub issue came from an LM 'File a Bug' report (hidden bug-report-id
    marker in the body), tell the hub work has STARTED so the LM bug-reports UI
    shows 'In Progress' (distinct from the passive 'Filed'). Best-effort +
    non-fatal — a failure here must never block the actual fix."""
    # Best-effort; any error is only logged at debug level.
    try:
        # Only issues with a hidden bug-report id are reported.
        m = _BUG_REPORT_ID_RE.search(getattr(issue, "body", "") or "")
        if not m:
            return
        # Need a connected hub client.
        from hub_agent import hub_agent_client
        if not hub_agent_client:
            return
        # Tell the hub work has started, with the issue link.
        hub_agent_client.request_sync(
            "MARK_BUG_IN_PROGRESS",
            {"id": m.group(1), "issue_url": getattr(issue, "html_url", "") or ""},
            timeout=10)
        logger.info(f"MARK_BUG_IN_PROGRESS sent for bug-report {m.group(1)} "
                    f"({getattr(issue, 'html_url', '')})")
    except Exception as e:  # noqa: BLE001
        logger.debug(f"_notify_bug_in_progress skipped: {e}")


@contextlib.contextmanager
def _authenticated_remote(remote, plain_url, token):
    """Re-embeds the GitHub token on a remote only for the duration of a push/pull,
    then strips it back out. Keeps the token out of .git/config the rest of the
    time, since that directory is mounted read/write into the Docker sandbox where
    untrusted repository code (deps, tests) runs with default network access."""
    # Put the token in the URL, hand the remote to the caller, and always remove it after.
    remote.set_url(plain_url.replace("https://", f"https://{token}@"))
    try:
        yield remote
    finally:
        remote.set_url(plain_url)


def push_or_raise(remote, refspec, force=False):
    """remote.push() that FAILS when the push did not land.

    GitPython's Remote.push() does not raise when the server rejects a ref
    (non-fast-forward, protected branch, hook decline): it returns PushInfo
    entries carrying REJECTED/REMOTE_REJECTED/ERROR flags. Callers treating
    "no exception" as success told lm#1247 its fix was "pushed directly to
    dev" and closed the issue, while the commit never reached GitHub — and
    the rebase-and-retry fallback (which only runs on an exception) never ran."""
    # Push, and let GitPython raise on errors if its version supports raise_if_error.
    infos = remote.push(refspec, force=force)
    try:
        infos.raise_if_error()
    except AttributeError:
        pass
    # No result at all means nothing was pushed.
    if not infos:
        raise git.GitCommandError(["git", "push", str(refspec)], 1,
                                  stderr="push reported no updated refs")
    # Any ref with an error or rejection flag means the push failed.
    bad = (git.PushInfo.ERROR | git.PushInfo.REJECTED
           | git.PushInfo.REMOTE_REJECTED | git.PushInfo.REMOTE_FAILURE)
    for info in infos:
        if info.flags & bad:
            raise git.GitCommandError(["git", "push", str(refspec)], 1,
                                      stderr=f"push rejected: {(info.summary or '').strip() or info.flags}")
    # Return the push results.
    return infos


# Name of the virtualenv directory created inside the checkout for tests.
SANDBOX_VENV_DIRNAME = ".ab-venv"
# A cold venv for a multi-component repo (lm installs eleven requirements files)
# downloads far more than a test run executes, so the two phases get separate
# budgets. The old single 300s ceiling was a Docker-image-era default and is not
# enough for either phase on a real fleet repo.
# Measured on LM-AB (1 vCPU): a GREEN lm run is ~196s across its six
# components, but a run with failures ballooned to 863s -- pytest formatting a
# traceback is itself slow enough there to trip pytest-timeout. Verification
# exists to catch failures, so the FAILING path is what the budget must fit.
SANDBOX_TEST_TIMEOUT = 1800
SANDBOX_INSTALL_TIMEOUT = 1800
# The sandbox /tmp is a tmpfs, which defaults to half of RAM. LM-AB has 1 GB,
# giving a 512 MB /tmp — small enough that repos with a free-space guard (lm's
# template upload keeps 1 GiB of headroom) fail on the sandbox rather than on
# the change under test. Size it explicitly; tmpfs allocates lazily.
SANDBOX_TMP_BYTES = 4 * 1024 * 1024 * 1024


# Only these /etc entries are exposed to sandboxed repository code. Binding all
# of /etc would hand untrusted tests /etc/ab/config.json -- which holds
# GITHUB_TOKEN and the hub secrets -- along with /etc/shadow, /etc/ssh and
# /etc/sudoers.d. A read-only bind stops writes, NOT reads, and the sandbox has
# network, so a wholesale /etc bind is a direct credential-exfiltration path.
# Everything here is needed to resolve users, hosts and TLS trust, or to let
# pip/python find their system configuration.
SANDBOX_ETC_ALLOWLIST = (
    "ca-certificates", "ca-certificates.conf", "alternatives",
    "ssl", "pki", "crypto-policies",
    "passwd", "group", "nsswitch.conf", "hosts", "hostname", "host.conf",
    "resolv.conf", "gai.conf", "services", "protocols", "networks",
    "localtime", "timezone", "mime.types", "debian_version", "os-release",
    "ld.so.cache", "ld.so.conf", "ld.so.conf.d",
    "pip.conf", "python3", "python3.11", "python3.12", "python3.13",
    "terminfo", "login.defs",
)

# Environment variables that may cross into the sandbox. Everything else is
# dropped by --clearenv: the AppBuilder service environment carries GITHUB_TOKEN
# and the LLM provider keys, and sandboxed code is untrusted.
SANDBOX_ENV_PASSTHROUGH = ("TZ", "TERM")

# Public lm repo cloned into _lm for spoke repos, and the imports that need it.
# Ten of the sixteen fleet repos are LM spokes that inherit BaseSpoke from the
# lm repo and import it as `base_spoke` / `core.src.base_spoke`. In a developer
# checkout that resolves via the sibling lm clone; a standalone clone fails at
# COLLECTION with "ModuleNotFoundError: No module named 'core'". Every spoke's
# CI therefore checks lm out into _lm and puts it on PYTHONPATH, and the
# sandbox has to do the same -- otherwise verification fails for a reason that
# is not in the diff, and AppBuilder rejects fixes that CI would have passed.
# Mirrored per-repo config would drift from CI; this is derived from the actual
# imports instead. lm is a public repo, so the clone needs no credential (and
# the sandbox deliberately has none).
SPOKE_CORE_URL = "https://github.com/lbockenstedt/lm.git"
SPOKE_CORE_DIRNAME = "_lm"
# The clone is small (depth 1, blob:none) and idempotent, so a transient
# network fault must not kill an otherwise good fix: the checkout is retried
# this many times before the infrastructure is declared unavailable (#1200:
# a single rc 254 clone failure ended the whole netbox attempt).
SPOKE_CORE_RETRIES = 3

# The fleet's local smoke test (lm .github/scripts/smoke.sh): the steps and
# test command it reads from the repo's own ci.yml are the ones CI runs, and
# every developer's pre-push hook runs it. AB runs the same script in the
# sandbox before pushing, so a fix is tested the way CI will test it and CI is
# only the backstop. lm's .github is sparse-cloned into this directory on each
# prepare_environment (public repo, no credential), from the branch the
# developers' sibling lm checkouts track.
SMOKE_HELPERS_DIRNAME = ".ab-smoke"
SMOKE_LM_REF = "dev"
SMOKE_SCRIPT = ".github/scripts/smoke.sh"
SMOKE_CI_FILE = os.path.join(".github", "workflows", "ci.yml")
_SPOKE_CORE_IMPORT_RE = re.compile(
    r"^\s*(?:from|import)\s+(?:core\.src\.base_spoke|core\.src|base_spoke)\b", re.M)


def _spoke_core_ready(repo_path):
    """True when _lm is a complete checkout: a git repo containing the module
    the spokes import. A clone killed mid-flight (timeout, OOM) leaves a
    partial directory with neither -- trusting it by name alone would skip
    provisioning and fail every test module at import, reported to the model
    as a code defect that is not in the diff."""
    core = os.path.join(repo_path, SPOKE_CORE_DIRNAME)
    return (os.path.exists(os.path.join(core, ".git"))
            and os.path.isfile(os.path.join(core, "core", "src", "base_spoke.py")))


def _needs_spoke_core(repo_path):
    """True when this repo imports BaseSpoke but does not contain it."""
    # Repo already has a usable _lm or contains BaseSpoke itself: not needed.
    # A _lm that exists but is not usable (a clone killed mid-flight) counts
    # as missing, so provisioning runs again from scratch.
    if _spoke_core_ready(repo_path):
        return False
    if os.path.exists(os.path.join(repo_path, "core", "src", "base_spoke.py")):
        return False
    # Directories not worth scanning.
    skip = {".git", "node_modules", "venv", ".venv", "__pycache__",
            SANDBOX_VENV_DIRNAME, SPOKE_CORE_DIRNAME, SMOKE_HELPERS_DIRNAME}
    # Walk the repo's Python files looking for a BaseSpoke import.
    try:
        for root, dirs, names in os.walk(repo_path):
            dirs[:] = [d for d in dirs if d not in skip]
            for n in names:
                if not n.endswith(".py"):
                    continue
                try:
                    # Unreadable files are skipped.
                    with open(os.path.join(root, n), "r", errors="ignore") as f:
                        if _SPOKE_CORE_IMPORT_RE.search(f.read()):
                            return True
                except Exception:  # noqa: BLE001
                    continue
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Could not scan {repo_path} for BaseSpoke imports: {e}")
    # No BaseSpoke import found.
    return False


def _exclude_spoke_core_from_pytest(test_cmd, repo_path):
    """Keep default pytest discovery out of a provisioned _lm checkout.

    _lm is there only so the spoke can IMPORT BaseSpoke; CI runs the spoke's
    own tests, never lm's. A bare `pytest` recursed into _lm/ and collected
    lm core's suite, which errors at import without lm's Fernet key (cs#184:
    "125 errors ... No Fernet key available") — failing every spoke fix for a
    reason outside the diff."""
    # No _lm checkout: leave the command alone.
    if not os.path.isdir(os.path.join(repo_path, SPOKE_CORE_DIRNAME)):
        return test_cmd
    # Only plain default pytest commands are changed.
    if test_cmd.strip() not in ("pytest", "python3 -m pytest", "python -m pytest"):
        return test_cmd
    # Tell pytest to skip the _lm directory.
    return f"{test_cmd.strip()} --ignore={SPOKE_CORE_DIRNAME}"


def _spoke_core_pythonpath(cwd):
    """PYTHONPATH entries for a provisioned _lm checkout, or None."""
    # No _lm checkout: nothing to add.
    base = os.path.join(cwd, SPOKE_CORE_DIRNAME)
    if not os.path.isdir(base):
        return None
    # Both the checkout root and its core/src folder.
    return f"{base}:{os.path.join(base, 'core', 'src')}"


#: Launcher that strips ambient capabilities before exec'ing bwrap.
#:
#: bwrap is NOT installed setuid on Debian; it isolates via unprivileged user
#: namespaces instead. A non-setuid bwrap REFUSES to start when the calling
#: process holds any capabilities, aborting with
#: "bwrap: Unexpected capabilities but not setuid, old file caps config?".
#:
#: AppBuilder's unit grants `AmbientCapabilities=CAP_NET_BIND_SERVICE` so the
#: service can bind :443 as an unprivileged user, and ambient capabilities are
#: inherited across exec -- so every bwrap the SERVICE launched failed, while
#: the identical command run by hand (`sudo -u svc_bg ...`, no ambient set)
#: worked. That discrepancy is why this was first misdiagnosed as missing user
#: namespaces and then as load-induced probe timeouts.
#:
#: Clearing the ambient set is enough on its own: for a file carrying no
#: capabilities, the permitted set after exec is derived from the ambient set,
#: so bwrap starts with none. Dropping the bounding set is NOT used -- that
#: needs CAP_SETPCAP, which this process does not have.
_CAP_CLEAR_ARGV = ("setpriv", "--ambient-caps=-all")


def _process_has_ambient_caps():
    """True when THIS process holds ambient capabilities.

    Read from /proc/self/status rather than assumed from the unit file, so the
    prefix is applied exactly when it is needed: a host that does not grant the
    service any ambient capability pays nothing, and one that does is fixed
    without an operator having to notice. Never raises -- on any parse problem
    we report False and let the bwrap probe produce the real diagnostic."""
    # Find the CapAmb line and check whether its hex value is non-zero.
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("CapAmb:"):
                    return int(line.split()[1], 16) != 0
    except Exception:  # noqa: BLE001 -- a probe helper must never break sandboxing
        return False
    return False


def _bwrap_launch_prefix():
    """argv prefix that lets bwrap start under ambient capabilities, or [].

    MUST be applied to the probe (`_bwrap_usable`) and the real jail
    (`_bwrap_argv`) identically: a probe that runs under different capabilities
    than the jail it is vouching for proves nothing."""
    # No ambient capabilities: no prefix needed.
    if not _process_has_ambient_caps():
        return []
    # Use setpriv to clear them if it is installed.
    if shutil.which("setpriv"):
        return list(_CAP_CLEAR_ARGV)
    # Otherwise warn how to fix it and return no prefix.
    logger.warning(
        "this process holds ambient capabilities and setpriv is not installed, so "
        "bubblewrap will refuse to start ('Unexpected capabilities but not setuid'); "
        "install util-linux (apt-get install -y util-linux)")
    return []


# Set once bubblewrap has been PROVEN to work. A host does not gain or lose
# user-namespace support while AppBuilder is running, so the probe is a
# one-off; a success is cached forever. A failure is deliberately NOT cached.
# The probe runs a real jail with a timeout, and LM-AB is a 1 vCPU box: under
# load that timeout can expire, and treating one slow probe as "this host has
# no user namespaces" would silently disable verification fleet-wide until the
# service was restarted. Observed live at 2026-09-30 00:19:34, where a single
# transient probe failure downgraded the backend to None mid-run.
_BWRAP_USABLE = False


def _bwrap_usable():
    """True when bwrap can actually create the namespaces it needs.

    `bwrap --version` succeeding proves only that the binary exists. On a host
    with unprivileged user namespaces disabled (kernel.unprivileged_userns_clone=0,
    or an AppArmor/seccomp restriction) bwrap is installed but every invocation
    fails at setup. Selecting it on that evidence alone would turn a host-level
    misconfiguration into a stream of "failing tests" fed back to the model, so
    the probe runs a real trivial jail."""
    # Use the cached success if bwrap already passed once.
    import subprocess
    global _BWRAP_USABLE
    if _BWRAP_USABLE:
        return True
    # Run a trivial jail (/bin/true) with the same filesystem setup as the real one.
    try:
        probe = subprocess.run(
            _bwrap_launch_prefix() +
            ["bwrap", "--unshare-user", "--unshare-pid",
             "--ro-bind", "/usr", "/usr",
             # The same usr-merge symlinks the real jail builds. /lib and
             # /lib64 are not optional decoration: without them the dynamic
             # loader is missing, every binary fails with
             # "execvp: No such file or directory", and a perfectly healthy
             # host is misread as having no user namespaces.
             "--symlink", "usr/bin", "/bin",
             "--symlink", "usr/sbin", "/sbin",
             "--symlink", "usr/lib", "/lib",
             "--symlink", "usr/lib64", "/lib64",
             "--proc", "/proc",
             "/bin/true"],
            capture_output=True, text=True, timeout=120)
        # Exit code 0 proves bwrap works; cache that.
        if probe.returncode == 0:
            _BWRAP_USABLE = True
            return True
        # A failure is logged and not cached, so the next call probes again.
        logger.warning("bubblewrap probe failed (rc %s): %s",
                       probe.returncode, (probe.stderr or "").strip()[:300])
        return False
    except Exception as e:  # noqa: BLE001
        logger.warning(f"bubblewrap probe could not complete: {e}")
        return False


def _sandbox_backend():
    """Returns the name of the first usable sandbox backend, or None.

    bubblewrap is preferred over Docker: it needs no daemon and no root (it
    isolates via unprivileged user namespaces), so AB can verify its own fixes
    as the unprivileged service user without a sudo helper. It is only selected
    when it can genuinely start a jail -- see _bwrap_usable -- so a host that
    has the binary but not the kernel support falls through to Docker instead
    of failing every verification."""
    import subprocess
    # Try each backend in order of preference; skip ones that are not installed.
    for name in ("bwrap", "docker"):
        try:
            subprocess.run([name, "--version"], capture_output=True, check=True, timeout=15)
        except Exception:
            continue
        # bwrap must also pass the real namespace probe.
        if name == "bwrap" and not _bwrap_usable():
            logger.warning("bubblewrap is installed but cannot create a user namespace; "
                           "falling back to the next sandbox backend.")
            continue
        return name
    # Neither backend is usable.
    return None


def _bwrap_argv(cwd, command, network=True, venv_bin=None, pythonpath=None):
    """Builds the bubblewrap argv for running `command` in `cwd`.

    The root filesystem is read-only; only `cwd` (bound read-write) and a
    private /tmp are writable, so repository code cannot modify the host, and
    every namespace is unshared. The environment is cleared and /etc is
    allowlisted, so the jail carries neither the service's credentials nor the
    host's secret configuration.

    Network is ON by default because the sandbox exists to REPRODUCE CI, and
    CI has network. Severing it made lm's mDNS test fail on the sandbox (it
    asserts a non-loopback address exists, and `--unshare-net` leaves only
    `lo`) — a verifier that disagrees with CI about a green commit is worse
    than no verifier, because AB spends its remediation budget chasing the
    phantom. Callers may still pass network=False."""
    # Command search path, with the repo's virtualenv first if there is one.
    path = "/usr/bin:/bin:/usr/sbin:/sbin"
    if venv_bin:
        path = f"{venv_bin}:{path}"

    # --clearenv drops the inherited AppBuilder environment (GITHUB_TOKEN, LLM
    # provider keys). It must precede every --setenv, since bwrap applies these
    # in argv order and would otherwise clear the values set before it.
    argv = _bwrap_launch_prefix() + [
            "bwrap", "--die-with-parent", "--clearenv",
            "--unshare-user", "--unshare-pid", "--unshare-ipc",
            "--unshare-uts", "--unshare-cgroup"]
    # Optionally cut off the network.
    if not network:
        argv.append("--unshare-net")


    # This host (and every Debian host in the fleet) is usr-merged: /bin, /sbin,
    # /lib and /lib64 are symlinks into /usr, so they must be recreated as
    # symlinks rather than bound — binding a symlink source would not resolve.
    argv += ["--ro-bind", "/usr", "/usr",
             "--symlink", "usr/bin", "/bin",
             "--symlink", "usr/sbin", "/sbin",
             "--symlink", "usr/lib", "/lib",
             "--symlink", "usr/lib64", "/lib64"]

    # Expose only the allowlisted /etc entries, read-only.
    # --ro-bind-try, so an entry absent on this host does not abort the jail.
    for entry in SANDBOX_ETC_ALLOWLIST:
        argv += ["--ro-bind-try", f"/etc/{entry}", f"/etc/{entry}"]

    # Fresh /proc and /dev, and a size-limited private /tmp.
    argv += ["--proc", "/proc", "--dev", "/dev",
             "--size", str(SANDBOX_TMP_BYTES), "--tmpfs", "/tmp"]

    if network:
        # /etc/resolv.conf is a symlink into systemd-resolved's runtime dir; without
        # this bind it dangles inside the sandbox and every name lookup fails.
        argv += ["--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve"]

    # Bind the checkout read-write, run there, and set HOME, PATH and LANG.
    argv += ["--bind", cwd, cwd, "--chdir", cwd,
             "--setenv", "HOME", "/tmp",
             "--setenv", "PATH", path,
             "--setenv", "LANG", "C.UTF-8"]
    # Optional PYTHONPATH (e.g. for the _lm checkout), and the allowed host variables.
    if pythonpath:
        argv += ["--setenv", "PYTHONPATH", pythonpath]
    for name in SANDBOX_ENV_PASSTHROUGH:
        value = os.environ.get(name)
        if value:
            argv += ["--setenv", name, value]

    # Run the command through a shell in a new session; return the argv list.
    argv += ["--new-session", "/bin/sh", "-c", command]
    return argv


def run_sandboxed_command(command, cwd, network=True, timeout=SANDBOX_TEST_TIMEOUT):
    """Executes a command in a sandbox. Fails closed (returns an error result)
    if no sandbox backend is available — NEVER runs untrusted repository code on
    the host.

    Network is available by default so that a run reproduces CI; pass
    network=False to sever it.

    The timeout defaults to a full test run; dependency installation passes a
    longer one, since a cold venv for a multi-component repo downloads far more
    than a test run executes."""
    # subprocess runs the sandbox; dataclass defines the result type below.
    import subprocess
    from dataclasses import dataclass

    @dataclass
    class MockResult:
        """Simple result object with the same fields as subprocess.CompletedProcess."""
        stdout: str
        stderr: str
        returncode: int

    # Pick bwrap or Docker.
    backend = _sandbox_backend()

    # No sandbox: refuse to run the command on the host.
    if backend is None:
        msg = ("No sandbox backend available (looked for bubblewrap and Docker); refusing to run "
               "untrusted repository commands on the host (fail-closed). "
               "Install bubblewrap (apt-get install -y bubblewrap) and retry.")
        logger.error("⚠️ " + msg)
        return MockResult("", msg, 127)

    # List the checkout's files (used to choose a Docker image below).
    try:
        files = os.listdir(cwd)
    except Exception as e:
        logger.error(f"Cannot read sandbox working directory {cwd}: {e}")
        return MockResult("", str(e), 1)

    # bubblewrap path: build the jail argv using the repo's venv and _lm path if present.
    if backend == "bwrap":
        venv_bin = os.path.join(cwd, SANDBOX_VENV_DIRNAME, "bin")
        argv = _bwrap_argv(cwd, command, network=network,
                           venv_bin=venv_bin if os.path.isdir(venv_bin) else None,
                           pythonpath=_spoke_core_pythonpath(cwd))
        logger.info("Running sandboxed command via bubblewrap "
                    f"(network {'on' if network else 'off'})...")
        # Run the jail with the timeout.
        try:
            result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
            if (result.returncode != 0 and not (result.stdout or "").strip()
                    and (result.stderr or "").lstrip().startswith("bwrap:")):
                # bubblewrap failed to build the jail, so the command never ran.
                # Reported as a plain non-zero rc this is indistinguishable from
                # a failing test suite, and would be fed to the model as a code
                # defect it can never fix.
                msg = f"{_SANDBOX_UNAVAILABLE_MARKER}: bubblewrap could not start: {result.stderr.strip()}"
                logger.error(msg)
                return MockResult("", msg, SANDBOX_UNAVAILABLE_RC)
            # Return the command's own output and exit code.
            return MockResult(result.stdout, result.stderr, result.returncode)
        # Timeouts and other errors return special result codes and messages.
        except subprocess.TimeoutExpired:
            msg = f"{_SANDBOX_TIMEOUT_MARKER} after {timeout}s"
            logger.error(msg)
            return MockResult("", msg, SANDBOX_TIMEOUT_RC)
        except Exception as e:
            logger.error(f"Sandbox execution error: {e}")
            return MockResult("", f"Sandbox execution error: {e}", 1)

    # Docker path: choose an image based on the repo's language files.
    image = "ubuntu:latest"
    if "package.json" in files: image = "node:18-slim"
    elif "requirements.txt" in files or "pyproject.toml" in files: image = "python:3.9-slim"
    elif "go.mod" in files: image = "golang:1.21-slim"
    elif "Cargo.toml" in files: image = "rust:1-slim"

    logger.info(f"Running sandboxed command in Docker image {image}...")

    try:
        if os.geteuid() != 0:
            if not network:
                msg = (f"{_SANDBOX_UNAVAILABLE_MARKER}: the Docker helper cannot disable "
                       "network access; refusing to run the command")
                logger.error(msg)
                return MockResult("", msg, SANDBOX_UNAVAILABLE_RC)
            # Non-root (svc_bg): docker socket needs root, so delegate to the
            # root helper. The helper validates cwd is under /opt/ab and
            # runs `docker run` as root; it exits with the docker rc and passes
            # stdout/stderr through. Image selection stays here (svc_bg picks
            # the image from repo files) and is passed as a single argv.
            result = subprocess.run(
                ["sudo", "-n", "/usr/local/bin/ab-sandbox", image, cwd, command],
                capture_output=True, text=True, timeout=timeout,
            )
        else:
            # Root user: run docker directly, mounting the checkout at /app (no network if asked).
            core_path = _spoke_core_pythonpath(cwd)
            docker_cmd = [
                "docker", "run", "--rm",
                *([] if network else ["--network", "none"]),
                "-v", f"{cwd}:/app",
                "-w", "/app",
                # Same BaseSpoke layout as the bubblewrap path; the bind lands
                # the repo at /app, so the host-side paths are rewritten.
                *(["-e", "PYTHONPATH=" + core_path.replace(cwd, "/app")]
                  if core_path else []),
                image,
                "sh", "-c", command
            ]
            result = subprocess.run(docker_cmd, capture_output=True, text=True, timeout=timeout)
        # Return the command's own output and exit code.
        return MockResult(result.stdout, result.stderr, result.returncode)
    except subprocess.TimeoutExpired:
        # Same classification as the bubblewrap path: a timeout is an
        # infrastructure failure, not a failing test. Without this the Docker
        # fallback returned rc 1 and verify_fix fed the timeout back to the
        # model as a code defect.
        msg = f"{_SANDBOX_TIMEOUT_MARKER} after {timeout}s"
        logger.error(msg)
        return MockResult("", msg, SANDBOX_TIMEOUT_RC)
    # Any other error is reported as a failed run.
    except Exception as e:
        logger.error(f"Docker execution error: {e}")
        return MockResult("", f"Docker execution error: {e}", 1)


# workers' automatic-retry budget; every record rewrite must keep it, or a
# failed issue would be retried forever (see workers.failed_retry_decision).
# local_retry_attempts (the unknown-outcome dispatch budget in the
# LmPoolUnavailable handler) is deliberately NOT carried here: it is
# episode-scoped, and a record rewrite is an episode boundary. An operator
# retry resets it explicitly in routes._retry_issue_when_idle, so the human
# unblock always gets a fresh budget instead of re-escalating at once.
_RETRY_BUDGET_KEYS = ("auto_retries", "needs_human_at")


def _retry_budget(rec):
    """The automatic-retry fields of an issue record, to carry into its next record."""
    return {k: rec[k] for k in _RETRY_BUDGET_KEYS if k in (rec or {})}


_SENTINEL_ESCALATION = "**Escalated by the LM hub log sentinel**"


_CREDENTIAL_RE = re.compile(
    r"(?i)\b(?:password|passwd|pwd|secret|token|api[_ -]?key|bearer|authorization|cookie|session[_ -]?id|credential)\b[\"']?\s*(?:is|was|[:=])?\s*[\"']?(?:(?:bearer|basic|token)\s+)?[^\s\"',}]+"
    r"|://[^\s/@]*@|\b(?:ghp|gho|ghs|github_pat|sk|xox[a-z])[-_][A-Za-z0-9_-]{16,}|\b[A-Za-z0-9+/_-]{32,}\b")


def _public_reason(text):
    """A model-written reason made safe for a public issue. Fails closed: text that mentions
    a credential at all is replaced whole, because pattern redaction cannot find the end of
    a quoted or spaced secret. Otherwise identities and token shapes are redacted, and the
    text is cut to 600 characters."""
    text = str(text or "")
    if _CREDENTIAL_RE.search(text):
        return "the analysis refers to credentials, so its text is withheld from this public issue."
    return github_ops.redact_identity(text)[:600]


def _stop_no_code_change(issue, issue_id, why, repo_git, dismiss=True):
    """The coder found no code cause: hand the issue to ops (label, record) and stop retrying.
    dismiss=False keeps it open for a person (a probable, not diagnosed, cause)."""
    try:
        if repo_git is not None:
            repo_git.git.reset("--hard", "HEAD")
            repo_git.git.clean("-fd")
    except Exception:  # noqa: BLE001 - the tree is thrown away anyway
        pass
    why = _public_reason(why)
    import log_scan
    # The ops-alert label takes it out of the fixer's retry lanes; if GitHub refused the
    # label or marker, record it failed instead (bounded retry, then a person), so the status matches the labels.
    # The handoff runs before the comment so the comment never outruns the state.
    handed = log_scan.mark_no_code_change(issue)
    # A diagnosis with no code cause closes the issue as dismissed, so the same report coming in
    # again is suppressed rather than filed and attempted again (knob dismiss_no_code_change).
    dismissed = bool(handed and dismiss and load_config().get("dismiss_no_code_change", True)
                     and log_scan.dismiss_no_code_change(issue))
    try:
        # Model-written prose never goes into the public comment (a secret can take any shape);
        # the redacted reason stays in AB's own record. The analysis is already on the issue.
        issue.create_comment("🤖 **AppBuilder Triage**\n\nThe coder found no code change that fixes this, so it "
                             "is an operational matter for a person to look at."
                             + (" Closing it as dismissed; a repeat of the same report is ignored "
                                "unless a person removes the `ab-dismissed` label and reopens it." if dismissed else "")
                             + ("" if handed else "\n\n(The ops-alert handoff failed; AppBuilder will retry it a "
                                                  "bounded number of times, then ask a person.)"))
    except Exception as ce:  # noqa: BLE001 - the comment is best effort
        logger.warning(f"Could not post no-code-change comment to {issue_id}: {ce}")
    stamp = datetime.now().isoformat()

    def record(current):
        """Record the outcome, keeping the issue's other fields (title, link, pipeline)."""
        current[issue_id] = {**(current.get(issue_id) or {}),
                             "status": "ops-alert" if handed else "failed",
                             # A failed handoff has no new alert to trigger the bounded retry, so
                             # count it as recurred: it is re-run after failed_retry_hours, then
                             # ab-needs-human once the budget is spent.
                             **({} if handed else {"last_recurrence_at": (datetime.fromisoformat(stamp)
                                                                           + timedelta(seconds=1)).isoformat()}),
                             "timestamp": stamp, "reason": ("No code change needed: " + why) if handed
                             # Fixed text: _hand_to_human posts a failed record's reason publicly.
                             else "No code change needed, but the ops-alert handoff failed."}

    update_processed(record)
    update_task_state(task_id=issue_id, action="end")
    return False, ("Handed to ops: no code change needed" if handed
                   else "Failed: no code change needed, ops handoff failed (retried a bounded number of times)")


def analyze_issue(issue):
    """Decide whether an issue has enough information to attempt a fix.

    Returns (actionable, request): request is the message asking the reporter for what is
    missing. LLM errors fail open, i.e. the issue is treated as actionable.
    """
    # A human explicitly filed this via "File a Bug" — that human IS the triage. Its
    # console/DOM/screenshot live on the hub and are pulled as fix context. Always attempt
    # it: skip the flaky LLM actionability check, which is non-deterministic and (when the
    # hub-stored artifacts are evicted) keeps demanding "the browser console output" we
    # can't re-supply. A genuinely unfixable report surfaces at the FIX step, not here.
    if _BUG_REPORT_ID_RE.search(issue.body or ""):
        logger.info("Triage: user-filed 'File a Bug' report — treating as actionable (skipping LLM triage).")
        return True, ""
    # The LM hub log sentinel already triaged an escalation, so the LLM may not demand
    # more evidence (lm#1876, ldap#63). It is still asked one question: does the analysis
    # point at a code change? An analysis that only says "check health/load/queue depth"
    # is operational, and the coder only invented unrelated edits for it (lm#1984).
    sentinel = _SENTINEL_ESCALATION in (issue.body or "")

    # Gather the issue title, body and every comment as context.
    full_context = f"Issue Title: {issue.title}\nIssue Body: {issue.body}\n\n"
    comments = issue.get_comments()
    for i, comment in enumerate(comments, 1):
        full_context += f"Comment {i}: {comment.body}\n"

    # Operator-chosen triage strictness decides the instruction given to the LLM.
    config = load_config()
    strictness = config.get("TRIAGE_STRICTNESS", "Moderate")

    if strictness == "Strict":
        strictness_instruction = "Specifically, for UI or runtime errors, you MUST have full console logs or stack traces. If these are missing, it is non-actionable."
    elif strictness == "Lenient":
        strictness_instruction = "Be generous. If the issue describes a bug and the repository is accessible, mark it as actionable even if full logs are missing, provided there is a plausible lead."
    else:
        strictness_instruction = "Specifically, for UI or runtime errors, prefer console logs or stack traces, but if the description is detailed enough for a senior engineer to hypothesize the bug accurately, mark it as actionable."

    # Ask for a JSON verdict on whether the issue is fixable as written.
    if sentinel:
        # A different question: the log slice is enough evidence, so only ask whether the
        # analysis names a code cause or just asks an operator to look at the system.
        question = (
            "This is a log-sentinel escalation; its log slice is enough evidence, so never ask for more. "
            "Answer actionable=true when the analysis or log points at a code cause or you are unsure. "
            "Answer false ONLY when the analysis merely asks an operator to check health, load, queue "
            "depth or a device, with no code cause; then also set \"operational\": true and put what the "
            "operator should check in \"request\". A reply that asks for more evidence is not operational.\n")
    else:
        question = (
            "Determine if this issue contains enough information to provide a code fix. \n"
            f"{strictness_instruction}\n"
            "Note: If this is an automated log alert, the provided log snippet is the primary evidence. Do not request a stack trace if a clear error is already present in the logs.\n"
            "The fixer has the repository's full source code and runs its tests itself, so never ask for source code, file contents or test output.\n"
            "If information is missing, specify exactly what is needed (e.g., 'Please provide the browser console output').\n\n")
    prompt = (
        f"{full_context}\n\n" + question
        + ("Return ONLY a JSON object: {\"actionable\": boolean, \"operational\": boolean, \"request\": \"message if not actionable\"}"
           if sentinel else
           "Return ONLY a JSON object: {\"actionable\": boolean, \"request\": \"message if not actionable\"}")
    )
    # Ask a trivial-size model; LLM errors fall through to the except below.
    try:
        from model_selection import LlmRequirements
        reqs = LlmRequirements(complexity="trivial", needs_structured_output=True,
                               min_context_tokens=len(prompt) // 4)
        res = call_llm(prompt, system_prompt="You are a triage bot. Only return a JSON object.",
                       requirements=reqs, lm_task="triage", defer_local=True)
        # Pull the JSON object out of the reply and read its fields (shared
        # locator, #1267): a truncated reply now reaches the fail-safe except
        # below instead of the "no JSON" branch that misreported it (#1257).
        raw = _extract_raw(res)
        if raw is not None:
            data = _robust_json_loads(raw)
            actionable = data.get("actionable", False)
            if sentinel and (not isinstance(actionable, bool)
                             or "actionable" not in data
                             or (actionable is False and (data.get("operational") is not True
                                                          or not str(data.get("request") or "").strip()))):
                # Only a real boolean is a verdict, and only an explicit operational one leaves
                # the fixer (a false that asks for evidence is not an ops handoff).
                actionable = True
            request = data.get("request", "More information is needed to proceed with a fix.")
            # A null request would crash the comment; an empty string keeps its old meaning.
            return actionable, "More information is needed to proceed with a fix." if request is None else str(request)
        # No JSON object in the reply; a sentinel escalation fails safe to the fixer.
        if sentinel:
            return True, ""
        return False, "Information provided is not in a usable format. Please provide more details."
    except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown):
        raise
    except Exception as e:
        # Log the error (quieter for cooldowns) and treat the issue as actionable.
        if is_llm_cooldown_error(e):
            logger.warning(f"Issue analysis deferred — LLM providers cooling down: {e}")
        else:
            logger.error(f"Error analyzing issue: {e}")
        return True, ""


# Frequent words that can look identifier-ish in a report but are never the symbol
# we're hunting; keeps the bare-token pass from grepping for English prose. Includes
# browser/user-agent tokens that leak in from the captured console context.
_IDENT_STOPWORDS = frozenset({
    "error", "report", "issue", "severity", "context", "filed", "fixed",
    "webui", "https", "http", "github", "console", "trace", "traceback", "stack",
    "function", "variable", "undefined", "return", "async", "await", "const", "class",
    # browser / user-agent noise from the captured console/DOM
    "applewebkit", "mozilla", "gecko", "khtml", "safari", "chrome", "firefox",
    "edge", "version", "windows", "macintosh", "linux", "webkit", "x11", "intel",
    "wow64", "trident", "opera", "mobile", "android", "iphone", "ipad",
})

# Error-message shapes that explicitly name a missing/offending symbol. Highest
# signal — a "Can't find variable: X" / "X is not defined" names the exact token.
_IDENT_PATTERNS = (
    r"can'?t find variable:?\s*([A-Za-z_$][\w$]+)",
    r"\b([A-Za-z_$][\w$]+)\s+is not defined\b",
    r"name '([A-Za-z_][\w]+)' is not defined",
    r"has no attribute '([A-Za-z_][\w]+)'",
    r"cannot find (?:name|module|symbol|variable) '?([A-Za-z_$][\w$]+)'?",
    r"ReferenceError:\s*([A-Za-z_$][\w$]+)",
    r"NameError:[^']*'([A-Za-z_][\w]+)'",
    r"AttributeError:[^']*'([A-Za-z_][\w]+)'",
)

# Binary / asset extensions never worth reading for a symbol grep.
_GREP_SKIP_EXT = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".pdf", ".zip", ".gz", ".tgz",
    ".woff", ".woff2", ".ttf", ".eot", ".mp4", ".mov", ".bin", ".so", ".pyc",
    ".lock", ".map", ".min.js", ".min.css",
})


def _looks_code_like(tok):
    """True if a bare token looks like a code symbol (camelCase, snake_case, has a
    digit or $) rather than an ordinary English word — so the grep pass targets real
    identifiers, not prose."""
    # Underscores, $ or digits suggest code.
    if "_" in tok or "$" in tok or any(c.isdigit() for c in tok):
        return True
    # camelCase / PascalCase boundary: an inner lower→UPPER transition.
    return any(a.islower() and b.isupper() for a, b in zip(tok, tok[1:]))


def _extract_issue_identifiers(issue_body):
    """Pull likely code symbols out of an issue body, most-specific first: explicit
    error-message captures, then quoted/backticked code-ish tokens, then bare
    code-like identifiers. Returns an ordered, de-duplicated, capped list."""
    # Work on the body text, never None.
    text = issue_body or ""
    # Drop HTML-comment markers (<!-- bug-report-id: bd1f… -->, <!-- report-type: … -->,
    # <!-- bf-module: … -->) so their hex ids/values aren't mistaken for code symbols.
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    # Identifiers found, in order.
    found = []

    def _add(tok):
        """Add tok to found unless it is too short, a stop word, already present, or a hex id."""
        # Ignore empty, short, common-word and duplicate tokens.
        if not tok:
            return
        tok = tok.strip()
        if len(tok) < 4 or tok.lower() in _IDENT_STOPWORDS or tok in found:
            return
        # Pure-hex tokens ≥8 chars are IDs (bug-report ids, commit SHAs) — the
        # File-a-Bug body mentions its id in backticks too, past the HTML-comment strip.
        low = tok.lower()
        if len(low) >= 8 and all(c in "0123456789abcdef" for c in low):
            return
        found.append(tok)

    # First: symbols named by error messages.
    for pat in _IDENT_PATTERNS:
        for m in re.finditer(pat, text, re.IGNORECASE):
            for g in m.groups():
                _add(g)
    # Next: quoted or backticked code-like tokens.
    for m in re.finditer(r"[`'\"]([A-Za-z_$][\w$.]{3,})[`'\"]", text):
        _add(m.group(1))
    # Last: bare words that look like code.
    for m in re.finditer(r"\b([A-Za-z_$][\w$]{3,})\b", text):
        tok = m.group(1)
        if _looks_code_like(tok):
            _add(tok)
    # Keep at most 12.
    return found[:12]


def _grep_files_for_identifiers(repo_path, all_files, identifiers):
    """Rank repo files by how many of the issue's identifiers they literally contain.

    The LLM file-guesser biases toward plausible-looking files and misses the actual
    fix site (e.g. it kept picking backend .py for a `ensureLDAPTennants` typo that
    lives in WebUI/main.js). A literal grep for the named symbol is deterministic —
    the file that CONTAINS the token is almost always where the fix goes. Ranked by
    distinct-identifiers-matched, then total hits."""
    # No identifiers: nothing to rank.
    if not identifiers:
        return []
    # file -> (distinct identifiers found, total occurrences).
    scores = {}
    for rel in all_files:
        # Skip binary/asset files.
        low = rel.lower()
        if any(low.endswith(ext) for ext in _GREP_SKIP_EXT):
            continue
        # Read the file; unreadable or huge files are skipped.
        full = os.path.join(repo_path, rel)
        try:
            if os.path.getsize(full) > 2_000_000:  # skip huge/generated files
                continue
            with open(full, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except Exception:
            continue
        # Count how many identifiers appear and how often.
        distinct = total = 0
        for ident in identifiers:
            c = content.count(ident)
            if c:
                distinct += 1
                total += c
        # Only files with at least one hit are ranked.
        if distinct:
            scores[rel] = (distinct, total)
    # Best first: most distinct identifiers, then most hits.
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    return [rel for rel, _ in ranked]


def _extract_error_symbols(issue_body):
    """The highest-signal identifiers ONLY — the exact symbol named by an error message
    (ReferenceError / "X is not defined" / NameError / AttributeError / "can't find
    variable: X"). These pin the fix site precisely, unlike incidental code tokens that
    happen to appear in the report."""
    # Remove hidden HTML comments so their ids are not mistaken for symbols.
    text = re.sub(r"<!--.*?-->", " ", issue_body or "", flags=re.DOTALL)
    out = []
    # Collect symbols captured by the error-message patterns, skipping noise and duplicates.
    for pat in _IDENT_PATTERNS:
        for m in re.finditer(pat, text, re.IGNORECASE):
            for g in m.groups():
                if not g:
                    continue
                g = g.strip()
                low = g.lower()
                if len(g) < 4 or low in _IDENT_STOPWORDS or g in out:
                    continue
                if len(low) >= 8 and all(c in "0123456789abcdef" for c in low):
                    continue
                out.append(g)
    # Return them in the order found.
    return out


def _extract_cited_paths(feedback, all_files, avoid=None):
    """On a RETRY, pull the file paths a reviewer explicitly named out of the
    previous attempt's feedback and map them to REAL repo files.

    A skeptical reviewer that rejects a fix as "wrong file" almost always names
    the correct location (e.g. "the real path is core/src/messaging/self_update.py:733"
    or "target `self_update.py`"). That is the single strongest signal available on
    a retry — stronger than re-deriving from the (unchanged) issue body, which is
    exactly what produced the rejected guess in the first place. Without this the
    next attempt re-identifies the identical wrong file every time and burns every
    attempt on the same decoy (see AppBuilder's own lm#452 failure).

    Reviewer text almost always names BOTH the rejected decoy and the correct
    target ("edits install_all.sh but the real path is …/self_update.py"), and we
    cannot reliably tell them apart by prose polarity. `avoid` is the set of files
    the previous attempt ACTUALLY modified — i.e. the decoy(s) the reviewer just
    rejected — and is excluded from the result, so a named-but-rejected file can
    never lead the next attempt regardless of the phrasing order.

    Matches full repo-relative paths (…/foo/bar.py, with an optional ':<line>'
    suffix stripped) and, for a UNIQUE basename, bare filenames in prose/backticks
    ("target `self_update.py`"). Returns an ordered, de-duplicated list of real
    repo-relative paths; [] when nothing matches or feedback is empty."""
    # No feedback: nothing cited.
    if not feedback:
        return []
    # Feedback text, the set of real files, and the files to avoid.
    text = str(feedback)
    rel_set = set(all_files)
    avoid_set = set(avoid or ())
    # Group repo files by base name so unique file names can be resolved.
    by_base = {}
    for f in all_files:
        by_base.setdefault(os.path.basename(f), []).append(f)

    # Result paths, in order.
    ordered = []
    def _add(rel):
        """Add rel to the result unless it is empty, already present, or a file to avoid."""
        # Never re-lead a file the previous attempt already modified: that is the
        # decoy the reviewer rejected, and re-targeting it reintroduces the loop.
        if rel and rel not in ordered and rel not in avoid_set:
            ordered.append(rel)

    # Full path-shaped tokens ('/'-containing, ending in a file extension); the
    # ':<line>[:<col>]' a reviewer appends ("self_update.py:733") is not part of
    # the regex-captured extension, so it is naturally excluded.
    for m in re.finditer(r"([A-Za-z0-9_][\w./-]*/[\w./-]+\.[A-Za-z0-9]+)", text):
        cand = m.group(1)
        if cand in rel_set:
            _add(cand)
        else:
            # Path cited relative to a subdir (or with an extra prefix) still
            # resolves via a UNIQUE basename, so a full "core/src/messaging/
            # self_update.py" maps to wherever the repo actually stores it.
            hits = by_base.get(os.path.basename(cand), [])
            if len(hits) == 1:
                _add(hits[0])

    # Bare filenames in prose or backticks — only when the basename is UNIQUE in
    # the repo, so we never guess between two same-named files.
    for m in re.finditer(r"[`'\"]?([A-Za-z0-9_][\w.-]*\.[A-Za-z0-9]+)[`'\"]?", text):
        hits = by_base.get(os.path.basename(m.group(1)), [])
        if len(hits) == 1:
            _add(hits[0])
    # Return the cited real files.
    return ordered


def identify_files_to_fix(repo_path, issue_body, error_context=None, retarget=False, avoid_paths=None):
    """error_context: the previous attempt's failure feedback, handed to the LLM
    guesser so a retry re-locates with the reviewer's reasoning rather than
    re-deriving the same wrong guess.

    retarget: an EXPLICIT wrong-file signal — True only when the previous attempt
    was rejected by REVIEW (the sole failure state whose feedback can name a
    different correct location). Every other retry kind (invalid/truncated JSON,
    missed edit anchors, no edits, failed tests, low confidence) failed while the
    TARGET file was correct, so re-targeting would steer AWAY from it. When
    retarget is False we neither anchor on cited paths nor tell the guesser to
    relocate — the file the last attempt aimed at is kept.

    avoid_paths: files the previous attempt ACTUALLY modified (the rejected
    decoys). Excluded from the reviewer-cited anchor so a named-but-rejected file
    can never lead the retry."""
    logger.info("Identifying relevant files for fix...")
    # List every repo file (relative path), skipping VCS, dependency and cache folders.
    all_files = []
    for root, _, files in os.walk(repo_path):
        for file in files:
            full_path = os.path.join(root, file)
            rel_path = os.path.relpath(full_path, repo_path)
            if any(x in rel_path for x in [".git", "node_modules", "__pycache__", "venv", ".env"]):
                continue
            all_files.append(rel_path)

    # Reviewer-cited files lead ONLY on an explicit wrong-file signal (retarget) —
    # a review rejection. For all other failure kinds the last target was correct,
    # so cited stays empty and the existing candidate ordering is preserved. Any
    # file the previous attempt modified (avoid_paths) is excluded so a rejected
    # decoy can never lead. Merged in front of every return path below via _lead().
    cited = _extract_cited_paths(error_context, all_files, avoid=avoid_paths) if retarget else []
    if cited:
        logger.info("File identification: review rejection cited existing file(s) "
                    "→ re-targeting the fix, prioritising %s", ", ".join(cited[:5]))

    def _lead(*groups):
        """Merge the given lists of paths into one, keeping order and dropping duplicates."""
        # Keep the first occurrence of each string path.
        out = []
        for g in groups:
            for f in (g or []):
                if isinstance(f, str) and f not in out:
                    out.append(f)
        return out

    # Deterministic anchor: grep the repo for the exact symbols named in the issue
    # (e.g. "Can't find variable: ensureLDAPTennants") and rank those files FIRST —
    # the file that literally contains the token is the fix site, regardless of what
    # the LLM guesses. Capped so it augments, not floods, the candidate list.
    identifiers = _extract_issue_identifiers(issue_body)
    grep_hits = _grep_files_for_identifiers(repo_path, all_files, identifiers)[:8]
    if identifiers:
        logger.info("File identification: issue identifiers %s → grep matched %d file(s)%s",
                    identifiers[:6], len(grep_hits),
                    (": " + ", ".join(grep_hits[:5])) if grep_hits else " (none)")

    # Precise anchor: if the issue names an exact error symbol (ReferenceError /
    # "X is not defined" …), the file(s) literally containing THAT symbol are the fix
    # site. Restrict the builder to them (skip the LLM guess + the incidental-token
    # matches) so models — especially the small CPU rungs — aren't diluted into editing
    # unrelated files. Only kicks in when the symbol resolves to a small set of files.
    error_symbols = _extract_error_symbols(issue_body)
    symbol_hits = _grep_files_for_identifiers(repo_path, all_files, error_symbols) if error_symbols else []
    if symbol_hits and len(symbol_hits) <= 4:
        focused = symbol_hits[:3]
        logger.info("File identification: error symbol(s) %s → focusing the fix on %s",
                    error_symbols[:3], ", ".join(focused))
        # cited leads even here: on a retry the error-symbol focus is the SAME
        # guess the reviewer just rejected, so the reviewer-named file must win.
        return _lead(cited, focused)

    # Full file list for the LLM prompt, plus any retry hint.
    file_list_str = "\n".join(all_files)
    retry_hint = ""
    if error_context and retarget:
        # Wrong-file signal (review rejection): the reviewer MAY name a different
        # correct location. Ask the guesser to prefer a cited file if present, but
        # do NOT assert the last file was wrong — a rejection is often about the
        # edit's content, not its location — so it can legitimately keep the same
        # target. Cap it: this is the SMALL file-id prompt and the precise signal
        # is already captured by _extract_cited_paths above.
        retry_hint = (
            "\nA previous fix attempt was REJECTED BY REVIEW. Reviewer feedback follows. If it "
            "names a specific file as the correct location, target THAT file; otherwise keep the "
            "same target file and address the critique — do NOT relocate to an unrelated file:\n"
            f"{str(error_context)[:2000]}\n"
        )
    elif error_context:
        # Non-review failure (bad/truncated JSON, missed anchors, no edits, failed
        # tests, low confidence): the target file was NOT wrong. Keep the same
        # file(s); the fault was in the edit, not its location.
        retry_hint = (
            "\nA previous fix attempt for the SAME file(s) failed for the reason below. The target "
            "file was NOT wrong — do not switch files; produce a corrected fix for the same "
            f"location:\n{str(error_context)[:2000]}\n"
        )
    # Prompt asking the LLM for the relevant files as a JSON array.
    prompt = (
        f"Issue Description: {issue_body}\n\n"
        f"Repository File List:\n{file_list_str}\n"
        f"{retry_hint}\n"
        "Identify which files are most likely relevant to fixing this issue. "
        "Return ONLY a JSON array of file paths: [\"path/to/file1\", \"path/to/file2\"]"
    )
    # Ask a small model and parse the first array of strings in its reply.
    llm_files = []
    try:
        from model_selection import LlmRequirements
        import stage_models
        reqs = LlmRequirements(complexity="small", needs_structured_output=True,
                               min_context_tokens=len(prompt) // 4)
        # Health-check findings need the stronger file-finding models (Settings -> Model policy).
        if stage_models.is_diagnostic(issue_body):
            _cfg = load_config()
            reqs = dataclasses.replace(
                reqs, complexity="medium",
                exclude_models=stage_models.exclusions(_cfg, "diag_identify", reqs.exclude_models))
        res = call_llm(prompt, system_prompt="You are a repository analyzer. Only return a JSON array of paths.",
                       requirements=reqs, lm_task="identify_files", defer_local=True)
        llm_files = _first_json_array_of_strings(res or "") or []
    except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown):
        raise
    except Exception as e:
        # Log the error (quieter for cooldowns).
        if is_llm_cooldown_error(e):
            logger.warning(f"File identification deferred — LLM providers cooling down: {e}")
        else:
            logger.error(f"Error identifying files: {e}", exc_info=True)
        # A grep hit alone is still a usable answer even if the LLM leg failed.
        return _lead(cited, grep_hits)

    # Merge: reviewer-cited files first (retry re-targeting), then grep hits
    # (literal symbol location beats a guess), then any LLM-suggested files not
    # already covered. De-duped, order preserved.
    merged = _lead(cited, grep_hits)
    for f in (llm_files or []):
        if isinstance(f, str) and f not in merged:
            merged.append(f)
    return merged


# Exit codes and message markers used to report sandbox failures (not test failures).
SANDBOX_UNAVAILABLE_RC = 127
SANDBOX_TIMEOUT_RC = 124
_SANDBOX_UNAVAILABLE_MARKER = "No sandbox backend available"
_SANDBOX_TIMEOUT_MARKER = "Sandbox timed out"


def _test_failure_headline(output, max_ids=5):
    """One-line summary of a failed test run, for the first line of the log entry.

    The log scanner only reads the line that carries the ERROR prefix. A pytest
    run puts its failures hundreds of lines below that line, after the progress
    dots, so the scanner saw "failed:" with nothing after it. This summary lists
    the failing test ids, the pytest totals and the component line."""
    lines = [ln.strip() for ln in (output or "").splitlines() if ln.strip()]
    failed = [ln.split(" - ")[0].split(" ", 1)[1] for ln in lines
              if ln.startswith(("FAILED ", "ERROR "))]
    # Cargo-shaped input is handled by the cargo branch below; its totals line
    # ("test result: FAILED. ... finished in 0.12s") would otherwise match the
    # pytest totals regex and be counted twice. pytest lines never start with
    # "test result:", so this exclusion cannot change pytest-shaped output.
    totals = [ln.strip("= ") for ln in lines
              if re.search(r"\d+ (failed|error|errors)\b", ln) and " in " in ln
              and not ln.startswith("test result:")]
    # Cargo branch: libtest prints "test <name> ... FAILED" per failure and a
    # "test result: ..." totals line; neither starts with "FAILED "/"ERROR ",
    # so pytest-shaped input is untouched by these two lists.
    cargo_failed = []
    for ln in lines:
        m = re.match(r"test (.+?)(?: \.\.\.)? FAILED$", ln)
        if m:
            cargo_failed.append(m.group(1))
    cargo_totals = [ln for ln in lines if ln.startswith("test result:")]
    parts = []
    if failed:
        more = f" (+{len(failed) - max_ids} more)" if len(failed) > max_ids else ""
        parts.append("failing: " + ", ".join(failed[:max_ids]) + more)
    elif cargo_failed:
        more = f" (+{len(cargo_failed) - max_ids} more)" if len(cargo_failed) > max_ids else ""
        parts.append("failing: " + ", ".join(cargo_failed[:max_ids]) + more)
    parts += totals
    parts += cargo_totals
    parts += [ln for ln in lines if ln.startswith("failing components:")]
    if not parts and lines:
        parts.append(lines[-1])
    return "; ".join(parts) or "no output"


def _sandbox_infra_failure(result):
    """True when the sandbox itself failed, rather than the repository's tests.

    Two cases: no backend was present (the command never ran), or the run blew
    its wall-clock budget. Neither must be reported to the fixer as a failing
    test -- no code change would make either pass, so feeding it back as an
    error context just sends the model chasing a phantom defect and burns the
    remediation budget."""
    # Exit code and error text of the run.
    rc = getattr(result, "returncode", None)
    err = getattr(result, "stderr", "") or ""
    # Match the exit code together with its marker text.
    return ((rc == SANDBOX_UNAVAILABLE_RC and _SANDBOX_UNAVAILABLE_MARKER in err)
            or (rc == SANDBOX_TIMEOUT_RC and _SANDBOX_TIMEOUT_MARKER in err))


# verify_fix and prepare_environment report an unusable sandbox by prefixing
# their message with this marker, rather than by raising. Raising would be the
# obvious design, but every caller of these two functions runs them inside a
# broad `except Exception` that records the attempt as a generic code error --
# and "error" is a REPLAYABLE failure kind, so a sandbox outage would come back
# on a later run as "a verified finding about the CODE". A sentinel in the
# return value keeps the existing (bool, str) contract and cannot crash a
# caller that has not been taught about it.
VERIFICATION_INFRA_PREFIX = "Verification infrastructure unavailable:"


def is_verification_infra_failure(message):
    """True when a verify_fix/prepare_environment message reports a broken
    sandbox rather than a broken repository."""
    # The message starts with the infrastructure prefix.
    return bool(message) and str(message).startswith(VERIFICATION_INFRA_PREFIX)


def _exclude_sandbox_venv(repo_path):
    """Keeps sandbox scaffolding out of commits.

    The fixer stages with `git add -A`, so a venv or an lm core checkout
    created inside the repo would be committed wholesale. Writing to
    .git/info/exclude (rather than .gitignore) keeps the working tree clean —
    it never shows up in a diff, and it also keeps both directories out of
    `git status`, so discard_verification_artifacts does not try to remove
    them between the install and the test run."""
    try:
        # Read the repo's local exclude file (creating its folder if needed).
        exclude = os.path.join(repo_path, ".git", "info", "exclude")
        os.makedirs(os.path.dirname(exclude), exist_ok=True)
        existing = ""
        if os.path.exists(exclude):
            with open(exclude, "r") as f:
                existing = f.read()
        # Append an entry for the venv and _lm folders if not already listed.
        present = existing.split()
        for name in (SANDBOX_VENV_DIRNAME, SPOKE_CORE_DIRNAME, SMOKE_HELPERS_DIRNAME):
            entry = f"/{name}/"
            if entry not in present:
                with open(exclude, "a") as f:
                    f.write(f"\n{entry}\n")
                present.append(entry)
    # Failure is only logged; it does not stop verification.
    except Exception as e:
        logger.warning(f"Could not exclude {SANDBOX_VENV_DIRNAME} from git: {e}")


def _worktree_state(repo_path):
    """Porcelain status as a {path: code} map, or None if it cannot be read.

    Uses -z: the default porcelain output quotes and escapes paths containing
    spaces or non-ASCII, and renders a rename as `old -> new`, so naive
    `line[3:]` slicing yields a path that does not exist on disk. With -z each
    record is NUL-terminated and never quoted; a rename/copy record carries a
    second NUL-terminated field (the source), which is consumed and ignored."""
    import subprocess
    # Ask git for NUL-separated porcelain status; failure gives None.
    try:
        out = subprocess.run(["git", "-C", repo_path, "status", "--porcelain", "-z"],
                             capture_output=True, text=True, timeout=120)
        if out.returncode != 0:
            return None
        # Parse each record into path -> two-letter status code.
        records = out.stdout.split("\0")
        state = {}
        i = 0
        while i < len(records):
            record = records[i]
            i += 1
            # Skip empty or too-short records.
            if len(record) < 4:
                continue
            code, path = record[:2], record[3:]
            if code[0] in ("R", "C") or code[1] in ("R", "C"):
                i += 1  # the following record is the rename/copy source
            # Record the path and its status.
            if path:
                state[path] = code
        return state
    except Exception as e:
        logger.warning(f"Could not read worktree state for {repo_path}: {e}")
        return None


def discard_verification_artifacts(repo_path, before):
    """Reverts files that the TEST RUN touched, leaving the fix itself intact.

    Repository suites write into their own tree (lm's agent tests rewrite
    pxmx_agent_cache.json, and pytest leaves __pycache__ behind). The fixer
    stages with `git add -A` AFTER verification, so without this those
    artifacts get committed into the PR as though they were part of the fix —
    turning a one-line change into a noisy diff the review panel then rejects.

    Only paths that were clean before verification are reverted, so the fix's
    own modifications are never touched."""
    import shutil
    import subprocess
    # No usable before/after status: nothing to compare.
    if before is None:
        return
    after = _worktree_state(repo_path)
    if after is None:
        return
    # Look at every path that is dirty now but was clean before verification.
    root = os.path.realpath(repo_path)
    for path, code in sorted(after.items()):
        if path in before:
            continue
        full = os.path.realpath(os.path.join(repo_path, path))
        # Never step outside the repo, and never delete the repo itself.
        if full == root or not full.startswith(root + os.sep):
            continue
        # Delete new untracked files/folders; restore modified tracked files from git.
        try:
            if code.strip() == "??":
                if os.path.isdir(full):
                    shutil.rmtree(full)
                elif os.path.exists(full):
                    os.remove(full)
            else:
                subprocess.run(["git", "-C", repo_path, "checkout", "--", path],
                               capture_output=True, text=True, timeout=60)
            logger.info(f"Discarded verification artifact: {path}")
        except Exception as e:
            logger.warning(f"Could not discard verification artifact {path}: {e}")


def _python_requirement_files(repo_path):
    """Every requirements*.txt in the repo, repo-relative and sorted.

    Requirements are NOT always at the repo root: several fleet repos (lm most
    of all) declare them per component and have no root file at all. Looking
    only at the root would classify such a repo as "not Python" and install
    nothing, so every test module would fail to import and verification would
    fail for reasons unrelated to the fix."""
    # Folders not worth scanning.
    found = []
    skip = {".git", "node_modules", "venv", ".venv", "__pycache__",
            SANDBOX_VENV_DIRNAME, SPOKE_CORE_DIRNAME, SMOKE_HELPERS_DIRNAME}
    # Collect every requirements*.txt file in the repo.
    try:
        for root, dirs, names in os.walk(repo_path):
            dirs[:] = [d for d in dirs if d not in skip]
            for n in names:
                if n.startswith("requirements") and n.endswith(".txt"):
                    found.append(os.path.relpath(os.path.join(root, n), repo_path))
    except Exception as e:
        logger.warning(f"Could not scan {repo_path} for requirements files: {e}")
    # Return them in a stable order.
    return sorted(found)


def _smoke_available(repo_path):
    """True when verify_fix can run the fleet smoke test: the repo has a CI
    workflow to read and prepare_environment fetched the script."""
    return (os.path.isfile(os.path.join(repo_path, SMOKE_CI_FILE))
            and os.path.isfile(os.path.join(repo_path, SMOKE_HELPERS_DIRNAME, SMOKE_SCRIPT)))


def _smoke_command(*flags):
    """The sandboxed smoke.sh invocation. Fleet rules are skipped because AB
    already gates the change on them in-process (fleet_checks.gate), and fetch
    because the sandbox has no git credential. The venv is the sandbox's own."""
    return (f'SMOKE_HELPERS="$PWD/{SMOKE_HELPERS_DIRNAME}/.github" '
            f'SMOKE_VENV="$PWD/{SANDBOX_VENV_DIRNAME}" '
            f"bash {SMOKE_HELPERS_DIRNAME}/{SMOKE_SCRIPT} --no-fleet-rules --no-fetch"
            + "".join(f" {f}" for f in flags))


def prepare_environment(repo_path):
    """Installs dependencies in the sandbox.

    Returns None on success, or a VERIFICATION_INFRA_PREFIX message when the
    sandbox itself is unusable or the MANDATORY Python test-runner install
    failed. Optional bootstrap steps (npm/go/make, and each individual
    requirements file) stay best-effort: many fleet repos have a Makefile with
    no `install` target, and treating that as fatal would abort fix attempts
    that previously succeeded."""
    # Files at the repo root, the venv name, and keep the venv out of git.
    import shlex
    logger.info("Preparing environment (installing dependencies)...")
    files = os.listdir(repo_path)
    venv = SANDBOX_VENV_DIRNAME
    _exclude_sandbox_venv(repo_path)

    # Spoke repos need the lm core checked out (sparse, shallow) as their CI does.
    # .github too: ab's CI checks it out for its tests of lm's reusable
    # workflows, which otherwise skip; the other spokes never read it.
    if _needs_spoke_core(repo_path):
        logger.info("Repo imports BaseSpoke but does not contain it; "
                    "checking out lm core into %s (as its CI does)..." % SPOKE_CORE_DIRNAME)
        # rm -rf first: a clone killed mid-flight leaves a partial _lm, and
        # git clone refuses a non-empty destination, so without this a repo
        # interrupted once can never be provisioned again.
        clone = (f"rm -rf {SPOKE_CORE_DIRNAME} && "
                 f"git clone --depth 1 --filter=blob:none --sparse {SPOKE_CORE_URL} "
                 f"{SPOKE_CORE_DIRNAME} && "
                 f"git -C {SPOKE_CORE_DIRNAME} sparse-checkout set core .github")
        # A transient network fault must not kill an otherwise good fix: the
        # clone is small and idempotent, so retry it a bounded number of
        # times before declaring the infrastructure unavailable (#1200).
        provisioned, result = False, None
        for attempt in range(1, SPOKE_CORE_RETRIES + 1):
            result = run_sandboxed_command(clone, repo_path, network=True,
                                           timeout=SANDBOX_INSTALL_TIMEOUT)
            # A broken sandbox will not heal on a retry; stop at once.
            if _sandbox_infra_failure(result):
                return f"{VERIFICATION_INFRA_PREFIX} {result.stderr}"
            # rc 0 with the module still missing counts as a failed attempt
            # too: without BaseSpoke every test module fails to import, which
            # the model would chase as a code defect that is not in the diff.
            if result.returncode == 0 and _spoke_core_ready(repo_path):
                provisioned = True
                break
            logger.warning("lm core checkout attempt %d/%d failed (rc %s): %s",
                           attempt, SPOKE_CORE_RETRIES, result.returncode,
                           (result.stderr or result.stdout or "").strip()[-500:])
        if not provisioned:
            # The primary clone with --filter=blob:none may fail on servers
            # that do not support partial clones (git 2.19+ / server-side
            # uploadpackfilter capability).  Fall back to a regular clone.
            fallback = (f"rm -rf {SPOKE_CORE_DIRNAME} && "
                        f"git clone --depth 1 --sparse {SPOKE_CORE_URL} "
                        f"{SPOKE_CORE_DIRNAME} && "
                        f"git -C {SPOKE_CORE_DIRNAME} sparse-checkout set core .github")
            result = run_sandboxed_command(fallback, repo_path, network=True,
                                           timeout=SANDBOX_INSTALL_TIMEOUT)
            if _sandbox_infra_failure(result):
                return f"{VERIFICATION_INFRA_PREFIX} {result.stderr}"
            if result.returncode == 0 and _spoke_core_ready(repo_path):
                provisioned = True
            else:
                logger.warning("lm core fallback clone also failed (rc %s): %s",
                               result.returncode,
                               (result.stderr or result.stdout or "").strip()[-500:])
        if not provisioned:
            # Without BaseSpoke every test module fails to import, so the whole
            # suite errors at collection -- reported to the model as a code
            # defect that is not in the diff.
            detail = (result.stderr or result.stdout or "").strip()[-2000:]
            return (f"{VERIFICATION_INFRA_PREFIX} could not check out the lm core dependency "
                    f"(after {SPOKE_CORE_RETRIES} primary attempts + 1 fallback, "
                    f"rc {result.returncode}): {detail}")

    # The fleet smoke test, for repos with a CI workflow. Re-fetched every
    # time so a fix is tested with the current script. Best-effort: without it
    # verify_fix falls back to its detected test command.
    if os.path.isfile(os.path.join(repo_path, SMOKE_CI_FILE)):
        d = SMOKE_HELPERS_DIRNAME
        fetch = (f"rm -rf {d} && git clone -q --depth 1 --filter=blob:none --sparse "
                 f"-b {SMOKE_LM_REF} {SPOKE_CORE_URL} {d} && "
                 f"git -C {d} sparse-checkout set .github")
        result = run_sandboxed_command(fetch, repo_path, network=True,
                                       timeout=SANDBOX_INSTALL_TIMEOUT)
        if _sandbox_infra_failure(result):
            return f"{VERIFICATION_INFRA_PREFIX} {result.stderr}"
        if result.returncode != 0:
            logger.warning("Could not fetch the fleet smoke test (rc %s); verify_fix will "
                           "use the detected test command: %s", result.returncode,
                           (result.stderr or result.stdout or "").strip()[-500:])

    # All requirements files in the repo.
    reqs = _python_requirement_files(repo_path)

    def _optional(command, label):
        """Run an optional install step; only a sandbox failure is returned as an error."""
        # Run the step with network access and the install timeout.
        result = run_sandboxed_command(command, repo_path, network=True,
                                       timeout=SANDBOX_INSTALL_TIMEOUT)
        if _sandbox_infra_failure(result):
            return f"{VERIFICATION_INFRA_PREFIX} {result.stderr}"
        # Other failures are logged and ignored.
        if result.returncode != 0:
            logger.warning(f"{label} exited {result.returncode}; continuing (best-effort).")
        return None

    # Choose the install steps based on the project type.
    if "package.json" in files:
        logger.info("Detected Node.js project. Running npm install...")
        return _optional("npm install", "npm install")
    elif reqs or "pyproject.toml" in files:
        # The sandbox rootfs is read-only, so dependencies cannot be installed
        # into the system interpreter; they go into a venv inside the repo,
        # which is the one writable location and is also put on PATH for the
        # later test run.
        logger.info(f"Detected Python project ({len(reqs)} requirements file(s)). "
                    "Building sandbox venv...")
        import shutil
        # Every pip invocation goes through `python3 -m pip`, never the venv's
        # bin/pip console script: a failed self-upgrade can leave that script
        # half-uninstalled ("ERROR: Failed to restore .../bin/pip", rc 126 --
        # issue #1190) and a broken console script would then block every
        # later step of the chain.
        py = f"{venv}/bin/python3"
        # Every pip invocation carries --no-cache-dir: the sandbox sets
        # HOME=/tmp, a size-limited tmpfs, and pip otherwise writes its
        # download/build cache there -- a cold install of a multi-component
        # repo (lm has eleven requirements files) can fill it and fail the
        # whole chain with "[Errno 28] No space left on device" (#1196).
        # The cache only speeds up repeat installs inside one sandbox run,
        # which never happens: the venv is rebuilt from scratch on failure.
        # The pip upgrade is best-effort: it only speeds up modern pyproject
        # builds, and a failed self-uninstall is exactly what corrupts the venv.
        steps = [f"python3 -m venv {venv}",
                 f"{py} -m pip install --no-cache-dir --upgrade pip || true"]
        for req in reqs:
            # Non-fatal, as in CI: a transient index failure must not gate the
            # merge, while a genuinely missing import still fails the tests.
            steps.append(f"{py} -m pip install --no-cache-dir -r {shlex.quote(req)} || true")
        if "pyproject.toml" in files:
            steps.append(f"{py} -m pip install --no-cache-dir . || true")
        # verify_fix runs pytest; install it explicitly so verification cannot
        # fail merely because the repo does not pin its own test runner.
        steps.append(f"{py} -m pip install --no-cache-dir pytest pytest-timeout")
        # Run the whole chain in the sandbox.
        chain = " && ".join(steps)
        result = run_sandboxed_command(chain, repo_path, network=True,
                                       timeout=SANDBOX_INSTALL_TIMEOUT)
        # Sandbox failure stops preparation.
        if _sandbox_infra_failure(result):
            return f"{VERIFICATION_INFRA_PREFIX} {result.stderr}"
        if result.returncode != 0:
            # A corrupted venv (a failed pip self-upgrade once left bin/pip
            # non-executable, rc 126) can poison the entire chain. Rebuild the
            # venv from scratch once before declaring the sandbox unusable.
            logger.warning("Sandbox venv build failed (rc %s); rebuilding it once: %s",
                           result.returncode,
                           (result.stderr or result.stdout or "").strip()[-500:])
            shutil.rmtree(os.path.join(repo_path, venv), ignore_errors=True)
            result = run_sandboxed_command(chain, repo_path, network=True,
                                           timeout=SANDBOX_INSTALL_TIMEOUT)
        if result.returncode != 0:
            # This chain is `&&`-joined and ends with the pytest install, so a
            # non-zero rc means the venv or the test runner is missing. Letting
            # that through produces a "pytest: not found" test failure that gets
            # reported to the model as a code defect -- the exact phantom this
            # classification exists to prevent.
            detail = (result.stderr or result.stdout or "").strip()[-2000:]
            return (f"{VERIFICATION_INFRA_PREFIX} could not build the sandbox venv or install "
                    f"the test runner (rc {result.returncode}): {detail}")
        if _smoke_available(repo_path):
            # The smoke test's own setup: the extra pip packages its ci.yml
            # installs (pytest-asyncio, websockets, ruff ...), into the same
            # venv, under the install timeout rather than the test one.
            result = run_sandboxed_command(_smoke_command("--setup-only"), repo_path,
                                           network=True, timeout=SANDBOX_INSTALL_TIMEOUT)
            if _sandbox_infra_failure(result) or result.returncode != 0:
                detail = (result.stderr or result.stdout or "").strip()[-2000:]
                return (f"{VERIFICATION_INFRA_PREFIX} smoke test setup failed "
                        f"(rc {result.returncode}): {detail}")
        return None
    # Go and Makefile projects: best-effort installs.
    elif "go.mod" in files:
        logger.info("Detected Go project. Running go mod download...")
        return _optional("go mod download", "go mod download")
    elif "Makefile" in files:
        logger.info("Detected Makefile. Attempting 'make install'...")
        return _optional("make install", "make install")
    else:
        logger.info("No known dependency file detected. Skipping installation.")
    return None



# ── Review-panel tool access (fetch_repo_file) ──────────────────────────────
# The panel is normally fed only a diff/patch, which can be truncated or
# simply not show a referenced symbol's definition (it lives outside the
# changed hunk). Rather than reject on "can't verify" — the exact failure
# mode that produced a false-negative Reject on cs#65 — a reviewer can call
# this tool to pull the ACTUAL file content from the commit being reviewed
# and settle the question. Read-only, scoped to the SAME repo/commit already
# under review: this is the same content a human reviewer sees browsing the
# repo on GitHub, not a broader system-state probe — contrast chat.py's
# CHAT_TOOLS, which redact results (_sanitize_tool_result there) because they
# CAN reach other tenants'/system state a single source file never does.
#
# Only wired up when the caller passes repo+head_sha (i.e. pr_review.py's PR
# pre-review path). Every other review_fix caller (the bot-fix pipeline,
# which has no GitHub repo/commit context) is completely unaffected — falls
# through to the exact prior single-turn call, unchanged.
_REVIEW_TOOLS = [
    {"type": "function", "function": {
        "name": "fetch_repo_file",
        "description": "Fetch the content of a file from this repo at the "
                        "commit being reviewed. Use this when the diff doesn't "
                        "show whether a referenced symbol (function, route, "
                        "constant) actually exists, or when the diff was "
                        "truncated and you need more of a file than you were "
                        "shown. Do not guess or default to rejecting when a "
                        "tool call would settle it — but don't call this for "
                        "every trivial PR either; most reviews don't need it. "
                        "Large files are capped, so for anything big pass "
                        "`pattern` to get the regions around a symbol instead "
                        "of just the start of the file. The reply includes "
                        "`total_lines` so you can tell how much you were shown.",
        "parameters": {"type": "object",
                       "properties": {"path": {"type": "string",
                                                "description": "repo-relative file path"},
                                      "pattern": {"type": "string",
                                                  "description": "optional literal substring "
                                                  "(e.g. a function name) — returns the lines "
                                                  "around each occurrence rather than the "
                                                  "truncated head of the file"}},
                       "required": ["path"]},
    }},
]
_REVIEW_TOOL_MAX_ITER = 7  # >= _REVIEW_TOOL_MAX_FILES + 1, so the file budget below is actually
                           # reachable: at 3 a reviewer fetching one file per turn ran out of turns
                           # after 2 files and never got to answer. The wrap-up turn at the end of
                           # _run_reviewer_turn bounds the cost of raising this to one extra call.
# Most files one reviewer may fetch, and the most characters returned per file.
_REVIEW_TOOL_MAX_FILES = 5
_REVIEW_FILE_MAX_CHARS = 20000
# Total characters of inline "FULL FILE" context embedded up front. The old
# build embedded up to _REVIEW_TOOL_MAX_FILES whole files at _REVIEW_FILE_MAX_CHARS
# each (~100k chars / ~25k tokens) on top of a 60k-char diff, so a review
# conversation could reach ~40k tokens — past the size at which the local pool
# model (qwen4) degenerates into 18-140 char stub replies on the multi-turn
# review format (measured 2026-12-13: 28k-token prompt -> 18 chars, 38k -> 140).
# This cap keeps the inline context inside the model's working envelope; the
# fetch_repo_file tool still covers genuinely out-of-context questions.
_REVIEW_CONTEXT_MAX_CHARS = 24000
# Total characters of the ENTIRE reviewer prompt (issue + diff + rules + inline
# context). The two caps above are applied independently and nothing bounded
# their sum, so a working-tree review could stack a large diff on a full inline
# context and push the local pool model past its ~24k-token stub threshold
# (measured 2026-12-14: a 24276-token prompt returned a 128-char stub, wedging
# the review panel — lm:2463/2477). LM review seats size their inline context
# to what is left of this budget after the prompt.
_REVIEW_TOTAL_MAX_CHARS = 72000

# Model-aware caps for reasoning models with low stub thresholds.
# deepseek-r1:70b and similar reasoning models degenerate at ~5K tokens (measured
# 2026-12-19: 4957-token prompt -> 84-char stub), far below qwen4's ~24-28K threshold.
# These tighter caps keep reasoning-model reviews within their working envelope.
_REASONING_MODEL_CONTEXT_MAX_CHARS = 16000
_REASONING_MODEL_TOTAL_MAX_CHARS = 20000


def _is_reasoning_model_with_low_threshold(model_name):
    """Detect reasoning models that stub at ~5K tokens vs qwen4's ~24-28K.

    deepseek-r1 and similar reasoning models degenerate into stub replies when
    the tool-blob review format prompt exceeds ~5K tokens, far below the
    ~24-28K threshold measured for qwen4. This function identifies those models
    so we can apply tighter caps.

    Args:
        model_name: The model name (e.g., "deepseek-r1:70b", "qwen4:35b-a3b")

    Returns:
        True if this is a reasoning model with a low stub threshold (~5K tokens),
        False otherwise (including qwen4, gemma, and non-reasoning models).
    """
    if not model_name:
        return False
    model_lower = model_name.lower()
    # deepseek-r1 is the primary reasoning model with low threshold
    if "deepseek-r1" in model_lower:
        return True
    # Other reasoning models may have similar issues (extend as needed)
    if "reasoning" in model_lower and "deepseek" in model_lower:
        return True
    return False


def _get_review_caps_for_model(model_name, candidate=None):
    """Return (context_max_chars, total_max_chars) appropriate for this reviewer.

    Reasoning models like deepseek-r1:70b stub at ~5K tokens and need much
    tighter caps than qwen4's ~24-28K threshold. ``model_name`` classifies cloud
    and claude_cli reviewers directly. An LM seat's ``model`` is an alias
    (``lm:<task>``) that never names the serving model, so when a ``candidate``
    is given its ``label`` is consulted too: a DeepSeek-backed seat needs the
    tight caps even though its alias does not contain "deepseek". (The
    ``review_deep`` seat was DeepSeek-backed until deepseek was dropped on
    2026-12-23; it is Qwen-backed now and takes the normal caps.) Keying off the
    alias alone once handed a reasoning seat the loose qwen4 caps, the prompt
    overshot its ~5K-token working envelope, the reviewer stubbed, and the panel
    wedged in an endless local_reviewer_failed retry (lm:2203).

    Args:
        model_name: The model name (e.g., "deepseek-r1:70b", "qwen4:35b-a3b",
            or an LM seat alias such as "lm:review_deep").
        candidate: Optional review-candidate dict whose ``label`` carries the
            serving vendor for LM seats. Absent for bare model-name callers
            (and the unit tests that pin the model-name behaviour).

    Returns:
        Tuple of (context_max_chars, total_max_chars) for this reviewer.
    """
    candidate = candidate or {}
    label = str(candidate.get("label") or "")
    # Only a DeepSeek-backed seat (by label) needs the tight reasoning caps.
    # The review_deep seat is now Qwen-backed, so it takes the normal caps.
    seat_is_low_threshold = "deepseek" in label.lower()
    if _is_reasoning_model_with_low_threshold(model_name) or seat_is_low_threshold:
        return (_REASONING_MODEL_CONTEXT_MAX_CHARS, _REASONING_MODEL_TOTAL_MAX_CHARS)
    return (_REVIEW_CONTEXT_MAX_CHARS, _REVIEW_TOTAL_MAX_CHARS)
# The reviewer's required output shape (confidence/verdict/critique) — passed
# as claude_cli's --json-schema so the CLI itself validates + pre-parses the
# response (structured_output) instead of the caller regex-extracting a
# {...} blob from freeform text, which is where claude_cli's "JSON parse
# failed (Extra data: ...)" errors came from (stray prose/markdown fences
# around the JSON). Other providers are unaffected — this is only consumed
# by _request_claude_cli via call_llm's json_schema= kwarg.
_REVIEWER_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "confidence": {"type": "number", "description": "0.0-1.0"},
        "verdict": {"type": "string", "enum": ["Approve", "Reject"]},
        "critique": {"type": "string"},
    },
    "required": ["confidence", "verdict", "critique"],
}
# apply_ai_fix's required output shape — same --json-schema treatment as the
# reviewer, for the same reason (claude_cli only; other providers ignore it).
_FIX_GENERATION_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "confidence": {"type": "number", "description": "0.0-1.0"},
        "edits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "description": "repo-relative path"},
                    "search": {"type": "string", "description": "exact substring to find"},
                    "function": {"type": "string",
                                 "description": "instead of search: a Python function name or Class.name; replace is then its whole new def"},
                    "replace": {"type": "string", "description": "its replacement"},
                },
                "required": ["file", "replace"],
            },
        },
        # Optional: full contents of NEW files only (path -> complete text).
        "fixes": {
            "type": "object",
            "description": "optional: NEW files only, repo-relative path -> complete file content",
            "additionalProperties": {"type": "string"},
        },
    },
    "required": ["confidence", "edits"],
}
# Some local models emit a tool call as "<tool_call>{...}</tool_call>" TEXT
# instead of the structured tool_calls field (the same shape chat.py's agent
# loop already guards against). Kept as its own minimal copy rather than an
# import from chat.py, to keep this change isolated to the review path.
_REVIEW_TOOLCALL_TAG_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)


def _parse_review_text_tool_calls(text):
    """Pull <tool_call>{...}</tool_call> blocks out of a reply's text.

    Returns (remaining text, list of tool calls in the structured tool_calls shape).
    """
    # No tags: the text is unchanged and there are no calls.
    if not text or "<tool_call>" not in text:
        return text, []
    # Parse each tag's JSON; skip ones that do not parse.
    calls = []
    for m in _REVIEW_TOOLCALL_TAG_RE.finditer(text):
        try:
            obj = json.loads(m.group(1))
        except Exception:  # noqa: BLE001
            continue
        # Accept the name/arguments either at the top level or under "function".
        fn = obj.get("function") if isinstance(obj.get("function"), dict) else {}
        name = obj.get("name") or fn.get("name")
        args = obj.get("arguments") or fn.get("arguments") or {}
        if name:
            calls.append({"function": {"name": name, "arguments": args}})
    # Return the text with the tags removed, and the calls.
    return _REVIEW_TOOLCALL_TAG_RE.sub("", text).strip(), calls


def _repo_file_text(repo, head_sha, path, checkout_path=None):
    """Resolve one file's text for the reviewer. Returns (text, error) — exactly
    one is None.

    Order matters, and it is LOCAL-FIRST on purpose:

      1. ``checkout_path`` — the on-disk clone AppBuilder already has (the fix
         pipeline works in one; the PR pre-review path clones at head_sha via
         _ensure_review_checkout). Reading here has no size ceiling and costs
         no API call.
      2. Contents API — the fallback when no checkout could be arranged.
      3. Git Blobs API — because the Contents API REFUSES to inline any file
         over 1MB: it returns ``encoding: "none"`` with an empty ``content``,
         so PyGithub's decoded_content raises "unsupported encoding: none".
         That is what made every fix attempt on lm's WebUI/main.js (1.99MB)
         impossible — the reviewer got "no fetchable content", never saw the
         file, and the model invented search anchors that could not match.
         The Blobs API has no such limit (100MB), so it recovers the exact
         case the Contents API drops.
    """
    # 1. Read from the local checkout if the file is there (path kept inside the checkout).
    if checkout_path and os.path.isdir(checkout_path):
        full = _safe_repo_target(checkout_path, path, what="read file")
        if full and os.path.isfile(full):
            try:
                with open(full, encoding="utf-8") as fh:
                    return fh.read(), None
            except UnicodeDecodeError:
                return None, f"{path} is not valid UTF-8 (binary file?)"
            except Exception as e:  # noqa: BLE001 — fall through to the API
                logger.info("review file read from checkout failed for %r (%s) — trying API",
                            path, e)
    # 2. No checkout and no API: give up.
    if repo is None:
        return None, f"{path} not found in the local checkout (and no API access)"
    # Fetch via the Contents API at the reviewed commit.
    try:
        c = repo.get_contents(path, ref=head_sha)
    except Exception as e:  # noqa: BLE001
        return None, f"could not fetch {path}@{head_sha}: {e}"
    # Decode the content; files over 1MB fail here.
    raw = None
    try:
        raw = c.decoded_content
    except Exception:  # noqa: BLE001 — the >1MB "unsupported encoding: none" case
        raw = None
    # 3. Fall back to the Git Blobs API using the file's blob sha.
    if raw is None:
        sha = getattr(c, "sha", None)
        if not sha:
            return None, f"{path} has no fetchable content (directory or binary?)"
        try:
            blob = repo.get_git_blob(sha)
            raw = base64.b64decode(blob.content or "")
        except Exception as e:  # noqa: BLE001
            return None, f"{path} has no fetchable content ({e})"
    # Return the text, or an error for non-UTF-8 files.
    try:
        return raw.decode("utf-8"), None
    except UnicodeDecodeError:
        return None, f"{path} is not valid UTF-8 (binary file?)"


def _fetch_repo_file_for_review(repo, head_sha, path, checkout_path=None, pattern=None):
    """Executor for fetch_repo_file — read-only, bounded, never raises (a bad
    path/binary/oversized file degrades to an {"error": ...} the reviewer can
    react to instead of crashing the panel turn).

    ``pattern`` exists because head-truncation is useless on a genuinely large
    file: capped at _REVIEW_FILE_MAX_CHARS, a 1.99MB/30k-line file returns its
    first ~1%, so a reviewer asking about a symbol at line 1669 was shown
    nothing relevant and had to guess. With a pattern, the reviewer gets the
    windows AROUND each match instead of the head, which is what makes an
    exact, copyable search anchor available at all.
    """
    # Read the file; errors are returned to the reviewer.
    text, err = _repo_file_text(repo, head_sha, path, checkout_path)
    if err:
        return {"error": err}
    # Line count, so the reviewer knows how much it was shown.
    total_lines = text.count("\n") + 1
    # With a pattern: return the regions around each match, or an error if none.
    if pattern:
        windows = _targeted_file_context(text, [pattern], _REVIEW_FILE_MAX_CHARS)
        if windows is None:
            return {"path": path, "pattern": pattern, "total_lines": total_lines,
                    "matches": 0,
                    "error": f"pattern {pattern!r} not found in {path} "
                             f"({total_lines} lines) — it does not appear in this file"}
        return {"path": path, "pattern": pattern, "total_lines": total_lines,
                "content": windows, "windowed": True}
    # Without a pattern: return the start of the file, capped in size.
    return {"path": path, "total_lines": total_lines,
            "content": _trunc(text, _REVIEW_FILE_MAX_CHARS),
            "truncated": len(text) > _REVIEW_FILE_MAX_CHARS}


# Path from a git-style "diff --git a/X b/X" header.
_DIFF_FILE_HEADER_RE = re.compile(r'^diff --git a/(\S+) b/\S+', re.MULTILINE)
# pr_review._pr_diff_text does NOT emit `diff --git` headers -- it assembles the
# panel's view as "--- <filename>" + GitHub's per-file `patch`. Matching only the
# git form meant _full_file_context found ZERO paths for every PR pre-review, so
# the "hand the reviewer the touched files up front" mitigation was silently dead
# on exactly the path it was written for. A claude_cli reviewer is also excluded
# from fetch_repo_file and gets no checkout, so it was left with no file access at
# all and said so in its critique ("I could not fetch any files"), parking those
# reviews in the 0.85-0.895 band just under the auto-merge threshold.
#
# `a/` is excluded so a real unified-diff "--- a/foo" header falls to the git
# pattern above rather than being captured with a bogus leading directory.
_PLAIN_FILE_HEADER_RE = re.compile(r'^--- (?!a/)([^\s/][^\s]*)$', re.MULTILINE)


def _diff_context_paths(prompt, limit):
    """Ordered, de-duplicated file paths named by either header style.

    Permissive on purpose: a false positive costs one skipped fetch (callers
    swallow the failure) whereas a miss costs the reviewer its file context.
    """
    # Paths found, and those already seen.
    paths, seen = [], set()
    # Collect paths from both header styles, without duplicates, up to the limit.
    for pat in (_DIFF_FILE_HEADER_RE, _PLAIN_FILE_HEADER_RE):
        for p in pat.findall(prompt or ""):
            if p not in seen:
                seen.add(p)
                paths.append(p)
    return paths[:limit]


def _full_file_context(repo, head_sha, prompt, can_fetch_itself, checkout_path=None,
                       context_budget=None, model_name=None):
    """Full text of the files this diff touches, as a prompt addendum ("" if none).

    Reviewers overwhelmingly reject on one question: "does this symbol exist /
    is this module already imported above the hunk?" The diff alone cannot
    answer it, so handing the reviewer the touched files up front removes the
    single largest source of unverifiable-therefore-Reject verdicts.

    Best-effort by construction — a file that can't be fetched is skipped, never
    raised, because a review must not fail over missing context."""
    # Issue reviews use the proposed working tree even without a GitHub ref.
    if not checkout_path and (repo is None or head_sha is None):
        return ""
    # Fetch each touched file (up to the file limit); failures are skipped.
    paths = _diff_context_paths(prompt, _REVIEW_TOOL_MAX_FILES)
    blocks = []
    used = 0
    omitted = []
    # Effective inline-context cap: model-aware (reasoning models like deepseek-r1
    # stub at ~5K tokens vs qwen4's ~24-28K), or the caller's remaining total
    # budget when it is tighter (LM review seats, which stub past ~24k tokens
    # regardless of how the diff and context stack).
    context_cap, _ = _get_review_caps_for_model(model_name)
    cap = context_cap if context_budget is None else min(context_cap, context_budget)
    for p in paths:
        try:
            out = _fetch_repo_file_for_review(repo, head_sha, p, checkout_path=checkout_path)
        except Exception:  # noqa: BLE001 — context is optional; skip this file
            continue
        if "content" not in out:
            continue
        # Stop embedding whole files once the context budget is spent: the rest
        # are reachable via fetch_repo_file (or are already windowed by pattern).
        # A bounded context beats a complete one that pushes the model past its
        # working envelope into stub replies.
        if used + len(out["content"]) > cap:
            omitted.append(p)
            continue
        blocks.append("\n--- FULL FILE: %s ---\n%s\n" % (p, out["content"]))
        used += len(out["content"])
    # No files fetched: no addendum.
    if not blocks:
        return ""
    # Explain why the files are included (depends on whether the reviewer can fetch itself).
    why = ("this reviewer can't fetch files on its own"
           if not can_fetch_itself else
           "you do NOT need to spend your fetch budget re-reading them")
    addendum = (
        "\n\nThe file(s) below are shown in FULL (not just the diff above) — %s. "
        "Use them to verify whether a referenced symbol exists elsewhere in the "
        "file, an import is already present above the visible diff, etc. Do not "
        "reject or call something 'unverifiable' when the file below would "
        "settle it:\n" % why
    )
    if omitted and can_fetch_itself:
        # Be explicit so a reviewer doesn't treat the missing files as "not there".
        addendum += ("\nNote: %s %s shown in full to keep this review within the "
                     "model's working context. Use fetch_repo_file (with a `pattern` "
                     "argument for large files) to inspect them if a specific "
                     "uncertainty requires it.\n"
                     % ("were omitted" if len(omitted) > 1 else "was omitted",
                        ", ".join(omitted)))
    return addendum + "".join(blocks)


def _run_reviewer_turn(prompt, system_prompt, reviewer_candidate, task_id, repo, head_sha,
                       repo_checkout_path=None):
    """One reviewer's turn. Local seats use bounded JSON tool requests on the
    same host-side review loop; no source is executed on an inference worker.
    With repo+head_sha AND a provider that can actually
    receive `tools=`, runs a bounded tool-calling loop (fetch_repo_file, up to
    _REVIEW_TOOL_MAX_ITER turns / _REVIEW_TOOL_MAX_FILES files) before
    producing final text.

    reviewer_candidate: the exact candidate dict (llm_client._enumerate_
    candidates' shape: key/provider/model/base_url/api_key/rpm/caps) that
    _select_review_panel already picked for this reviewer, dispatched
    directly via llm_client._try_candidate — no re-picking, no failover to a
    different model (a reviewer IS that specific model for this turn, by
    design: diversity across the panel is the picker's job, done once,
    up front, in _select_review_panel). None only for the "no candidates
    configured at all" Default Reviewer fallback, which instead runs a
    plain call_llm (today's normal provider-1-through-4 failover, unpinned).

    claude_cli is a special case — not because it can't use tools at all
    (it can, natively, just not via the generic `tools=` API param every
    OTHER provider consumes), but because that requires an actual local
    checkout its Read/Grep/Glob can see. When ``repo_checkout_path`` is
    given, this runs claude_cli through its OWN native-tool path instead
    (call_llm's enable_native_tools=True — see _request_claude_cli): real
    Read/Grep/Glob/git-log access, scoped to that checkout, plus
    --json-schema (_REVIEWER_JSON_SCHEMA) so the response is pre-validated
    JSON rather than something to regex out of freeform text — the fix for
    claude_cli's "JSON parse failed (Extra data: ...)" errors, which came
    from stray prose/markdown around the JSON in the old single-turn path.

    Without a checkout (repo_checkout_path is None — e.g. the caller
    couldn't clone), claude_cli falls back to the tools-blind path below,
    same as before this existed: telling it about a fetch_repo_file tool it
    has no way to invoke made it try to fake a tool call in prose instead of
    returning clean JSON (ab#730/#731 — the ORIGINAL report of this
    error class), so the tool-primed addendum is only ever added when a
    provider will really see it as a callable tool.

    For that tools-blind fallback, when repo+head_sha ARE available (so the
    files genuinely could be fetched, just not by this provider itself),
    proactively embed the FULL current content of every file the diff
    touches instead of leaving the reviewer stuck with only the diff hunk.
    Without this, a tools-blind reviewer has no way to confirm a referenced
    symbol exists, an import is already present above the visible diff, etc.
    — and reliably produces exactly that class of unverifiable, false-alarm
    finding (confirmed live: AppBuilder's own review of lm#151 flagged "is
    `time` imported" and "does `_all_tenant_ids` exist" as unverifiable from
    the diff — both were actually true, just outside the hunk claude_cli was
    shown). Bounded the same way the tool-calling path is (_REVIEW_TOOL_MAX_FILES
    files, _REVIEW_FILE_MAX_CHARS each) so this can't blow the prompt budget
    on a big PR.

    Returns the reviewer's final text (same plain-string contract call_llm's
    non-tools return already had) so the caller's existing JSON-extraction
    regex needs no changes."""
    # Which provider/model this reviewer is, and whether it is claude_cli.
    provider = (reviewer_candidate or {}).get("provider")
    model = (reviewer_candidate or {}).get("model")
    is_claude_cli = (provider or "").lower().strip() == "claude_cli"
    config = load_config()
    local_adapter = None
    # Local inference drives the same review loop; it cannot execute code on a worker.
    if (provider == "lm" and config.get("LM_REPO_TOOLS", True)
            and (repo_checkout_path or (repo is not None and head_sha is not None))):
        from local_repo_agent import POOL_TOOL_SYSTEM, PoolToolAdapter

        def complete_turn(serialized):
            """Use the pinned local role without retrying completed or unknown jobs."""
            task = reviewer_candidate["lm_task"]
            # Default to free-pool spillover (LM pool + free NIM/OpenRouter) unless explicitly pinned.
            return llm_client.lm_complete(
                task, serialized, POOL_TOOL_SYSTEM,
                {**config, "lm_llm_tasks": {task: task}},
                defer_local=True, response_format="json", request_scope=task_id)

        local_adapter = PoolToolAdapter(complete_turn, review_file_alias=True)

    def _dispatch(messages, tools=None, **kwargs):
        """Run this exact turn: against reviewer_candidate directly (no
        re-picking/failover — llm_client._try_candidate is the picker path's
        own single-candidate executor) when one was resolved, or a plain
        requirements-based call_llm (the picker chooses a strong, large-capable
        reviewer at the lowest available cost) for the no-candidates Default
        Reviewer case."""
        if local_adapter is not None:
            return local_adapter(messages, tools)
        # No pinned candidate: let the picker choose a strong reviewer.
        if reviewer_candidate is None:
            from model_selection import LlmRequirements
            _reqs = LlmRequirements(complexity="large", needs_structured_output=True)
            return call_llm("", messages=messages, tools=tools, task_id=task_id,
                            requirements=_reqs, **kwargs)
        # Otherwise run exactly the pinned candidate; errors are raised to the caller.
        result, err = llm_client._try_candidate(reviewer_candidate, messages, tools, True,
                                                task_id, config, **kwargs)
        if err is not None:
            raise err if isinstance(err, Exception) else Exception(str(err))
        return result

    # With tools disabled/unavailable, retain bounded inline context and local routing.
    if provider == "lm" and local_adapter is None:
        # Candidate-aware caps: an LM seat's "model" is an alias (lm:<task>) that
        # never names the serving model, so the seat task/label decide the working
        # envelope here (see _get_review_caps_for_model) — not the alias.
        _, total_cap = _get_review_caps_for_model(model, reviewer_candidate)
        file_ctx = _full_file_context(repo, head_sha, prompt, can_fetch_itself=False,
                                      checkout_path=repo_checkout_path,
                                      context_budget=max(0, total_cap - len(prompt)),
                                      model_name=model)
        full_prompt = prompt + file_ctx
        # The inline-context cap cannot shrink a base prompt that is ALREADY over the
        # envelope (issue + diff alone can exceed it), and an over-large prompt is what
        # drives the stub. Cut start-kept on a line boundary with a marker so the WHOLE
        # prompt stays inside the model's working envelope; the reviewer must not read
        # the cut as a syntax error.
        if len(full_prompt) > total_cap:
            _marker = ("\n\n[Note: this review was truncated to fit the reviewer's "
                       "working envelope; the cut is a size limit, not a syntax error.]")
            _keep = max(0, total_cap - len(_marker))
            _cut = full_prompt.rfind("\n", 0, _keep)
            full_prompt = full_prompt[:_cut if _cut > 0 else _keep] + _marker
        text = llm_client.lm_complete(reviewer_candidate["lm_task"], full_prompt, system_prompt,
                                      {**config, "lm_llm_tasks": {reviewer_candidate["lm_task"]: reviewer_candidate["lm_task"]}},
                                      defer_local=True, request_scope=task_id)
        if text is None:
            raise RuntimeError("LM review pass %s unavailable" % reviewer_candidate["lm_task"])
        return text
    # claude_cli with a checkout: use its own native read/search tools and the JSON schema.
    if is_claude_cli and repo_checkout_path:
        native_prompt = prompt + (
            "\n\nYou have real Read/Grep/Glob access to this repo's checkout "
            "(plus git log/diff/show/blame) — use it to confirm whether a "
            "referenced symbol exists, check a file the diff didn't fully "
            "show, or see recent history INSTEAD OF rejecting because you "
            "can't verify something. Most reviews won't need it; use it when "
            "a specific, nameable uncertainty would change your verdict, not "
            "as a first step. You may delegate mechanical file-hunting "
            "('find where X is defined', 'which files reference Y') to the "
            "searcher subagent instead of searching yourself."
        )
        messages = [{"role": "system", "content": system_prompt},
                   {"role": "user", "content": native_prompt}]
        return _dispatch(messages, repo_checkout_path=repo_checkout_path, enable_native_tools=True,
                         json_schema=_REVIEWER_JSON_SCHEMA)
    # Providers that cannot use tools here get the touched files inline instead.
    supports_tools = local_adapter is not None or not (repo is None or head_sha is None or is_claude_cli)
    if not supports_tools:
        extra = _full_file_context(repo, head_sha, prompt, can_fetch_itself=False,
                                    checkout_path=repo_checkout_path,
                                    model_name=model)
        messages = [{"role": "system", "content": system_prompt},
                   {"role": "user", "content": prompt + extra}]
        return _dispatch(messages)

    # Tool-capable reviewers got NONE of the context above and had to spend
    # fetch calls rediscovering it. Measured on LM-AB: 9 of 35 panel-1 Rejects
    # (26%) cited something the reviewer could not verify rather than a real
    # defect — every one of them with zero findings, and on lm#1047 the two
    # blocking doubts (is `ipaddress` imported, does `_console_creds_for_tenant`
    # exist) were both answerable from files the diff already touched, and were
    # in fact confirmed fine by the OTHER reviewer on the same panel. Hand them
    # the same files up front; the tool then covers only genuinely out-of-diff
    # questions.
    # Bound the whole prompt for LM reviewers — the local pool stubs past
    # ~24k tokens (qwen4) or ~5k tokens (deepseek-r1). Cloud seats have headroom,
    # so they keep the flat cap. Candidate-aware: an LM seat's "model" is an alias
    # (lm:<task>), so the seat task/label decide the envelope, not the alias.
    _, total_cap = _get_review_caps_for_model(model, reviewer_candidate)
    _ctx_budget = (max(0, total_cap - len(prompt))
                   if provider == "lm" else None)
    file_ctx = _full_file_context(repo, head_sha, prompt, can_fetch_itself=True,
                                  checkout_path=repo_checkout_path,
                                  context_budget=_ctx_budget,
                                  model_name=model)
    prompt = prompt + (
        "\n\nThe diff above may be TRUNCATED (large files/diffs are capped). "
        "You have a fetch_repo_file tool that reads the ACTUAL file at this "
        "commit — use it to confirm whether a referenced symbol exists, or "
        "to see the rest of a file the diff cut off, INSTEAD OF rejecting "
        "because you can't verify something. For a large file, pass its "
        "`pattern` argument (a symbol name) to get the surrounding lines "
        "rather than the truncated start of the file. Most reviews won't "
        "need it; use it when a specific, nameable uncertainty would change "
        "your verdict, not as a first step."
    ) + file_ctx
    # Tool-calling loop state: messages, files fetched so far, last reply text.
    messages = [{"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt}]
    files_fetched = 0
    last_text = ""
    # _compact_history (local_repo_agent) can only elide TOOL-role messages, so
    # assistant replies are the one growth axis left unbounded in this loop: a
    # reasoning model (deepseek-r1 at num_predict=8192) emits ~25-33 KB of
    # narration per turn, and up to _REVIEW_TOOL_MAX_ITER of those plus the
    # prompt overflowed the PoolToolAdapter's 156 KB input budget ("Local
    # repository-tool conversation exceeds its input budget", seen twice in 24h
    # on LM-AB). Cap the copy that is fed BACK to the model — the full text
    # stays in `last_text` for verdict parsing and the return path. A quarter
    # of the inline-context budget keeps the elision-proof floor (system +
    # user + 7 assistant turns ~ 116k chars) inside the adapter's budget even
    # after _compact_history strips every tool result.
    _assistant_cap = _REVIEW_CONTEXT_MAX_CHARS // 4

    def _cap_assistant(reply):
        if len(reply) <= _assistant_cap:
            return reply
        return (reply[:_assistant_cap]
                + "\n[... earlier reasoning truncated for conversation budget ...]")

    # A pool model that cannot emit the tool-call envelope at all (observed live
    # with deepseek-r1:70b on the review_deep seat: a ~21-token reply that is
    # valid JSON but matches no offered-tool shape, logged as "invalid tool-call
    # envelope") would otherwise kill the seat right here — before the model is
    # ever asked for a verdict — and the whole fix would queue for retry hourly
    # forever (fixed=0 while reviews churn). Degrade instead: break out to the
    # tools-free wrap-up below, which asks for a plain JSON verdict object — a
    # shape the adapter accepts as text. The diff and full file context are
    # already in the prompt, so the verdict is still evidence-based.
    from local_repo_agent import LocalAgentResponseError
    # Each turn: call the model with the fetch tool available.
    for _ in range(_REVIEW_TOOL_MAX_ITER):
        try:
            result = _dispatch(messages, tools=_REVIEW_TOOLS)
        except LocalAgentResponseError as e:
            logger.warning("reviewer %s cannot use the repository tool protocol "
                           "(%s) — asking for a verdict without tools", model, e)
            break
        # A plain (non-dict) result is the final answer.
        if not isinstance(result, dict):
            return str(result or "")
        # Reply text and tool calls (also parsing any calls written as text tags).
        text = result.get("text") or ""
        tool_calls = result.get("tool_calls") or []
        if not tool_calls:
            text, tool_calls = _parse_review_text_tool_calls(text)
        last_text = text
        if not tool_calls:
            # A turn that neither calls a tool nor carries a verdict is the
            # model narrating its intent and stopping ("Need to verify the
            # endpoints and port in api_server.py."). Returning that hands the
            # caller prose it cannot parse; fall through to the wrap-up turn
            # below and ask for the verdict instead.
            if _extract_reviewer_verdict(text) is not None:
                return text
            if text.strip():
                messages.append({"role": "assistant",
                                 "content": _cap_assistant(text)})
            break
        # Record the assistant turn, then run each tool call.
        messages.append({"role": "assistant", "content": _cap_assistant(text),
                         "tool_calls": tool_calls})
        for tc in tool_calls:
            # Tool name and its arguments (JSON string or dict).
            fn = tc.get("function") or {}
            name = fn.get("name") or tc.get("name")
            raw_args = fn.get("arguments") if fn else tc.get("arguments")
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
            except Exception:  # noqa: BLE001
                args = {}
            # Fetch the file while under the per-review file budget.
            if name == "fetch_repo_file" and files_fetched < _REVIEW_TOOL_MAX_FILES:
                files_fetched += 1
                out = _fetch_repo_file_for_review(
                    repo, head_sha, str(args.get("path") or ""),
                    checkout_path=repo_checkout_path,
                    pattern=(str(args["pattern"]) if args.get("pattern") else None))
            # Over budget, or an unknown tool: return an error the model can see.
            elif name == "fetch_repo_file":
                out = {"error": "file-fetch budget exhausted for this review (%d files) "
                                "— decide from what you've already seen" % _REVIEW_TOOL_MAX_FILES}
            else:
                out = {"error": f"unknown tool: {name}"}
            # Feed the tool result back to the model, capped in size. The cap is
            # deliberately tighter than the inline-context budget: a reviewer that
            # fetches several large files would otherwise re-grow the conversation
            # past the size at which the local pool model degrades into stubs.
            messages.append({"role": "tool", "name": name or "unknown",
                             "content": json.dumps(out)[:_REVIEW_CONTEXT_MAX_CHARS // 2],
                             "tool_call_id": tc.get("id") or f"call_{name}"})
    # Reached either by exhausting the iteration budget or by a narration-only
    # turn above. In both cases `last_text` is something the model said while
    # still mid-investigation — the narration alongside its final tool call
    # ("Key uncertainties: whether `_console_probe` ...") or "" — never a
    # verdict, because it was never asked to conclude. Returning it made
    # _extract_reviewer_verdict find nothing, so the reviewer was logged as
    # "returned no parseable verdict" and dropped from the panel. Give it one
    # final turn with NO tools, so the only thing it can do is answer.
    messages.append({"role": "user", "content": (
        "Your file-inspection budget for this review is now exhausted and no further "
        "tool calls are available. Decide from what you have already seen and reply "
        "with ONLY one JSON object and no other text: "
        '{"confidence": <fraction 0.0-1.0>, "verdict": "Approve"|"Reject", '
        '"critique": "<explanation>"}. Do not ask for more files. If something '
        "remains unverified, weigh it in `confidence` and say so in `critique`.")})
    # Run the final no-tools turn; on failure return the last text seen.
    try:
        final = _dispatch(messages)
    except Exception as e:  # noqa: BLE001 — fall back to the old behaviour on any failure
        if local_adapter is not None:
            raise
        logger.info(f"reviewer wrap-up turn failed ({e}) — falling back to last tool-turn text")
        return last_text
    # Return the final answer, or the last text if the answer is empty.
    final_text = (final.get("text") or "") if isinstance(final, dict) else str(final or "")
    return final_text.strip() or last_text


def _ensure_review_checkout(repo_path, repo, head_sha, config):
    """A local directory claude_cli's native tools (Read/Grep/Glob/git) can
    see, or (None, False) if none is available — best-effort, a review must
    never fail just because this couldn't be arranged (every caller falls
    back to the tools-blind path when it gets None).

    Two cases:
      * ``repo_path`` is already a real local checkout — the bug-fix pipeline
        (apply_ai_fix/verify_fix) already operates on one. Used directly, no
        clone; ``is_temp=False`` so the caller never deletes a LIVE working
        tree it doesn't own.
      * Otherwise, with ``repo``+``head_sha`` (the PR pre-review path, which
        reviews a ``diff_override`` string — no local checkout exists yet),
        clones fresh into a temp dir at that exact commit, reusing
        check_test_regressions.py's ``_clone_and_checkout`` (same
        token-embedded-URL clone + strip pattern used elsewhere in this file
        for the QA-suite clone). ``is_temp=True`` — the caller must clean it
        up once every reviewer in the pass is done with it.

    Returns (path_or_None, is_temp)."""
    # An existing local checkout is used as-is (and must not be deleted).
    if repo_path and os.path.isdir(repo_path):
        return repo_path, False
    # Without repo/commit there is nothing to clone.
    if repo is None or head_sha is None:
        return None, False
    # Clone the reviewed commit into a new temp folder (caller deletes it).
    # ``dest`` is tracked outside the try so a failure AFTER mkdtemp (a bad ref,
    # auth, or network error inside _clone_and_checkout) can still purge the
    # half-made clone instead of orphaning a full fleet-repo copy in /tmp.
    dest = None
    try:
        from check_test_regressions import _clone_and_checkout
        token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN") or ""
        dest = tempfile.mkdtemp(prefix="ab-review-")
        _clone_and_checkout(repo.clone_url, token, head_sha, dest)
        return dest, True
    except Exception as e:  # noqa: BLE001 — best-effort; reviewer falls back to tools-blind
        logger.info("review checkout skipped (%s) — claude_cli reviewer(s) fall back to tools-blind", e)
        if dest:
            shutil.rmtree(dest, ignore_errors=True)
        return None, False


_REVIEW_PANEL_MAX = 4  # bounded like the largest configured pool this replaces (4 code slots)
_REVIEW_PANEL_MIN = 2  # a lone reviewer is a single opinion; get a second whenever one exists

#: Reviewer models allowed on the panels (exact ids / glob / family-wildcard patterns,
#: case-insensitive, matched against the model id with any "vendor/" prefix removed).
#: Override with config `pr_review_panel_allowlist`
#: (list or comma/space-separated string); an explicit empty list DISABLES the policy (legacy picker).
#: "gpt-5.6-*" (not "gpt-5.6-sol*") deliberately: Copilot serves this family under several
#: variant suffixes (sol, terra, ...) and a suffix-pinned pattern silently locks the panel out
#: of every one it doesn't happen to name whenever the configured variant changes/renames —
#: exactly what happened when "gpt-5.6-sol" (rejected by Copilot's /chat/completions with
#: "unsupported_api_for_model") was replaced in config by "gpt-5.6-terra".
DEFAULT_PANEL_ALLOWLIST = ("claude-opus-5*", "claude-opus-6*", "gpt-5.6-*")


def _panel_allowlist(config):
    """Active allowlist patterns as a tuple of lower-case strings; () means policy disabled."""
    # No setting: use the default patterns.
    raw = (config or {}).get("pr_review_panel_allowlist")
    if raw is None:
        return DEFAULT_PANEL_ALLOWLIST
    # A string setting is split on commas/whitespace; patterns are lower-cased.
    if isinstance(raw, str):
        raw = re.split(r"[,\s]+", raw)
    return tuple(p.strip().lower() for p in raw if p and str(p).strip())


def _model_allowed(model, patterns):
    """True when `model` matches any pattern in `patterns` (case-insensitive, on the id
    with any leading "vendor/" removed). Patterns are exact ids, fnmatch globs and --
    since the Models & Ladders rebuild -- family wildcards like "Opus*" or "Nemotron*",
    all resolved by :func:`model_families.pattern_matches`.

    The import is function-local so this matcher stays self-contained: several test
    harnesses lift it out of the source by name and exec it in a minimal namespace."""
    import model_families
    return any(model_families.pattern_matches(p, model) for p in patterns or ())


#: Defaults only -- the operator sets this from Settings -> "Premium escalation
#: models" (routes.save_settings writes pr_remediate_premium_model_allowlist),
#: because which models are top-tier changes faster than AppBuilder ships.
DEFAULT_PREMIUM_FIX_ALLOWLIST = ("claude-fable-*", "gpt-6*")


#: Models admitted to the fix path ON TOP of the panel bar, because they are
#: demonstrably stronger at WRITING code than at judging it. Sonnet 5.5 beats
#: Opus 5 on code generation and repair at roughly a third of the request
#: multiplier, so it is the model the ordinary ladder should seat FIRST.
#:
#: Kept separate from DEFAULT_PANEL_ALLOWLIST on purpose. The fix bar was
#: previously *derived* from the panel bar ("a model trusted to author a fix
#: should be at least as strong as one trusted to reject it"), and widening the
#: panel to admit Sonnet would change who REVIEWS every PR in the fleet -- a far
#: bigger and unrelated policy change. This constant widens exactly the write
#: bar.
#:
#: Pinned to 5.5 rather than "claude-sonnet-5*": plain Sonnet 5 is the model
#: DEFAULT_LAST_TURN_FIX_ALLOWLIST documents as unable to resolve findings Opus
#: resolved, and "claude-sonnet-5*" would silently re-admit it.
DEFAULT_FIX_EXTRA_ALLOWLIST = ("claude-sonnet-5.5*",)


#: Models allowed to WRITE code, as opposed to merely judging it. The floor is the
#: review panel's bar -- a model trusted to author a fix that lands in the fleet
#: should be at least as strong as one trusted to reject it -- plus the write-only
#: additions above. Without this the fix path built LlmRequirements(complexity="large")
#: and let the cost-first picker choose, so the CHEAPEST model clearing "large" wrote our
#: code -- in practice a flash-class model that answered with reasoning prose instead of
#: JSON, burning the remediation budget on every PR in the fleet. Override with config
#: `pr_fix_model_allowlist`; an explicit empty list DISABLES the policy.
#:
#: The premium tier is unioned in because it sits ABOVE the panel bar, not
#: below it: every premium model outranks Opus in model_registry. Without the
#: union the two policies intersect to nothing on the escalation turn --
#: _premium_fix_exclusions keeps everything non-premium out while this floor
#: keeps everything non-Opus out -- so the pool is empty and the tier is
#: silently inert. Widening the PANEL bar instead would have been wrong: the
#: panel runs on every PR, so it would seat the most expensive models on the
#: roster for routine reviews, which is the cost blow-up this tier avoids.
DEFAULT_FIX_ALLOWLIST = (DEFAULT_PANEL_ALLOWLIST + DEFAULT_FIX_EXTRA_ALLOWLIST
                         + DEFAULT_PREMIUM_FIX_ALLOWLIST)


def _fix_allowlist(config):
    """Active fix-model allowlist patterns; () means policy disabled.

    Whatever the operator marks premium is always admitted here. Settings lets
    them name any model as premium, and a premium model the fix floor rejects
    could never write the escalation fix it was chosen for -- the UI would
    appear to work and change nothing. Admitting it is safe because
    _premium_fix_exclusions still bars premium models from every ORDINARY
    turn, so this widens exactly one turn, not the general write bar.
    """
    # Read the operator's setting (default, string or list) as lower-case patterns.
    raw = (config or {}).get("pr_fix_model_allowlist")
    if raw is None:
        base = DEFAULT_FIX_ALLOWLIST
    elif isinstance(raw, str):
        base = tuple(p.strip().lower() for p in re.split(r"[,\s]+", raw) if p and p.strip())
    else:
        base = tuple(p.strip().lower() for p in raw if p and str(p).strip())
    if not base:
        return ()  # explicit empty list DISABLES the policy -- preserved exactly
    # Add the premium models, keeping order and removing duplicates.
    return tuple(dict.fromkeys(base + _premium_allowlist(config)))


#: The fleet coding ladder (cheapest rung first). Absent in many checkouts; that is normal.
MODEL_POLICY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".github", "model-policy.json")


def _csv_models(value):
    """Model ids from a comma/space separated Settings value, in order, without repeats."""
    return tuple(dict.fromkeys(m.strip() for m in re.split(r"[,\s]+", str(value or "")) if m.strip()))


def _ladder_models(config=None):
    """The coding ladder's model ids, in order: the Settings override (FIX_LADDER_MODELS)
    when set, else MODEL_POLICY_FILE; () when neither is usable."""
    override = _csv_models((config or {}).get("FIX_LADDER_MODELS"))
    if override:
        return override
    try:
        with open(MODEL_POLICY_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return tuple(str(r["model"]) for r in data["coding"]["ladder"] if r.get("model"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ()


#: AB's fixed review bar; review.pass_confidence in the policy can only raise it.
_REVIEW_PASS_FLOOR = 0.90


def _review_policy(config=None):
    """The ``review`` section from MODEL_POLICY_FILE (``{}`` on any error), with the
    Settings overrides applied: REVIEW_FRONTIER_FOR_CLAUDE,
    REVIEW_FRONTIER_FOR_OTHER and REVIEW_PASS_CONFIDENCE. A blank override keeps the
    file's value, so new models are swapped in from the UI without a release."""
    try:
        with open(MODEL_POLICY_FILE, encoding="utf-8") as f:
            data = json.load(f)
        policy = dict(data.get("review", {}))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        policy = {}
    cfg = config or {}
    frontier = dict(policy.get("frontier") or {})
    for key, name in (("anthropic_author", "REVIEW_FRONTIER_FOR_CLAUDE"),
                      ("other_author", "REVIEW_FRONTIER_FOR_OTHER")):
        if str(cfg.get(name) or "").strip():
            frontier[key] = str(cfg[name]).strip()
    if frontier:
        policy["frontier"] = frontier
    if str(cfg.get("REVIEW_PASS_CONFIDENCE") or "").strip():
        policy["pass_confidence"] = cfg["REVIEW_PASS_CONFIDENCE"]
    return policy


def _ladder_exclusions(config, existing=()):
    """Exclusions that seat the first coding-ladder rung still available, or None.

    A rung is available when a configured candidate's model matches it and is
    marked available (not rate-limited, dead or gated). A rung is used up once any
    of its endpoints, or its rung id, is in `existing` (the models already tried or
    barred by the caller, e.g. the last-turn or premium tier), so a second provider
    endpoint of a tried model does not cost a second attempt. Walking the rungs in
    order means each failed attempt moves the fix one rung up. None (knob off, no
    policy, enumeration failed, or every rung used) means: keep the existing
    cost-first picker.
    """
    # Knob off, or no policy file: nothing to climb.
    if not (config or {}).get("FIX_MODEL_LADDER", True):
        return None
    models = _ladder_models(config)
    if not models:
        return None
    # Enumeration failure must never block fixing; fall back to the cost-first picker.
    try:
        candidates = llm_client._enumerate_candidates(config)
    except Exception as e:  # noqa: BLE001 -- never block fixing because enumeration broke
        logger.debug("_ladder_exclusions: could not enumerate candidates: %s", e)
        return None
    # A candidate is "tried" when the caller listed its key or its model name.
    existing_set = set(existing)
    def tried(c):
        """True when candidate `c` was already tried or barred, by key or model name."""
        return c["key"] in existing_set or (c.get("model") or "") in existing_set
    def rung_pats(m):
        """Patterns for rung `m`: its id or a dated id; with no such endpoint configured,
        any version of the same family (the rung "claude-haiku-5.5" seats an enabled
        "claude-haiku-4.5" instead of being skipped)."""
        pats = (m.lower(), m.lower() + "-20*")
        if any(_model_allowed(c.get("model"), pats) for c in candidates):
            return pats
        family = re.sub(r"-\d+(\.\d+)*$", "", m.lower())
        return pats + ((family + "-*",) if family != m.lower() else ())
    def rung_used(m):
        """True when rung `m` (or any of its endpoints) was already tried or listed."""
        pats = rung_pats(m)
        return m.lower() in existing_set or any(
            tried(c) for c in candidates if _model_allowed(c.get("model"), pats))
    # Climb only upward: never seat a rung below the highest one already used, even if
    # a lower rung that was cooling down has become available again.
    start = max((i + 1 for i, m in enumerate(models) if rung_used(m)), default=0)
    # Seat the first rung above that is not used up and has an available endpoint.
    for m in models[start:]:
        # A rung matches its id exactly or with a dated suffix (claude-sonnet-5.5-20260101).
        pats = rung_pats(m)
        matching = [c for c in candidates if _model_allowed(c.get("model"), pats)]
        # Safety: a used rung is skipped even if a later scan reaches it.
        if rung_used(m):
            continue
        # Only endpoints the router can use now; an unavailable rung is skipped, not seated.
        rung = [c for c in matching if c.get("available", True)]
        if rung:
            exclude = set(existing) | {c["key"] for c in candidates if c not in rung}
            logger.info("fix ladder: seating rung %s", m)
            return tuple(sorted(exclude, key=str))
    return None


def _fix_model_exclusions(config, existing=()):
    """Model keys to exclude so only allowlisted models can write code.

    Expressed as exclusions rather than a pool filter because `exclude_models`
    is already a HARD filter the picker honours everywhere, so the floor cannot
    be bypassed by whichever path happens to build the requirements.
    """
    # Policy disabled: keep only the caller's exclusions.
    patterns = _fix_allowlist(config)
    if not patterns:
        return tuple(existing)
    # List every configured model; on error keep only the caller's exclusions.
    try:
        candidates = llm_client._enumerate_candidates(config)
    except Exception as e:  # noqa: BLE001 -- never block fixing because enumeration broke
        logger.debug("_fix_model_exclusions: could not enumerate candidates: %s", e)
        return tuple(existing)
    # Exclude every model that does not match the allowlist.
    exclude = set(existing)
    for c in candidates:
        if not _model_allowed(c.get("model"), patterns):
            exclude.add(c["key"])
    # sorted(key=str): exclude sets legitimately MIX types -- callers pass model-name
    # strings (what the review records persist) while _enumerate_candidates yields
    # ModelKey tuples, and a bare sorted() over both raises TypeError, which surfaced
    # as an unfixable "'<' not supported between str and tuple" on every PR.
    return tuple(sorted(exclude, key=str))


#: Models trusted to write code at the LAST remediation turn, after cheaper
#: allowlisted models have already failed twice.
#:
#: This is deliberately a MODEL-NAME allowlist and NOT the `frontier` cost tier.
#: Cost tier is a billing signal, not a capability one: Opus and Sonnet are BOTH
#: cost_tier=frontier/max_complexity=large, and in practice Sonnet could not
#: resolve review findings that Opus resolved. Anything that re-expresses this
#: bar as "cost_tier == frontier" silently re-admits Sonnet and regresses the
#: escalation to a model already shown to be insufficient. Override with config
#: `pr_remediate_last_turn_model_allowlist`; an explicit empty list disables it.
DEFAULT_LAST_TURN_FIX_ALLOWLIST = ("claude-opus-5*", "claude-opus-6*")


#: The PREMIUM escalation tier: the models kept in reserve for a PR that the
#: ordinary ladder (including the Opus-class last turn) has already failed to
#: repair. They are the most expensive models on the roster, so unlike every
#: other tier this one is capped by a COUNT, not just by position:
#: `pr_remediate_premium_attempts` (default 1) is the total number of
#: remediation attempts a single PR may spend on them, ever.
#:
#: Two separate mechanisms are needed and BOTH matter:
#:   * `_premium_fix_exclusions(want_premium=False)` keeps them OUT of every
#:     ordinary turn -- without it the cost-first picker reaches for them
#:     first, because Copilot's generic registry fallback rates unmatched
#:     models "cheap" (see model_registry copilot-claude-fable/-gpt6-astra).
#:   * `_premium_fix_exclusions(want_premium=True)` narrows the pool TO them
#:     for the single escalation turn that is allowed to use them.
#:
#: A name allowlist, never a cost-tier bar: Opus and Sonnet share the frontier
#: tier, so such a bar would both re-admit Sonnet and swallow the
#: Opus rung this tier is meant to sit above. Override with config
#: `pr_remediate_premium_model_allowlist`; an explicit empty list disables it.



def _premium_allowlist(config):
    """Return the premium escalation model patterns (lower-case); () means the tier is disabled."""
    # No setting: use the default patterns.
    raw = (config or {}).get("pr_remediate_premium_model_allowlist")
    if raw is None:
        return DEFAULT_PREMIUM_FIX_ALLOWLIST
    # A string setting is split on commas/whitespace; patterns are lower-cased.
    if isinstance(raw, str):
        raw = re.split(r"[,\s]+", raw)
    return tuple(p.strip().lower() for p in raw if p and str(p).strip())


def is_premium_fix_model(model, config=None):
    """Is *model* one of the premium escalation models?

    Used to decide whether a completed attempt should be charged to the
    premium budget. Charging is by MODEL ACTUALLY USED rather than by which
    turn we thought we were on, so a premium call always costs a premium
    attempt even if the picker reached it by some other route."""
    # Premium only if the tier is enabled and the model matches it.
    patterns = _premium_allowlist(config or {})
    return bool(patterns) and _model_allowed(model, patterns)


def _premium_fix_exclusions(config, existing=(), *, want_premium=False):
    """Model keys to exclude so the fix pool contains ONLY the premium
    escalation models (``want_premium=True``) or NONE of them
    (``want_premium=False``, the default for every ordinary turn).

    Returns `existing` unchanged if the policy is disabled, if candidates
    cannot be enumerated, or if the requested side of the split has no
    SELECTABLE candidate left -- excluding everything would hand the picker an
    empty pool and turn a cost guard into a dead end. That last case is the
    normal one when no premium model is configured at all: every candidate is
    non-premium, so `want_premium=False` narrows nothing and
    `want_premium=True` correctly declines to fire."""
    # Tier disabled: keep only the caller's exclusions.
    patterns = _premium_allowlist(config or {})
    if not patterns:
        return tuple(existing)
    # List every configured model; on error keep only the caller's exclusions.
    try:
        candidates = llm_client._enumerate_candidates(config)
    except Exception as e:  # noqa: BLE001 -- never block fixing because enumeration broke
        logger.debug("_premium_fix_exclusions: could not enumerate candidates: %s", e)
        return tuple(existing)
    # Exclude models on the unwanted side; count selectable ones on the wanted side.
    exclude, eligible = set(existing), 0
    for c in candidates:
        if bool(_model_allowed(c.get("model"), patterns)) == bool(want_premium):
            # Membership is tested in BOTH forms because exclusion sets
            # legitimately mix name strings and ModelKey tuples.
            if c["key"] not in exclude and c.get("model") not in exclude:
                eligible += 1
        else:
            exclude.add(c["key"])
    # Nothing selectable would remain: do not narrow the pool.
    if not eligible:
        if want_premium:
            logger.warning("_premium_fix_exclusions: no selectable premium model (want one of "
                           "%s); leaving the fix pool unnarrowed", ", ".join(patterns))
        return tuple(existing)
    # sorted(key=str): exclude sets legitimately MIX types -- see
    # _last_turn_fix_exclusions for the TypeError this prevents.
    return tuple(sorted(exclude, key=str))


def _last_turn_fix_exclusions(config, existing=()):
    """Model keys to exclude so only Opus-class models write the final fix.

    Returns `existing` unchanged if the policy is disabled, if candidates can't
    be enumerated, or if no Opus-class candidate is still SELECTABLE (one that
    is already in `existing` does not count) -- excluding everything would
    leave the picker with nothing and turn an escalation into a dead end.
    """
    # Read the operator's setting (default, string or list) as lower-case patterns.
    raw = (config or {}).get("pr_remediate_last_turn_model_allowlist")
    if raw is None:
        patterns = DEFAULT_LAST_TURN_FIX_ALLOWLIST
    else:
        if isinstance(raw, str):
            raw = re.split(r"[,\s]+", raw)
        patterns = tuple(p.strip().lower() for p in raw if p and str(p).strip())
    # Policy disabled: keep only the caller's exclusions.
    if not patterns:
        return tuple(existing)
    # List every configured model; on error keep only the caller's exclusions.
    try:
        candidates = llm_client._enumerate_candidates(config)
    except Exception as e:  # noqa: BLE001 -- never block fixing because enumeration broke
        logger.debug("_last_turn_fix_exclusions: could not enumerate candidates: %s", e)
        return tuple(existing)
    # Exclude non-Opus-class models; count Opus-class ones that can still be picked.
    exclude, eligible = set(existing), 0
    for c in candidates:
        if _model_allowed(c.get("model"), patterns):
            # Count only Opus-class candidates that are still SELECTABLE. An
            # allowlisted model already sitting in `existing` cannot be picked,
            # so counting it conflates "an Opus model is configured" with "an
            # Opus model can still be chosen". The escalating caller adds
            # tried_key before calling us, so the sole Opus candidate being
            # already excluded is the ordinary case on the turn that matters --
            # and treating it as available would let us exclude every candidate
            # and hand the picker an empty pool, the exact dead end this guard
            # exists to prevent. Membership is tested in BOTH forms because
            # exclusion sets legitimately mix name strings and ModelKey tuples.
            if c["key"] not in exclude and c.get("model") not in exclude:
                eligible += 1
        else:
            exclude.add(c["key"])
    # Nothing selectable would remain: do not narrow the pool.
    if not eligible:
        logger.warning("_last_turn_fix_exclusions: no selectable Opus-class model (want one of "
                       "%s); leaving the fix pool unnarrowed", ", ".join(patterns))
        return tuple(existing)
    # sorted(key=str): exclude sets legitimately MIX types -- callers pass model-name
    # strings (what the review records persist) while _enumerate_candidates yields
    # ModelKey tuples, and a bare sorted() over both raises TypeError, which surfaced
    # as an unfixable "'<' not supported between str and tuple" on every PR.
    return tuple(sorted(exclude, key=str))


def _is_local_provider(provider):
    """Use the same self-hosted provider classification as the model picker."""
    from model_registry import is_local_provider

    return is_local_provider(provider)


def _reviewer_name(candidate):
    """Panel display name carrying the model, e.g. "Reviewer (copilot/claude-opus-5)". Kept under
    60 chars so pr_review._REVIEWER_TAG_RE still round-trips it."""
    # "provider/model" (or just the provider), capped to 48 characters.
    label = ("%s/%s" % (candidate.get("provider"), candidate.get("model"))
             if candidate.get("model") else str(candidate.get("provider")))[:48]
    return f"Reviewer ({label})"


def _resolve_builder(config, candidates, builder_n=None, builder_key=None):
    """Resolve the builder's model and exclusion key from ``builder_key`` or ``builder_n``.

    Returns ``(excluded_set, builder_model)``.  ``builder_key`` is the
    preferred, fully-resolved ModelKey; ``builder_n`` is the legacy provider
    slot number.  When neither is given, returns ``(set(), None)``.
    """
    excluded = set()
    builder_model = None
    if builder_key is not None:
        excluded.add(builder_key)
        for c in candidates:
            if c.get("key") == builder_key or c.get("model") == builder_key:
                builder_model = c.get("model")
                break
        if builder_model is None:
            logger.debug(f"_resolve_builder: builder {builder_key!r} not found among "
                         f"candidates; vendor rules skipped (builder unknown)")
    elif builder_n:
        try:
            b_provider, _b_key, b_model, b_url = _get_provider_config(builder_n, config)
            if b_provider and b_model:
                excluded.add(llm_client._model_key(b_provider, b_url, b_model))
                builder_model = b_model
        except Exception as e:  # noqa: BLE001 — best-effort; worst case the builder's
                                 # own model can also be picked as a reviewer.
            logger.debug(f"_resolve_builder: could not resolve builder slot {builder_n}: {e}")
    return excluded, builder_model


def _select_review_panel(config, builder_n=None, builder_key=None, max_reviewers=_REVIEW_PANEL_MAX):
    """Picks up to max_reviewers DISTINCT models for the reviewer panel via
    model_selection.select_model, replacing the old _REVIEW_SLOTS/_CODE_SLOTS
    pool iteration (a static, operator-curated list of provider slots).
    Diversity across the panel is now the picker's job: each successive pick
    excludes every prior pick (an accumulating exclude_models set), so the
    panel is naturally made of distinct models rather than requiring an
    operator to have configured a dedicated review pool.

    Strong models (large-capability floor) are chosen first. If fewer than
    _REVIEW_PANEL_MIN of them exist, the remaining slots are backfilled with
    distinct models at a relaxed floor (medium, then any) so the panel still
    delivers MULTIPLE opinions whenever more than one model is configured —
    a lone reviewer's verdict would otherwise gate the fix unchecked. The
    builder and already-picked models are never re-added.

    Allowlist mode (default; see _panel_allowlist): only candidates matching the
    allowlist (frontier models) are eligible, the capability floor is relaxed so
    every allowlisted model can be seated, and there is NO weaker-model backfill —
    a lone allowlisted model reviews alone and none yields []. An empty allowlist
    restores the legacy strong-first + backfill behaviour described above.

    builder_key: the builder's already-resolved ModelKey (e.g. from
    apply_ai_fix's used_model_out=), excluded up front so the builder never
    reviews its own work. Preferred over builder_n when given — the picker-
    based fix-generation call site (process_single_issue) knows the exact
    model that built the fix directly, with no slot number involved.

    builder_n: legacy fallback — the (still slot-numbered) provider slot that
    built the fix, resolved to a ModelKey and excluded up front, for callers
    that haven't converted to the requirements= path yet. Ignored when
    builder_key is given. builder_n of None or 0 (and no builder_key) excludes
    nothing (pr_review.py's pre-review callers pass builder_n=0: "no builder
    to exclude, every configured model reviews").

    Returns a list of candidate dicts (llm_client._enumerate_candidates'
    shape) — empty if nothing at all is configured."""
    # Model requirements and the picker.
    from model_selection import LlmRequirements, select_model

    # All configured models, limited to the allowlist if one is active, plus performance data.
    candidates = llm_client._enumerate_candidates(config)
    patterns = _panel_allowlist(config)
    if patterns:
        candidates = [c for c in candidates if _model_allowed(c.get("model"), patterns)]
    perf = llm_client.get_llm_perf_snapshot()

    # Models that must not review (the builder and each model already picked).
    excluded, builder_model = _resolve_builder(config, candidates, builder_n, builder_key)

    # A model-name glob (including the built-in frontier patterns) isn't an
    # explicit local seat. Only a literal model name in the allowlist opts in.
    local_keys = tuple(c["key"] for c in candidates if _is_local_provider(c.get("provider"))
                       and (c.get("model") or "").lower().split("/")[-1] in patterns)
    candidates = [c for c in candidates
                  if not _is_local_provider(c.get("provider")) or c["key"] in local_keys]

    # OpenRouter models are NOT reviewers — only the LLM pool should perform
    # preliminary reviewer passes. Exclude them from the review panel.
    candidates = [c for c in candidates if not _is_openrouter_candidate(c)]

    # Keywords that identify each model vendor family.
    _FAMILY_KEYWORDS = (
        ("anthropic", ("claude", "opus", "sonnet", "haiku")),
        ("openai", ("gpt", "o1-", "o3-", "o4-")),
        ("google", ("gemini",)),
        ("xai", ("grok",)),
    )

    def _vendor_family(model):
        """Best-effort vendor family from a model id, used only to diversify the
        review panel across vendors (e.g. one Anthropic + one OpenAI reviewer
        instead of two Anthropic ones) -- not a capability gate."""
        # First family whose keyword appears in the model id, else "other".
        m = (model or "").lower()
        for family, needles in _FAMILY_KEYWORDS:
            if any(n in m for n in needles):
                return family
        return "other"

    # A model must never be the sole judge of its own vendor's work: the whole
    # value of the panel is an independent cross-check, and same-vendor models
    # share training data, failure modes and blind spots. This is a HARD filter
    # (unlike the soft diverse_pool preference below), relaxed only when it
    # would leave no reviewer at all -- a same-vendor review still beats none.
    builder_family = _vendor_family(builder_model) if builder_model else None
    cross_vendor_applied = False
    if builder_family and builder_family != "other":
        cross_vendor = [c for c in candidates if _vendor_family(c.get("model")) != builder_family]
        if cross_vendor:
            candidates = cross_vendor
            cross_vendor_applied = True
        else:
            logger.warning(
                f"_select_review_panel: no cross-vendor reviewer available for builder "
                f"family {builder_family!r} ({builder_model}); falling back to same-vendor review"
            )

    # An Opus-class model wrote this fix, so the dual panel has little left to
    # add: the expensive frontier judgement already went into the code. One
    # independent (now guaranteed cross-vendor) reviewer is enough to check it.
    # The confidence bar is unchanged -- this narrows who reviews, not how hard.
    if builder_model and "opus" in builder_model.lower() and not cross_vendor_applied:
        logger.info(
            f"_select_review_panel: Opus-class builder {builder_model} but no cross-vendor "
            f"reviewer available -- keeping the dual panel"
        )
    elif builder_model and "opus" in builder_model.lower():
        max_reviewers = 1
        logger.info(
            f"_select_review_panel: Opus-class builder {builder_model} -- "
            f"seating a single cross-vendor reviewer instead of a dual panel"
        )

    # Seat reviewers one at a time, each excluding the models already picked.
    panel = []
    for _ in range(max_reviewers):
        # Skeptical reviewer: demand a genuinely strong model (large-capability
        # floor) so weak/small models can't review, but keep the default
        # cost-first ordering — the cheapest *capable* model wins and we only
        # ratchet up to a frontier model when nothing cheaper qualifies.
        # (Allowlist mode: the allowlist already guarantees capability, so the floor
        # is relaxed to seat every allowlisted model the registry doesn't tag large.)
        reqs = LlmRequirements(complexity="small" if patterns else "large",
                               needs_structured_output=True, exclude_models=tuple(excluded),
                               explicit_local_keys=local_keys)
        # Start from every candidate.
        pool = candidates
        if panel:
            # Prefer a reviewer from a vendor family not already seated: two
            # reviewers from the same vendor share that vendor's blind spots,
            # which weakens the whole point of a cross-check panel. Only
            # narrow the pool when a different-family candidate is actually
            # available -- otherwise seating a same-family second opinion
            # still beats leaving the seat empty.
            seated_families = {_vendor_family(c.get("model")) for c in panel}
            diverse_pool = [c for c in candidates
                            if c["key"] not in excluded and _vendor_family(c.get("model")) not in seated_families]
            if diverse_pool:
                pool = diverse_pool
        # Ask the picker for the next reviewer.
        sel = select_model(reqs, pool, perf)
        if sel is None and pool is not candidates:
            # The vendor-diversity-preferred pool had no qualifying candidate
            # (e.g. only weaker models remained in the other families) --
            # retry against the full pool so a same-family strong reviewer
            # still gets seated instead of leaving the slot empty.
            sel = select_model(reqs, candidates, perf)
            pool = candidates
        # No more qualifying models: stop.
        if sel is None:
            break
        # Seat the matching candidate and exclude it from later picks.
        matched = next((c for c in pool if c["key"] == sel.key), None)
        if matched is None:
            break
        panel.append(matched)
        excluded.add(sel.key)

    if patterns:
        # Frontier-only policy: NEVER backfill a weaker or unlisted model to reach
        # the minimum, local Ollama included -- a local model is only ever seated
        # when the operator has explicitly added it to the allowlist above (it is
        # then just another allowlisted candidate in `candidates`, picked by the
        # loop like any other). This only logs when the allowlist alone falls
        # short; it never substitutes anything in its place.
        _ids = [c.get("model") for c in panel]
        logger.info("review panel (allowlist): seated %s", _ids)
        if len(panel) < _REVIEW_PANEL_MIN:
            logger.warning("review panel: only %d of %d reviewer seat(s) filled (frontier "
                           "allowlist, no weaker-model backfill): %s",
                           len(panel), _REVIEW_PANEL_MIN, _ids)
        return panel

    # Multiple opinions whenever possible: a single reviewer is one opinion, and
    # the whole point of the panel is cross-checking — a lone strong model gives
    # no second opinion and its verdict alone gates the fix. When fewer than
    # _REVIEW_PANEL_MIN strong models exist but OTHER distinct (non-builder,
    # not-yet-picked) models are configured, backfill the remaining slots at a
    # relaxed capability floor (medium, then any) so at least a second reviewer
    # weighs in. Strong models are always chosen FIRST above; this only ADDS
    # weaker distinct reviewers to reach a second opinion, never displaces a
    # strong one, and never re-adds the builder or a model already on the panel.
    for fallback_complexity in ("medium", "small"):
        while len(panel) < _REVIEW_PANEL_MIN:
            reqs = LlmRequirements(complexity=fallback_complexity, needs_structured_output=True,
                                   exclude_models=tuple(excluded))
            sel = select_model(reqs, candidates, perf)
            if sel is None:
                break
            matched = next((c for c in candidates if c["key"] == sel.key), None)
            if matched is None:
                break
            logger.info("review panel: backfilling a second opinion at relaxed floor "
                        "'%s' with %s (only %d strong reviewer(s) available)",
                        fallback_complexity, sel.key, len(panel))
            panel.append(matched)
            excluded.add(sel.key)
    return panel


# Local review passes ahead of the cloud ladder: Qwen on both seats (zero-cost gate).
_LM_REVIEW_PASSES = (("review", "Qwen"), ("review_deep", "Qwen"))


def _lm_review_filters(config):
    """Seats for the LM-hosted review passes the config maps, in order (Qwen on both seats)."""
    mapping = (config or {}).get("lm_llm_tasks")
    if not isinstance(mapping, dict):
        mapping = {"review": "review", "review_deep": "review_deep"}
    return [{"key": "lm|%s" % task, "provider": "lm", "model": "lm:%s" % task,
             "label": label, "lm_task": mapping[task], "available": True}
            for task, label in _LM_REVIEW_PASSES if mapping.get(task)]


def _is_openrouter_candidate(candidate):
    """True when a review candidate would dispatch to OpenRouter (never a reviewer).

    Catches the ``openrouter`` provider AND an OpenAI-compatible provider whose
    ``base_url`` host is openrouter.ai (or a subdomain). The host is parsed, not
    substring-matched, so ``openrouter.ai.evil.com`` and ``notopenrouter.ai`` are
    not classified. Review-only: coding routing does not use this.
    """
    from urllib.parse import urlparse
    candidate = candidate or {}
    if (candidate.get("provider") or "").lower().strip() == "openrouter":
        return True
    url = str(candidate.get("base_url") or "").strip()
    if not url:
        return False
    try:
        host = (urlparse(url if "//" in url else "//" + url).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def _review_ladder(config, builder_n=None, builder_key=None):
    """The review ladder panel from MODEL_POLICY_FILE, or ``None`` (use existing panel).

    Returns ``None`` when the ``REVIEW_MODEL_LADDER`` knob is off, the policy
    file has no ``frontier`` dict, or candidate enumeration fails.  Otherwise
    returns ``{"filters": [...], "frontier": ..., "pass_confidence": ...}``
    where ``filters`` are the ladder's cheap models (first matching candidate
    for each id) and ``frontier`` is the single model that gives the final
    verdict.
    """
    # Knob off: keep the existing panel unchanged.
    if not (config or {}).get("REVIEW_MODEL_LADDER", True):
        return None
    # Read the review policy from the model-policy file.
    policy = _review_policy(config)
    frontier = policy.get("frontier")
    if not isinstance(frontier, dict):
        return None
    # Enumerate candidates — an enumeration failure must never block review.
    try:
        candidates = llm_client._enumerate_candidates(config)
    except Exception as e:  # noqa: BLE001
        logger.debug("_review_ladder: could not enumerate candidates: %s", e)
        return None
    # Pick the frontier model id based on the builder's vendor.
    _, builder_model = _resolve_builder(config, candidates, builder_n, builder_key)
    if builder_model is None or "claude" in builder_model.lower():
        frontier_id = str(frontier.get("anthropic_author", ""))
    else:
        frontier_id = str(frontier.get("other_author", ""))
    def _is_builder(c):
        """True when candidate ``c`` is the model that wrote the change."""
        return ((builder_key is not None and c.get("key") == builder_key)
                or (builder_model is not None and c.get("model") == builder_model))

    # Preliminary filter seats are ONLY the configured LM review passes
    # (review, then review_deep). OpenRouter and other nonlocal cheap models are
    # never reviewers, so the policy's cheap ``ladder`` ids are not used here.
    filters = _lm_review_filters(config)
    # Select the frontier candidate. It is never the builder and never the
    # other vendor's model: cross-vendor review is the point, so when the
    # chosen frontier is unavailable the existing panel is used instead.
    frontier_cand = None
    for c in candidates:
        if _model_allowed(c.get("model"), (frontier_id.lower(), frontier_id.lower() + "-20*")) \
                and c.get("available", True) and not _is_builder(c) \
                and not _is_openrouter_candidate(c):
            frontier_cand = c
            break
    if frontier_cand is None:
        logger.warning("_review_ladder: no candidate found for frontier model %s", frontier_id)
        return None
    # AB never passes a review below 0.90 (fleet rule 10.3), so the policy can
    # only raise the bar; a malformed value makes the policy unusable here.
    try:
        pass_confidence = max(_REVIEW_PASS_FLOOR, float(policy.get("pass_confidence", _REVIEW_PASS_FLOOR)))
    except (TypeError, ValueError):
        logger.warning("_review_ladder: invalid review.pass_confidence %r; using the panel",
                       policy.get("pass_confidence"))
        return None
    return {"filters": filters, "frontier": frontier_cand, "pass_confidence": pass_confidence}


def _truncate_diff(text, limit):
    """Cap a diff at `limit` chars on a LINE boundary, with a marker that tells the
    reviewer the cut is not a syntax error (a mid-hunk cut got reported as a phantom
    "unterminated dict literal")."""
    # Short enough: unchanged.
    if len(text) <= limit:
        return text
    # Cut at the last newline before the limit (or at the limit if there is none).
    cut = text.rfind("\n", 0, limit + 1)
    kept = text[:cut] if cut > 0 else text[:limit]
    # Append a note saying the diff was cut, not broken.
    return kept + (
        "\n… [DIFF TRUNCATED at %d chars: %d more chars omitted. The rest of the file "
        "is NOT deleted and the cut point is NOT a syntax error - do not report it as "
        "one; use fetch_repo_file to read the omitted code.]" % (len(kept), len(text) - len(kept)))


# One file's patch is capped here before the whole diff is capped, so a single
# large file cannot consume the entire diff budget and starve the other changed
# files the reviewer needs (the flat-cap-only issue path let this happen).
_REVIEW_DIFF_PER_FILE_CHARS = 20000


def _cap_diff_per_file(diff_text, per_file_chars):
    """Cap each file's section of a unified diff independently, on a line boundary.

    Splits on `diff --git` headers; content before the first header (rare) is
    kept as-is. A file whose section exceeds `per_file_chars` is cut at the last
    newline before the cap with a truncation marker, mirroring _truncate_diff.
    """
    if not diff_text or _DIFF_FILE_HEADER_RE.search(diff_text) is None:
        return diff_text
    # Split into (header_line, section) pairs; content before the first header
    # becomes a leading section with an empty header.
    parts = re.split(r"(?m)^(?=diff --git )", diff_text)
    capped = []
    for part in parts:
        if not part:
            continue
        if len(part) > per_file_chars:
            part = _truncate_diff(part, per_file_chars)
        capped.append(part)
    return "".join(capped)


# Extra instruction added when a reviewer's reply had no JSON object.
_REVIEWER_RETRY_NOTE = (
    "\n\nYour previous reply was not a JSON object. Reply with ONLY one JSON object and no "
    "other text: {\"confidence\": <fraction 0.0-1.0>, \"verdict\": \"Approve\"|\"Reject\", "
    "\"critique\": \"<explanation>\"}")


def _cloud_frontier_fallback(exclude_keys, config):
    """One allowlisted (see _panel_allowlist) candidate on a NON-local provider, not in
    exclude_keys, or None if none is available. Used only to escalate a failed local
    reviewer call - never changes panel SELECTION, only a single retry's target.

    OpenRouter models are NOT reviewers — exclude them from cloud fallback too.
    """
    # No allowlist: no fallback.
    patterns = _panel_allowlist(config)
    if not patterns:
        return None
    # First cloud (non-local), allowlisted candidate that is not excluded.
    for c in llm_client._enumerate_candidates(config):
        if c.get("key") in exclude_keys or not c.get("available", True):
            continue
        if _is_local_provider(c.get("provider")):
            continue
        # Exclude OpenRouter models — they are not reviewers.
        if _is_openrouter_candidate(c):
            continue
        if _model_allowed(c.get("model"), patterns):
            return c
    return None


def _reviewer_vote(r, prompt, checkout_path, task_id, repo, head_sha, config, panel_keys=None, panel_candidates=None,
                   allow_fallback=True):
    """Run ONE reviewer turn. Returns (vote_dict|None, failed_name|None).

    Read-only: a reviewer only reads the diff and emits a JSON verdict, so
    the panel is safe to run CONCURRENTLY — distinct models review in true
    parallel; calls that land on the same model are serialised by
    call_llm's per-model lock. No shared state is mutated here (results are
    returned and collected by the caller in panel order).

    A reply with no parseable verdict is retried once against the SAME candidate,
    then counted as a failure (never silently dropped, which reported
    `all_reviewers_failed` with no cause) — independent of the retry below, which
    is for a different failure mode (the call itself raised).

    A call that raises (cooldown excepted) is retried once too — escalated to a
    cloud candidate if one qualifies, otherwise against the same candidate.
    A retry never adds a new self-hosted reviewer. The vote/failure is
    reported under the ORIGINAL reviewer's name, so the panel seat's identity is
    stable regardless of which model actually answered it. When escalated to cloud,
    `escalated_to` records the fallback model's name in the vote dictionary.

    ``allow_fallback=False`` (the review ladder) always retries the same
    candidate: a fallback vote cannot fill a ladder seat, so paying for
    another, possibly frontier-class, model there would be wasted."""
    # Last raw reply (used in error logs).
    res = None
    # Keys of models already on the panel, and the panel's candidates.
    if panel_keys is None:
        panel_keys = r.get("seated_panel_keys") or set()
    else:
        panel_keys = set(panel_keys)
    if panel_candidates is None:
        panel_candidates = r.get("panel_candidates")

    def _attempt(reviewer):
        """Run one reviewer turn (plus one retry if the reply has no verdict); return the verdict or None."""
        nonlocal res
        # Ask the reviewer and parse its verdict.
        system = "You are a skeptical senior engineer. Be critical. Only return JSON."
        res = _run_reviewer_turn(prompt, system, reviewer.get("candidate"), task_id, repo, head_sha,
                                 repo_checkout_path=checkout_path)
        _v = _extract_reviewer_verdict(res)
        # No verdict: retry once with an explicit JSON-only reminder.
        if _v is None:
            logger.info(f"{reviewer['name']} reply had no parseable verdict — retrying once")
            res = _run_reviewer_turn(prompt + _REVIEWER_RETRY_NOTE, system, reviewer.get("candidate"),
                                     task_id, repo, head_sha, repo_checkout_path=checkout_path)
            _v = _extract_reviewer_verdict(res)
        return _v

    def _log_hard_failure(e):
        """Log a reviewer failure at a level that matches its cause."""
        # Cooldown: warning only.
        if is_llm_cooldown_error(e):
            logger.warning(f"{r['name']} deferred — LLM providers cooling down: {e}")
        # Unparseable JSON: show the start of the raw reply if available.
        elif isinstance(e, json.JSONDecodeError):
            raw = res if res is not None else getattr(e, "doc", None)
            if raw is not None:
                logger.error(f"{r['name']} JSON parse failed ({e}) — raw response: {str(raw)[:300]!r}")
            else:
                logger.error(f"{r['name']} JSON parse failed ({e})")
        elif is_llm_auth_error(e):
            # A credential / permission state on that provider, not a fault in
            # AppBuilder. The panel degrades gracefully -- the remaining
            # reviewers carry the verdict -- so this is a WARNING telling an
            # operator what to configure. At ERROR it was harvested by the log
            # scanner and filed against AppBuilder (ab#17, ab#190).
            logger.warning(f"{r['name']} unavailable — provider credentials or permissions "
                           f"need attention (Settings → LLM Vault): {e}")
        # Anything else is a real error.
        else:
            logger.error(f"{r['name']} failed: {e}")

    # First attempt with the seated reviewer.
    try:
        logger.info(f"{r['name']} analyzing fix...")
        _v = _attempt(r)
        # No verdict even after the retry: count this reviewer as failed.
        if _v is None:
            logger.warning(f"{r['name']} returned no parseable verdict after retry - "
                           f"raw response: {str(res)[:300]!r}")
            return (None, r["name"])
        # Normalise confidence and tag the vote with the reviewer's name.
        # Record whether the raw confidence was valid; local filters must have one.
        _v["confidence_valid"] = _confidence_valid(_v.get("confidence"))
        _v["confidence"] = _norm_confidence(_v.get("confidence"))
        return ({**_v, "reviewer": r["name"]}, None)
    except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown, llm_client.LmPoolUnavailable):
        raise
    except Exception as e:
        if is_llm_cooldown_error(e):
            # A cooldown is a known, already-classified condition — not worth
            # retrying, and escalating past it would just hit the same cooldown
            # on every other candidate sharing the provider.
            logger.warning(f"{r['name']} deferred — LLM providers cooling down: {e}")
            return (None, r["name"])
        elif isinstance(e, json.JSONDecodeError):
            raw = res if res is not None else getattr(e, "doc", None)
            if raw is not None:
                logger.warning(f"{r['name']} JSON parse failed ({e}) — raw response: {str(raw)[:300]!r}")
            else:
                logger.warning(f"{r['name']} JSON parse failed ({e})")

        # The failed reviewer's key; it and the rest of the panel are excluded from the retry.
        orig_candidate = r.get("candidate") or {}
        orig_key = orig_candidate.get("key")
        exclude_keys = panel_keys | ({orig_key} if orig_key else set())

        # Pick a different model for the retry (never on the review ladder).
        fallback_candidate = None
        if not allow_fallback:
            pass
        # A failed local reviewer escalates to a cloud allowlisted model.
        elif _is_local_provider(orig_candidate.get("provider")):
            fallback_candidate = _cloud_frontier_fallback(exclude_keys, config)
        else:
            # Otherwise: another cloud panel candidate not already seated.
            if panel_candidates:
                for c in panel_candidates:
                    if (c.get("available", True) and c.get("key") not in exclude_keys
                            and not _is_local_provider(c.get("provider"))
                            and not _is_openrouter_candidate(c)):
                        fallback_candidate = c
                        break
            # Then any cloud allowlisted model.
            if fallback_candidate is None:
                fallback_candidate = _cloud_frontier_fallback(exclude_keys, config)
            # Then (only with no allowlist) any cloud model.
            if fallback_candidate is None and not _panel_allowlist(config):
                for c in llm_client._enumerate_candidates(config):
                    if (c.get("available", True) and c.get("key") not in exclude_keys
                            and not _is_local_provider(c.get("provider"))
                            and not _is_openrouter_candidate(c)):
                        fallback_candidate = c
                        break

        # Log which kind of fallback is used for the retry.
        if fallback_candidate is not None:
            fallback_name = _reviewer_name(fallback_candidate)
            retry_reviewer = {"name": fallback_name, "candidate": fallback_candidate,
                              "seated_panel_keys": panel_keys}
            if _is_local_provider(orig_candidate.get("provider")):
                logger.info("%s failed (%s); retrying via cloud frontier escalation: %s",
                            r["name"], e, fallback_name)
            else:
                logger.info("%s failed (%s); retrying via cloud fallback: %s",
                            r["name"], e, fallback_name)
        # No other model: retry the same reviewer.
        else:
            fallback_name = None
            retry_reviewer = r
            logger.info("%s failed (%s); retrying", r["name"], e)

        # Short pause before retrying.
        import time
        time.sleep(2.0)

        # Retry; a second exception counts this reviewer as failed.
        try:
            _v = _attempt(retry_reviewer)
        except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown, llm_client.LmPoolUnavailable):
            raise
        except Exception as e2:
            _log_hard_failure(e2)
            return (None, r["name"])

        # No verdict after the retry: failed.
        if _v is None:
            logger.warning(f"{r['name']} returned no parseable verdict after retry - "
                           f"raw response: {str(res)[:300]!r}")
            return (None, r["name"])
        # Return the vote under the original reviewer's name, noting any fallback model used.
        _v["confidence_valid"] = _confidence_valid(_v.get("confidence"))
        _v["confidence"] = _norm_confidence(_v.get("confidence"))
        out = {**_v, "reviewer": r["name"]}
        if fallback_name is not None:
            out["escalated_to"] = fallback_name
        return (out, None)


SKIP_CONFIDENCE_THRESHOLD = 0.80  # skip missing reviewer only above this confidence


def panel_verdict(votes, missing=0):
    """A panel's (average confidence, verdict) from its reviewers' votes.

    ``missing`` counts seats that gave no usable vote. With any missing, the
    panel goes on only if every surviving vote is Approve at an average
    confidence >= SKIP_CONFIDENCE_THRESHOLD; otherwise the verdict is "Retry".
    Then: Approve when the average confidence is >= 0.90, whatever the vote
    split (a high-confidence Reject is contradictory), or when a strict
    majority approves; otherwise Reject. Shared with
    scripts/local_review.py --gate."""
    avg_conf = sum(v.get("confidence", 0.0) for v in votes) / len(votes)
    approvals = [v for v in votes if v.get("verdict") == "Approve"]
    if missing and not (avg_conf >= SKIP_CONFIDENCE_THRESHOLD and len(approvals) == len(votes)):
        return avg_conf, "Retry"
    if avg_conf >= 0.90 or len(approvals) >= (len(votes) / 2 + 0.5):
        return avg_conf, "Approve"
    return avg_conf, "Reject"


def diff_details(diff_text):
    """The change as review_fix shows it to reviewers: a headed diff block."""
    return f"\n--- DIFF (working tree vs HEAD) ---\n{diff_text}\n"


def reviewer_prompt(issue_body, fix_details):
    """The prompt every review-panel reviewer gets: the issue or PR brief, the
    change, the skeptical checklist, the fleet code rules and the verdict rules.

    Shared with scripts/local_review.py, so a local pre-push review asks exactly
    what AB asks; change the prompt here and both change."""
    # The fleet code rules, for checklist item 5 ("" if unavailable).
    try:
        import fleet_checks as _fc
        _rules_block = (_fc.rules_text() + "\n\n") if _fc.rules_text() else ""
    except Exception:  # noqa: BLE001
        _rules_block = ""
    # What may block a merge (fleet rule 1.9). Reviewers kept rejecting on corner cases that need a
    # double failure or a hand-edited label, which cost rounds and never changed live behaviour.
    blocking_rule = (
        "WHAT BLOCKS (fleet rule 1.9): Reject only for a security hole or cross-tenant leak, a "
        "regression, a bug on a path real input reaches, a crash, data loss, or a fleet-rule breach "
        "in the new lines. A corner case is NOT a blocker when it is unlikely to be hit (it needs a "
        "transient API failure, a double failure, or a hand-edited label or state), fails safe (the "
        "worst outcome is a missed or repeated action a person can undo), and breaks nothing that "
        "works today. List each such case in the critique under 'Follow-ups', one line each, and still "
        "Approve at your real confidence. Do not lower confidence below 0.90 for them, and do not "
        "Reject for them."
    )
    # Reviewer prompt: the issue, the change, the checklist, and confidence/verdict rules.
    return (
        f"Issue Description: {issue_body}\n\n"
        f"Proposed Fixes:\n{fix_details}\n\n"
        "You are a Skeptical Senior Engineer. Your job is to review this proposed fix. "
        "Check for: \n"
        "1. Does it actually fix the described issue?\n"
        "2. Does it introduce new bugs or regressions?\n"
        "3. Is the code quality acceptable?\n"
        "4. Are there any obvious edge cases missed?\n"
        "5. Does it follow the FLEET CODE RULES below? In particular: credentials "
        "through the Credential Vault (backend AND WebUI picker), JSON-only storage, "
        "tenant scope / no UUIDs in the UI, nothing hard-coded, generic not "
        "vendor-specific, docstrings, few dependencies.\n"
        "6. Is the logic in the right place (spoke does the work, hub relays), and "
        "are hub<->spoke wire changes backward-compatible and reversible?\n"
        "A rule breach is a defect: lower confidence below 0.90 unless the issue "
        "text explicitly asks for it.\n\n"
        + blocking_rule + "\n\n"
        + _rules_block +
        "NOTE: Small, targeted changes that correct obvious typos or naming mismatches are considered high-signal; "
        "if they correctly address the issue without regressions, they SHOULD be approved.\n\n"
        "Return ONLY a JSON object: {\"confidence\": float, \"verdict\": \"Approve\"|\"Reject\", \"critique\": \"detailed explanation\"}\n"
        "\"confidence\" MUST be a fraction between 0.0 and 1.0 — e.g. 0.95 for 95% confidence. Do NOT return a 0-100 percentage.\n"
        "CRITICAL RULES: Your confidence score IS the decision. If you believe the fix is correct with >= 0.90 confidence, you MUST return 'Approve'. A 'Reject' verdict is only valid when you genuinely doubt the fix (confidence < 0.90). Do NOT give a high confidence score alongside a 'Reject' — that's contradictory and will cause the fix to be unnecessarily kicked back.\n"
        "The same rule applies in the other direction: do NOT return 'Approve' with a confidence below 0.90. "
        "'confidence' means how sure you are that this change is correct and safe to merge — it is NOT a rating of "
        "how much you like the change, how thorough your own review felt, or how interesting the remaining nitpicks are. "
        "If your only remaining points are ones you would describe as minor, non-blocking, cosmetic, stylistic, "
        "defensive/harmless, or 'worth a follow-up', they do NOT justify a sub-0.90 score: say them in the critique and "
        "score your actual belief that the change is safe. Reserve a sub-0.90 score for a doubt that would genuinely make "
        "you stop the merge — and if you have one, return 'Reject' and name it explicitly."
    )


def _build_critique_reviews(votes):
    """The ``critique`` string and structured ``reviews`` list for ``votes``.

    ``critique`` joins every reviewer's prose into one " | " string and drops each
    reviewer's verdict and confidence; ``reviews`` keeps them, so the PR comment
    and WebUI can say which reviewer objected and how strongly. Shared by the
    panel and ladder paths of ``review_fix``.
    """
    critiques = " | ".join(
        f"[{v.get('reviewer', '?')}] {v.get('critique', '')}" for v in votes
    )
    reviews = [
        {
            "reviewer": v.get("reviewer", "?"),
            "verdict": v.get("verdict"),
            "confidence": v.get("confidence"),
            "critique": v.get("critique", ""),
            **({"escalated_to": v["escalated_to"]} if "escalated_to" in v else {}),
        }
        for v in votes
    ]
    return critiques, reviews


def _ladder_result(votes, reviewers, failed_reviewers, verdict, confidence, stage,
                   pass_confidence=None):
    """Build the panel-result dict used by ``review_fix``.

    Same keys as the existing final return, plus ``ladder_stage``.
    """
    critiques, reviews = _build_critique_reviews(votes)
    return {
        "confidence": confidence,
        "verdict": verdict,
        "critique": critiques,
        "reviews": reviews,
        "failed_reviewers": failed_reviewers,
        "panel_size": len(reviewers),
        "panel_models": [(r["candidate"] or {}).get("model") or "" for r in reviewers],
        "ladder_stage": stage,
        "pass_confidence": pass_confidence,
    }


def _run_review_filters(filters, reviewers, review_one, pass_confidence):
    """Run the LM filter seats in order; return (votes, failed, early_result).

    Every seat must give a valid, non-escalated vote before the caller may go on
    to the cloud reviewer. A Reject ends the pass early with that critique; a seat
    with no verdict (failed, busy, unknown) returns ``queue_for_retry`` with an
    explicit reason and never lets the cloud reviewer run. Pool signals
    (LmPoolDeferred / LmPoolDispatchUnknown / LmPoolUnavailable) propagate out of
    ``review_one`` untouched so review_fix keeps their distinct statuses.
    """
    votes = []
    for r in filters:
        vote, failed = review_one(r)
        # No usable vote: stop here, before any other seat or the cloud reviewer.
        # (including a missing/malformed/out-of-range raw confidence).
        if (failed is not None or not isinstance(vote, dict) or "escalated_to" in vote
                or vote.get("verdict") not in ("Approve", "Reject")
                or vote.get("confidence_valid") is False):
            name = failed or r["name"]
            return votes, [name], {"status": "queue_for_retry",
                                   "reason": "local_reviewer_failed: %s" % name,
                                   "seats": [f["name"] for f in filters]}
        votes.append(vote)
        # A local Reject can stop early and hands its critique back.
        if vote.get("verdict") == "Reject":
            result = _ladder_result(votes, reviewers, [], "Reject",
                                    float(vote.get("confidence") or 0), "filter",
                                    pass_confidence)
            return votes, [], result
    return votes, [], None


def _run_review_ladder(reviewers, review_one, pass_confidence):
    """Run the review ladder one seat at a time and return review_fix's result.

    ``reviewers`` is every cheap filter seat followed by the frontier seat;
    ``review_one(r)`` returns ``(vote|None, failed_name|None)``. Every filter
    is a configured LM seat and must vote: a filter with no verdict returns
    ``queue_for_retry`` and a filter Reject ends the panel, both before the
    frontier is paid for. Only the frontier model's own verdict can Approve, and only at
    ``pass_confidence`` or more. A frontier that gives no verdict (or whose
    seat was answered by an escalated fallback model) is queued for retry —
    UNLESS the LM filter seats all Approve at ``pass_confidence`` or more, in
    which case a deliberate, logged fallback lets their verdict stand instead
    of stalling every fix on a frontier outage.
    """
    *filters, frontier_r = reviewers
    votes, failed_reviewers, rejected = _run_review_filters(filters, reviewers, review_one, pass_confidence)
    if rejected is not None:
        return rejected
    # The frontier reviewer's own verdict is the gate.
    vote, _failed = review_one(frontier_r)
    if vote is None or "escalated_to" in vote:
        # Deliberate fallback, never silent: a frontier outage must not stall
        # every fix. When the LM filter seats all Approve at or above the bar,
        # their verdict stands in the frontier's place. (Every vote in ``votes``
        # is a valid Approve here: a Reject or a failed seat returned before
        # the frontier was ever called.) Below the bar, the fix cannot carry
        # itself and is queued for retry as before.
        filter_confs = [float(v.get("confidence") or 0) for v in votes]
        if votes and all(c >= pass_confidence for c in filter_confs):
            confidence = sum(filter_confs) / len(filter_confs)
            logger.warning("review_fix: frontier reviewer %s gave no verdict — the LM filter "
                           "panel Approve stands (confidence %.2f >= %.2f); stage local_fallback.",
                           frontier_r["name"], confidence, pass_confidence)
            return _ladder_result(votes, reviewers, failed_reviewers, "Approve", confidence,
                                  "local_fallback", pass_confidence)
        logger.warning("review_fix: frontier reviewer %s gave no verdict; queued for retry.",
                       frontier_r["name"])
        return {"status": "queue_for_retry",
                "reason": "frontier_reviewer_failed: %s" % frontier_r["name"],
                "seats": [r["name"] for r in reviewers]}
    votes.append(vote)
    confidence = float(vote.get("confidence") or 0)
    passed = vote.get("verdict") == "Approve" and confidence >= pass_confidence
    return _ladder_result(votes, reviewers, failed_reviewers,
                          "Approve" if passed else "Reject", confidence, "frontier",
                          pass_confidence)


#: How many follow-up items one review may file: a reviewer listing more than
#: this is misusing the section, and the first lines are the real ones.
_FOLLOWUP_FILE_MAX = 10

# A 'Follow-ups' section header (the section reviewer_prompt asks for), with an
# optional bullet, bold markers or "(non-blocking)" aside, and an optional
# colon followed by an inline item. Prose that merely mentions "follow-up"
# without one of those shapes never matches.
_FOLLOWUP_HEADER_RE = re.compile(
    r"^\s*(?:[-*]\s*)?\*{0,2}\s*follow[\s\-]?ups?\*{0,2}\s*(?:\([^)]*\))?\s*(?::\s*(.*))?$",
    re.IGNORECASE)
# One follow-up line: "- a", "* a", "• a", "1. a" or "1) a".
_FOLLOWUP_ITEM_RE = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+(.+?)\s*$")
# A follow-up is only worth filing if it carries at least one letter/digit. A
# line that is just markdown markers ("**", "-", "...") is a formatting
# artifact the reviewer emitted, not a corner case; filing one produced the
# junk issues GitHub #1084 ("Review follow-up (#882): **"), #1091
# ("Review follow-up (#1081): **"), #1065 and #1097 (both "Review
# follow-up (#1057): **"; #1065 is the earlier instance),
# #1174 ("Review follow-up (#883): **"), #1074 ("Review follow-up (#1003): **",
# filed from the #1003 review alongside the substantive #1075-#1078),
# #1069 ("Review follow-up (#1007): **", filed from the #1007 review),
# #1056 ("Review follow-up (#1050): **", filed from the #1050 review) and
# #1130 ("Review follow-up (#1066): **", filed alongside the substantive
# #1131/#1132/#1133 from the same review).
_FOLLOWUP_MEANINGFUL_RE = re.compile(r"[A-Za-z0-9]")
# A bare category header echoed as the corner case ("**Code quality issues
# (non-blocking):**", filed as "Review follow-up (#1256): **Code quality
# issues (non-blocking):**"): the whole line is a label — optional bullet,
# optional bold markers, label text (a parenthetical aside included), a
# trailing colon inside or outside the bold, and NOTHING behind it. Like the
# 'Follow-ups' header echo it carries letters, so the letter/digit test alone
# mistakes it for content; a header with no case behind it is the artifact,
# not a corner case. The ``$`` anchor after the colon is what keeps the
# filter narrow: a label WITH content ("**Low risk**: double-fire on a
# transient failure.") never matches and stays fileable.
_FOLLOWUP_CATEGORY_HEADER_RE = re.compile(
    r"^\s*(?:[-*]\s+)?\*{0,2}\s*[A-Za-z][^:\n]*?\*{0,2}\s*:\s*\*{0,2}\s*$")
# The stamp the filer (_file_review_followups) puts on the first line of every
# review-followup issue body. The filer builds its body from this constant and
# _is_junk_review_followup (#1084) matches on it, so detection can never drift
# from the template.
_FOLLOWUP_BODY_MARK = "**Review follow-up** — filed automatically by the review panel."
# Dedup window: a follow-up whose identical issue was closed within this many
# days is NOT refiled — a person who just closed it does not want it back.
_FOLLOWUP_CLOSED_DEDUP_DAYS = 30


def _is_meaningful_followup(text):
    """True when ``text`` carries real corner-case content worth filing.

    Three shapes are formatting artifacts, not corner cases, and are dropped:

    * a marker-only line ("**", "-", "...") with no letter/digit at all —
      filing one created the junk issues #1084/#1097/#1130;
    * a 'Follow-ups' section header echoed as content ("**Follow-ups:**",
      "Follow-ups:") — the section title leaked into the item list. It carries
      the word 'Follow-ups' (so a letter/digit test passes) but has no corner
      case behind it; filing one produced "Review follow-up (#1256):
      **Follow-ups:**", which the engine then churned on because there was
      nothing to fix and no reporter could ever supply details; and
    * a bare category header echoed as content ("**Code quality issues
      (non-blocking):**") — the review's own category label leaked into the
      item list. It carries letters and is not a 'Follow-ups' header, so the
      first two shapes miss it; filing one produced "Review follow-up
      (#1256): **Code quality issues (non-blocking):**".

    Shared by the filer's parser (``_parse_review_followups``) and the junk
    detector (``_is_junk_review_followup``) so the two criteria can never
    drift: an item the parser drops is junk the detector recognises.
    """
    if not _FOLLOWUP_MEANINGFUL_RE.search(text):
        return False
    header = _FOLLOWUP_HEADER_RE.match(text)
    if header and not _FOLLOWUP_MEANINGFUL_RE.search(header.group(1) or ""):
        return False  # A bare 'Follow-ups' header: the artifact, not a case.
    if _FOLLOWUP_CATEGORY_HEADER_RE.match(text):
        return False  # A bare category header: the artifact, not a case.
    return True


def _parse_review_followups(critique):
    """The reviewer's non-blocking 'Follow-ups' items from a critique, one per line.

    ``reviewer_prompt`` tells reviewers that a corner case which is unlikely,
    fails safe and breaks nothing is NOT a blocker: list it under 'Follow-ups'
    and still Approve. This recovers those lines so each can be filed as its
    own tracked issue instead of dying in the critique prose. Tolerates the
    header as a bare line ("Follow-ups", "**Follow-ups**", "- Follow-ups") or
    with an inline item ("Follow-ups: a"); items are bullet/number lines.
    Stops at the first non-item line after the header, so unrelated prose is
    never mistaken for a follow-up. Dedupes (reviewers may list the same case
    twice) and caps at ``_FOLLOWUP_FILE_MAX``. Items that carry no corner-case
    content are dropped: marker-only lines ("**", "-"; junk issue #1097) and
    'Follow-ups' headers echoed as content ("**Follow-ups:**"; the #1256
    review). Both are formatting artifacts, not corner cases.
    """
    critique = str(critique or "")
    if "follow" not in critique.lower():
        return []
    items, in_section = [], False
    for line in critique.splitlines():
        m = _FOLLOWUP_HEADER_RE.match(line)
        if m:
            in_section = True
            rest = (m.group(1) or "").strip()
            if rest:
                items.append(rest)
            continue
        if not in_section or not line.strip():
            continue
        m = _FOLLOWUP_ITEM_RE.match(line)
        if m:
            items.append(m.group(1).strip())
        else:
            break  # The section ended; anything after it is not a follow-up.
    seen, out = set(), []
    for item in items:
        # Drop formatting artifacts before dedup so they never reach the filer
        # and become a junk issue: marker-only lines ("**", "-", "..."; GitHub
        # #1097) and 'Follow-ups' headers echoed as content ("**Follow-ups:**";
        # the #1256 review). See _is_meaningful_followup.
        if not _is_meaningful_followup(item):
            continue
        if item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return out[:_FOLLOWUP_FILE_MAX]


def _is_junk_review_followup(issue):
    """True when ``issue`` is a review-followup whose flagged corner case is a
    formatting artifact rather than a corner case:

    * a marker-only line (GitHub #1084, "Review follow-up (#882): **"; the same
      shape as #1074, "Review follow-up (#1003): **", #1069,
      "Review follow-up (#1007): **", and #1056, "Review follow-up (#1050): **"); or
    * a 'Follow-ups' section header echoed as the corner case ("Review follow-up
      (#1256): **Follow-ups:**", filed from the #1256 review) — it carries the
      word 'Follow-ups', so a letter/digit test alone mistakes it for content.

    ``_is_meaningful_followup`` stops NEW junk of these shapes from being filed,
    but the issues filed before the filter landed stay open — and the engine
    then churns on them forever: there is no corner case to describe, so no
    reporter can ever supply the "missing details" the non-actionable triage
    asks for, and the issue cycles triage -> bounded retry -> ab-needs-human
    (#1174 had to be closed by a person by hand).

    Detection is deliberately narrow and provable: the body carries the filer's
    template AND every non-empty quoted ("> ") line of the flagged content
    carries no corner-case content — the same criterion the filer's parser uses.
    Everything else is left alone: a substantive follow-up such as #882 ("the
    ranks dict should be serialized alongside the events data") is never junk.
    """
    body = getattr(issue, "body", None) or ""
    if _FOLLOWUP_BODY_MARK not in body:
        return False
    quoted = [ln.lstrip().lstrip(">").strip()
              for ln in body.splitlines() if ln.lstrip().startswith(">")]
    quoted = [ln for ln in quoted if ln]
    if not quoted:
        return False  # No provable flagged content — leave it alone.
    return not any(_is_meaningful_followup(ln) for ln in quoted)


def _close_junk_review_followup(repo_obj, issue, issue_id):
    """Close a junk review-followup artifact (GitHub #1084) and record it
    terminal. The comment is fixed text — never model-written prose. The close
    is attempted first: if GitHub refuses it, nothing is recorded and no
    comment is posted, so the issue stays in the normal lane and the close is
    attempted again on the next cycle."""
    try:
        issue.edit(state="closed")
    except Exception as ce:  # noqa: BLE001 - a refused close must not record a lie
        logger.warning("Could not close junk follow-up %s: %s",
                       issue_id, type(ce).__name__)
        return False, "Junk review-followup detected, but GitHub refused the close"
    try:
        issue.create_comment(
            "🤖 **AppBuilder Triage**\n\nThis 'Review follow-up' issue carries only a "
            "markdown formatting artifact where the flagged corner case should be — "
            "there is nothing to fix, and no details can ever be supplied. The review "
            "panel's follow-up parser now drops formatting-artifact items, so this "
            "class of junk issue is no longer filed. Closing as an artifact.")
    except Exception as ce:  # noqa: BLE001 - the comment is best effort
        logger.warning("Could not post junk-followup comment to %s: %s",
                       issue_id, type(ce).__name__)
    # Best effort internally: a labeling failure never undoes the close.
    _apply_closed_label(repo_obj, issue, issue_id)
    stamp = datetime.now().isoformat()

    def record(current):
        """Terminal 'closed' record, mirroring what the GitHub state sync writes
        when it observes a close, so no retry lane picks the issue up again."""
        cur = current.get(issue_id) or {}
        current[issue_id] = {**cur,
                             "status": "closed",
                             "status_before_close": cur.get("status") or "non-actionable",
                             "timestamp": stamp, "closed_at": stamp,
                             "reason": "Junk review-followup: the flagged corner "
                                       "case is a marker-only artifact (GitHub #1084)"}

    update_processed(record)
    update_task_state(task_id=issue_id, action="end")
    return False, "Closed junk review-followup artifact"


def _followup_title_exists(gh_current, repo_name, title):
    """True when an open issue with this exact title already exists; None when
    the search failed and the answer is unknown — the caller then files anyway
    (the record-layer dedup covers retries, and losing a follow-up is worse
    than a rare duplicate)."""
    try:
        found = gh_current.search_issues('repo:%s is:issue is:open in:title "%s"'
                                         % (repo_name, title.replace('"', '\\"')))
        return bool(getattr(found, "total_count", 0))
    except Exception as e:  # noqa: BLE001 -- dedup search is best effort
        logger.warning("Follow-up dedup search failed for %s: %s", repo_name, e)
        return None


def _followup_recently_closed(gh_current, repo_name, title,
                              days=_FOLLOWUP_CLOSED_DEDUP_DAYS):
    """True when an issue with this exact title was closed within the last
    ``days`` days; None when the search failed (the caller then files anyway —
    losing a follow-up is worse than a rare duplicate)."""
    try:
        cutoff = (datetime.now() - timedelta(days=days)).date().isoformat()
        found = gh_current.search_issues('repo:%s is:issue is:closed in:title "%s" closed:>=%s'
                                         % (repo_name, title.replace('"', '\\"'), cutoff))
        return bool(getattr(found, "total_count", 0))
    except Exception as e:  # noqa: BLE001 -- dedup search is best effort
        logger.warning("Follow-up closed-search failed for %s: %s", repo_name, e)
        return None


def _followup_concern_exists(gh_current, repo_name, item):
    """True when an OPEN follow-up issue covering the same concern already
    exists — on this parent or another. Every follow-up title carries the
    parent number and the concern text, so a phrase search for the concern
    snippet catches cross-parent duplicates the exact-title search misses.
    None when the search failed (the caller then files anyway)."""
    try:
        snippet = str(item)[:100]
        found = gh_current.search_issues('repo:%s is:issue is:open in:title "Review follow-up" "%s"'
                                         % (repo_name, snippet.replace('"', '\\"')))
        return bool(getattr(found, "total_count", 0))
    except Exception as e:  # noqa: BLE001 -- dedup search is best effort
        logger.warning("Follow-up concern search failed for %s: %s", repo_name, e)
        return None


def _followup_duplicate_exists(gh_current, repo_name, title, item):
    """True when this follow-up is already tracked on GitHub: an OPEN issue
    with the same title, one CLOSED within the dedup window (a person who
    just closed it does not want it refiled), or an open follow-up on
    ANOTHER parent covering the same concern. None when every search failed —
    the caller then files anyway (losing a follow-up is worse than a rare
    duplicate)."""
    open_hit = _followup_title_exists(gh_current, repo_name, title)
    if open_hit:
        return True
    closed_hit = _followup_recently_closed(gh_current, repo_name, title)
    if closed_hit:
        return True
    concern_hit = _followup_concern_exists(gh_current, repo_name, item)
    if concern_hit:
        return True
    if open_hit is None and closed_hit is None and concern_hit is None:
        return None
    return False


def _file_followup_items(gh_current, repo_name, gh_repo, issue, issue_id, items):
    """File the given follow-up items as separate GitHub issues.

    Deduplicated twice: against this issue's processed record (retries never
    refile) and against GitHub (an open issue with the same title, one closed
    within the dedup window, or the same concern on another parent — see
    ``_followup_duplicate_exists``). Returns the titles filed this call.
    """
    # Titles already filed for this issue, from its processed record.
    rec = load_processed().get(issue_id) or {}
    already = set(rec.get("review_followups") or [])
    num = getattr(issue, "number", None)
    todo = []
    for item in items:
        title = ("Review follow-up (#%s): %s" % (num if num is not None else "?", item))[:200]
        if title in already:
            continue
        if _followup_duplicate_exists(gh_current, repo_name, title, item):
            # Already tracked (filed by an earlier run): remember it so
            # this issue's retries stop searching for it.
            already.add(title)
            continue
        todo.append((title, item))
    filed = []
    if todo:
        # Ensure both labels exist once; cheap no-ops when already present.
        for lbl in ("automated-fix", "review-followup"):
            github_ops._ensure_label(gh_repo, lbl)
        for title, item in todo:
            body = ("🤖 " + _FOLLOWUP_BODY_MARK + "\n\n"
                    "The reviewers approved the fix but flagged this corner case as "
                    "non-blocking. It is tracked here so it is worked separately and "
                    "never holds up a fix again.\n\n"
                    "> %s\n" % item)
            if isinstance(num, int):
                body += "\nSource: https://github.com/%s/issues/%d" % (repo_name, num)
            gh_repo.create_issue(title=title, body=body,
                                 labels=["automated-fix", "review-followup"])
            filed.append(title)
            logger.info("Filed review follow-up for %s: %s", issue_id, title)
    # Record the filed titles on the issue's record so retries never refile.
    if filed or (already - set(rec.get("review_followups") or [])):
        def _record(current):
            """Append the known titles; a removed record is simply gone."""
            cur = current.get(issue_id)
            if cur is None:
                return
            cur["review_followups"] = sorted(set(cur.get("review_followups") or []) | already)
        update_processed(_record)
    return filed


def _file_review_followups(gh_current, repo_name, gh_repo, issue, issue_id, critique):
    """File a review's non-blocking 'Follow-ups' as separate GitHub issues.

    A reviewer that Approves may still list corner cases under 'Follow-ups'
    (see ``reviewer_prompt``); they must not block the fix and must not be
    lost, so each becomes its own tracked issue, worked separately. The engine
    normally does NOT call this at review time any more: filing is deferred
    until the parent fix lands (``_defer_review_followups`` stores the items,
    ``_flush_pending_review_followups`` files them once the fix PR merges or
    the fix is committed directly). NON-BLOCKING by contract: every failure is
    logged and swallowed — a review that Approves is never held up or failed
    by filing. Returns the titles filed this call.
    """
    try:
        items = _parse_review_followups(critique)
        if not items:
            return []
        return _file_followup_items(gh_current, repo_name, gh_repo, issue, issue_id, items)
    except Exception as e:  # noqa: BLE001 -- filing never blocks a review
        logger.warning("Could not file review follow-ups for %s: %s", issue_id, e)
        return []


def _defer_review_followups(issue_id, critique):
    """Store an approved review's non-blocking follow-ups on the issue's record
    WITHOUT filing GitHub issues yet.

    Filing waits until the parent fix lands: the engine publishes the fix as a
    direct commit (the follow-ups are filed immediately — there is no PR to
    wait for) or as a PR (the merge sweep files them once the PR merges to
    dev/deployed, and drops them when the PR is closed without merging).
    Filing at review time — before the fix is pushed or merged — filed
    follow-ups for fixes that never landed. NON-BLOCKING by contract: failures
    are logged, never raised. Returns the deferred items.
    """
    try:
        items = _parse_review_followups(critique)
        if not items:
            return []

        def record(current):
            """Append the items to the pending list, deduped case-insensitively
            (a retry re-reviews and must not stack duplicates)."""
            cur = current.get(issue_id)
            if cur is None:
                return
            pending = list(cur.get("review_followups_pending") or [])
            seen = {str(i).lower() for i in pending}
            for item in items:
                if item.lower() not in seen:
                    pending.append(item)
                    seen.add(item.lower())
            cur["review_followups_pending"] = pending

        update_processed(record)
        return items
    except Exception as e:  # noqa: BLE001 -- deferring never blocks a review
        logger.warning("Could not defer review follow-ups for %s: %s", issue_id, e)
        return []


def _flush_pending_review_followups(gh_current, issue_id):
    """File the review follow-ups deferred while the parent fix awaited merge.

    Called once the parent PR has merged (the merge sweep) or the fix landed
    as a direct commit. Files every pending item — deduplicated against open
    issues, recently closed issues and the same concern on another parent —
    then clears the pending list: each item was either filed or found already
    tracked. NON-BLOCKING by contract: on any failure the pending list is left
    intact for the next attempt and [] is returned.
    """
    try:
        rec = load_processed().get(issue_id) or {}
        pending = list(rec.get("review_followups_pending") or [])
        if not pending:
            return []
        repo_name, _, number = issue_id.rpartition(":")
        repo = gh_current.get_repo(repo_name)
        issue = repo.get_issue(int(number)) if number.isdigit() else None
        if issue is None:
            return []
        filed = _file_followup_items(gh_current, repo_name, repo, issue, issue_id, pending)

        def clear(current):
            """Every pending item was filed or found already tracked."""
            cur = current.get(issue_id)
            if cur is None:
                return
            cur["review_followups_pending"] = []

        update_processed(clear)
        return filed
    except Exception as e:  # noqa: BLE001 -- filing never blocks a merge sweep
        logger.warning("Could not file deferred review follow-ups for %s: %s", issue_id, e)
        return []


def _spend_gate_hold_seconds(config):
    """Seconds this review should HOLD while the AI spend gate is shut, else 0.

    Fleet rule 1.10: when today's paid AI spend reaches the gate, paid models
    stop being offered (unavailable_reason "spend_gate") until local midnight
    or a person's Continue. A review that needs such a model cannot run, so it
    must HOLD and re-check when the gate reopens — queue_for_retry would burn
    its bounded retries against a gate that stays shut for hours and escalate a
    fix to a person over it. Returns >0 only when the gate is closed AND at
    least one reviewer-eligible candidate is gate-blocked: the gate — not a
    missing configuration — is why no reviewer could be seated.
    """
    try:
        if not ai_spend.closed(config):
            return 0.0
        candidates = llm_client._enumerate_candidates(config)
    except Exception as e:  # noqa: BLE001 -- the gate check must never block review
        logger.debug("review_fix: spend-gate hold check failed: %s", e)
        return 0.0
    patterns = _panel_allowlist(config)
    gated = [c for c in candidates
             if not c.get("available", True) and c.get("unavailable_reason") == "spend_gate"
             and (not patterns or _model_allowed(c.get("model"), patterns))]
    if not gated:
        return 0.0
    return max(0.0, ai_spend.seconds_left_today())


def _frontier_rework_local(last_failure, used_model_out):
    """True when the coder should be the free/local tier: the last attempt was
    rejected (or approved below the bar) by the FRONTIER seat, and was not
    already written by a free/local model. The findings then get a free/local
    try; the review ladder restarts at its free seats either way."""
    used = used_model_out or {}
    key = used.get("key")
    provider = (used.get("provider") or (key[0] if isinstance(key, (tuple, list)) and key else "") or "").lower()
    model = (used.get("model") or "").lower()
    already_free = (provider in ("lm", "lm_pool")
                    or used.get("cost_tier") == "free"
                    or (provider == "openrouter" and (model.endswith(":free") or model == "openrouter/free")))
    return (isinstance(last_failure, dict) and last_failure.get("kind") == "review_rejected"
            and last_failure.get("stage") == "frontier"
            and not already_free)


def review_fix(repo_path, issue_body, proposed_fixes, force_cloud=None, task_id=None,
               builder_n=None, builder_key=None, diff_override=None, repo=None, head_sha=None,
               progress=None):
    """Run a cross-provider reviewer panel on a proposed fix.

    progress: optional (task_id, label) whose Working on now card shows the
    panel's progress ("Panel 1: 2 of 3 reviewers done"); defaults to task_id.

    builder_key: the builder's already-resolved ModelKey (e.g. apply_ai_fix's
    used_model_out=) — the picker-based fix-generation call site's preferred
    way to identify the builder, with no slot number involved. Preferred over
    builder_n when given.

    builder_n: legacy fallback — which provider slot (1/2/3) generated the fix
    being reviewed, for callers that haven't converted to the requirements=
    path yet. Reviewers are all OTHER configured providers — the builder is
    never asked to review its own work. If neither builder_key nor builder_n
    is given, builder_n is inferred from force_cloud. Pass builder_n=0 when
    there is no builder to exclude (e.g. a human-authored PR pre-review) so
    EVERY configured provider reviews.

    diff_override: a pre-computed diff string to review INSTEAD of computing one
    from ``repo_path``'s working tree. This lets a caller review a diff that is
    not checked out — e.g. pr_review feeding a GitHub PR's diff into the same
    panel. When given, ``repo_path`` may be None and ``proposed_fixes`` empty.

    If a reviewer provider is unavailable (offline, credit-exhausted, or errored):
      - If surviving reviewers reach confidence >= 0.80 with Approve: skip missing reviewer, proceed.
      - Otherwise: return {"status": "pending_review", "reason": ...} so the caller
        can queue the issue for manual approval or retry once providers come back.
    """
    # Load settings.
    logger.info("Running Reviewer Panel pass...")
    config = load_config()

    # The configured LM review seats (review, then review_deep) must run before
    # any cloud reviewer, whatever the ladder switch says. With none mapped there is
    # nothing local to run: block rather than let a cloud reviewer approve alone.
    local_seats = _lm_review_filters(config)
    if not local_seats:
        logger.warning("review_fix: no LM review task is mapped; not reviewing in the cloud.")
        return {"status": "local_unavailable", "reason": "no_local_review_seats_configured"}

    # Determine which provider built the fix — builder_key (a resolved
    # ModelKey) is preferred when given; the legacy slot-numbered fallback
    # below only applies for callers that still pass builder_n/force_cloud
    # (see _select_review_panel's docstring for how each maps to an exclusion).
    if builder_key is None and builder_n is None:
        builder_n = 2 if force_cloud is True else 1

    # Build the reviewer panel: try the review ladder first, fall back to the
    # existing panel picker when the ladder is not active or not available.
    ladder = _review_ladder(config, builder_n=builder_n, builder_key=builder_key)
    if ladder is not None:
        panel_candidates = ladder["filters"] + [ladder["frontier"]]
    else:
        panel_candidates = _select_review_panel(config, builder_n=builder_n, builder_key=builder_key)

    # One reviewer entry per seated candidate; each knows the whole panel's keys.
    reviewers = []
    for c in panel_candidates:
        reviewers.append({"name": _reviewer_name(c), "candidate": c, "panel_candidates": panel_candidates})
    panel_keys = {m.get("candidate", {}).get("key") for m in reviewers if m.get("candidate", {}).get("key")}
    for r in reviewers:
        r["seated_panel_keys"] = panel_keys

    # The AI spend gate may be the very reason no reviewer could be seated:
    # paid models stop being offered while it is shut. HOLD rather than
    # queue_for_retry — the gate stays shut for hours, and burning the bounded
    # retry budget against it would escalate a fix to a human over a gate that
    # reopens on its own at local midnight (or on a person's Continue).
    if not reviewers:
        _hold_s = _spend_gate_hold_seconds(config)
        if _hold_s > 0:
            logger.warning("review_fix: AI spend gate is closed (%.0f s until it reopens); "
                           "holding review instead of queueing for retry.", _hold_s)
            return {"status": "spend_gate_hold", "reason": "ai_spend_gate_closed",
                    "retry_after_s": _hold_s}

    if not reviewers and _panel_allowlist(config):
        # Frontier-only policy: never fall back to an arbitrary model.
        patterns = _panel_allowlist(config)
        logger.warning("review_fix: no allowlisted frontier reviewer available (need one of: %s)",
                       ", ".join(patterns))
        return {"status": "queue_for_retry",
                "reason": "no_frontier_reviewer: no allowlisted model available (need one of: "
                          + ", ".join(patterns) + ")"}

    # No reviewers and no allowlist: do not fall back to an unpinned default
    # reviewer (it could pick OpenRouter or another nonlocal cheap model).
    if not reviewers:
        logger.warning("No reviewers configured and no allowlist active. Returning queue_for_retry.")
        return {"status": "queue_for_retry", "reason": "no_reviewers_configured"}

    # With the ladder the LM seats are already the leading panel seats; the
    # fallback panel gets them prepended so they still run first.
    local_filters = ([] if ladder is not None else
                     [{"name": _reviewer_name(c), "candidate": c} for c in local_seats])
    all_reviewers = local_filters + reviewers
    panel_candidates = [r["candidate"] for r in all_reviewers if r.get("candidate")]
    panel_keys = {c["key"] for c in panel_candidates if c.get("key")}
    for r in all_reviewers:
        r["panel_candidates"] = panel_candidates
        r["seated_panel_keys"] = panel_keys

    # Show reviewers the actual working-tree DIFF (parse_and_apply already wrote
    # the change) rather than dumping full file bodies — a targeted edit to a large
    # file would otherwise flood the review prompt with ~1MB of unchanged code and
    # blow the provider limit. Fall back to (capped) file bodies if no diff.
    fix_details = ""
    if diff_override is not None:
        # Caller supplied the diff (e.g. a PR diff not checked out locally) —
        # review it directly, skip the working-tree git diff. pr_review._pr_diff_text
        # already budgets this to _PANEL_DIFF_CHARS (60000, per-file capped at
        # _PANEL_PATCH_CHARS) — re-truncating it here at a tighter flat cap silently
        # re-introduced the exact cs#65 bug d504df3 fixed one layer up: on PR #759 it
        # clipped llm_client.py's diff to 2% of its content and the panel rejected
        # reasoning almost entirely from what it couldn't see. Trust the caller's budget.
        diff_text = str(diff_override or "")
    else:
        try:
            diff_text = git.Repo(repo_path).git.diff("HEAD")
        except Exception as e:  # noqa: BLE001
            logger.debug(f"review_fix: git diff unavailable ({e}); using file bodies")
            diff_text = ""
        # No caller-side budgeting on this path (raw working-tree diff, not the
        # per-file-capped PR diff above) — cap it ourselves. A flat cap alone lets
        # one large file's diff consume the entire budget, starving the other
        # changed files the reviewer needs; cap each file's patch first (as
        # _pr_diff_text does), then the total. This total is tighter than
        # _PANEL_DIFF_CHARS (60000) because this path ALSO appends inline
        # full-file context: the whole reviewer prompt must stay inside
        # _REVIEW_TOTAL_MAX_CHARS or the local pool model stubs past its ~24k
        # working envelope. 40000 leaves room for the full 24000 context cap in
        # the common case.
        diff_text = _truncate_diff(_cap_diff_per_file(diff_text, _REVIEW_DIFF_PER_FILE_CHARS), 40000)
    # Use the diff if there is one; otherwise list the proposed file contents (capped).
    if diff_text.strip():
        fix_details = diff_details(diff_text)
    else:
        for path, code in proposed_fixes.items():
            body = str(code) if len(str(code)) <= 8000 else _trunc(str(code), 8000)
            fix_details += f"\n--- FILE: {path} ---\n{body}\n"

    prompt = reviewer_prompt(issue_body, fix_details)
    # NOTE: the tool-primed addendum used to be appended here, to one shared
    # `prompt` handed to every reviewer regardless of provider. Moved into
    # _run_reviewer_turn, which resolves each reviewer's actual provider and
    # only adds it for providers that can actually receive `tools=` — see its
    # docstring for why (claude_cli silently drops tools and got confused).

    # A local checkout for claude_cli reviewers' native Read/Grep/Glob/git
    # tools (see _run_reviewer_turn / _ensure_review_checkout), and — for any
    # provider — a size-limit-free, API-call-free source for fetch_repo_file.
    #
    # Deliberately NOT acquired unconditionally: _ensure_review_checkout does a
    # FULL clone (no --depth) when it has to make one, which is far too costly
    # to pay on every PR pre-review. So:
    #   * an EXISTING checkout (the bug-fix pipeline's working tree) is reused
    #     whenever there is one — that path is free, it just returns repo_path;
    #   * a fresh clone is still only made for claude_cli, which cannot work
    #     without one.
    # Every other reviewer falls back to the API, which now handles >1MB files
    # via the Git Blobs API (see _repo_file_text), so nothing depends on this.
    checkout_path, checkout_is_temp = (None, False)
    _wants_clone = any(((r.get("candidate") or {}).get("provider") or "").lower().strip() == "claude_cli"
                       for r in reviewers)
    if _wants_clone or (repo_path and os.path.isdir(repo_path)):
        checkout_path, checkout_is_temp = _ensure_review_checkout(repo_path, repo, head_sha, config)

    # Votes collected, and names of reviewers that failed.
    votes = []
    failed_reviewers = []
    filter_votes = []

    progress_task, progress_label = progress or (task_id, "Review panel")
    progress_done = []
    for r in all_reviewers:
        _progress(progress_task, model=(r.get("candidate") or {}).get("model"))
    _progress(progress_task, "%s reviewing the diff — 0 of %d reviewers done" % (progress_label, len(all_reviewers)),
              stage="review")

    def _review_one(r, allow_fallback=True):
        """Run one reviewer from this panel and return (vote, failed_name)."""
        # Pass the shared prompt, checkout and panel details.
        result = _reviewer_vote(r, prompt, checkout_path, task_id, repo, head_sha, config, panel_keys=panel_keys,
                                panel_candidates=panel_candidates, allow_fallback=allow_fallback)
        # Count finished seats for the progress line; the panel runs serially.
        progress_done.append(r["name"])
        _progress(progress_task, "%s reviewing the diff — %d of %d reviewers done (last: %s)" % (
            progress_label, len(progress_done), len(all_reviewers),
            (r.get("candidate") or {}).get("model") or r["name"]))
        return result

    try:
        if ladder is not None:
            # Ladder seats retry their own model only; see _reviewer_vote.
            return _run_review_ladder(reviewers, lambda r: _review_one(r, allow_fallback=False),
                                      ladder["pass_confidence"])
        else:
            # Local filters can reject but never contribute to the fallback panel's verdict.
            filter_votes, _filter_failed, rejected = _run_review_filters(
                local_filters, all_reviewers, lambda r: _review_one(r, allow_fallback=False),
                _REVIEW_PASS_FLOOR)
            if rejected is not None:
                return rejected
            # Existing panel path: run all reviewers serially, one at a time.
            # Serial (not parallel) so a contended LM pool is never hit by
            # simultaneous dispatches — parallel dispatch was a root cause of
            # the dispatch_outcome_unknown wedges seen under load.
            results = [_review_one(r) for r in reviewers]
            for vote, failed in results:
                if vote is not None:
                    votes.append(vote)
                if failed is not None:
                    failed_reviewers.append(failed)
    except llm_client.LmPoolDeferred as e:
        return {"status": "awaiting_local", "reason": str(e)}
    except llm_client.LmPoolDispatchUnknown as e:
        return {"status": "dispatch_outcome_unknown", "reason": str(e)}
    except llm_client.LmPoolUnavailable as e:
        return {"status": "local_unavailable", "reason": str(e)}
    # Always delete a temporary review clone.
    finally:
        if checkout_is_temp and checkout_path:
            import shutil
            shutil.rmtree(checkout_path, ignore_errors=True)

    if not votes:
        # Every configured reviewer errored (transient network/provider issue,
        # a tool-calling edge case, a malformed response) — NOT the panel
        # actually judging the fix. This used to return a hard 0%-confidence
        # Reject, which reads identically to "the panel looked at this and
        # rejected it" everywhere it's rendered (PR row, GitHub comment) even
        # though no reviewer produced an opinion at all. Queue for retry
        # instead, same as the pre-check above for all-offline — the caller
        # (process_single_issue) already handles this status by retrying in an
        # hour; PR review's _render_panel already renders it as "Panel
        # unavailable this pass" rather than a false verdict.
        _names = ", ".join(failed_reviewers) if failed_reviewers else "reviewer(s)"
        logger.warning("review_fix: all %d reviewer(s) failed to produce a parseable response (%s).",
                       len(reviewers), _names)
        return {"status": "queue_for_retry", "reason": "all_reviewers_failed: %s" % _names,
                "seats": [r["name"] for r in all_reviewers]}

    # Average confidence, the panel's verdict, and all critiques joined into one string.
    avg_conf, final_verdict = panel_verdict(votes, len(failed_reviewers))
    critiques, reviews = _build_critique_reviews(filter_votes + votes)
    for review in reviews[:len(filter_votes)]:
        review["filter"] = True

    # If some reviewers were skipped, decide whether to proceed or queue.
    if final_verdict == "Retry":
        reason = (
            f"Reviewers {failed_reviewers} unavailable and surviving panel confidence "
            f"{avg_conf:.2f} < {SKIP_CONFIDENCE_THRESHOLD} or not unanimous."
        )
        logger.warning(f"Queuing for manual approval: {reason}")
        return {
            "status": "queue_for_retry",
            "reason": reason,
            "partial_confidence": avg_conf,
            "partial_votes": votes,
            "critique": critiques,
            "reviews": reviews,
            "seats": [r["name"] for r in all_reviewers],
        }
    if failed_reviewers:
        logger.warning(
            f"Skipped unavailable reviewers {failed_reviewers} — "
            f"surviving panel approved with confidence {avg_conf:.2f} (>= {SKIP_CONFIDENCE_THRESHOLD}). Proceeding."
        )

    # Return the panel result.
    # failed_reviewers: seats that gave no usable vote. The PR comment names
    # them, so every review lists its whole panel (the local review skill reads
    # its seats from there) and an operator can see which reviewer failed. The
    # two queue_for_retry returns above carry the whole panel as `seats` instead.
    return {"confidence": avg_conf, "verdict": final_verdict, "critique": critiques,
            "reviews": reviews, "failed_reviewers": failed_reviewers, "panel_size": len(reviewers),
            "panel_models": [(r["candidate"] or {}).get("model") or "" for r in reviewers]}

#: Failure kind -> operator-facing label. The pipeline knows precisely why it
#: gave up; before this the UI showed a generic sentence and the reason lived
#: only in the logs.
_FAILURE_LABELS = {
    "review_rejected": "Reviewers rejected the fix",
    "low_confidence":  "Confidence below threshold",
    "qa_failed":       "Fix failed QA tests",
    "error":           "Error during fix",
    "invalid_json":    "AI output was not parseable JSON",
    "empty_response":  "AI returned an empty response",
    "no_json":         "AI replied without a JSON object",
    "truncated_json":  "AI response was cut off mid-object",
    "edit_anchor_miss": "Edit search text did not match the file",
    "fleet_owned_file": "Fix only touched files synced from lm",
    "no_edits":        "AI returned no edits",
    "unsafe_rewrite":  "Fix rejected as an unsafe/truncated rewrite",
    "unknown":         "No verified fix found",
}


def _failure_summary(last_failure, attempts):
    """One line naming why the run gave up, cause first.

    Shown truncated in the status table, so the distinguishing part -- the label
    and any confidence numbers -- has to come before the boilerplate, not after.
    """
    # Failure kind and its label, plus any confidence/threshold numbers.
    kind = (last_failure or {}).get("kind") or "unknown"
    label = _FAILURE_LABELS.get(kind, _FAILURE_LABELS["unknown"])
    conf = (last_failure or {}).get("confidence")
    thr = (last_failure or {}).get("threshold")
    # Extra details: confidence vs threshold, then the start of the detail text.
    bits = []
    try:
        if conf is not None:
            bits.append(f"confidence {float(conf):.0%}"
                        + (f" < required {float(thr):.0%}" if thr is not None else ""))
    except (TypeError, ValueError):
        pass
    detail = str((last_failure or {}).get("detail") or "").strip()
    if detail:
        bits.append(detail[:160])
    # "<label> after N attempt(s) — <details>".
    head = f"{label} after {attempts} attempt(s)"
    return head + (" — " + "; ".join(bits) if bits else "")


def _confidence_valid(value):
    """True when a reviewer's RAW confidence is a real number in 0..100.

    ``_norm_confidence`` turns anything unusable into 0.0, which hides a
    malformed local filter answer behind a valid-looking vote. Numeric strings
    pass; booleans, NaN, infinity, negatives and values above 100 do not."""
    if isinstance(value, bool):
        return False
    try:
        c = float(value)
    except (TypeError, ValueError):
        return False
    return 0.0 <= c <= 100.0   # NaN fails both comparisons; inf exceeds 100


def _norm_confidence(value):
    """Coerce a reviewer's ``confidence`` to the 0.0–1.0 scale every consumer assumes.

    Models answer this prompt on BOTH scales — 0.95 and 95 alike — because "95%
    confidence" reads naturally either way. Left raw, a 0–100 answer sails past
    every gate keyed to a fraction (SKIP_CONFIDENCE_THRESHOLD 0.80, the
    ``avg >= 0.90`` implicit approval in both panels, the ``>= 0.999`` auto-commit
    gate) and renders as "confidence 9500%" in the PR comment. Anything above 1 is
    therefore read as a percentage; the result is clamped so a nonsense value can
    never exceed certainty. Non-numeric/missing → 0.0 (no confidence, not a crash).
    """
    # Non-numbers count as no confidence.
    try:
        c = float(value)
    except (TypeError, ValueError):
        return 0.0
    if c != c or c in (float("inf"), float("-inf")):   # NaN / inf
        return 0.0
    # Values above 1 are percentages; clamp to 0..1.
    if c > 1.0:
        c /= 100.0
    return max(0.0, min(1.0, c))


#: Failure kinds where NO accepted change was produced because the model either
#: found nothing to change (``no_edits``) or produced something the reviewers did
#: not accept (``review_rejected`` / ``low_confidence``). These are the only states
#: where "the code is already correct" is a plausible explanation, so they are the
#: only ones worth an already-resolved check. Mechanical output failures (bad or
#: truncated JSON, missed edit anchors, unsafe rewrite) and ``qa_failed`` (a change
#: WAS made and broke tests) are never evidence of an already-fixed tree.
_RESOLVED_CHECK_KINDS = frozenset({"no_edits", "review_rejected", "low_confidence"})


def _should_check_already_resolved(last_failure, config):
    """Pure gate (no LLM/network): run the already-resolved verification only for
    failure kinds that mean 'the model engaged but produced no accepted change',
    and only when the feature is enabled (config ``verify_already_resolved``,
    default on)."""
    # Feature turned off.
    if not (config or {}).get("verify_already_resolved", True):
        return False
    # Only for failure kinds where "already fixed" is plausible.
    kind = (last_failure or {}).get("kind") or "unknown"
    return kind in _RESOLVED_CHECK_KINDS


def _resolved_gate(result, config):
    """Pure decision: given the verifier's parsed result, decide whether to mark
    the issue resolved. Deliberately strict — requires an explicit ``resolved`` is
    true, non-empty ``evidence``, and a ``confidence`` at/above the configured
    threshold (config ``resolved_confidence_threshold``, default 0.85) — so an
    unsure or hallucinated verdict falls through to the normal failure path."""
    # Must say resolved and give evidence.
    if not isinstance(result, dict) or not result.get("resolved"):
        return False
    if not str(result.get("evidence") or "").strip():
        return False
    # Confidence must be a number at or above the threshold (default 0.85).
    try:
        conf = float(result.get("confidence"))
    except (TypeError, ValueError):
        return False
    try:
        threshold = float((config or {}).get("resolved_confidence_threshold", 0.85))
    except (TypeError, ValueError):
        threshold = 0.85
    return conf >= threshold


#: Landed-fix pre-check tuning. Few commits and a bounded diff: this runs before
#: any attempt, so it must stay cheap.
_LANDED_FIX_MAX_COMMITS = 5
_LANDED_FIX_DIFF_BUDGET = 20000


def _should_precheck_landed_fix(config):
    """Gate for the landed-fix pre-check (config ``precheck_landed_fix``).

    Shares ``verify_already_resolved``'s off switch: the pre-check only ever
    ENDS in that verification, so disabling the verification must disable this
    too, otherwise the gate would be advertised and not honoured."""
    # Off when already-resolved checks are off, else follow its own setting (default on).
    cfg = config or {}
    if not cfg.get("verify_already_resolved", True):
        return False
    return bool(cfg.get("precheck_landed_fix", True))


def _landed_fix_commits(repo_git, issue_num, limit=_LANDED_FIX_MAX_COMMITS):
    """Commits already on this branch whose message references *issue_num*.

    "Was this already fixed?" is a question git answers with certainty in
    milliseconds and zero tokens. verify_already_resolved instead infers it from
    file contents -- and for a 2 MB WebUI/main.js its 24 000-char budget shows
    the model the first ~1% of the file, which is almost never where the fix is,
    so the check could not succeed even when the fix was plainly there.

    Anchored on non-digit boundaries so #44 does not match #440 or #4400.
    """
    # Search history for commit messages that mention #<issue_num>, as "sha<US>subject".
    try:
        out = repo_git.git.log(
            "--extended-regexp",
            "--grep=(^|[^0-9])#%d([^0-9]|$)" % int(issue_num),
            "--max-count=%d" % int(limit),
            "--pretty=format:%H%x1f%s",
        )
    except Exception as e:  # noqa: BLE001 - a scan failure must never block a fix
        logger.debug("landed-fix scan failed: %s", e)
        return []
    # Parse each line into a {sha, subject} entry.
    commits = []
    for line in (out or "").splitlines():
        if "\x1f" not in line:
            continue
        sha, subject = line.split("\x1f", 1)
        if sha.strip():
            commits.append({"sha": sha.strip(), "subject": subject.strip()})
    return commits


def _added_lines(diff_text, limit=40):
    """Substantive added lines of a unified diff (no +++ header, no blank/brace
    noise that would match anywhere in any file)."""
    # Collect added lines (skipping the +++ header) that are long enough to mean something.
    out = []
    for line in (diff_text or "").splitlines():
        if not line.startswith("+") or line.startswith("+++"):
            continue
        body = line[1:].strip()
        if len(body) < 12:
            continue
        out.append(body)
        if len(out) >= limit:
            break
    return out


def _landed_fix_still_applied(repo_git, commits, min_ratio=0.6):
    """True when the landed commits' added lines are STILL in the working tree.

    Guards the regression case: a commit referencing the issue exists in history,
    but the change was later reverted or overwritten, so the bug is genuinely
    back and a fix really is needed. Deterministic -- no model involved.

    Checks EVERY commit that references the issue, not just the newest
    (``commits[0]``): a newer, unrelated commit that happens to mention the
    issue (e.g. "reopening #488", "revert fix for #488") would otherwise be
    the only evidence consulted, and its added lines being trivially present
    (or its diff having few/no additions) says nothing about whether the
    ACTUAL fix commit further back is still applied. The strongest ratio
    across all referencing commits is used, so a genuine still-applied fix is
    found even when it isn't the most recent issue-referencing commit.
    """
    # Track the best match ratio across all commits that mention the issue.
    root = repo_git.working_dir
    best_ratio = 0.0
    for commit in commits or []:
        try:
            # Read the commit's diff with no context lines.
            diff = repo_git.git.show(commit["sha"], "--unified=0", "--format=")
        except Exception as e:  # noqa: BLE001
            logger.debug("landed-fix diff read failed for %s: %s",
                         commit.get("sha"), e)
            continue
        # Commits that added nothing tell us nothing.
        added = _added_lines(diff)
        if not added:
            continue
        # Read the current contents of the files that commit touched.
        cache = {}
        for rel in _diff_files(diff):
            full = _safe_repo_target(root, rel, what="landed-fix read")
            if not full:
                continue
            try:
                with open(full, "r", encoding="utf-8", errors="replace") as fh:
                    cache[rel] = fh.read()
            except OSError:
                continue
        # Share of the commit's added lines that are still present; stop early once it is good
        # enough.
        haystack = "\n".join(cache.values())
        if not haystack:
            continue
        present = sum(1 for line in added if line in haystack)
        ratio = present / float(len(added))
        if ratio > best_ratio:
            best_ratio = ratio
        if best_ratio >= min_ratio:
            break
    return best_ratio >= min_ratio, best_ratio


def _diff_files(diff_text):
    """Paths touched by a unified diff."""
    return [m.group(1) for m in re.finditer(r"^\+\+\+ b/(.+)$", diff_text or "",
                                            re.MULTILINE)]


def _landed_fix_context(repo_git, commits):
    """Evidence blob for the verifier: what landed, and the diff that landed."""
    # List the matching commits.
    lines = ["A commit referencing this issue is ALREADY on this branch:"]
    for c in commits:
        lines.append("  %s  %s" % (c["sha"][:8], c["subject"]))
    # Add the newest commit's diff, truncated to the budget.
    try:
        diff = repo_git.git.show(commits[0]["sha"], "--format=")
    except Exception:  # noqa: BLE001
        diff = ""
    if diff:
        lines.append("\nThe diff that landed (truncated):\n"
                     + diff[:_LANDED_FIX_DIFF_BUDGET])
    return "\n".join(lines)


def _already_resolved_verdict(repo_git, issue_body, config, issue_id,
                              landed_context=""):
    """Run the verifier and ALWAYS log what came back.

    A declined verdict previously logged nothing at all, so "did the check run,
    and what did it say?" was unanswerable from the log -- which is why five
    issues that were already fixed looked like the feature had never fired."""
    # Ask the verifier; an error returns empty and the normal path continues.
    try:
        verdict = verify_already_resolved(
            repo_git.working_dir, issue_body, config, task_id=issue_id,
            landed_context=landed_context)
    # A local capacity wait or an uncertain dispatch must reach the caller: continuing
    # into fix generation could replay a request whose outcome is unknown.
    except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown):
        raise
    except Exception as e:  # noqa: BLE001 - never block the normal path
        logger.warning(f"already-resolved check errored for {issue_id}: {e}")
        return {}
    # No verdict: log it and return empty.
    if not verdict:
        logger.info("%s: already-resolved check returned no verdict.", issue_id)
        return {}
    # Log declined verdicts so the outcome is visible.
    if not _resolved_gate(verdict, config):
        logger.info("%s: already-resolved check DECLINED (resolved=%s, "
                    "confidence=%s, evidence=%s) — continuing with the normal path.",
                    issue_id, verdict.get("resolved"), verdict.get("confidence"),
                    "yes" if str(verdict.get("evidence") or "").strip() else "no")
    return verdict


def _resolve_as_already_fixed(issue, issue_id, repo_name, issue_num, verdict,
                              attempts, state, how=""):
    """Close *issue* as already fixed and record it as RESOLVED, not failed."""
    # Pull out the evidence and confidence, and log the resolution.
    evidence = str(verdict.get("evidence") or "").strip()
    conf = _norm_confidence(verdict.get("confidence"))
    logger.info("%s: no fix was needed — already resolved in tree "
                "(confidence %.0f%%%s); marking resolved, not failed.",
                issue_id, conf * 100, (", " + how) if how else "")
    # Tell the reporter why the issue is closing, with the evidence.
    try:
        issue.create_comment(
            "✅ **AppBuilder — already resolved**\n\n"
            "I found no code change to make because the reported problem does "
            "not appear to be present in the current code — it looks like this "
            f"was already fixed (verification confidence {conf:.0%}).\n\n"
            f"**Evidence:**\n{evidence[:1500]}\n\n"
            "Marking this as resolved. Reopen if it recurs.")
    except Exception as ce:  # noqa: BLE001
        logger.warning(f"could not post already-resolved comment to {issue_id}: {ce}")
    # Label and close the issue (best-effort).
    try:
        issue.add_to_labels("ab-already-resolved")
    except Exception:  # noqa: BLE001
        pass
    try:
        issue.edit(state="closed")
    except Exception as ce:  # noqa: BLE001
        logger.warning(f"could not close already-resolved issue {issue_id}: {ce}")
    # The bookkeeping below must not be able to raise past this point: the
    # issue may already be closed on GitHub by the call above, and a caller
    # (the landed-fix pre-check) relies on this function returning normally
    # so it can `return` instead of falling through into fix attempts on an
    # issue it just closed.
    try:
        record = {
            "status": "resolved",
            "timestamp": datetime.now().isoformat(),
            "resolution": "already_fixed",
            "evidence": evidence[:1000],
            "confidence": conf,
            "attempts": attempts,
            "original_body": issue.body,
        }
        def resolved(current):
            """Record this intentional already-fixed replacement in fresh history."""
            current[f"{repo_name}:{issue_num}"] = record

        update_processed(resolved)
    except ProcessedStoreError as ce:
        logger.error(f"GitHub resolution attempted but history was not persisted for {issue_id}: {ce}")
        update_task_state(task_id=issue_id, action="end")
        return False, f"Resolution attempted on GitHub; history persistence failed: {ce}"
    except Exception as ce:  # noqa: BLE001
        logger.warning(f"could not persist already-resolved state for {issue_id}: {ce}")
    # Refresh the issue counters, then end the task.
    try:
        recompute_issue_counters()
    except Exception:  # noqa: BLE001
        pass
    update_task_state(task_id=issue_id, action="end")
    return True, "Already resolved (no code change needed)"


def verify_already_resolved(repo_path, issue_body, config, task_id=None,
                            landed_context=""):
    """Ask a model whether the reported problem is ALREADY absent from the current
    code — i.e. the run produced no accepted fix because there is nothing left to
    fix (a re-filed/duplicate report, or a fix already merged), not because the fix
    could not be found. Returns the parsed dict
    ``{"resolved": bool, "confidence": float, "evidence": str}``. An ordinary failure
    returns ``{}``; a deferred or unknown-dispatch pool signal (LmPoolDeferred,
    LmPoolDispatchUnknown) propagates to the caller instead of returning ``{}``.

    Best-effort and side-effect-free for ordinary errors: a provider/cooldown/parse
    error yields ``{}`` so the caller falls through to the normal failure path and
    never emits a false 'resolved'. Judges ONLY from the current file contents on disk
    (the tree is pristine at HEAD by the time a run is declared failed)."""
    # Find the files relevant to the issue.
    try:
        files = identify_files_to_fix(repo_path, issue_body) or []
    # Pool capacity signals propagate to the caller instead of failing open.
    except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown):
        raise
    except Exception as e:  # noqa: BLE001
        logger.warning(f"already-resolved check: file identification failed: {e}")
        return {}
    # Read up to 6 of them, within a total size budget of 24000 characters.
    blobs, budget = [], 24000
    for rel in files[:6]:
        full = _safe_repo_target(repo_path, rel, what="already-resolved read")
        if not full:
            continue
        try:
            with open(full, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        take = text[:budget]
        blobs.append(f"=== {rel} ===\n{take}")
        budget -= len(take)
        if budget <= 0:
            break
    # With landed evidence the DIFF is the proof, so an empty file read is not
    # fatal -- it is the normal case for a multi-megabyte file whose relevant
    # region lies far past the read budget.
    if not blobs and not landed_context:
        return {}
    # Prompt: the problem, any landed-fix evidence, the code, and the strict JSON question.
    prompt = (
        f"Reported problem:\n{issue_body}\n\n"
        + (landed_context + "\n\n" if landed_context else "")
        + "Current code (the files most relevant to this problem):\n\n"
        + "\n\n".join(blobs)
        + "\n\nQuestion: Is the reported problem ALREADY resolved in the current code shown "
          "above — i.e. is there NO code change left to make because the code already behaves "
          "correctly? Judge ONLY from the code shown. If the fix is clearly already present, "
          "quote the specific current-code lines that prove it. If you are unsure, or the "
          "problem still appears present, answer resolved=false.\n"
          "Return ONLY a JSON object: {\"resolved\": boolean, \"confidence\": number between 0 "
          "and 1, \"evidence\": \"the specific current-code lines proving it, or empty\"}"
    )
    # Ask a small structured-output model.
    try:
        from model_selection import LlmRequirements
        reqs = LlmRequirements(complexity="small", needs_structured_output=True,
                               min_context_tokens=len(prompt) // 4)
        res = call_llm(prompt, system_prompt="You are a strict verification bot. Only return a JSON object.",
                       requirements=reqs, task_id=task_id)
        # Pull the JSON object out of the reply and parse it.
        raw = _extract_raw(res or "")
        if raw is None:
            return {}
        data = _robust_json_loads(raw)
        return data if isinstance(data, dict) else {}
    # Pool capacity signals propagate: an uncertain dispatch must not fall through to fix generation.
    except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown):
        raise
    # On error, log (cooldown separately) and return empty.
    except Exception as e:  # noqa: BLE001
        if is_llm_cooldown_error(e):
            logger.warning(f"already-resolved check deferred — LLM providers cooling down: {e}")
        else:
            logger.warning(f"already-resolved check failed: {e}")
        return {}


def _strip_repo_prefix(repo_root, filepath):
    """Longest trailing part of `filepath` that is an existing file under `repo_root`, else None.

    Leading directories are dropped, so "lm/core/src/x.py" finds "core/src/x.py". A wrong
    directory resolves only when the file name is unique in the repo."""
    parts = [s for s in str(filepath).replace("\\", "/").split("/") if s not in ("", ".")]
    if ".." in parts:
        return None
    for i in range(1, len(parts)):
        cand = "/".join(parts[i:])
        if os.path.isfile(os.path.join(repo_root, cand)):
            return cand
    # Last resort: a model's wrong directory ("lm/js/x.js" for "WebUI/js/x.js") resolves only
    # when exactly one file in the repo has that name, so nothing ambiguous is guessed.
    if len(parts) > 1:
        # Tracked files only, so .venv, build output and other untracked trees never match.
        import subprocess
        try:
            tracked = subprocess.run(["git", "-C", repo_root, "ls-files", "-z"], capture_output=True,
                                     timeout=20, check=True).stdout.decode("utf-8", "replace").split("\0")
        except Exception:  # noqa: BLE001
            return None
        hits = [f for f in tracked if f.rsplit("/", 1)[-1] == parts[-1]]
        if len(hits) > 1:
            return None
        if hits:
            return hits[0]
    return None


def _safe_repo_target(repo_root, filepath, what="apply fix"):
    """Resolve *filepath* under *repo_root*, rejecting absolute paths, ``..``
    traversal, and symlinks that escape the repo. Returns the absolute path or
    None (logging the reason). Shared by the full-file and targeted-edit apply
    paths so both enforce identical containment.

    ``what`` only labels the log lines. The reviewer's read-only file fetch
    reuses this guard (one containment implementation, never a second copy to
    drift), but a refused READ must not log "Refusing to apply fix …": those
    ERROR lines are harvested verbatim by log_scan.py, which would then file a
    write-failure bug for what was actually a reviewer asking for a bad path.
    """
    # Reject non-strings, absolute paths and ".." parts.
    if (not isinstance(filepath, str) or os.path.isabs(filepath)
            or ".." in filepath.replace("\\", "/").split("/")):
        logger.error(f"Refusing to {what} with unsafe path: {filepath!r}")
        return None
    # Resolve the path lexically and make sure it stays inside the repo.
    repo_root = os.path.abspath(repo_root)
    full_path = os.path.abspath(os.path.join(repo_root, filepath))
    try:
        if os.path.commonpath([repo_root, full_path]) != repo_root:
            logger.error(f"Refusing to {what} escaping repo root: {filepath!r}")
            return None
    except ValueError:
        logger.error(f"Refusing to {what} with unresolvable path: {filepath!r}")
        return None
    # No symlink anywhere on the path may lead outside the repo: realpath
    # follows every link, in parent directories as well as the final component
    # (a relative link target is resolved against its own directory, not the
    # process cwd). A leaf that does not exist yet is fine: realpath still
    # resolves the directories above it. Compared against the resolved root,
    # so a repo checkout that itself sits behind a symlink is not rejected.
    try:
        real_root = os.path.realpath(repo_root)
        real_path = os.path.realpath(full_path)
        if os.path.commonpath([real_root, real_path]) != real_root:
            logger.error(f"Refusing to write through symlink escaping repo: {filepath!r}")
            return None
    except Exception:  # noqa: BLE001
        logger.error(f"Refusing to write through unresolvable symlink: {filepath!r}")
        return None
    return full_path


# Common English / report-boilerplate words that are NOT code identifiers — kept
# out of the file-windowing search so we anchor on real symbols (e.g. a mistyped
# function name) rather than noise words that match half the file.
_ISSUE_STOP_TOKENS = {
    "error", "cannot", "undefined", "reading", "variable", "reference",
    "referenceerror", "typeerror", "null", "function", "return", "const", "await",
    "async", "true", "false", "none", "type", "line", "view", "http", "https",
    "report", "context", "severity", "filed", "console", "unknown", "this", "that",
    "with", "from", "have", "hubversion", "webuiversion", "useragent", "currentview",
    "currentsubview", "currenttenant", "tenant", "user", "runtime", "browser",
    "button", "request", "feature", "what", "wrong", "auto", "find", "properties",
}


_GREP_EXTS = (".py", ".js", ".mjs", ".ts", ".sh", ".html")


def _mask_line_values(line):
    """Mask what a source line may hold as a secret: URL userinfo, quoted or backtick string values
    and 20+ character tokens. The code shape stays; the values never reach a prompt or a log."""
    line = re.sub(r"(://)[^/\s@]+@", r"\1...@", line)
    line = re.sub(r"""(["'`])(?:\\.|(?!\1).)*\1""", r"\1...\1", line)
    return re.sub(r"\b[A-Za-z0-9+/_=-]{20,}\b", "...", line)


def _repo_grep_context(repo_path, identifiers, skip_paths=(), max_chars=6000, per_id=6):
    """Where the issue's code-like identifiers (GET_AGENTS, _KEEPALIVE_CMDS, fooBar) appear in the
    whole checkout, as "path:line: text" rows. The pool model sees only the files in the prompt,
    so this shows it every definition and use, including that a name it wants to add already
    exists. Code files only (config files may hold secrets); files already in the prompt and
    plain English words are skipped. Returns "" when nothing is found or git grep fails."""
    import subprocess
    syms = [i for i in identifiers if "_" in i or i.isupper() or (re.search(r"[a-z]", i) and re.search(r"[A-Z]", i[1:]))][:6]
    rows, used = [], 0
    for sym in syms:
        try:
            out = subprocess.run(["git", "grep", "-n", "-I", "-w", "-F", "-e", sym, "--"]
                                 + [f"*{e}" for e in _GREP_EXTS],
                                 cwd=repo_path, capture_output=True, text=True, timeout=20).stdout
        except Exception:  # noqa: BLE001 - the extra context is optional
            return ""
        hits = [ln for ln in out.splitlines() if ln.split(":", 1)[0] not in skip_paths][:per_id]
        for ln in hits:
            # Cross-file lines can hold literal secrets; drop any naming a credential.
            if re.search(r"(?i)token|secret|passw|api_?key|credential|bearer|signing|private[_ ]?key", ln):
                continue
            row = _mask_line_values(ln)[:200]
            if used + len(row) > max_chars:
                return "\n".join(rows)
            rows.append(row)
            used += len(row) + 1
    return "\n".join(rows)


def _issue_identifiers(issue_body):
    """Pull candidate code identifiers from an issue body (prioritising the
    ``Error:`` line) so a large file can be windowed around the buggy region
    instead of blindly head-truncated. Returns identifiers most-relevant-first,
    de-noised of common English / markup words."""
    # Identifiers found so far (lowercased for de-duplication) and the ordered result.
    text = str(issue_body or "")
    seen, out = set(), []

    def _add(tok):
        """Add an identifier unless it is short, a stop word, or already seen."""
        # Skip short tokens, stop words and duplicates.
        k = tok.lower()
        if len(tok) < 4 or k in _ISSUE_STOP_TOKENS or k in seen:
            return
        seen.add(k)
        out.append(tok)

    # "Error..." lines first, then the rest of the text; keep the top 12.
    err_lines = [ln for ln in text.splitlines()
                 if ln.strip().lower().lstrip("*").startswith("error")]
    for ln in err_lines:
        for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", ln):
            _add(t)
    for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", text):
        _add(t)
    return out[:12]


def _targeted_file_context(content, identifiers, max_chars, window=60, max_hits_per_id=4):
    """For a large file, return only the regions AROUND lines that mention the
    issue's identifiers — RAREST identifier first — verbatim (no line numbers, so
    the model can copy an exact search snippet). Returns None when no identifier
    matches, so the caller falls back to head-truncation.

    Ranking by rarity is essential: a distinctive symbol (e.g. the exact mistyped
    function name) usually pinpoints the bug AND sits next to its correctly-spelled
    twin, while a common word from the issue ("ldap", "user") can match hundreds of
    lines. Emitting windows in file order let the common word fill the whole budget
    with noise before ever reaching the buggy region, so the model saw only "symbol
    not found" and invented a no-op stub instead of fixing the typo. We instead emit
    the rarest identifiers' neighbourhoods first (capped per identifier), so the
    pinpoint region — with its correct twin — is always in-context."""
    # No identifiers: nothing to search for.
    if not identifiers:
        return None
    # For each identifier, find the lines that mention it.
    lines = content.split("\n")
    n = len(lines)
    id_hits = []
    for idn in identifiers:
        hits = [i for i, ln in enumerate(lines) if idn in ln]
        if hits:
            id_hits.append((len(hits), idn, hits))
    if not id_hits:
        return None
    id_hits.sort(key=lambda t: t[0])  # rarest (most distinctive) identifier first

    covered = []  # emitted [start, end) ranges — skip windows that overlap these

    def _overlaps(s, e):
        """True if the range [s, e) overlaps a window already emitted."""
        return any(s < ce and cs < e for cs, ce in covered)

    # Emit windows around each identifier's first few hits, skipping overlaps, until the
    # budget runs out.
    parts, total = [], 0
    for _cnt, _idn, hits in id_hits:
        for i in hits[:max_hits_per_id]:
            s, e = max(0, i - window), min(n, i + window + 1)
            if _overlaps(s, e):
                continue
            seg = f"\n... (showing lines {s + 1}-{e}) ...\n" + "\n".join(lines[s:e])
            if total + len(seg) > max_chars:
                # Budget exhausted. The rare/distinctive regions are emitted first,
                # so whatever is already collected is the most relevant context.
                if parts:
                    return "\n".join(parts)
                return seg[:max(0, max_chars)] + "\n... [window truncated] ..."
            # Keep this window and remember its range.
            parts.append(seg)
            covered.append((s, e))
            total += len(seg)
    return "\n".join(parts) if parts else None


def _publication_boundary_requirement(repo_git, config, repo_name):
    """Require a human PR when the staged tree hits a boundary or cannot be checked."""
    try:
        paths = [p for p in repo_git.git.diff("--cached", "--name-only").splitlines()
                 if p.strip()]
        hits = feature_boundary.boundary_hits(paths, config.get("feature_boundaries") or [])
    except Exception as error:
        reason = (f"Core-systems boundary check failed ({type(error).__name__}); "
                  "human-reviewed PR required")
        logger.warning(f"Boundary check failed for {repo_name} ({error}); fail-closed to human-reviewed PR.")
        return True, reason
    if not hits:
        return False, ""

    ids = ", ".join(hit.get("id", "?") for hit in hits)
    reason = f"Diff touches core-systems boundary path(s): {ids}; human-reviewed PR required"
    logger.info(f"Direct push blocked for {repo_name}: {reason}")
    return True, reason


def _cap_fix_prompt_text(config, issue_body, error_context):
    """Return (issue_body, error_context) cut to the fix_prompt_issue_chars and
    fix_prompt_error_chars knobs (defaults 12000 and 6000; 0 turns a cap off).
    Keeps the head of each: the title and first findings carry the cause."""
    issue_cap = int(config.get("fix_prompt_issue_chars", 12000) or 0)
    error_cap = int(config.get("fix_prompt_error_chars", 6000) or 0)
    if issue_cap > 0 and issue_body and len(str(issue_body)) > issue_cap:
        logger.info(f"apply_ai_fix: issue text cut from {len(str(issue_body))} to {issue_cap} chars")
        issue_body = _trunc(issue_body, issue_cap)
    if error_cap > 0 and error_context and len(str(error_context)) > error_cap:
        logger.info(f"apply_ai_fix: retry error text cut from {len(str(error_context))} to {error_cap} chars")
        error_context = _trunc(error_context, error_cap)
    return issue_body, error_context


def _fix_body_for_coder(fix_body, issue_text):
    """Return fix_body with its leading issue_text cut to the fix_prompt_issue_chars knob,
    the rest (rules, skills, regression and prior-failure context) kept whole.
    The reviewers keep the uncut fix_body, so they judge against the full issue.
    When fix_prompt_rules_digest is truthy, the full fleet rules text is replaced
    by a short digest to save tokens for small local coders."""
    cfg = load_config()
    capped = _cap_fix_prompt_text(cfg, issue_text, None)[0]
    # Only the text AB appended after the issue is swapped: rules quoted in the issue stay as written.
    if fix_body.startswith(issue_text):
        head, tail = capped, fix_body[len(issue_text):]
    else:
        head, tail = "", fix_body
    if cfg.get("fix_prompt_rules_digest", True):
        try:
            import fleet_checks as _fc
            full = _fc.rules_text()
            if full and full in tail:
                tail = tail.replace(full, _fc.rules_digest(int(cfg.get("fix_prompt_rules_chars", 0) or 0)))
        except Exception:  # noqa: BLE001
            pass
    return head + tail


def _shown_in_prompt(context_code, shown_at, limit=None):
    """Return, per file, the part of its code that survived the total-context cap.

    shown_at maps path -> (offset of the code in context_code, the code), recorded while the
    context was assembled, so a header-like string quoted inside another file cannot be mistaken
    for a file block. Code starting at or past the cap is dropped; a file the cap cut keeps only
    its leading part, so a function edit is judged on what the model saw."""
    end = len(context_code) if limit is None else min(limit, len(context_code))
    out = {}
    for path, (start, content) in shown_at.items():
        part = context_code[start:min(start + len(content), end)]
        if part:
            out[path] = part
    return out


def apply_ai_fix(repo_path, issue_body, error_context=None, task_id=None, files_override=None, requirements=None, used_model_out=None, retarget=False, avoid_paths=None, local_first=False, cloud_ok=False, localization_text=None):
    """local_first: try the LM-hosted local coder (llm_client.lm_complete, task
    "fix") before any cloud model -- used when the frontier reviewer's findings
    go back to the coder, so the cheap models get the first go at them.

    files_override: skip the identify_files_to_fix guess and target exactly
    these repo-relative paths instead — for callers (pr_review's fix_one_pr)
    that already know precisely which files are at issue (a PR's own changed-
    file set), where the identifier-grep heuristic has nothing reliable to
    anchor on.

    localization_text: optional bug/evidence text used only to locate code: file
    identification, the identifiers that window large files, and repo grep.
    None falls back to issue_body; "" stays empty. The coding prompt still
    receives issue_body with policy and skills injected.

    requirements=/used_model_out=: the LLM Selection Redesign's picker path
    (see call_llm's own docstring) — routing is capability/cost-aware. When
    requirements is None a fix-appropriate default is built here (large,
    structured output). used_model_out, when given a dict, is populated in
    place with the winning candidate's identity so the caller
    (process_single_issue's retry loop) can exclude it from the next attempt
    and from the reviewer panel."""
    from repo_tools import LocalFixRollbackError
    # Load the size limits from settings (with defaults).
    config = load_config()
    # Local fix edit mode: allow higher file budget for multi-file fixes + test files.
    enable_native_tools = config.get("LOCAL_FIX_EDIT_TOOLS", True)
    max_files = int(config.get("LOCAL_FIX_MAX_FILES", 8) or 8) if enable_native_tools else int(config.get("FIX_MAX_FILES", CHAT_CONFIG_DEFAULTS["FIX_MAX_FILES"]) or CHAT_CONFIG_DEFAULTS["FIX_MAX_FILES"])
    max_file_chars = int(config.get("FIX_MAX_FILE_CHARS", CHAT_CONFIG_DEFAULTS["FIX_MAX_FILE_CHARS"]) or CHAT_CONFIG_DEFAULTS["FIX_MAX_FILE_CHARS"])
    max_ctx_chars = int(config.get("FIX_MAX_CONTEXT_CHARS", CHAT_CONFIG_DEFAULTS["FIX_MAX_CONTEXT_CHARS"]) or CHAT_CONFIG_DEFAULTS["FIX_MAX_CONTEXT_CHARS"])
    # Target files: the caller's list, or ones guessed from localization text.
    _loc = localization_text if localization_text is not None else issue_body
    relevant_files = list(files_override) if files_override else identify_files_to_fix(repo_path, _loc, error_context, retarget=retarget, avoid_paths=avoid_paths)
    if not relevant_files:
        logger.warning(f"No specific files identified for issue. Attempting general fix.")
    # Record the localization outcome for the caller's fix loop: an issue whose
    # files could not be localized is underspecified — too little detail to know
    # what is wrong — and the loop's escalation handler classifies on this signal
    # before holding for human review (see classify_fix_failure). Written before
    # the LLM call so it survives a picker dead-end.
    if isinstance(used_model_out, dict):
        used_model_out["files_identified"] = bool(relevant_files)
    # Bound the prompt: cap file count, per-file chars, and total chars so the
    # request stays under provider limits (groq 413, ollama truncation) and the
    # returned fix JSON parses cleanly instead of hitting "unmatched '}'".
    relevant_files = relevant_files[:max_files]
    identifiers = _issue_identifiers(_loc)
    context_code = ""
    shown_text = {}  # path -> (offset in context_code, code the model was shown); a function edit needs its old def inside it
    # Read each file into the prompt context.
    for f_path in relevant_files:
        full_p = os.path.join(repo_path, f_path)
        if os.path.exists(full_p):
            try:
                with open(full_p, 'r') as f:
                    content = f.read()
                _orig_content = content
                if len(content) > max_file_chars:
                    # Large file: window around the buggy region (identifiers from
                    # the issue) so the model actually SEES the bug. A blind head
                    # truncation hides a bug that lives past the cutoff — e.g. line
                    # 20357 of a 22k-line file is never shown, so the model "fixes"
                    # blind and returns a truncated whole-file rewrite. Fall back to
                    # head-truncation only when no identifier matches.
                    windowed = _targeted_file_context(content, identifiers, max_file_chars)
                    if windowed is None:
                        content = _trunc(content, max_file_chars)
                        logger.info(f"apply_ai_fix: {f_path} head-truncated (no issue identifier matched)")
                    else:
                        content = windowed
                        logger.info(f"apply_ai_fix: {f_path} windowed around issue identifiers ({len(content)} chars)")
                # Add the file and stop once the total context limit is reached.
                _hdr = f"\n--- FILE: {f_path} ---\n"
                _block = f"{_hdr}{content}\n"
                shown_text[f_path] = (len(context_code) + len(_hdr), content)
                context_code += _block
                if len(context_code) >= max_ctx_chars:
                    context_code = context_code[:max_ctx_chars] + "\n…[context truncated to stay under provider limit]\n"
                    logger.info(f"apply_ai_fix context capped at {max_ctx_chars} chars across {len(relevant_files)} files")
                    break
            except Exception as e:
                logger.error(f"Could not read file {f_path}: {e}")
    # Show where the issue's symbols appear across the whole checkout (the model sees only the
    # files above), so it can see a name already exists or where a caller lives.
    grep_chars = int(config.get("fix_repo_grep_chars", 6000) or 0)
    if grep_chars > 0 and repo_path and os.path.isdir(repo_path):
        found = _repo_grep_context(repo_path, identifiers, skip_paths=set(relevant_files), max_chars=grep_chars)
        if found:
            context_code += ("\n--- WHERE THE ISSUE'S SYMBOLS APPEAR ELSEWHERE IN THE REPO (path:line: text; "
                             "not editable context, check before adding a name that already exists) ---\n"
                             + found + "\n")
    # Ask for TARGETED search/replace edits, not a full-file rewrite: a local model
    # cannot faithfully reproduce a large file, and a truncated rewrite would delete
    # real code (the truncated-rewrite guard then aborts the whole fix). An edit
    # only needs the changed snippet, so it scales to any file size.
    fix_format = (
        "Return ONLY a JSON object. \"confidence\" (a float from 0.0 to 1.0) and \"edits\" "
        "(a list, possibly empty) are required; \"fixes\" is optional:\n"
        "  \"edits\": a list of targeted edits to EXISTING files, each an object "
        "{\"file\": <path>, \"search\": <snippet>, \"replace\": <snippet>}.\n"
        "  \"fixes\": an object mapping the repo-relative path of a NEW file to its COMPLETE "
        "content, e.g. {\"tests/test_new.py\": \"<full file text>\"}. Use \"fixes\" only to "
        "CREATE a file that does not exist yet; never use it to rewrite an existing file.\n"
        "Rules for each edit:\n"
        "- \"search\" MUST be a NON-EMPTY, EXACT substring of the current file content shown "
        "above — copy it character-for-character INCLUDING indentation, and include "
        "enough surrounding lines that it appears exactly once. Never use an empty "
        "\"search\" to create a file: a new file goes under \"fixes\".\n"
        + ("- A whole-function replacement {\"file\": <path.py>, \"function\": <name or Class.name>, "
           "\"replace\": <the complete new def, same name, with its decorators>} with NO \"search\" "
           "is allowed ONLY if the ENTIRE original function, including its decorators, is shown "
           "contiguously in Current Relevant Code. Otherwise do NOT use \"function\": make exact "
           "search/replace edits taken from a single shown region.\n"
           if config.get("fix_function_edits", True) else "") +
        "- The code above is shown as SEPARATE, NON-CONTIGUOUS regions, each preceded "
        "by a '... (showing lines N-M) ...' marker. Those marker lines are NOT part of "
        "the file, and two regions shown next to each other are NOT adjacent in the "
        "file. A \"search\" must come from INSIDE a single region and must never span "
        "a marker or a region boundary — such a snippet cannot exist in the file and "
        "the edit will be discarded.\n"
        "- Make the SMALLEST change that fixes the issue. Do NOT return the whole "
        "existing file; return only the snippet(s) that change.\n"
        "- A NEW file under \"fixes\" must be complete and valid, with no placeholders "
        "such as \"rest of file unchanged\".\n"
        "- \"edits\" and \"fixes\" may both appear in one response, and may target different "
        "files. A response that only creates new files has \"edits\": [].\n"
        "- If the report is an operational fault or load problem with NO code cause, do not "
        "invent edits: return {\"no_change\": \"<why no code change fixes it>\", \"edits\": []}.\n"
        "Example: {\"confidence\": 0.97, \"edits\": [{\"file\": \"WebUI/main.js\", "
        "\"search\": \"    await badName();\", \"replace\": \"    await goodName();\"}]}\n"
        "Example for a new file: {\"confidence\": 0.95, \"edits\": [], \"fixes\": "
        "{\"tests/test_new.py\": \"def test_ok():\\n    assert True\\n\"}}"
        + ("\nFunction form: {\"confidence\": 0.9, \"edits\": [{\"file\": \"app/x.py\", "
           "\"function\": \"Svc.run\", \"replace\": \"    def run(self):\\n        return 1\"}]}"
           if config.get("fix_function_edits", True) else "")
    )
    # Cap the retry error too: file context was bounded above, but it was not, and prompts
    # reached 120-130k chars on the pool coder. The issue text is capped where it is assembled.
    error_context = _cap_fix_prompt_text(config, None, error_context)[1]
    # Build the prompt: the issue, the code, any previous error, and the edit format.
    if error_context:
        prompt = (
            f"Issue: {issue_body}\n\n"
            f"Current Relevant Code:\n{context_code}\n\n"
            f"Previous attempt failed with error:\n{error_context}\n\n"
            f"{fix_format}"
        )
    else:
        prompt = (
            f"Issue: {issue_body}\n\n"
            f"Current Relevant Code:\n{context_code}\n\n"
            f"{fix_format}"
        )
    try:
        # Let tool-capable providers explore the real checkout before returning
        # exact-substring edits: claude_cli uses its native Read/Grep/Glob path;
        # API providers use AppBuilder's local read-only repo-tool loop. The
        # returned edits are still matched by parse_and_apply against the real
        # file content, so exploration never bypasses that safety net.
        _native = bool(repo_path and os.path.isdir(repo_path))
        # Default requirements for a fix: large and structured, with enough context for the prompt.
        import dataclasses
        from model_selection import LlmRequirements
        if requirements is None:
            requirements = LlmRequirements(complexity="large", needs_structured_output=True)
        # A fresh fix (no earlier-attempt exclusions, no pin) goes to the free pool
        # first; the checkout path below bypasses call_llm's lm_task routing. The
        # picker already chooses among the unified free pool, so cloud_ok is moot.
        local_first = (local_first
                       or not (requirements.exclude_models or requirements.pin_key or requirements.restrict))
        if requirements.pin_key or requirements.restrict in ("cloud", "claude"):
            local_first = False
        requirements = dataclasses.replace(
            requirements, min_context_tokens=max(requirements.min_context_tokens, len(prompt) // 4))
        # Preserve caller exclusions/complexity/context before cloud ladder/allowlist rules narrow the pool.
        _free_reqs = requirements
        if isinstance(used_model_out, dict):
            used_model_out["prompt_chars"] = len(prompt)  # for the failure log
            # Drop anything the total-context cap cut off the end of the prompt.
            used_model_out["shown_text"] = _shown_in_prompt(context_code, shown_text, max_ctx_chars)
        # Hold the model that WRITES the fix to the same bar as the panel that
        # judges it. Applied here because every fix path -- PR remediation,
        # issue fixing, retries that escalate complexity -- funnels through this
        # call, so the floor cannot be sidestepped by whichever caller built the
        # requirements.
        import stage_models
        # The coding ladder goes first for ordinary fixes: it names the one cheapest
        # untried rung, so the floor below is not applied on top of it. This is the
        # owner's choice (fleet model policy): the allowlist bars Haiku, the ladder
        # starts there. FIX_MODEL_LADDER off restores the allowlist floor, including
        # an operator-set pr_fix_model_allowlist. Diagnostic fixes, pinned fixes and
        # an explicit provider choice ("Retry with Claude", local) skip the ladder and
        # keep the existing path: a rung outside the restriction would leave no model.
        _ladder = None
        if (not stage_models.is_diagnostic(issue_body) and not requirements.pin_key
                and not requirements.restrict):
            _ladder = _ladder_exclusions(config, requirements.exclude_models or ())
        if _ladder is not None:
            # The ladder already names the one model to use, so relax the complexity floor the
            # way the allowlisted review panel does. Complexity is a minimum, so every rung still
            # qualifies; escalation is the rung climb, and keeping "large" would bar Haiku (the
            # registry caps it at "medium") and hold the fix for a human.
            requirements = dataclasses.replace(requirements, exclude_models=_ladder, complexity="small")
        else:
            _fix_excl = _fix_model_exclusions(config, requirements.exclude_models or ())
            if stage_models.is_diagnostic(issue_body):
                # Health-check findings: the stage's own model list replaces the ordinary
                # write floor until those models are used up, then the floor applies.
                _fix_excl = stage_models.exclusions(config, "diag_fix", requirements.exclude_models or (),
                                                    fallback=_fix_excl)
            if _fix_excl != tuple(requirements.exclude_models or ()):
                requirements = dataclasses.replace(requirements, exclude_models=_fix_excl)
        # Free-first for coding. An explicit provider_priority_order governs when
        # set: ("free_cloud", "lm_pool") tries the free-cloud seats (NVIDIA NIM +
        # OpenRouter :free, rotating until exhausted) before the LM pool workers;
        # ("lm_pool", "free_cloud") skips free cloud entirely. Absent setting: the
        # legacy openrouter_free_first knob (OpenRouter-only) keeps governing. A
        # miss falls through to the cloud picker only when authorized.
        if local_first:
            _prio = llm_client.provider_priority_order(config)
            _try_or_free = None
            if _prio == ("free_cloud", "lm_pool"):
                _try_or_free = getattr(llm_client, "try_free_cloud", None)
            elif not _prio and llm_client.openrouter_free_first_enabled(config):
                _try_or_free = getattr(llm_client, "try_openrouter_free", None)
            if callable(_try_or_free):
                _or_reply = _try_or_free(
                    prompt, "You are a master coder. Only return a JSON object.",
                    config, task_id=task_id, used_model_out=used_model_out,
                    requirements=_free_reqs,
                    repo_checkout_path=repo_path if _native else None,
                    enable_native_tools=_native, profile="readonly",
                    json_schema=_FIX_GENERATION_JSON_SCHEMA,
                )
                if _or_reply is not None:
                    logger.info("Fix generated by a free cloud seat (%s/%s); no paid cloud model used.",
                                (used_model_out or {}).get("provider"),
                                (used_model_out or {}).get("model"))
                    return _or_reply
            if isinstance(used_model_out, dict):
                mapping = config.get("lm_llm_tasks")
                target = (mapping if isinstance(mapping, dict) else llm_client.DEFAULT_LM_TASKS).get("fix")
                if target:
                    used_model_out.update(provider="lm", model="lm:" + target,
                                          key=llm_client._model_key("lm_pool", "", target))
            _local = llm_client.lm_complete("fix", prompt, "You are a master coder. Only return a JSON object.",
                                            config, defer_local=True,
                                            repo_checkout_path=repo_path if _native else None,
                                            profile="fix_edit" if config.get("LOCAL_FIX_EDIT_TOOLS", True) else "readonly",
                                            request_scope=task_id)
            if _local is not None:
                if isinstance(used_model_out, dict):
                    mapping = config.get("lm_llm_tasks")
                    target = (mapping if isinstance(mapping, dict) else llm_client.DEFAULT_LM_TASKS)["fix"]
                    used_model_out.update(provider="lm", model="lm:" + target,
                                          key=llm_client._model_key("lm_pool", "", target))
                logger.info("Fix generated by the LM pool; no cloud model used.")
                return _local
        # Ask for the fix.
        _reply = call_llm(prompt, system_prompt="You are a master coder. Only return a JSON object.", task_id=task_id,
                          repo_checkout_path=repo_path if _native else None,
                          enable_native_tools=_native,
                          json_schema=_FIX_GENERATION_JSON_SCHEMA,
                          requirements=requirements, used_model_out=used_model_out, lm_task="fix")
        if isinstance(used_model_out, dict):
            logger.info("Fix generated by %s / %s.", used_model_out.get("provider"), used_model_out.get("model"))
        return _reply
    except ProcessedStoreError:
        raise
    except (llm_client.LlmHumanEscalationNeeded, llm_client.LLMCreditExhausted,
            llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown):
        # Typed control-flow signals from the picker must reach the fix loop's
        # dedicated handlers with their type intact. A plain LmPoolUnavailable
        # (not_configured, error, empty pool) is an ordinary failure of this
        # attempt, so it is wrapped below and the bounded local retry can run.
        # Infrastructure misses never authorize cloud. Wrapping them in a bare
        # Exception here erased LlmHumanEscalationNeeded's type, so the loop's
        # `except LlmHumanEscalationNeeded` (which posts the clean "held for
        # human review" note and stops) never fired — the escalation fell to the
        # generic per-attempt error path, was retried, and finally surfaced as a
        # raw, truncated "No candidate satisfies requirements (reqs=LlmRequire…"
        # repr dumped onto the issue. Re-raise unchanged.
        raise
    except LocalFixRollbackError:
        raise
    # Any other error becomes a generic fix-generation failure.
    except Exception as e:
        from local_repo_agent import LocalAgentResponseError
        if isinstance(e, LocalAgentResponseError):
            raise
        raise Exception(f"Fix generation failed: {e}")


# Complexity ranks from cheapest to most capable.
_COMPLEXITY_RANK_ORDER = ("trivial", "small", "medium", "large")


FLEET_FEEDBACK = ("Your previous fix broke the fleet code rules below. Keep the fix, "
                  "but also satisfy every rule:\n%s")


def fleet_gate(repo_path, repo_full_name, config):
    """Fleet code rules on the uncommitted worktree change (see fleet_checks.gate)."""
    import fleet_checks
    return fleet_checks.gate(repo_path, repo_full_name, config)


def next_attempt_requirements(prev_reqs, failure_kind, tried_key, config):
    """Pure per-attempt escalation step for the fix-generation retry loop (site
    #7 of the LLM Selection Redesign plan) — replaces the old fixed
    `ladder[(attempt-1) % len(ladder)]` provider-slot ratchet. Every failure
    kind excludes the just-tried model's ModelKey (a retry can never repeat
    it — exclusions make the old wraparound unnecessary and `max_attempts` a
    real bound instead of a modulus); ONLY `low_confidence` additionally
    raises `complexity` one rank, pushing the picker into a costlier tier —
    that's the entire meaning of "escalate" now that there's no fixed
    provider list to walk instead. `config` is accepted for symmetry with
    every other requirement-building call site and future tuning, but isn't
    consulted today."""
    # Never retry the model that just failed.
    exclude = set(prev_reqs.exclude_models)
    if tried_key is not None:
        exclude.add(tried_key)
    # Low confidence: move up one complexity rank (capped at the top).
    complexity = prev_reqs.complexity
    if failure_kind == "low_confidence":
        try:
            idx = _COMPLEXITY_RANK_ORDER.index(complexity)
        except ValueError:
            idx = 0
        complexity = _COMPLEXITY_RANK_ORDER[min(idx + 1, len(_COMPLEXITY_RANK_ORDER) - 1)]
    # Same requirements otherwise, with the new exclusions and complexity.
    from model_selection import LlmRequirements
    return LlmRequirements(
        complexity=complexity,
        needs_structured_output=prev_reqs.needs_structured_output,
        min_context_tokens=prev_reqs.min_context_tokens,
        restrict=prev_reqs.restrict,
        must_escalate_to_human=prev_reqs.must_escalate_to_human,
        pin_key=prev_reqs.pin_key,
        exclude_models=tuple(exclude),
    )


# Failure kinds that mean the run never had enough to act on: the provider died
# mid-attempt, or the model returned nothing applicable. These are diagnostic
# gaps in the ISSUE's detail, not difficulty of the fix.
_UNDERSPECIFIED_FAILURE_KINDS = frozenset(
    {"error", "no_edits", "empty_response", "no_json"})

# Failure kinds where a fix was actually attempted and failed on merit: review
# rejection, low confidence, QA failure, partial application, or anchor misses
# on an identified file. The fix is hard; the issue is not vague.
_COMPLEX_FIX_FAILURE_KINDS = frozenset(
    {"review_rejected", "low_confidence", "qa_failed", "partial_edit_rejected",
     "edit_anchor_miss"})


def classify_fix_failure(last_failure, files_identified):
    """Classify a fix run that dead-ended as "complex_fix" or
    "underspecified_issue" before the human-escalation path fires.

    The fix loop holds for human review whenever the picker dead-ends (every
    candidate excluded, or nothing meets the requirements). That conflates two
    very different situations, so this splits them:

    - "underspecified_issue": there is too little detail to know what is
      wrong — localization could not identify any file to target
      (``files_identified is False``), or the run died diagnostically (a
      provider error, or nothing applicable came back) before a fix could take
      shape. These SHOULD escalate to a human, with a comment that asks for the
      missing detail.
    - "complex_fix": the issue was localizable and a fix was actually attempted
      but failed on merit (review rejection, low confidence, QA failure,
      partial application, anchor misses), or candidates were burned while a
      fix was being attempted. These should NOT escalate yet: the loop gets one
      more autonomous attempt with a rotated candidate set
      (rotated_attempt_requirements) before considering a human.

    ``last_failure`` is the run's structured failure record ({"kind": ...}), or
    {} when no attempt recorded one; ``files_identified`` is the latest
    localization outcome — True when identify_files_to_fix named at least one
    file, False when it named none, None when localization never ran (or its
    outcome is unknown). Pure: no LLM call, no I/O."""
    kind = str((last_failure or {}).get("kind") or "")
    # Primary underspecified signal: localization named no target file. No
    # candidate rotation can supply the detail the issue is missing.
    if files_identified is False:
        return "underspecified_issue"
    # A fix was attempted and failed on merit: the fix is hard, not the issue
    # vague. (An unlocalized issue already returned above.)
    if kind in _COMPLEX_FIX_FAILURE_KINDS:
        return "complex_fix"
    # Diagnostic failure: the model never had enough to act on.
    if kind in _UNDERSPECIFIED_FAILURE_KINDS:
        return "underspecified_issue"
    # A localized target plus any other kind (malformed JSON, unsafe rewrite,
    # fleet-owned file, ...) means candidates were burned while a fix was
    # actually being attempted — complex.
    if files_identified is True:
        return "complex_fix"
    # No signal at all (e.g. a resumed run whose first attempt never localized):
    # keep the old human-escalation default rather than guess.
    return "underspecified_issue"


def rotated_attempt_requirements(prev_reqs):
    """One autonomous second chance for a complex fix (see classify_fix_failure).

    The accumulated ``exclude_models`` is what dead-ends the picker on a
    well-specified issue: every failed attempt adds the model it just tried,
    and once every candidate is excluded select_model() returns nothing. This
    resets that exclusion set so the full candidate set is reconsidered —
    ranked as usual — while every other requirement (complexity, context,
    routing restriction, ``must_escalate_to_human``) is preserved unchanged:
    the review panel and QA gates are not bypassed, and if the rotated set
    still dead-ends, the escalation semantics stand."""
    from model_selection import LlmRequirements
    return LlmRequirements(
        complexity=prev_reqs.complexity,
        needs_structured_output=prev_reqs.needs_structured_output,
        min_context_tokens=prev_reqs.min_context_tokens,
        restrict=prev_reqs.restrict,
        must_escalate_to_human=prev_reqs.must_escalate_to_human,
        pin_key=prev_reqs.pin_key,
        exclude_models=(),
    )


def _relaxed_edit_span(haystack, needle):
    """Locate *needle* in *haystack* tolerating whitespace-only differences.

    Exact `str.count` matching drops an edit for a single trailing space, a
    tab-vs-spaces indent, or CRLF — differences a model reproducing a snippet by
    eye gets wrong constantly, and which have no semantic meaning here.

    Each line is matched by its stripped content with flexible surrounding
    whitespace. Returns the ORIGINAL (start, end) span so the real file text is
    what gets replaced. Returns None unless the relaxed match is UNIQUE — an
    ambiguous match must never be applied blind, which is the safety property the
    exact matcher gave for free.
    """
    # Split the snippet into lines; an all-blank snippet cannot be matched.
    import re as _re
    lines = (needle or "").replace("\r\n", "\n").split("\n")
    if not any(l.strip() for l in lines):
        return None
    # Each line matches its stripped text with any spaces/tabs around it.
    parts = []
    for ln in lines:
        stripped = ln.strip()
        parts.append(r"[ \t]*" + _re.escape(stripped) + r"[ \t]*" if stripped else r"[ \t]*")
    # Join lines with LF or CRLF and only accept a single match.
    try:
        matches = list(_re.finditer(r"\r?\n".join(parts), haystack))
    except _re.error:
        return None
    return matches[0].span() if len(matches) == 1 else None


# Cheap cross-language sanity check for a failed edit (ab#760): a search
# snippet with JS-only syntax against a .py target (or vice versa) can NEVER
# match — that's not a whitespace/staleness miss, it's the model crossing the
# file/search pairing between two DIFFERENT edits in the same response (e.g. a
# fix that touches both a JS caller and a Python route). Token sets are each
# other's near-complement (arrow functions/`.catch(`/`console.log(` don't
# occur in Python; `def `/`self.`/`elif `/indented `except` don't occur in JS)
# so a real snippet should trip at most one side — this is a hint for the
# retry prompt and log line, never a gate on whether the edit is attempted.
_JS_ONLY_TOKENS_RE = re.compile(r'=>|\.catch\(|\bconst\s|\blet\s|console\.log\(|===|!==')
_PY_ONLY_TOKENS_RE = re.compile(r'\bdef\s|\bself\.|\belif\s|\bexcept\s+\w|^\s*#', re.MULTILINE)
_JS_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
_PY_EXTS = {".py"}


def _snippet_language_mismatch_hint(search, filepath):
    """Return a short explanation when *search*'s syntax looks like the wrong
    language for *filepath*'s extension, else None."""
    # Check the snippet for JS-only and Python-only syntax.
    ext = os.path.splitext(filepath)[1].lower()
    has_js = bool(_JS_ONLY_TOKENS_RE.search(search))
    has_py = bool(_PY_ONLY_TOKENS_RE.search(search))
    # Flag it when the syntax clearly belongs to the other language.
    if ext in _PY_EXTS and has_js and not has_py:
        return "search snippet looks like JavaScript, not Python — wrong file for this edit?"
    if ext in _JS_EXTS and has_py and not has_js:
        return "search snippet looks like Python, not JavaScript/TypeScript — wrong file for this edit?"
    return None


_FIX_FAIL_TALLY = {}
_FIX_FAIL_LOCK = threading.Lock()  # fixes run in threads: rotate and append as one step


def _edits_shape(edits):
    """What a fix reply's edits tried to change, safe to log by construction: for each edit its file
    (only a plain path to a code file), a hash of the first line of its search text (to spot a
    repeated anchor) and its line count. Reply text is never kept. At most 10 edits are listed;
    the caller records the total. Works on the edits parse_and_apply itself accepted."""
    import hashlib
    out = []
    for e in (edits if isinstance(edits, list) else []):
        if not isinstance(e, dict):
            continue
        search = str(e.get("search") or "")
        first = next((ln.strip() for ln in search.splitlines() if ln.strip()), "")
        fname = str(e.get("file") or e.get("filepath") or e.get("path") or "")
        out.append({"file": fname[:200] if re.fullmatch(r"[A-Za-z0-9_./-]{1,200}\.(?:py|js|mjs|ts|sh|html)", fname) else "(unusual name)",
                    "search_first_line_sha": hashlib.sha1(first.encode("utf-8", "replace")).hexdigest()[:12],
                    "search_lines": len(search.splitlines())})
    return out[:10]


def _fix_model_label(built_key, used_model_out):
    """Name the model behind a fix attempt: the picker key, else provider/model (the LM pool
    path sets only those), else "unknown"."""
    if built_key:
        return "/".join(str(p) for p in built_key if p)
    out = used_model_out or {}
    return "/".join(str(out[k]) for k in ("provider", "model") if out.get(k)) or "unknown"


def _log_fix_failure(config, issue_id, attempt, max_attempts, kind, model, parse_feedback,
                     used_model_out, detail, state):
    """Append one JSON line per issue-fix attempt whose reply could not be applied (unusable reply,
    anchor miss, no edits, or some edits applied while others missed; review and QA rejections and PR remediation are not covered) to fix_failures.jsonl beside the log (knob
    fix_failure_log, default on): the cause, the model, prompt size, a bounded excerpt of the
    reply and whether it repeats the previous attempt's reply. Lines naming a secret are dropped
    from the excerpt. state is a per-issue dict that carries the previous reply's hash. Returns
    the running count of failures of this kind. Never raises: diagnostics must not stop a fix."""
    import hashlib
    _FIX_FAIL_TALLY[kind] = _FIX_FAIL_TALLY.get(kind, 0) + 1
    if not config.get("fix_failure_log", True):
        return _FIX_FAIL_TALLY[kind]
    try:
        digest = parse_feedback.get("last_raw_sha") or ""
        state.setdefault("cur", digest)
        excerpt = parse_feedback.get("last_edits_shape") or []
        rec = {"ts": datetime.utcnow().isoformat(timespec="seconds") + "Z", "issue": issue_id,
               "attempt": attempt, "of": max_attempts, "kind": kind, "model": model,
               "prompt_chars": (used_model_out or {}).get("prompt_chars"),
               "reply_chars": parse_feedback.get("last_raw_len", 0), "reply_sha": digest,
               "same_as_previous": bool(state.get("prev")) and state.get("prev") == state.get("cur"), "closest_lines": [int(n) for n in re.findall(r"closest line in the file is (\d+)", detail or "")][:10],
               "anchor_misses": (detail or "").count("not found"),
               "edits_total": parse_feedback.get("last_edits_total", 0), "edits": excerpt}
        if kind in ("invalid_json", "truncated_json") and parse_feedback.get("last_json_error"):
            rec["json_error"] = parse_feedback["last_json_error"]
        from main import get_log_path  # the log folder AB actually writes to (it may fall back to ./)
        path = os.path.join(os.path.dirname(get_log_path()) or ".", "fix_failures.jsonl")
        with _FIX_FAIL_LOCK:
            if os.path.exists(path) and os.path.getsize(path) > 2_000_000:
                os.replace(path, path + ".1")  # one rotated generation keeps the disk bounded
                os.chmod(path + ".1", 0o600)
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            os.fchmod(fd, 0o600)  # also tighten a file an older run or a person created wider
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
    except Exception as e:  # noqa: BLE001 - diagnostics only
        logger.debug(f"fix failure log not written: {e}")
    return _FIX_FAIL_TALLY[kind]


def _closest_line_hint(current, search, filepath):
    """For a search snippet that is not in the file, name the file's closest real line so the
    retry can anchor on text that exists (pool models often write anchors from memory).
    Returns " — closest line in the file is N: '...'" or "" when nothing is close."""
    import difflib
    first = next((ln.strip() for ln in search.splitlines() if ln.strip()), "")
    if len(first) < 8 or not filepath.endswith((".py", ".js", ".mjs", ".ts")):  # config files may hold secrets
        return ""
    lines = current.splitlines()
    stripped = [ln.strip() for ln in lines]
    close = difflib.get_close_matches(first, stripped, n=1, cutoff=0.6)
    if not close or re.search(r"(?i)token|secret|passw|api_?key|credential|bearer|signing", close[0]):
        return ""
    # Quoted values and long tokens are masked: the line number and code shape locate the anchor,
    # and a secret in the file never reaches a log or an issue.
    shape = _mask_line_values(close[0])
    return f" — closest line in the file is {stripped.index(close[0]) + 1}: {shape[:120]!r} (string values masked)"


def _set_duplicate_noop(old_text, new_text):
    """True when a Python edit only adds items a set literal already holds. Both texts are parsed,
    set literals are collapsed to their distinct items, and the edit is a no-op when the trees then
    match although they differed before (a comment-only edit differs in neither). A set that
    already held the name changes nothing at runtime, so the reviewer would reject the diff."""
    import ast as _a

    class _Dedupe(_a.NodeTransformer):
        """Collapse repeated items in set literals."""
        def visit_Set(self, node):
            """Keep the first of each distinct element."""
            self.generic_visit(node)
            seen, kept = set(), []
            for el in node.elts:
                key = _a.dump(el)
                if isinstance(el, _a.Constant) and key in seen:
                    continue  # only literal items are safe to collapse; a call may have side effects
                seen.add(key)
                kept.append(el)
            node.elts = kept
            return node

    try:
        old_t, new_t = _a.parse(old_text), _a.parse(new_text)
        raw_equal = _a.dump(old_t) == _a.dump(new_t)
        return not raw_equal and _a.dump(_Dedupe().visit(old_t)) == _a.dump(_Dedupe().visit(new_t))
    except (SyntaxError, ValueError, RecursionError):
        return False


def _syntax_regressed(rel_path, old_text, new_text):
    """True when an edit turns a Python file that PARSED into one that does not.

    The existing truncation guards (placeholder markers, the >60% shrink check)
    only cover FULL-FILE rewrites. A targeted search/replace whose `replace`
    block was itself truncated mid-expression slips past all of them: it changes
    the file by a couple of hundred bytes, so nothing looks suspicious by size,
    yet the result is unparseable Python. That is exactly how AppBuilder
    committed a `core/src/routes/pxmx.py` whose `entry = {` literal ended mid-
    key, breaking the branch it had been asked to repair.

    The invariant is deliberately narrow so it can never block a legitimate fix:
    AppBuilder may not make a file that parsed stop parsing. A file that was
    already broken, or a brand-new file, is not a regression this guard owns.
    """
    try:
        import ast as _a

        # Only Python files, and only actual changes.
        if not str(rel_path or "").lower().endswith(".py"):
            return False
        old_text = old_text or ""
        new_text = new_text or ""
        if old_text == new_text:
            return False
        # A brand-new (or effectively empty) file had no parseable state to
        # regress FROM — ast.parse("") succeeds, so this must be explicit.
        if not old_text.strip():
            return False
        # Old text did not parse: not this guard's concern.
        try:
            _a.parse(old_text)
        except (SyntaxError, ValueError):
            return False
        # New text does not parse: regression.
        try:
            _a.parse(new_text)
        except (SyntaxError, ValueError):
            return True
        return False
    except Exception:  # noqa: BLE001 - a guard must never break the fix path
        return False


def _is_fleet_checkout(repo_root):
    """Does this checkout carry lm's synced fleet-rules.md? Only then does lm sync files into it.

    Same marker pr_remediate uses for PRs, read from the clone so no GitHub call is needed."""
    from pr_remediate import _FLEET_RULES_MARKER
    try:
        with open(os.path.join(repo_root, ".github", "fleet-rules.md"), encoding="utf-8", errors="replace") as f:
            return _FLEET_RULES_MARKER in f.read()
    except OSError:
        return False


def _fleet_synced_path(repo_full_name, rel):
    """Is rel a file lm syncs into this repo, so a fix to it here is overwritten by the next sync?

    Uses pr_remediate's lists. Always False for lm itself (the source) and for a repo's own
    <repo>-* agent or skill. AGENTS.md is not listed: only part of it is synced."""
    name = (repo_full_name or "").rsplit("/", 1)[-1].lower()
    if not name or name == "lm" or not isinstance(rel, str):
        return False
    from pr_remediate import _FLEET_OWNED_FILES, _FLEET_OWNED_DIRS
    rel = posixpath.normpath(rel.replace("\\", "/"))
    if rel in _FLEET_OWNED_FILES:
        return True
    return any(rel.startswith(d) and not rel[len(d):].lower().startswith(name + "-") for d in _FLEET_OWNED_DIRS)


def _resolve_target_path(repo_root, filepath, repo_full_name):
    """Return the repo-relative path a model's file name means, resolved once for every guard.

    A path that exists as given is kept. Otherwise a leading directory equal to the repo name
    is dropped even when the file is absent here (a new file under a synced dir), else the
    path unchanged. The longest trailing part that exists (_strip_repo_prefix) is tried first."""
    if not isinstance(filepath, str) or os.path.isfile(os.path.join(repo_root, filepath)):
        return filepath
    # An existing file wins, so this agrees with the edit loop's own prefix fallback that does the write.
    existing = _strip_repo_prefix(repo_root, filepath)
    if existing:
        return existing
    name = (repo_full_name or "").rsplit("/", 1)[-1].lower()
    parts = [s for s in filepath.replace("\\", "/").split("/") if s not in ("", ".")]
    if name and len(parts) > 1 and parts[0].lower() == name and ".." not in parts:
        return "/".join(parts[1:])
    return filepath


def _is_synced_target(repo_root, filepath, repo_full_name):
    """Would a write for filepath land on a file lm syncs in? Checks every spelling it can take.

    The path as given (what the whole-file loop writes), the resolved path (_resolve_target_path,
    what the edit loop writes) and the real path after symlinks, so an in-repo alias cannot hide it."""
    if not repo_full_name or not isinstance(filepath, str):
        return False
    cands = [filepath, _resolve_target_path(repo_root, filepath, repo_full_name)]
    root = os.path.realpath(repo_root)
    for c in list(cands):
        try:
            cands.append(os.path.relpath(os.path.realpath(os.path.join(root, c)), root))
        except (OSError, ValueError):
            pass
    return any(_fleet_synced_path(repo_full_name, c) for c in cands)


def _function_edit_span(source, qualname):
    """Locate one function in Python source by name; return (start, end, indent) or None.

    qualname is "name" (module level or any nesting) or "Class.name". The offsets cover whole
    lines, from the first decorator (or the def line) to end_lineno inclusive; indent is the def's
    leading whitespace. None when nothing matches, when several functions match (ambiguous: the
    caller should ask for "Class.name") or when the source does not parse."""
    import ast as _ast
    try:
        tree = _ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    found = []

    def walk(node, prefix):
        """Collect every function whose dotted qualname equals the wanted name."""
        for child in _ast.iter_child_nodes(node):
            if isinstance(child, (_ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
                dotted = prefix + child.name
                if not isinstance(child, _ast.ClassDef) and qualname in (child.name, dotted):
                    found.append(child)
                walk(child, dotted + ".")
            else:
                walk(child, prefix)

    walk(tree, "")
    if len(found) != 1:
        return None
    node = found[0]
    first = min([node.lineno] + [d.lineno for d in node.decorator_list])
    lines = source.splitlines(keepends=True)
    start = sum(len(x) for x in lines[:first - 1])
    end = sum(len(x) for x in lines[:node.end_lineno])
    def_line = lines[node.lineno - 1]
    return start, end, def_line[:len(def_line) - len(def_line.lstrip())]


def _apply_function_edit(source, qualname, replacement):
    """Replace one function in source with replacement; return the new source or None.

    The replacement is dedented and re-indented to the old def's indent. It must parse and its
    first top-level statement must be a function named like the last segment of qualname, so the
    model cannot silently rename or drop the function."""
    import ast as _ast, textwrap as _textwrap
    span = _function_edit_span(source, qualname)
    if not span or not isinstance(replacement, str):
        return None
    start, end, indent = span
    body = _textwrap.dedent(replacement.strip("\n"))
    try:
        stmts = _ast.parse(body).body
    except (SyntaxError, ValueError):
        return None
    if len(stmts) != 1 or not isinstance(stmts[0], (_ast.FunctionDef, _ast.AsyncFunctionDef)) \
            or stmts[0].name != qualname.split(".")[-1]:
        return None
    new = "".join((indent + ln if ln.strip() else ln) for ln in body.splitlines(keepends=True))
    if not new.endswith("\n"):
        new += "\n"
    return source[:start] + new + source[end:]


def parse_and_apply(content, repo_path, *, feedback_out=None, repo_full_name=None, function_edits=True, shown_text=None):
    """Parse a model's fix JSON (targeted edits or whole files) and apply it under repo_path.
    Return (ok, fixes, confidence); write diagnostics to optional caller-owned feedback_out.
    repo_full_name, when given, skips edits to files lm syncs into that repo (_fleet_synced_path).
    function_edits=False rejects {"file","function","replace"} edits (see _apply_function_edit).
    shown_text, when a dict of path -> the code the model was shown, limits those edits to
    functions whose complete old definition was in that text, so an edit cannot delete lines
    the model never saw. None means unrestricted.
    """
    import ast as _ast
    feedback = {} if feedback_out is None else feedback_out
    feedback["last_failures"] = []   # reset per call; read by the retry loop
    feedback["fleet_owned"] = 0      # edits skipped as lm-synced files
    feedback["noop_edits"] = []      # edits skipped because they change nothing; read by the retry loop
    feedback["last_json_error"] = None
    # Coarse reason for the LAST return, read by the retry loop so it can give
    # the model accurate feedback. "invalid_json" is NOT a catch-all: a valid
    # JSON object whose edit anchors simply didn't match the file is a
    # different failure ("edit_anchor_miss") that needs different feedback —
    # conflating them made the model keep repeating a well-formed but
    # non-matching edit while being told its JSON was malformed.
    feedback["last_reason"] = "unknown"
    # What the model ACTUALLY said, for the caller's barren log line. A barren
    # reply (empty / no_json / invalid_json) is the one failure mode that
    # carries no structured signal, so the raw prefix is the only evidence of
    # why it happened -- and it used to exist solely on a logger.debug() line,
    # which production never emits. lm#1071 retried barren every scan for hours
    # with "No JSON object was found in the response" as the only record, making
    # a model that was replying in prose indistinguishable from one that was not
    # being called at all. Bounded hard: this is untrusted model output on its
    # way into the log.
    feedback["last_raw_prefix"] = (content or "")[:240]
    import hashlib
    feedback["last_raw_sha"] = hashlib.sha1((content or "").encode("utf-8", "replace")).hexdigest()[:12]  # whole reply
    feedback["last_raw_len"] = len(content or "")
    # --- Locate a JSON / Python-dict object in the LLM response ---
    if not content or not content.strip():
        logger.debug("parse_and_apply: empty content — expected retry case.")
        feedback["last_reason"] = "empty"
        return False, {}, 0.0

    # Take the outermost {...} block from the reply: everything from the first
    # "{" when the response stopped mid-object (so fallback 4 below can still
    # repair it), or None when the reply holds no JSON object at all.
    try:
        raw = _extract_raw(content)
        if raw is None:
            # LLM returned prose / "None" / refusal — no JSON object present.
            # This is a non-error transient failure; caller will retry.
            logger.debug("parse_and_apply: no JSON object in response (%d chars, thread=%s)",
                         len(content), threading.get_ident())
            feedback["last_reason"] = "no_json"
            return False, {}, 0.0

        # Parse it, trying a series of repairs if plain JSON fails.
        try:
            data = _robust_json_loads(raw)
        except json.JSONDecodeError as error:
            # Only fixed categories and numeric locations leave the parser.
            json_error = {
                "category": {
                    "Expecting value": "expecting_value",
                    "Expecting property name enclosed in double quotes": "expecting_property_name",
                    "Expecting ':' delimiter": "expecting_colon",
                    "Expecting ',' delimiter": "expecting_comma",
                    "Unterminated string starting at": "unterminated_string",
                    "Invalid control character at": "invalid_control_character",
                    "Invalid \\escape": "invalid_escape",
                    "Extra data": "extra_data",
                }.get(error.msg, "invalid_syntax"),
                "line": error.lineno,
                "column": error.colno,
                "offset": error.pos,
            }
            # Fallback 1: a multi-line code snippet with literal (unescaped)
            # newlines in a string value — repair and retry as JSON.
            try:
                data = _robust_json_loads(_sanitize_json_string_newlines(raw))
            except json.JSONDecodeError:
                # Fallback 1b: a code snippet whose OWN string literals contain
                # unescaped double-quotes (logger.error("…")) — the first inner
                # quote prematurely ends the value, so newline-repair alone is
                # not enough. Escape inner quotes (and control chars) by anchoring
                # the real closing quote on the following structural token, then
                # retry as JSON. This is the confirmed cause of the recurring
                # "invalid character '—'"/"Expecting ',' delimiter" fix failures.
                try:
                    data = _robust_json_loads(_relax_json_fix_strings(raw))
                except json.JSONDecodeError:
                    data = None
                # Still not parsed: try the next repair.
                if data is None:
                    # Fallback 1c: the model emitted a value but forgot its KEY
                    # (`{"file": …, "<search text>", "replace": …}`). Purely
                    # structural, so none of the quote/newline repairs above can
                    # touch it — see _repair_missing_object_keys.
                    try:
                        data = _robust_json_loads(_repair_missing_object_keys(raw))
                    except json.JSONDecodeError:
                        data = None
                if data is None:
                    # Fallback 2: some LLMs (Gemini Flash) return Python-style
                    # dicts with single quotes instead of JSON double quotes.
                    # ast.literal_eval is safe (only evaluates literals).
                    try:
                        parsed = _ast.literal_eval(raw)
                        if not isinstance(parsed, dict):
                            raise ValueError(f"Expected dict, got {type(parsed).__name__}")
                        data = parsed
                    except Exception:
                        # Fallback 3: same single-quote-dict case, but with the same
                        # literal-newline repair as fallback 1 applied first.
                        try:
                            parsed = _ast.literal_eval(_sanitize_json_string_newlines(raw))
                            if not isinstance(parsed, dict):
                                raise ValueError(f"Expected dict, got {type(parsed).__name__}")
                            data = parsed
                        except Exception:
                            # Close the unfinished JSON and parse it.
                            # Fallback 4: the response simply STOPPED early, so
                            # everything before the cut is valid JSON. Close the
                            # open containers (and rewind past a half-written
                            # trailing edit) and keep the complete edits rather
                            # than discarding an otherwise-good fix over a
                            # missing brace — the failure mode that burned all
                            # three attempts on lm#440/#453/#486/#487.
                            #
                            # Repair `raw`, NOT `content`: every fallback above
                            # works on the fence-stripped object, and this one
                            # must too. _close_truncated_json re-parses what it
                            # builds, so a leading ```json fence made BOTH of
                            # its passes fail to parse and the whole repair
                            # return None — silently discarding complete edits
                            # from any fenced response that stopped early.
                            data = None
                            repaired = _close_truncated_json(raw)
                            if repaired is not None:
                                try:
                                    data = _robust_json_loads(repaired)
                                except json.JSONDecodeError:
                                    data = None
                            # Log how much was salvaged.
                            if data is not None:
                                logger.warning(
                                    "Recovered a truncated fix response by closing "
                                    "%d unterminated char(s) — %d edit(s) salvaged (thread=%s).",
                                    len(repaired) - len(content),
                                    len(data.get("edits") or []), threading.get_ident())
                            else:
                                # This is a syntax heuristic, not evidence of a token limit.
                                # Drives the diagnostic log string and last_reason below.
                                truncated = _looks_truncated_json(content)
                                logger.error("Error parsing or applying JSON fix: %s (%d chars, thread=%s)",
                                             "unclosed JSON" if truncated else "invalid JSON",
                                             len(content), threading.get_ident())
                                feedback["last_reason"] = (
                                    "truncated_json" if truncated else "invalid_json")
                                feedback["last_json_error"] = json_error
                                return False, {}, 0.0

        # Read the fixes, edits and confidence from the parsed object.
        fixes = data.get("fixes", {}) or {}
        edits = data.get("edits", []) or []
        feedback["last_edits_shape"] = _edits_shape(edits)
        feedback["last_edits_total"] = len(edits) if isinstance(edits, list) else 0
        confidence = data.get("confidence", 0.0)
        repo_root = os.path.abspath(repo_path)
        if repo_full_name and not _is_fleet_checkout(repo_root):
            repo_full_name = None  # not a fleet repo: lm syncs nothing into it
        applied = {}
        # Unique targets (resolved paths) skipped as lm-synced; compared with all unique
        # targets at the end so an edit stub plus its 'fixes' entry count once, not twice.
        fleet_skipped = set()

        # Validate empty anchors before any writes: otherwise a mixed batch can
        # report success while silently dropping part of the requested fix.
        if isinstance(edits, list):
            for ed in edits:
                if isinstance(ed, dict) and ed.get("search") == "":
                    filepath = ed.get("file") or ed.get("filepath") or ed.get("path")
                    if _is_synced_target(repo_root, filepath, repo_full_name):
                        continue  # skipped later as fleet-owned; not an anchor failure
                    feedback["last_failures"].append(
                        f"{filepath}: search must be non-empty exact text from the file; "
                        "to create a new file, provide its full content under 'fixes'")
            if feedback["last_failures"]:
                feedback["last_reason"] = "edit_anchor_miss"
                logger.warning("Rejected edit batch before writing: %s",
                               "; ".join(feedback["last_failures"]))
                return False, {}, 0.0

        # --- 1) Targeted search/replace edits (preferred) -------------------
        # An edit changes only the snippet it names, so it scales to files the
        # model cannot reproduce whole and never trips the truncated-rewrite
        # guard. Edits to the same file compose in order. We only write (and mark
        # applied) files whose content actually changed.
        if isinstance(edits, list) and edits:
            orig_contents, file_contents = {}, {}
            # Reasons an edit could not be applied, captured in caller-owned
            # feedback so the retry loop can tell the model exactly which
            # anchor missed. Kept off the return value to preserve the existing
            # (ok, fixes, confidence) contract used by three call sites.
            _miss = feedback["last_failures"] = []
            # Apply each edit in turn.
            for ed in edits:
                # Skip edits that are not objects.
                if not isinstance(ed, dict):
                    continue
                # Accept file/filepath/path as the target key; every edit needs file, search and
                # replace.
                filepath = ed.get("file") or ed.get("filepath") or ed.get("path")
                search = ed.get("search")
                replace = ed.get("replace")
                # A function edit names a function instead of quoting text to find.
                is_func = (isinstance(ed.get("function"), str) and isinstance(replace, str)
                           and isinstance(filepath, str) and filepath.endswith(".py")
                           and "search" not in ed)
                if is_func:
                    search = ""  # unused; keeps the shape check below satisfied
                if not isinstance(filepath, str) or not isinstance(search, str) or replace is None:
                    # A model that writes a new file whole under "fixes" often also
                    # lists it here with no search/replace. The stub has nothing to
                    # apply and the file is in "fixes", so it is not an error (ab#539).
                    if isinstance(filepath, str) and isinstance(fixes, dict) and filepath in fixes:
                        continue
                    logger.error(f"Skipping malformed edit (need file/search/replace): {str(ed)[:160]!r}")
                    continue
                # Checked on the supplied and the repo-prefix-stripped path, before the
                # existence guard, so neither a prefix nor a file absent here dodges it.
                _resolved = _resolve_target_path(repo_root, filepath, repo_full_name)
                if _is_synced_target(repo_root, filepath, repo_full_name):
                    feedback["last_failures"].append(
                        f"{filepath} is synced from lm; edit it in lm, not in this repo")
                    fleet_skipped.add(_resolved)
                    feedback["fleet_owned"] = len(fleet_skipped)
                    continue
                # The target must be a safe path to an existing file.
                full_path = _safe_repo_target(repo_root, filepath)
                if not full_path:
                    continue
                if not os.path.isfile(full_path):
                    # Local models often prefix the repo name ("lm/core/src/x.py"); retry
                    # with the longest trailing path that exists in this checkout.
                    _alt = _strip_repo_prefix(repo_root, filepath)
                    _alt_full = _safe_repo_target(repo_root, _alt) if _alt else None
                    if not _alt_full:
                        logger.error(f"Skipping edit: target file does not exist: {filepath!r}")
                        # Tell the retry which file was invented, rather than reporting "no edits".
                        feedback["last_failures"].append(
                            f"{filepath}: file does not exist in this repo (edit only files shown in the prompt)")
                        continue
                    logger.info("Edit path %r not found; using %r", filepath, _alt)
                    filepath, full_path = _alt, _alt_full
                # Read each file once, keeping the original to compare against later.
                if full_path not in file_contents:
                    try:
                        with open(full_path, encoding="utf-8", errors="replace") as ef:
                            file_contents[full_path] = ef.read()
                        orig_contents[full_path] = file_contents[full_path]
                    except Exception as e:  # noqa: BLE001
                        logger.error(f"Could not read {filepath!r} for edit: {e}")
                        continue
                # Count exact matches of the search text in the current (possibly already edited)
                # content.
                current = file_contents[full_path]
                if is_func:
                    # Replace the whole function by its ast line span; no verbatim anchor needed.
                    _orig = orig_contents[full_path]
                    _span = _function_edit_span(_orig, ed["function"])
                    # The old def must be shown at least as many times as it occurs in the ORIGINAL
                    # file (not the file after earlier edits), so an identical copy elsewhere can
                    # never stand in for the one replaced. Fails safe: two identical defs need both
                    # shown, or the model uses search/replace.
                    _old = _orig[_span[0]:_span[1]].strip("\n") if _span else ""
                    _seen = shown_text is None or bool(
                        _old and _orig.count(_old) <= shown_text.get(
                            os.path.relpath(full_path, repo_root), "").count(_old))
                    _new = (_apply_function_edit(current, ed["function"], replace)
                            if function_edits and _seen else None)
                    if _new is None:
                        _miss.append(
                            f"{filepath}: function edits are disabled" if not function_edits else
                            f"{filepath}: function '{ed['function']}' was not shown in full; use search/replace"
                            if not _seen else
                            f"{filepath}: function '{ed['function']}' not found or ambiguous "
                            "(or replacement does not parse)")
                    else:
                        file_contents[full_path] = _new
                    continue
                count = current.count(search)
                if count == 0:
                    # Whitespace-tolerant match: apply it to that span.
                    # Exact match failed — try the whitespace-tolerant matcher before
                    # discarding the edit.
                    _span = _relaxed_edit_span(current, search)
                    if _span:
                        if filepath.endswith(".py") and _set_duplicate_noop(
                                current, current[:_span[0]] + str(replace) + current[_span[1]:]):
                            feedback["noop_edits"].append(filepath)
                            continue
                        logger.info(f"Edit matched {filepath!r} only after whitespace "
                                    f"normalisation — applying (unique match).")
                        file_contents[full_path] = (current[:_span[0]] + str(replace)
                                                    + current[_span[1]:])
                        continue
                    # Note the miss (with a wrong-language hint if any) for the retry.
                    # Record WHAT failed so the retry can be told. parse_and_apply
                    # returns only (ok, fixes, conf), so the detail was previously
                    # logged and lost — leaving the next attempt to guess.
                    _first = (search.strip().splitlines() or [""])[0][:160]
                    _hint = _snippet_language_mismatch_hint(search, filepath)
                    _hint_sfx = f" — {_hint}" if _hint else ""
                    _hint_sfx += _closest_line_hint(current, search, filepath)
                    _miss.append(f"{filepath}: search snippet not found (starts with: {_first!r}){_hint_sfx}")
                    # _first embedded IN the ERROR line (not left only in _miss/
                    # last_failures): the self-log scanner captures single ERROR
                    # lines verbatim with no surrounding context, so this is the
                    # only copy of the actual failing snippet it will ever see —
                    # the same gap that made ab#735 recur as "non-actionable,
                    # please provide more context" instead of ever getting fixed.
                    logger.error(
                        f"Edit search snippet not found in {filepath!r}; skipping this edit "
                        f"(search starts with: {_first!r}){_hint_sfx}"
                    )
                    continue
                # An edit that only repeats an item a set literal already holds changes nothing.
                if filepath.endswith(".py") and _set_duplicate_noop(
                        current, current.replace(search, str(replace))):
                    feedback["noop_edits"].append(filepath)
                    logger.warning(f"Edit to {filepath!r} only repeats existing set items; skipping")
                    continue
                # Several matches: replace them all, with a warning.
                if count > 1:
                    logger.warning(f"Edit search matches {count}× in {filepath!r}; applying to all occurrences")
                file_contents[full_path] = current.replace(search, str(replace))
            # Write each changed file, unless the edit broke Python syntax.
            for full_path, new_content in file_contents.items():
                if new_content == orig_contents.get(full_path):
                    continue  # every edit for this file failed to match — no change
                # Reject an edit that makes a parseable Python file unparseable.
                rel = os.path.relpath(full_path, repo_root)
                if _syntax_regressed(rel, orig_contents.get(full_path), new_content):
                    _miss.append(
                        "%s: edit produced unparseable Python (likely a truncated "
                        "replacement block) — rejected" % rel)
                    logger.error(
                        f"REJECTING edit to {rel!r}: the file parsed before the edit and does "
                        f"not parse after it — the replacement text was almost certainly "
                        f"truncated. Leaving the file untouched."
                    )
                    continue
                # Write the edited file and record it.
                with open(full_path, "w") as f:
                    f.write(new_content)
                applied[rel] = new_content
                logger.info(f"Applied targeted edit(s) to file: {rel}")

        # --- 2) Full-file replacements (legacy / new files) ------------------
        for filepath, code in fixes.items():
            _resolved = _resolve_target_path(repo_root, filepath, repo_full_name)
            if _is_synced_target(repo_root, filepath, repo_full_name):
                feedback["last_failures"].append(f"{filepath} is synced from lm; edit it in lm, not in this repo")
                fleet_skipped.add(_resolved)
                feedback["fleet_owned"] = len(fleet_skipped)
                continue
            # Confine writes to the cloned repo (abs/traversal/symlink escape).
            full_path = _safe_repo_target(repo_root, filepath)
            if not full_path:
                continue
            # Read the existing file, if any, to compare against.
            # SAFETY: never let a "fix" rewrite a large file into a stub. A model
            # given a TRUNCATED view of a big file sometimes returns only a
            # skeleton, or a placeholder like "rest of file unchanged", which would
            # DELETE the real code (e.g. a 22,832-line main.js collapsed to a
            # 28-line stub). Abort the WHOLE fix if the new content is a truncation
            # placeholder or drops a large fraction of an existing non-trivial file
            # — a truncated rewrite means the model's output can't be trusted.
            new_code = code if not os.path.exists(full_path) else code.strip()
            existing = ""
            if os.path.isfile(full_path):
                try:
                    with open(full_path, encoding="utf-8", errors="replace") as ef:
                        existing = ef.read()
                except Exception:  # noqa: BLE001
                    existing = ""
            if existing:
                # Reject rewrites that contain "rest of file unchanged"-style placeholders.
                low = new_code.lower()
                trunc_markers = (
                    "too large to reproduce", "only the fix is shown", "rest of the file",
                    "rest of file unchanged", "unchanged from the original", "... unchanged",
                    "full file is too large", "truncated for brevity", "remainder of the file",
                    "existing code here", "keep the rest", "<full file", "rest of the code",
                    "// ... (rest", "# ... (rest",
                )
                if any(m in low for m in trunc_markers):
                    logger.error(
                        f"ABORTING fix: new content for {filepath} contains a truncation/placeholder "
                        f"marker — the model did not reproduce the whole file; applying it would delete "
                        f"real code."
                    )
                    feedback["last_reason"] = "unsafe_rewrite"
                    return False, {}, 0.0
                # Reject rewrites that shrink a sizeable file by more than 60%.
                old_lines = existing.count("\n") + 1
                new_lines = new_code.count("\n") + 1
                if old_lines >= 40 and new_lines < old_lines * 0.4:
                    logger.error(
                        f"ABORTING fix: writing {filepath} would shrink it from {old_lines} to "
                        f"{new_lines} lines (>60% deleted) — almost certainly a truncated rewrite, "
                        f"not a targeted fix."
                    )
                    feedback["last_reason"] = "unsafe_rewrite"
                    return False, {}, 0.0
                # Reject rewrites that break Python syntax.
                if _syntax_regressed(filepath, existing, new_code):
                    logger.error(
                        f"ABORTING fix: the rewritten {filepath} does not parse, but the file it "
                        f"replaces did — the model's output was truncated or malformed."
                    )
                    feedback["last_reason"] = "unsafe_rewrite"
                    return False, {}, 0.0
            # Write the new file contents.
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "w") as f:
                f.write(new_code)
            applied[filepath] = code
            logger.info(f"Applied fix to file: {filepath}")
        # Nothing applied: log why and fail.
        if not applied:
            # The coder says the report has no code cause: stop rather than retry.
            if not edits and not fixes and isinstance(data.get("no_change"), str) and data["no_change"].strip():
                feedback["no_change"] = data["no_change"].strip()[:600]
                feedback["last_reason"] = "no_change_needed"
                return False, {}, 0.0
            _detail = "; ".join(feedback["last_failures"] or []) or \
                      "all edits rejected as unsafe or out-of-repo"
            logger.error(f"No fixes could be applied ({_detail}).")
            # Valid JSON that produced no change. Distinguish the two shapes so
            # the retry can give targeted feedback: edits present but every
            # anchor missed the file (requote the exact text) vs no edits/fixes
            # at all (return a non-empty edits array).
            _targets = {_resolve_target_path(repo_root, k, repo_full_name) for k in (
                [(e.get("file") or e.get("filepath") or e.get("path")) for e in edits if isinstance(e, dict)]
                if isinstance(edits, list) else []) + (list(fixes) if isinstance(fixes, dict) else [])
                if isinstance(k, str)}  # a non-string file value is malformed and never a target
            feedback["last_reason"] = (
                "fleet_owned_file" if fleet_skipped and fleet_skipped == _targets
                else "edit_anchor_miss" if feedback["last_failures"]
                else "noop_edit" if feedback["noop_edits"] else "no_edits")
            return False, {}, 0.0
        # Success: clear the failure reason.
        feedback["last_reason"] = None
        return True, applied, confidence
    # Any unexpected error: report its type without logging generated code.
    except Exception as e:
        logger.error("Error parsing or applying JSON fix: %s (%d chars, thread=%s)",
                     type(e).__name__, len(content), threading.get_ident())
        feedback["last_reason"] = "exception"
        return False, {}, 0.0


def _qa_service_verify(repo_name, config, timeout=120):
    """Call the QA service API to run targeted tests for a repo/module.

    Calls POST /api/run?module=<repo_name> and polls GET /api/status until
    COMPLETED or FAILED (or timeout).  Returns (passed: bool, summary: str).
    """
    # No QA service configured: inconclusive.
    qa_url = (config.get("QA_API_URL") or "").rstrip("/")
    if not qa_url:
        return None, "QA_API_URL not configured"

    # Map full repo name (owner/name) to just the module name the QA service knows.
    module = repo_name.split("/")[-1] if "/" in repo_name else repo_name

    try:
        # Trigger a targeted test run for this module.
        trigger = requests.post(
            f"{qa_url}/api/run",
            json={"module": module},
            timeout=15,
        )
        if trigger.status_code not in (200, 202):
            return None, f"QA service returned HTTP {trigger.status_code} on trigger"

        # Poll for completion.
        deadline = time.time() + timeout
        while time.time() < deadline:
            # Check status every 5 seconds.
            time.sleep(5)
            status_resp = requests.get(f"{qa_url}/api/status", timeout=10)
            if status_resp.status_code != 200:
                continue
            data = status_resp.json()
            status = data.get("status", "")
            # Finished: count passes and list the first few failures.
            if status in ("COMPLETED", "FAILED", "IDLE"):
                results = data.get("results", [])
                passed = sum(1 for r in results if r.get("status") == "PASS")
                total = len(results)
                failed_names = [r["name"] for r in results if r.get("status") != "PASS"]
                summary = f"QA: {passed}/{total} passed"
                if failed_names:
                    summary += f" — failed: {', '.join(failed_names[:5])}"
                if status != "COMPLETED":
                    # FAILED/IDLE never counts as a pass regardless of what
                    # (possibly stale) `results` happens to hold.
                    return False, summary or f"QA service ended in status {status!r} without completing"
                if total == 0:
                    # COMPLETED with zero results means nothing was actually
                    # tested (module name mismatch, no test suite registered
                    # for it, etc.) -- "0/0 passed" must NOT be treated as a
                    # pass: `passed == total` is vacuously True for 0 == 0,
                    # which previously let a fix that ran zero tests report
                    # "Tests passed successfully" (see ab PR #817: a
                    # commit with an actual IndentationError was marked
                    # verified). Returning None (inconclusive) lets the
                    # caller fall back to local tests instead of rubber-
                    # stamping an unverified fix.
                    return None, f"QA service completed with 0 results for module {module!r} — treating as unverified"
                return passed == total, summary

        # Ran out of time: inconclusive.
        return None, f"QA service timed out after {timeout}s"
    except Exception as e:
        return None, f"QA service error: {e}"


def verify_fix(repo_path, repo_name, config, network=True):
    """Run the tests for a fixed repo: the QA service or per-repo command when
    the operator configured one, else the fleet smoke test when the repo has a
    CI workflow, else detected local tests.
    Returns (passed, error_text).
    """
    logger.info(f"Verifying fix in {repo_path}...")

    # External QA bypasses this sandbox and cannot prove network isolation.
    if not network and (config.get("QA_API_URL") or os.getenv("QA_REPO")):
        return False, f"{VERIFICATION_INFRA_PREFIX} external QA is unavailable for isolated verification"

    # Priority 1: the fleet smoke test -- the checks and tests CI runs, read
    # from the repo's own ci.yml (see SMOKE_HELPERS_DIRNAME). A QA service or
    # per-repo command set in Settings is an explicit choice and wins.
    operator_set = config.get("QA_API_URL") or config.get("repo_tests", {}).get(repo_name)
    if _smoke_available(repo_path) and not operator_set:
        logger.info(f"Running the fleet smoke test for {repo_name}")
        result = run_sandboxed_command(_smoke_command(), repo_path, network=network)
        if _sandbox_infra_failure(result):
            logger.error(f"Cannot verify (sandbox failure): {result.stderr}")
            return False, f"{VERIFICATION_INFRA_PREFIX} {result.stderr}"
        if result.returncode == 0:
            logger.info(f"Smoke test passed for {repo_name}")
            return True, None
        output = (result.stdout or "") + (result.stderr or "")
        if result.returncode == 2:
            # smoke.sh exits 2 for its own setup problems (no python, missing
            # helper), never for a failing check or test.
            return False, f"{VERIFICATION_INFRA_PREFIX} smoke test could not run: {output[-2000:]}"
        logger.error(f"Smoke test failed for {repo_name}: {_test_failure_headline(output)}\n{output}")
        return False, output

    # Priority 2: QA service API (when QA_API_URL is configured).
    if config.get("QA_API_URL"):
        passed, summary = _qa_service_verify(repo_name, config)
        if passed is not None:
            if passed:
                logger.info(f"QA service verification passed — {summary}")
                return True, None
            else:
                logger.warning(f"QA service verification failed — {summary}")
                return False, summary
        else:
            logger.warning(f"QA service unreachable ({summary}), falling back to local tests")

    # Priority 3: per-repo explicit test command from config.
    repo_tests = config.get("repo_tests", {})
    test_cmd = repo_tests.get(repo_name)
    # Log the per-repo command, or fall back to an external QA repo or auto-detection.
    if test_cmd:
        logger.info(f"Using per-repo test command for {repo_name}: {test_cmd}")
    else:
        qa_repo = os.getenv("QA_REPO")
        test_cmd = os.getenv("QA_TEST_COMMAND", "pytest")
        if qa_repo:
            logger.info(f"Using external QA repository: {qa_repo}")
            # Clone the QA repo next to the target repo if not already present.
            token = os.getenv("GITHUB_TOKEN")
            qa_path = os.path.join(os.path.dirname(repo_path), "qa_suite")
            if not os.path.exists(qa_path):
                url = f"https://{token}@github.com/{qa_repo}.git"
                qa_git = git.Repo.clone_from(url, qa_path)
                # Strip the token back out immediately — this repo is only ever read
                # from inside the sandbox (never pushed), so it has no reason to keep
                # a live credential sitting in .git/config.
                qa_git.remotes.origin.set_url(f"https://github.com/{qa_repo}.git")
                logger.info(f"Cloned QA repository to {qa_path}")
            # Run the QA command in the sandbox; a sandbox failure is reported separately.
            logger.info(f"Executing QA command: {test_cmd}")
            full_cmd = f"{test_cmd} {repo_path}" if " " not in test_cmd else test_cmd
            result = run_sandboxed_command(full_cmd, qa_path, network=network)
            if _sandbox_infra_failure(result):
                logger.error(f"Cannot verify (sandbox failure): {result.stderr}")
                return False, f"{VERIFICATION_INFRA_PREFIX} {result.stderr}"
            if result.returncode == 0:
                logger.info("External QA tests passed!")
                return True, None
            else:
                error_msg = result.stdout + result.stderr
                logger.error(f"External QA tests failed: {_test_failure_headline(error_msg)}\n{error_msg}")
                return False, error_msg
        else:
            # Default command: guess from the files in the repo.
            if not test_cmd or test_cmd == "pytest":
                files = os.listdir(repo_path)
                if "package.json" in files: test_cmd = "npm test"
                elif "requirements.txt" in files or "pyproject.toml" in files: test_cmd = "python3 -m pytest"
                elif "go.mod" in files: test_cmd = "go test ./..."
                elif "Makefile" in files: test_cmd = "make test"
            # No test framework found: treat as passing.
            if not test_cmd:
                logger.info("No standard test framework detected. Assuming success (blind apply).")
                return True, "No tests found, assuming success"
            # Run the tests in the sandbox, excluding spoke core tests where needed.
            test_cmd = _exclude_spoke_core_from_pytest(test_cmd, repo_path)
            logger.info(f"Executing test command: {test_cmd}")
            result = run_sandboxed_command(test_cmd, repo_path, network=network)
            if _sandbox_infra_failure(result):
                logger.error(f"Cannot verify (sandbox failure): {result.stderr}")
                return False, f"{VERIFICATION_INFRA_PREFIX} {result.stderr}"
            if result.returncode == 0:
                logger.info("Tests passed successfully!")
                return True, None
            else:
                error_msg = result.stdout + result.stderr
                logger.error(f"Tests failed: {_test_failure_headline(error_msg)}\n{error_msg}")
                return False, error_msg
    # Per-repo command from settings: run it in the sandbox and report the result.
    result = run_sandboxed_command(test_cmd, repo_path, network=network)
    if _sandbox_infra_failure(result):
        logger.error(f"Cannot verify (sandbox failure): {result.stderr}")
        return False, f"{VERIFICATION_INFRA_PREFIX} {result.stderr}"
    if result.returncode == 0:
        logger.info(f"Per-repo tests for {repo_name} passed!")
        return True, None
    else:
        error_msg = result.stdout + result.stderr
        logger.error(f"Per-repo tests for {repo_name} failed: {_test_failure_headline(error_msg)}\n{error_msg}")
        return False, error_msg


# In-flight claim: AppBuilder runs as ONE process (background scan ThreadPoolExecutor
# + the FastAPI request thread that services the manual/reopen triggers), so a
# process-wide lock is enough to guarantee a given issue is worked by at most one
# worker at a time. Without it, the reopen re-queue and a concurrent scan both
# grabbed the same still-open issue, produced two competing fix commits (the loser
# couldn't fast-forward), and posted duplicate "resolved" comments — one citing a
# commit that never reached the default branch.
_inflight_lock = threading.Lock()
_inflight_issues = set()


def _issue_claim_key(issue_id):
    """Share claims across case/numeric aliases of a GitHub repo:number identity."""
    repo, separator, number = issue_id.rpartition(":")
    if not separator or "/" not in repo:
        return issue_id
    try:
        number = int(number)
    except ValueError:
        return issue_id
    return f"{repo.strip().casefold()}:{number}"


def _claim_issues(issue_ids):
    """Claim every identity or none, returning the conflicting identities on failure."""
    keys = {_issue_claim_key(issue_id) for issue_id in issue_ids}
    with _inflight_lock:
        busy = sorted(keys & _inflight_issues)
        if busy:
            return False, busy
        _inflight_issues.update(keys)
        return True, []


def _claim_issue(issue_id):
    """Claim one issue, never releasing a claim owned by another operation."""
    claimed, _ = _claim_issues([issue_id])
    return claimed


def _release_issues(issue_ids):
    """Release one owned batch atomically, including duplicate identity aliases."""
    keys = {_issue_claim_key(issue_id) for issue_id in issue_ids}
    with _inflight_lock:
        _inflight_issues.difference_update(keys)


def _release_issue(issue_id):
    """Release the in-flight claim on issue_id."""
    _release_issues([issue_id])


def _push_fix_with_evidence(repo_git, refspec, publication, *, branch, commit_type, force=False):
    """Capture the exact pre-push HEAD and retain only an acknowledged publication."""
    commit_hash = repo_git.head.commit.hexsha
    push_or_raise(repo_git.remotes.origin, refspec, force=force)
    publication.update(commit=commit_hash, branch=branch, commit_type=commit_type)


def _fix_publication_outcome(publication):
    """Describe only the branch, commit and PR that this attempt actually confirmed."""
    kind = publication["commit_type"].removeprefix("Published ")
    outcome = f"{kind} {publication['branch']} at {publication['commit']}"
    if publication.get("pr_url"):
        outcome += f" ({publication['pr_url']})"
    return outcome


def _record_fix_publication(issue_id, publication, context, was_reopened, error=None):
    """Commit a known published phase without reading lazy external metadata.

    A published fix lands in the counted set only once it is actually on the tree:
    a direct commit is "fixed" right away, while a fix published as a PR is held
    at "pr_opened" (not counted) until the merge sweep sees the PR merged and
    flips it to "resolved". The old "pending_verification" holding pen is gone —
    the LLM review panel does that verification inline now.
    """
    status = "pr_opened" if publication.get("pr_url") else "fixed"
    record = {
        **context, **publication, "status": status,
        "timestamp": datetime.now().isoformat(),
    }
    if publication["commit_type"] != "Published branch (PR unconfirmed)":
        record["fixed_at"] = datetime.now().isoformat(timespec="seconds")
    if error:
        record["error"] = error

    # Do not replace a newer operator-reopened flag with the pre-push snapshot.
    def fixed(current):
        """Replace the outcome while retaining a fresh operator-reopened flag
        and any review follow-ups: filed titles (retry dedup) and items
        deferred while this fix awaited its merge."""
        prior = current.get(issue_id) or {}
        current[issue_id] = {**record, "reopened": prior.get("reopened", was_reopened)}
        for key in ("review_followups", "review_followups_pending"):
            if prior.get(key):
                current[issue_id][key] = prior[key]

    update_processed(fixed)


def _report_fix_publication(repo_obj, issue, issue_id, commit_type, detail_msg,
                            files_list, commit_hash, awaiting_merge):
    """Tell the issue how its verified fix was published.

    A direct commit is reported as resolved, recorded "fixed" (counted) and the
    issue is closed. A fix published as a pull request has NOT landed: it still
    needs the standard PR review, the merge gate and CI. The issue stays open
    with a "PR opened" comment and its record is held at "pr_opened" (not
    counted); workers.close_merged_ai_fixes closes it and counts it once the PR
    merges. The pr_opened record (with the commit) keeps the issue poller from
    fixing it again meanwhile.
    """
    # Comment on the issue; a failed comment never blocks the rest.
    if awaiting_merge:
        comment_body = (
            f"🤖 **AppBuilder AI Update**\n\n"
            f"A fix was verified and published as a {commit_type}.\n"
            f"{detail_msg}\n\n"
            f"**Changes:**\n- Files modified: `{files_list}`\n- Commit: `{commit_hash[:7]}`\n\n"
            f"The issue stays open until the PR passes review and merges.")
    else:
        comment_body = (
            f"🤖 **AppBuilder AI Update**\n\n"
            f"The issue has been successfully resolved via {commit_type}.\n"
            f"{detail_msg}\n\n"
            f"**Changes:**\n- Files modified: `{files_list}`\n- Commit: `{commit_hash[:7]}`\n\n"
            f"Verification: ✅ Tests passed successfully.")
    try:
        issue.create_comment(comment_body)
    except Exception as ce:
        logger.warning(f"Could not post publication comment to {issue_id}: {ce}")
    # An unmerged PR is not a fix yet: no close, "fixed" notice or closed label.
    if awaiting_merge:
        return
    # Direct commit: it is already on the tree, so it is recorded "fixed"
    # (counted) — close the issue and notify.
    issue.edit(state='closed')
    _notify_bug_fixed(issue)  # LM "File a Bug" → hub → UI shows "Fixed"
    _apply_closed_label(repo_obj, issue, issue_id)


def _notify_human_hold(repo_obj, issue, issue_id):
    """Best effort: label the issue ab-needs-human and say how to unblock it.

    Called only after the hold is persisted, so a failure here never changes
    the stored status. Exception text is never logged or posted: it can carry
    tokens, URLs or hostnames. Only the exception type is logged, and the
    comment is fixed text. Each step has its own try, so a label error does
    not hide the comment and vice versa.
    """
    try:
        github_ops._ensure_label(repo_obj, "ab-needs-human")
    except Exception as e:  # noqa: BLE001
        logger.warning("%s: could not ensure ab-needs-human label (%s)", issue_id, type(e).__name__)
    try:
        issue.add_to_labels("ab-needs-human")
    except Exception as e:  # noqa: BLE001
        logger.warning("%s: could not add ab-needs-human label (%s)", issue_id, type(e).__name__)
    try:
        issue.create_comment(
            "🧑‍⚖️ **AppBuilder — held for human review**\n\nA previous local request for this issue may "
            "still be running. Once you have confirmed it has stopped, remove the ab-needs-human label and "
            "use Retry in AppBuilder. Otherwise that label silently blocks later automatic capacity retries.")
    except Exception as e:  # noqa: BLE001
        logger.warning("%s: could not post human-hold comment (%s)", issue_id, type(e).__name__)


def process_single_issue(repo_name, issue_num, llm_preference=None, preserve_cloud_attempts=False):
    """Core logic to fix a single issue. Used by poller and manual triggers."""
    global state
    from repo_tools import LocalFixRollbackError
    # Claim the issue so no other worker processes it at the same time.
    import local_requests
    issue_id = local_requests.ReceiptScope(f"{repo_name}:{issue_num}")
    if not _claim_issue(issue_id):
        logger.info(f"{issue_id}: already being processed by another worker — skipping duplicate.")
        return False, "Already being processed"
    publication, publication_context = {}, {}
    pending_review_fix = None
    publication_counted = False
    # Load settings; a GitHub token is required.
    try:
        config = load_config()
        token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")
        if not token:
            logger.error(f"Manual trigger failed: No GitHub Token configured.")
            return False, "No GitHub Token configured"
        if llm_preference == "claude" and _find_claude_cli_slot(config) is None:
            logger.error("Claude CLI fix requested but no claude_cli provider is configured.")
            return False, "Claude CLI is not configured in the LLM Vault."

        # Fetch the issue; if it was deleted or not found, drop it from history.
        gh_current = Github(token)
        try:
            repo_obj = gh_current.get_repo(repo_name)
            issue = repo_obj.get_issue(int(issue_num))
        except GithubException as ge:
            if ge.status == 410 or ge.status == 404:
                logger.warning(f"Issue {repo_name}:{issue_num} was deleted or not found. Removing from history.")
                update_processed(lambda current: current.pop(issue_id, None))
                return False, "Issue deleted"
            raise ge

        # --- Resume from awaiting_review ---
        processed = load_processed()
        issue_info = processed.get(issue_id, {})
        if issue_info.get("status") == "processing" and issue_info.get("_processing_unfinished"):
            import local_requests
            if local_requests.pending(issue_id):
                outcome = local_requests.status(issue_id)
                if outcome in ("running", "done", "unavailable"):
                    def recover_local(current):
                        """Only a tracked inference wait, not arbitrary host work, is resumable."""
                        rec = current.get(issue_id)
                        if rec and rec.get("status") == "processing" and rec.get("_processing_unfinished"):
                            rec.update(status="awaiting_local", reason="Reconciling tracked local inference",
                                       timestamp=datetime.now().isoformat())
                            rec.pop("_processing_unfinished", None)
                    update_processed(recover_local)
                    return False, "Tracked local inference is " + outcome + "; queued for safe resume"
            def hold_interrupted(current):
                """Do not automatically replay work whose previous process disappeared."""
                rec = current.get(issue_id)
                if rec and rec.get("status") == "processing" and rec.get("_processing_unfinished"):
                    rec.update(status="awaiting_human", reason="Previous issue run was interrupted; "
                               "a local dispatch may still be running.", timestamp=datetime.now().isoformat())
                    rec.pop("_processing_unfinished", None)
                    return True
                return False

            if update_processed(hold_interrupted):
                logger.warning("%s: interrupted issue run held for human review", issue_id)
                _notify_human_hold(repo_obj, issue, issue_id)
                return False, "Previous run interrupted; a local dispatch may still be running"
            return False, "Issue state changed while checking an interrupted run"
        # Was this issue reopened (by the operator or a recurrence)? If so, its
        # eventual close/resolve is tallied in the ReOpened buckets, and the flag
        # is carried into the terminal processed entry.
        was_reopened = bool(issue_info.get("reopened"))
        if issue_info.get("status") == "awaiting_local":
            import local_requests
            if local_requests.pending(issue_id):
                outcome = local_requests.status(issue_id)
                if outcome in ("running", "unavailable"):
                    return False, "Waiting for tracked local inference (" + outcome + ")"
                if outcome != "done":
                    def hold_unknown(current):
                        """An absent/expired receipt is not evidence that a worker stopped."""
                        if issue_id in current:
                            current[issue_id].update(status="awaiting_human",
                                                    reason="Tracked local dispatch outcome remains unknown")
                    update_processed(hold_unknown)
                    _notify_human_hold(repo_obj, issue, issue_id)
                    return False, "Tracked local dispatch outcome remains unknown"
            last_attempt = issue_info.get("timestamp")
            if last_attempt:
                try:
                    ts = datetime.fromisoformat(last_attempt)
                    if (datetime.now() - ts).total_seconds() < max(1.0, float(config.get("lm_pool_poll_s", 15))):
                        return False, "Waiting for eligible local capacity"
                except (ValueError, TypeError):
                    logger.warning("%s: invalid local retry timestamp or poll interval", issue_id)
        if issue_info.get("status") == "awaiting_spend_gate":
            # The AI spend gate was shut when this review was held. It reopens
            # at local midnight or when a person continues spend — re-check now
            # and resume the held fix the moment it does. No retry timer here:
            # the gate, not the clock, decides when this runs again.
            if ai_spend.closed(config):
                return False, ("Review held: AI spend gate closed "
                               "(resumes at local midnight or on Continue)")
            logger.info("AI spend gate reopened; resuming held review for %s.", issue_id)
            # Fall through: the saved pending_fix is reused below, like awaiting_review.
        if issue_info.get("status") == "awaiting_review":
            last_attempt = issue_info.get("timestamp")
            if last_attempt:
                try:
                    ts = datetime.fromisoformat(last_attempt)
                    if (datetime.now() - ts).total_seconds() < 3600:
                        logger.info(f"Issue {issue_id} is awaiting review. Next retry in 1 hour.")
                        return False, "Review queued: Cloud LLM offline (retrying in 1 hour)"
                except:
                    pass
            logger.info(f"Resuming review for {issue_id} after 1 hour timeout.")
            # We will use the saved fixes later in the loop.

        # A review-followup whose flagged corner case is a marker-only
        # artifact (GitHub #1084) can never be fixed, and no reporter can ever
        # supply the details its non-actionable triage would ask for: close it
        # as junk before it consumes a triage or fix attempt.
        if _is_junk_review_followup(issue):
            return _close_junk_review_followup(repo_obj, issue, issue_id)

        # Surface the issue in the Status table AS SOON AS work starts, so a long CPU
        # fix isn't invisible there (it's otherwise only an Active Task until it reaches
        # a terminal status). Terminal handlers + the exception path overwrite this.
        title = getattr(issue, "title", "")
        body = (getattr(issue, "body", "") or "")[:2000]
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        def mark_processing(current):
            """Preserve the current record, rather than a pre-GitHub snapshot."""
            prior = current.get(issue_id) or {}
            current[issue_id] = {
                **prior, "status": "processing",
                "_processing_unfinished": True,
                "title": title or prior.get("title", ""),
                "original_body": prior.get("original_body") or body,
                "timestamp": stamp,
            }

        update_processed(mark_processing)

        # Show the task as active and check whether the issue is actionable.
        update_task_state(task_id=issue_id, task_name=f"Triaging {issue_id}", action="start", stage="triage")
        actionable, request_msg = analyze_issue(issue)

        # Not actionable: ask the reporter for what is missing, record it, and stop.
        if not actionable and _SENTINEL_ESCALATION in (issue.body or ""):
            # An operational analysis with no code cause goes to ops, not back to the reporter.
            logger.info(f"Issue {repo_name}:{issue_num}: sentinel analysis has no code cause; handing to ops")
            return _stop_no_code_change(issue, issue_id, request_msg, None)
        if not actionable:
            logger.info(f"Issue {repo_name}:{issue_num} is non-actionable: {request_msg}")
            try:
                issue.create_comment(f"🤖 **AppBuilder Triage**\n\nThis issue is currently non-actionable. To help me fix this, please provide: {request_msg}")
            except Exception as ce:
                logger.warning(f"Could not post non-actionable comment to {issue_id}: {ce}")
            # Record the non-actionable status, keeping feature hand-off markers.
            original_body = issue.body.strip() if issue.body else ""
            stamp = datetime.now().isoformat()

            def non_actionable(current):
                """Replace the outcome, retaining only current handoff and retry fields."""
                _prior = current.get(issue_id) or {}
                current[issue_id] = {
                    # Preserve hand-off context for the Re-evaluate action.
                    **{k: _prior[k] for k in ("pipeline", "handoff_reason", "feature_skill",
                                             "classifier_reason") if k in _prior},
                    **_retry_budget(_prior),
                    "status": "non-actionable",
                    "timestamp": stamp,
                    "reason": request_msg,
                    "original_body": original_body,
                }

            update_processed(non_actionable)
            update_task_state(task_id=issue_id, action="end")
            return False, f"Non-actionable: {request_msg}"

        # Actionable → real fix work is about to begin (repo clone + LLM fix
        # attempts). Tell the hub so an LM-filed bug report flips to "In Progress"
        # (best-effort, never blocks the fix).
        _notify_bug_in_progress(issue)

        # Turn the user's provider preference into a picker restriction.
        # llm_preference maps straight onto the picker's restrict= hard filter —
        # "cloud"/"local"/"claude" narrow WHICH tier is eligible, same meaning as
        # the old force_cloud/force_provider pins, without pinning a specific slot.
        # Claude CLI availability was checked before issue work began.
        restrict = None
        if llm_preference == "cloud":
            restrict = "cloud"
        elif llm_preference == "local":
            restrict = "local"
        elif llm_preference == "claude":
            restrict = "claude"
            logger.info(f"Claude CLI fix requested for {issue_id} — restricting the picker to claude_cli")

        # Work in a temporary clone of the repo.
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = os.path.join(tmp_dir, "repo")
            url = repo_obj.clone_url.replace("https://", f"https://{token}@")
            logger.info(f"Cloning {repo_name} for manual fix...")
            # Clone the integration branch: the default branch is main, and a fix
            # made on main carries main's VERSION and history into dev.
            base_branch, base_why = integration_branch(config, repo_obj)
            # Disk-capacity guard + bounded retry + ENOSPC-aware error surface
            # (#1196-class): a full or flaky clone used to end the run with a
            # bare GitCommandError and no recovery.
            repo_git = _clone_fix_repo(url, path, base_branch, issue_id)
            # Strip the token back out of .git/config right after cloning. The AI
            # fix, review, and test/verify steps below run untrusted repository code
            # inside run_sandboxed_command()'s Docker container, which mounts this
            # same directory with default network access — a hostile dependency or
            # test could otherwise read the live token straight out of the remote
            # URL and exfiltrate it. The token is re-applied only transiently, right
            # before each push/pull, via _authenticated_remote().
            repo_git.remotes.origin.set_url(repo_obj.clone_url)
            # A commit identity for the CLI `pull --rebase` below: without one it
            # fails "unable to auto-detect email address" (ab#556).
            with repo_git.config_writer() as cw:
                cw.set_value("user", "name", "AppBuilder")
                cw.set_value("user", "email", "223556219+Copilot@users.noreply.github.com")

            # Retry loop settings: attempts, confidence bar, and the starting requirements.
            max_attempts = 3
            # Confidence escalation: when the user hasn't pinned a provider, a fix
            # that verifies but whose confidence is below MIN_BUILDER_CONFIDENCE is
            # not accepted — the NEXT attempt's requirements exclude the just-used
            # model and raise complexity one rank (next_attempt_requirements below),
            # so the picker is pushed toward a different, costlier-tier candidate
            # instead of the old fixed provider-slot ladder. Last attempt's verified
            # fix is accepted even if below the bar (best effort). Pinned
            # (llm_preference set) means "verified is good enough" exactly as
            # before — no confidence-driven escalation, just this one restricted
            # tier — but a hard failure (reject/QA/error) still excludes the
            # just-tried model on retry so attempt 2 isn't a pointless repeat of
            # attempt 1's already-exhausted chain.
            min_conf = float(config.get("MIN_BUILDER_CONFIDENCE", 0.80) or 0.80)
            escalate = (llm_preference is None)
            from model_selection import LlmRequirements
            base_reqs = LlmRequirements(complexity="large", needs_structured_output=True,
                                        restrict=restrict, must_escalate_to_human=True)
            reqs = base_reqs
            # Per-run state shared by the attempt loop.
            built_key = None
            _fail_state = {}  # previous reply hash, for the failure log
            # Files lm syncs in are skipped outside lm (fix_skip_fleet_owned, default on).
            _fleet_guard_repo = repo_name if config.get("fix_skip_fleet_owned", True) else None
            _func_edits = bool(config.get("fix_function_edits", True))
            success = False
            error_context = None
            # Files the previous attempt actually modified — the decoys a review
            # rejection may re-name. Passed as avoid_paths so a rejected file can
            # never lead the re-targeted retry.
            modified_paths = set()
            # WHY the last attempt failed, structured. error_context is written for
            # the NEXT builder prompt, so it is phrased as instructions to a model
            # and gets buried behind boilerplate by the time it reaches the UI.
            # This is the operator-facing answer to "why did this fail", kept as
            # (kind, detail, confidence, threshold) so the UI can lead with the
            # cause instead of truncating it away.
            last_failure = {}
            review_rejections = 0  # reviewer Rejects this run, kept apart from pre-review failures
            # Complex-fix vs underspecified-issue classification for the
            # human-escalation path (classify_fix_failure / rotated_attempt_
            # requirements below): files_identified carries the latest
            # localization outcome; the rotation flags grant exactly one extra
            # autonomous attempt to a complex fix before any hold for human
            # review fires.
            files_identified = None
            complex_rotation_done = False
            rotation_pending = False
            # Final verdict and confidence; reject by default.
            final_verdict = "Reject"
            final_confidence = 0.0
            # dev, never main: this is both the direct-push target for a trusted
            # repo and the base of any PR opened below. Work reaches main only
            # by promotion (dev -> qa -> main), which the repo owner drives.
            logger.info(f"fix_engine: integrating into {base_branch} -- {base_why}")

            # File-a-Bug enrichment: if this issue was filed from the WebUI "File
            # a Bug" button, its body carries a hidden <!-- bug-report-id: <id>
            # --> marker. Pull the full console/HTML/screenshot from the hub and
            # append them to the body fed to the AI fix/review — the public
            # issue stays clean, but the AI gets the rich artifacts as context.
            # For auto-filed error issues, _module_log_fix_context appends the
            # source module's surrounding logs from the local hub-log mirror so
            # the fix is informed by related log data, not just the error snippet.
            # Kept whole for review_fix. The fixer gets a capped copy of the issue's own text
            # (fix_issue_text) so its prompt stays small; the rules, skills and retry context
            # appended below are instructions the coder keeps whole.
            fix_issue_text = (issue.body or "") + _bug_report_fix_context(issue.body or "") + _module_log_fix_context(issue.body or "")
            fix_body = fix_issue_text
            # Bug evidence only, without the policy injected below, for file location.
            localization_text = (issue.title or "") + "\n" + fix_issue_text
            # Inject the project skills ("agents") so the fix follows their recipes +
            # boundaries (dual-copy rules, add-simulation touch-points, etc.).
            try:
                from skills_loader import skills_context as _skills_ctx, agents_context as _agents_ctx
                _sk = _skills_ctx()
                if _sk:
                    fix_body += "\n\n" + _sk
                # Full checklist of any specialist agent matching this issue.
                _ag = _agents_ctx("%s\n%s" % (issue.title or "", issue.body or ""))
                if _ag:
                    fix_body += "\n\n" + _ag
            except Exception:
                pass
            # The fleet code rules, so the fix follows them from the start.
            try:
                import fleet_checks as _fc
                if _fc.rules_text():
                    fix_body += "\n\n" + _fc.rules_text()
            except Exception:  # noqa: BLE001
                pass
            # Reopened + previously fixed → prepend "what changed since our fix" so the
            # builder triages from the regression cause, not from zero.
            if was_reopened:
                try:
                    _reg = _regression_triage_context(
                        repo_git, issue,
                        issue_info.get("prior_fix_commit") or issue_info.get("commit"),
                        issue_info.get("prior_fix_files") or issue_info.get("files"))
                    if _reg:
                        fix_body += _reg
                        localization_text += _reg
                        logger.info(f"Added regression-triage context for reopened {issue_id}.")
                except Exception as _re:  # noqa: BLE001
                    logger.debug(f"regression triage context skipped for {issue_id}: {_re}")

            # Re-run after a terminal failure → replay the reason so the builder
            # does not blindly re-derive the fix that was already rejected.
            try:
                _pf = _prior_failure_context(issue_info)
                if _pf:
                    fix_body += _pf
                    localization_text += _pf
                    logger.info("Added prior-failure context (%s) for retried %s.",
                                issue_info.get("failure_kind"), issue_id)
            except Exception as _pe:  # noqa: BLE001
                logger.debug(f"prior failure context skipped for {issue_id}: {_pe}")

            # ── Landed-fix pre-check ───────────────────────────────────
            # Ask git BEFORE spending an attempt: is a fix for this issue
            # already on the branch? Five issues (lm#441/#453/#486/#487/#488)
            # each burned all three attempts, escalated through three models and
            # collected reviewer rejections for diffs that were correctly judged
            # no-ops -- because the bug really was already fixed. The existing
            # already-resolved check could only run AFTER that waste, and being
            # file-content based it could not see a fix that lives deep inside a
            # 2 MB file anyway.
            #
            # Trigger is deterministic (a commit whose message references this
            # issue, whose added lines are STILL present so a later revert or
            # regression does not read as "fixed"); the verdict is still the
            # existing strict LLM gate, now shown the landed diff as evidence.
            if _should_precheck_landed_fix(config) and not was_reopened:
                # Skipped for reopened issues: a reopened issue is, by
                # construction, one whose "fix" commit is still on the branch
                # and still didn't fix the bug -- exactly the input that makes
                # this precheck fire and (wrongly) close a live regression
                # before any attempt is made. See _regression_triage_context
                # above, which already treats reopened issues as a distinct,
                # more skeptical case.
                try:
                    # Find commits that mention this issue and check that their changes are still in
                    # the tree.
                    _landed = _landed_fix_commits(repo_git, issue_num)
                    if _landed:
                        _applied, _ratio = _landed_fix_still_applied(repo_git, _landed)
                        logger.info(
                            "%s: found %d commit(s) referencing this issue "
                            "(%s); added lines still present: %.0f%%.",
                            issue_id, len(_landed), _landed[0]["sha"][:8], _ratio * 100)
                        # Still applied: let the verifier confirm, and close the issue if it passes.
                        if _applied:
                            _v = _already_resolved_verdict(
                                repo_git, issue.body or "", config, issue_id,
                                landed_context=_landed_fix_context(repo_git, _landed))
                            if _resolved_gate(_v, config):
                                return _resolve_as_already_fixed(
                                    issue, issue_id, repo_name, issue_num, _v, 0,
                                    state, how="before any attempt, from git history")
                        else:
                            logger.info(
                                "%s: the referenced commit's changes are NO LONGER "
                                "in the tree — treating this as a genuine regression "
                                "and fixing it.", issue_id)
                except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown):
                    # Hold the run for the outer handler instead of starting fix attempts.
                    raise
                except Exception as _pe:  # noqa: BLE001 - never block a real fix
                    logger.debug("landed-fix pre-check skipped for %s: %s", issue_id, _pe)

            # Pre-fix already-resolved check: even when no landed commit is found,
            # verify the issue is not already resolved before wasting fix attempts.
            # This closes already-fixed issues immediately (0 LLM cost) instead of
            # running 3 fix attempts first and checking only on failure.
            if not was_reopened:
                try:
                    _precheck_verdict = _already_resolved_verdict(
                        repo_git, issue.body or "", config, issue_id)
                    if _resolved_gate(_precheck_verdict, config):
                        return _resolve_as_already_fixed(
                            issue, issue_id, repo_name, issue_num, _precheck_verdict, 0,
                            state, how="pre-fix check confirmed already resolved")
                except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown):
                    raise
                except Exception as _pp:  # noqa: BLE001 - never block a real fix
                    logger.debug("pre-fix already-resolved check skipped for %s: %s", issue_id, _pp)

            # Fix attempts: free/local rounds continue while making progress (up to
            # free_max_rounds fuse); paid cloud turns are strictly capped at max_attempts (3).
            from fix_progress import FixProgress, is_free_provider
            progress = FixProgress([issue.body or "", repo_git.head.commit.hexsha],
                                   issue_info.get("fix_progress"))
            previous_model_out = {}
            attempt = 0
            if preserve_cloud_attempts and not llm_preference:
                cloud_attempts = int(progress.data.get("cloud_attempts") or 0)
            else:
                progress.data["cloud_attempts"] = 0
                cloud_attempts = 0
            unscored_errors = 0
            while True:
                # A granted complex-fix rotation (see the LlmHumanEscalationNeeded
                # handler below) runs one extra autonomous attempt even when the
                # normal gates would stop the loop; after it, the gates stand.
                if not rotation_pending:
                    if unscored_errors >= max_attempts:
                        break
                    if not progress.can_continue(config, cloud_attempts, max_attempts):
                        break
                rotation_pending = False
                attempt += 1
                failure_before = last_failure
                attempt_receipts = []
                used_model_out = {}
                try:
                    # Show progress for this attempt.
                    update_task_state(task_id=issue_id, task_name=f"Fix Attempt {attempt} for {issue_id}", action="start", stage="fix")
                    _progress(issue_id, "attempt %d (cloud %d/%d): generating the fix" % (attempt, cloud_attempts, max_attempts))
                    logger.info(f"AI Fix Attempt {attempt} (cloud {cloud_attempts}/{max_attempts}) for {repo_name}:{issue_num}...")
                    logger.info(f"Attempt {attempt}: requirements = {reqs!r}.")
                    # A fresh attempt has not built anything yet.
                    built_key = None
                    used_model_out = {}

                    # --- Resume from awaiting_review ---
                    pending_fix = issue_info.get("pending_fix") if attempt == 1 and issue_info.get("status") in ("awaiting_review", "awaiting_local", "awaiting_spend_gate") else None
                    parse_feedback = {}
                    if pending_fix:
                        logger.info(f"Resuming from queued review for {issue_id} using saved fix.")
                        success_applied, fixes, confidence = parse_and_apply(
                            json.dumps(pending_fix), path, feedback_out=parse_feedback,
                            repo_full_name=_fleet_guard_repo, function_edits=_func_edits,
                            shown_text={})
                        # Clear the pending status now that we're processing it
                        def resume_review(current):
                            """A deleted record must not be restored by a stale resume."""
                            if issue_id in current:
                                current[issue_id]["status"] = "processing"
                                current[issue_id].pop("pending_fix", None)

                        update_processed(resume_review)
                        # Restore the model that built the queued fix, so a rejection still
                        # excludes it and the next attempt climbs (JSON stored the key as a list).
                        if pending_fix.get("builder_key"):
                            used_model_out["key"] = tuple(pending_fix["builder_key"])
                            if len(used_model_out["key"]) >= 3:
                                used_model_out.setdefault("provider", used_model_out["key"][0])
                                used_model_out.setdefault("model", used_model_out["key"][2])
                    # Otherwise generate a new fix (re-targeting after a review rejection) and apply
                    # it.
                    elif not pending_fix:
                        fix_code = apply_ai_fix(path, _fix_body_for_coder(fix_body, fix_issue_text), error_context, task_id=issue_id, requirements=reqs, used_model_out=used_model_out,
                                                retarget=(last_failure.get("kind") == "review_rejected"),
                                                avoid_paths=sorted(modified_paths),
                                                local_first=_frontier_rework_local(last_failure, previous_model_out),
                                                cloud_ok=progress.cloud_allowed(config),
                                                localization_text=localization_text)
                        success_applied, fixes, confidence = parse_and_apply(
                            fix_code, path, feedback_out=parse_feedback, repo_full_name=_fleet_guard_repo,
                            function_edits=_func_edits,
                            shown_text=used_model_out.get("shown_text"))
                    if success_applied and parse_feedback.get("last_failures"):
                        success_applied = False
                        parse_feedback["last_reason"] = "partial_edit_rejected"
                    # Remember which model built this fix.
                    if success_applied:
                        # The durable unfinished-host marker now protects the parsed proposal.
                        attempt_receipts = local_requests.evidence(issue_id)
                        local_requests.retire_completed(issue_id)
                    built_key = used_model_out.get("key")
                    previous_model_out = dict(used_model_out)
                    # Every attempt's reply hash, so the failure log can flag a repeated reply.
                    _fail_state["prev"], _fail_state["cur"] = _fail_state.get("cur"), parse_feedback.get("last_raw_sha")
                    if isinstance(built_key, tuple) and built_key:
                        _progress(issue_id, model=built_key[-1])
                    # The fix could not be applied: explain why to the next attempt.
                    if not success_applied:
                        verified = False
                        # Turn the parse failure reason into feedback for the model.
                        # Classify WHY parse_and_apply gave up so the retry can
                        # feed the model accurate, actionable guidance. Labeling
                        # every non-apply as "invalid JSON" is what let issue
                        # #834 fail 3× : the JSON was valid, but the edits' search
                        # anchors didn't match the file, and the model was told to
                        # fix its JSON instead of to requote the file text.
                        _reason = parse_feedback.get("last_reason") or "invalid_json"
                        _misses = parse_feedback.get("last_failures") or []
                        if _reason == "no_change_needed":
                            return _stop_no_code_change(issue, issue_id, parse_feedback["no_change"], repo_git)
                        if _reason == "partial_edit_rejected":
                            failure_msg = (
                                "Only part of the proposed fix applied; the partial changes were discarded. "
                                "Read the current files and return the complete fix. Rejected edits: "
                                + "; ".join(_misses)[:800])
                            _kind = "edit_anchor_miss"
                        elif _reason == "edit_anchor_miss":
                            _detail = "; ".join(_misses)[:800]
                            failure_msg = (
                                "The JSON was valid, but an edit named a file that does not exist or its "
                                "\"search\" text was not found in the file. Copy the EXACT current file text (byte-for-byte, "
                                "correct indentation) into each \"search\", or use a larger unique "
                                "anchor. Anchors that did not match: " + _detail)
                            _kind = "edit_anchor_miss"
                        elif _reason == "fleet_owned_file":
                            failure_msg = (
                                "Those files are synced from lm and overwritten in this repo. Do not edit "
                                "them here; change this repo's own files, or say no code change is needed: "
                                + "; ".join(_misses)[:400])
                            _kind = "fleet_owned_file"
                        elif _reason == "noop_edit":
                            failure_msg = (
                                "Your edit only repeats items a set already holds in " +
                                ", ".join(parse_feedback.get("noop_edits") or []) +
                                ", so it changes nothing. The anchor matched; the cause is elsewhere. "
                                "Find the real cause or say no code change is needed.")
                            _kind = "no_edits"
                        elif _reason == "no_edits":
                            failure_msg = (
                                "The JSON parsed but contained no applicable changes. Return a JSON "
                                "object with a non-empty \"edits\" array, each item having "
                                "\"file\", \"search\", and \"replace\", or with the full content of "
                                "each NEW file under the optional \"fixes\" map.")
                            _kind = "no_edits"
                        elif _reason == "unsafe_rewrite":
                            failure_msg = (
                                "The fix was rejected as an unsafe/truncated full-file rewrite. Use "
                                "targeted \"edits\" (file/search/replace) instead of replacing the "
                                "whole file, and never use placeholders like \"rest of file "
                                "unchanged\".")
                            _kind = "unsafe_rewrite"
                        elif _reason == "truncated_json":
                            failure_msg = (
                                "Your previous response was cut off mid-object, so it could "
                                "not be parsed. The JSON itself was well-formed as far as it "
                                "got — do NOT change your syntax. Instead return FEWER and "
                                "SMALLER edits: use the shortest unique \"search\" anchor that "
                                "identifies the spot (a few lines, not the whole function), "
                                "and split unrelated changes across separate edits.")
                            _kind = "truncated_json"
                        elif _reason == "empty":
                            failure_msg = (
                                "Your previous response was EMPTY. Return ONLY a JSON object "
                                "with an \"edits\" array (file/search/replace), an optional \"fixes\" "
                                "map of new-file contents, and a \"confidence\" number — no prose.")
                            _kind = "empty_response"
                        elif _reason == "no_json":
                            failure_msg = (
                                "Your previous response contained no JSON object (prose only). "
                                "Do not narrate or ask to read more files: everything you need is in "
                                "the prompt. Return ONLY a JSON object with an \"edits\" array "
                                "(file/search/replace) and a \"confidence\" number. Create a new file "
                                "only under the optional \"fixes\" map, with its full content.")
                            _kind = "no_json"
                        else:
                            failure_msg = "AI generated invalid JSON format"
                            _kind = "invalid_json"
                        _json_error = parse_feedback.get("last_json_error")
                        if _kind in ("invalid_json", "truncated_json") and _json_error:
                            failure_msg += (
                                f" First JSON parser error: {_json_error['category']} at line "
                                f"{_json_error['line']}, column {_json_error['column']} "
                                f"(offset {_json_error['offset']} in the extracted object).")
                        _raw_prefix = parse_feedback.get("last_raw_prefix") or ""
                        _model = _fix_model_label(built_key, used_model_out)
                        logger.warning(
                            f"Unusable fix response for {issue_id} (attempt {attempt}/{max_attempts}, "
                            f"model {_model}): {_kind} ({parse_feedback.get('last_raw_len', 0)} chars, "
                            f"thread={threading.get_ident()})")
                        _n = _log_fix_failure(config, issue_id, attempt, max_attempts, _kind, _model,
                                              parse_feedback, used_model_out,
                                              "; ".join(parse_feedback.get("last_failures") or []),
                                              _fail_state)
                        logger.info(f"Fix failure tally since start: {_FIX_FAIL_TALLY} ({_kind} #{_n})")
                        # Record the failure and use it as context for the next attempt.
                        last_failure = {"kind": _kind, "detail": failure_msg,
                                        "model": _model, "raw_excerpt": _raw_prefix}
                        error_context = failure_msg
                        # parse_and_apply can apply some edits before hitting the
                        # malformed tail, so reset to a pristine tree before the
                        # next attempt (same discipline as the other failure paths).
                        # The reset is recovered (stale locks/index discarded,
                        # bounded retries) before FixCheckoutResetError ends the
                        # run -- #1296: a transient git lock or a corrupt index
                        # must not cost the remaining attempts.
                        _reset_failed_checkout(repo_git, issue_id)
                        # Next attempt: exclude this model (and escalate if needed).
                        reqs = next_attempt_requirements(reqs, last_failure["kind"], built_key, config)
                    # The fix applied: review it (unless review is turned off).
                    else:
                        critique = ""
                        # Fleet code rules first (vault, storage, deps,
                        # docstrings, ...): deterministic, so a breach goes
                        # straight back to the builder before any panel cost.
                        _fleet = fleet_gate(path, repo_name, config)
                        if _fleet:
                            logger.warning(f"Fleet rules failed for {issue_id}: {_fleet[:400]}")
                            error_context = FLEET_FEEDBACK % _fleet
                            last_failure = {"kind": "fleet_rules", "detail": _fleet,
                                            "confidence": 0.0}
                            try:
                                _reset_failed_checkout(repo_git, issue_id)
                            except FixCheckoutResetError:
                                logger.error(f"Checkout for {issue_id} could not be reset; "
                                             f"continuing with a possibly dirty tree")
                            reqs = next_attempt_requirements(reqs, "review_rejected", built_key, config)
                            continue
                        if config.get("skip_review", False):
                            logger.info("Skeptical Reviewer bypassed by configuration.")
                            review_conf = confidence
                            review_verdict = "Approve"
                        else:
                            # Show the review step and run the panel.
                            update_task_state(task_id=issue_id, task_name=f"Reviewing {issue_id}", action="start", stage="review")
                            pending_review_fix = {"confidence": confidence, "fixes": fixes,
                                                  "builder_key": list(built_key) if built_key else None}
                            review = review_fix(path, fix_body, fixes, task_id=issue_id, builder_key=built_key)

                            if isinstance(review, dict) and review.get("status") == "awaiting_local":
                                raise llm_client.LmPoolDeferred(review.get("reason") or "Waiting for eligible local capacity")
                            if isinstance(review, dict) and review.get("status") == "dispatch_outcome_unknown":
                                raise llm_client.LmPoolDispatchUnknown(review.get("reason") or "Local dispatch outcome unknown")
                            if isinstance(review, dict) and review.get("status") == "local_unavailable":
                                raise llm_client.LmPoolUnavailable(review.get("reason") or "Local pool unavailable")
                            if isinstance(review, dict) and review.get("status") == "spend_gate_hold":
                                # The AI spend gate is shut and this review needs a
                                # paid reviewer. HOLD — re-check when the gate reopens
                                # (local midnight or Continue) instead of burning the
                                # bounded retry budget and escalating a fix to a human
                                # over a gate that reopens on its own.
                                _hold_reason = review.get("reason") or "ai_spend_gate_closed"
                                logger.info(f"Review held for {issue_id}: {_hold_reason}. "
                                            f"Resumes when the AI spend gate reopens.")
                                original_body = issue.body.strip() if issue.body else ""
                                stamp = datetime.now().isoformat()

                                def hold_spend_gate(current, stamp=stamp, confidence=confidence,
                                                    fixes=fixes, original_body=original_body,
                                                    builder_key=built_key, reason=_hold_reason):
                                    """Replace pending review, retaining the retry budget
                                    and any follow-ups already filed for this issue."""
                                    prev = current.get(issue_id) or {}
                                    current[issue_id] = {
                                        **_retry_budget(prev),
                                        "status": "awaiting_spend_gate",
                                        "reason": reason,
                                        "timestamp": stamp,
                                        "pending_fix": {"confidence": confidence, "fixes": fixes,
                                                        "builder_key": list(builder_key) if builder_key else None},
                                        "original_body": original_body,
                                    }
                                    if prev.get("review_followups"):
                                        current[issue_id]["review_followups"] = prev["review_followups"]
                                    if prev.get("review_followups_pending"):
                                        current[issue_id]["review_followups_pending"] = prev["review_followups_pending"]

                                update_processed(hold_spend_gate)
                                local_requests.retire_completed(issue_id)
                                update_task_state(task_id=issue_id, action="end")
                                return False, ("Review held: AI spend gate closed "
                                               "(resumes at local midnight or on Continue).")
                            pending_review_fix = None
                            # --- Handle Queue for Retry ---
                            if isinstance(review, dict) and review.get("status") == "queue_for_retry":
                                _q_reason = review.get("reason") or "reviewers unavailable"
                                logger.info(f"Review queued for {issue_id}: {_q_reason}. Saving fix for retry in 1 hour.")
                                original_body = issue.body.strip() if issue.body else ""
                                stamp = datetime.now().isoformat()

                                def queue_review(current, stamp=stamp, confidence=confidence,
                                                 fixes=fixes, original_body=original_body,
                                                 builder_key=built_key):
                                    """Replace pending review, retaining the fresh retry
                                    budget and any follow-ups already filed for this issue."""
                                    prev = current.get(issue_id) or {}
                                    current[issue_id] = {
                                        **_retry_budget(prev),
                                        "status": "awaiting_review",
                                        "timestamp": stamp,
                                        "pending_fix": {"confidence": confidence, "fixes": fixes,
                                                        "builder_key": list(builder_key) if builder_key else None},
                                        "original_body": original_body,
                                    }
                                    if prev.get("review_followups"):
                                        current[issue_id]["review_followups"] = prev["review_followups"]
                                    if prev.get("review_followups_pending"):
                                        current[issue_id]["review_followups_pending"] = prev["review_followups_pending"]

                                update_processed(queue_review)
                                local_requests.retire_completed(issue_id)
                                update_task_state(task_id=issue_id, action="end")
                                return False, f"Review queued for retry in 1 hour ({_q_reason})."

                            # Read the panel's confidence, verdict and critique.
                            review_conf = review.get("confidence", 0.0)
                            review_verdict = review.get("verdict", "Reject")
                            critique = review.get("critique", "")

                            # An approved review may still list non-blocking corner
                            # cases under 'Follow-ups'. DEFER them on the record:
                            # filing waits until the parent fix lands — a direct
                            # commit files immediately (no PR to wait for), a PR's
                            # follow-ups are filed by the merge sweep once it merges
                            # and dropped when it closes unmerged. Filing at review
                            # time filed follow-ups for fixes that never landed.
                            # Non-blocking by contract: failures are logged, never raised.
                            if review_verdict == "Approve":
                                _defer_review_followups(issue_id, critique)

                            # Rejected: pass the critique to the next attempt.
                            if review_verdict == "Reject":
                                logger.warning(f"Reviewer REJECTED fix for {issue_id}: {critique}")
                                review_rejections += 1
                                # A health-check timing/slowness finding that a reviewer rejected usually traces
                                # to a slow host, not code; hand it to ops instead of burning more pool attempts.
                                import log_scan
                                if (config.get("perf_reject_to_ops", True) and review_rejections >= 2
                                        and progress.cloud_allowed(config) and cloud_attempts + 1 >= max_attempts
                                        and log_scan.is_performance_finding(getattr(issue, "title", ""),
                                                                config.get("slow_findings_to_ops", True))):
                                    return _stop_no_code_change(
                                        issue, issue_id,
                                        "A reviewer rejected the final code fix (after earlier rejected attempts) for this health-check finding, so the "
                                        "cause is probably the host or network, not the code. Reviewer: "
                                        + str(critique or "")[:400], repo_git, dismiss=False)
                                error_context = f"Reviewer rejected the fix: {critique}"
                                # Record the files this rejected attempt modified so
                                # the re-targeted retry excludes them (never re-lead
                                # a decoy the reviewer just rejected).
                                try:
                                    if isinstance(fixes, dict):
                                        modified_paths.update(fixes.keys())
                                except Exception:  # noqa: BLE001
                                    pass
                                # Record the rejection, reset the tree, and retry with a different
                                # model.
                                last_failure = {
                                    "kind": "review_rejected",
                                    "detail": str(critique or "").strip(),
                                    "confidence": review_conf,
                                    "stage": review.get("ladder_stage"),
                                }
                                try:
                                    _reset_failed_checkout(repo_git, issue_id)
                                except FixCheckoutResetError:
                                    logger.error(f"Checkout for {issue_id} could not be reset; "
                                                 f"continuing with a possibly dirty tree")
                                reqs = next_attempt_requirements(reqs, last_failure["kind"], built_key, config)
                                continue
                        attempt_receipts += local_requests.evidence(issue_id)
                        local_requests.retire_completed(issue_id)
                        # Run the tests (after preparing the environment), unless QA is turned off.
                        if config.get("qa_enabled", True):
                            before_verify = _worktree_state(path)
                            try:
                                failure_msg = prepare_environment(path)
                                if failure_msg:
                                    verified = False
                                else:
                                    update_task_state(task_id=issue_id, task_name=f"Verifying {issue_id}", action="start", stage="tests")
                                    _progress(issue_id, "running the test suite on the fix (attempt %d/%d)" % (attempt, max_attempts))
                                    verified, failure_msg = verify_fix(path, repo_name, config)
                            finally:
                                # Tests write into their own tree; the commit
                                # below stages with `git add -A`, so those
                                # artifacts must not survive verification.
                                discard_verification_artifacts(path, before_verify)
                        else:
                            logger.info("QA Testing disabled. Assuming verified.")
                            verified, failure_msg = True, "QA disabled"

                        if not verified and is_verification_infra_failure(failure_msg):
                            # The sandbox is broken, not the code. Stop the
                            # attempt loop: no retry can fix a missing sandbox,
                            # and recording this as "qa_failed"/"error" would be
                            # replayed on a later run as a verified finding
                            # about the CODE (see _REPLAYABLE_FAILURE_KINDS).
                            logger.error(f"process_single_issue: cannot verify {issue_id}: {failure_msg}")
                            last_failure = {"kind": "sandbox_unavailable",
                                            "detail": str(failure_msg or "").strip()}
                            try:
                                _reset_failed_checkout(repo_git, issue_id)
                            except FixCheckoutResetError:
                                logger.error(f"Checkout for {issue_id} could not be reset; "
                                             f"stopping the attempt loop with a possibly dirty tree")
                            break

                        # Verified: combine builder and reviewer confidence.
                        if verified:
                            final_confidence = (confidence + review_conf) / 2
                            # Low confidence + escalation still available →
                            # discard this fix; next_attempt_requirements excludes
                            # this model and raises complexity one rank so the
                            # picker reaches for something stronger.
                            if (escalate and final_confidence < min_conf
                                    and not progress.free_fuse_reached(config)
                                    and (not progress.cloud_allowed(config) or cloud_attempts + 1 < max_attempts)):
                                logger.info(
                                    f"Fix verified but confidence {final_confidence:.0%} < "
                                    f"{min_conf:.0%} — escalating to the next provider.")
                                error_context = (
                                    f"The previous provider's fix passed tests but only reached "
                                    f"{final_confidence:.0%} confidence. Review critique: {critique}. "
                                    f"Produce a more robust fix.")
                                last_failure = {
                                    "kind": "low_confidence",
                                    "detail": str(critique or "").strip(),
                                    "confidence": final_confidence,
                                    "threshold": min_conf,
                                }
                                try:
                                    _reset_failed_checkout(repo_git, issue_id)
                                except FixCheckoutResetError:
                                    logger.error(f"Checkout for {issue_id} could not be reset; "
                                                 f"continuing with a possibly dirty tree")
                                reqs = next_attempt_requirements(reqs, last_failure["kind"], built_key, config)
                                continue
                            # Accept the fix.
                            success = True
                            _progress(issue_id, "fix accepted — committing and pushing")
                            final_verdict = review_verdict
                            break
                        else:
                            # Tests failed: record it, reset the tree, and retry with a different
                            # model.
                            error_context = failure_msg
                            last_failure = {"kind": "qa_failed",
                                            "detail": str(failure_msg or "").strip()}
                            # Reset the working tree so attempt N+1 builds against
                            # the ORIGINAL source, not attempt N's failed edits.
                            # Every other failure path (review_rejected,
                            # low_confidence, error) already does this; QA-fail was
                            # the one that silently let the next attempt inherit the
                            # rejected diff and "re-solve" a file that was no longer
                            # pristine.
                            try:
                                _reset_failed_checkout(repo_git, issue_id)
                            except FixCheckoutResetError:
                                logger.error(f"Checkout for {issue_id} could not be reset; "
                                             f"continuing with a possibly dirty tree")
                            reqs = next_attempt_requirements(reqs, last_failure["kind"], built_key, config)
                # The picker dead-ended on this attempt. Before holding for a
                # human, classify the failure (classify_fix_failure): an
                # underspecified issue escalates now with a comment that asks
                # for the missing detail; a complex fix gets one more autonomous
                # attempt with a rotated candidate set and only escalates if
                # that also fails.
                except llm_client.LlmHumanEscalationNeeded as _human_esc:
                    logger.warning(f"{issue_id}: no candidate meets the fix-generation requirements "
                                   f"({_human_esc}).")
                    try:
                        _reset_failed_checkout(repo_git, issue_id)
                    except FixCheckoutResetError:
                        logger.error(f"Checkout for {issue_id} could not be reset; "
                                     f"continuing with a possibly dirty tree")
                    # The latest localization outcome wins; earlier attempts'
                    # signal is kept when this one never localized (a resumed
                    # run's first attempt, say).
                    _located = (used_model_out or {}).get("files_identified")
                    if _located is not None:
                        files_identified = _located
                    _classification = classify_fix_failure(last_failure, files_identified)
                    if _classification == "complex_fix" and not complex_rotation_done:
                        # Well-specified but hard: spend one more autonomous
                        # effort before a human — reset the accumulated
                        # exclusions so the picker can reach an untried or
                        # stronger candidate again instead of dead-ending.
                        complex_rotation_done = True
                        rotation_pending = True
                        reqs = rotated_attempt_requirements(reqs)
                        logger.info(f"{issue_id}: classified complex_fix — rotating the candidate "
                                    f"exclusions for one more autonomous attempt before any human "
                                    f"escalation.")
                        continue
                    _underspecified = _classification == "underspecified_issue"
                    _hold_reason = ("issue lacks the detail needed to localize a fix"
                                    if _underspecified
                                    else "no configured model meets this fix's requirements")
                    logger.warning(f"{issue_id}: holding for human review instead of a silent "
                                   f"safety-floor fallback ({_classification}).")
                    try:
                        if _underspecified:
                            issue.create_comment(
                                "🧑‍⚖️ **AppBuilder — held for human review**\n\nThis issue does not "
                                "carry enough detail to localize a fix: file identification could not "
                                "find any file to target, or the attempts never produced an applicable "
                                "change. Please add the missing detail — what happens, where it happens, "
                                "and any error text, stack trace or reproduction steps — then remove the "
                                "ab-needs-human label and use Retry in AppBuilder.")
                        else:
                            issue.create_comment(
                                "🧑‍⚖️ **AppBuilder — held for human review**\n\nNo configured model currently "
                                "meets the current fix attempt's requirements. Earlier attempts may have "
                                "run; a human should review. Once reviewed, remove the ab-needs-human label "
                                "and then use Retry in AppBuilder.")
                        issue.add_to_labels("ab-needs-human")
                    except Exception as ce:  # noqa: BLE001
                        logger.warning(f"human-review note failed for {issue_id}: {ce}")
                    # Record the issue as awaiting a human.
                    original_body = issue.body or ""
                    stamp = datetime.now().isoformat()

                    def await_human(current, stamp=stamp, original_body=original_body,
                                    reason=_hold_reason):
                        """Retain the fresh retry budget while replacing the outcome."""
                        current[issue_id] = {
                            **_retry_budget(current.get(issue_id)),
                            "status": "awaiting_human",
                            "timestamp": stamp,
                            "reason": reason,
                            "original_body": original_body,
                        }

                    update_processed(await_human)
                    update_task_state(task_id=issue_id, action="end")
                    return False, f"Held for human review ({_hold_reason})"
                # Other errors: stop if no LLM providers exist at all.
                except (ProcessedStoreError, FixCheckoutResetError, LocalFixRollbackError):
                    # A storage or checkout failure cannot be repaired by another LLM attempt.
                    raise
                except (llm_client.LmPoolDeferred, llm_client.LmPoolDispatchUnknown):
                    # Known capacity waits and uncertain dispatches stop the run; plain
                    # LmPoolUnavailable is an ordinary attempt failure and retries.
                    raise
                except Exception as inner_e:
                    if "No LLM providers" in str(inner_e):
                        logger.error(f"No LLM providers configured for issue {issue_id}: {inner_e}")
                        update_task_state(task_id=issue_id, action="end")
                        return False, "No LLM providers configured"
                    # A provider/apply/verify error on THIS attempt must NOT kill the
                    # whole run — record it and let the loop escalate to the next
                    # provider (e.g. a pinned P1 that's unreachable → try P2/P3).
                    logger.warning(f"Attempt {attempt} errored ({inner_e}); escalating to the next provider/attempt.")
                    error_context = f"Previous attempt failed with: {str(inner_e)[:300]}"
                    from local_repo_agent import LocalAgentResponseError
                    _kind = "error"
                    if isinstance(inner_e, LocalAgentResponseError):
                        _kind = "invalid_json"
                    last_failure = {"kind": _kind, "detail": str(inner_e)[:300]}
                    try:
                        _reset_failed_checkout(repo_git, issue_id)
                    except FixCheckoutResetError:
                        logger.error(f"Checkout for {issue_id} could not be reset; "
                                     f"continuing with a possibly dirty tree")
                    # Exclude the endpoints that just failed (used_model_out is set only on
                    # success, so built_key may be the previous attempt's model).
                    for _fk in (locals().get("used_model_out") or {}).get("failed_keys", []):
                        reqs = next_attempt_requirements(reqs, "error", _fk, config)
                    reqs = next_attempt_requirements(reqs, last_failure["kind"], built_key, config)
                    continue

                finally:
                    if last_failure is not failure_before:
                        last_failure["receipt_ids"] = sorted(set(
                            attempt_receipts + local_requests.evidence(issue_id)))
                        _used = used_model_out or {}
                        _key = _used.get("key")
                        _prov = _used.get("provider")
                        _mod = _used.get("model")
                        if _prov is None and isinstance(_key, (tuple, list)) and len(_key) >= 1 and _key[0]:
                            _prov = _key[0]
                        if _mod is None and isinstance(_key, (tuple, list)) and len(_key) >= 3 and _key[2]:
                            _mod = _key[2]
                        _tier = _used.get("cost_tier")
                        _effective_prov = _prov if _prov is not None else ("lm" if not progress.cloud_allowed(config) else "cloud")
                        recorded = progress.record(last_failure, _effective_prov, model=_mod, cost_tier=_tier)
                        if not recorded:
                            # Unscored infrastructure errors (e.g. kind=="error") do not
                            # authorize cloud, so bound them separately to avoid looping.
                            unscored_errors += 1
                        elif not is_free_provider(_effective_prov, _mod, _tier):
                            cloud_attempts += 1
                        def save_progress(current):
                            """Carry stall evidence across capacity waits and later scans."""
                            if issue_id in current:
                                current[issue_id]["fix_progress"] = progress.data
                        update_processed(save_progress)
                        local_requests.retire_completed(issue_id)

            # All attempts failed.
            if not success:
                if attempt == 0:
                    # Resumed scan already exhausted its cloud cap before attempt 1:
                    # keep prior failure diagnostics and avoid posting a duplicate comment.
                    prior_reason = (issue_info.get("error")
                                    or f"Cloud attempt cap already reached ({cloud_attempts}/{max_attempts})")
                    def keep_failed(current):
                        """Mark failed without clobbering stored failure diagnostics on a zero-attempt exit."""
                        _prior = current.get(issue_id) or {}
                        current[issue_id] = {
                            **_prior,
                            **_retry_budget(_prior),
                            "status": "failed",
                            "fix_progress": progress.data,
                            "error": _prior.get("error") or prior_reason,
                            "failure_kind": _prior.get("failure_kind") or "cloud_cap_reached",
                        }
                    update_processed(keep_failed)
                    update_task_state(task_id=issue_id, action="end")
                    return False, prior_reason
                # "Failure" must mean "I could not fix it" — NOT "there was nothing
                # to fix". Before recording a failure, for the kinds where no accepted
                # change was produced, verify whether the reported problem is ALREADY
                # resolved in the current tree (a re-filed/duplicate report, or a fix
                # already merged). If so, mark the issue resolved instead of failed.
                if _should_check_already_resolved(last_failure, config):
                    _verdict = _already_resolved_verdict(
                        repo_git, issue.body or "", config, issue_id)
                    if _resolved_gate(_verdict, config):
                        return _resolve_as_already_fixed(
                            issue, issue_id, repo_name, issue_num, _verdict,
                            max_attempts, state, how="after %d attempt(s)" % max_attempts)

                # Count the failure and build a cause-first reason.
                # Lead with the CAUSE. This string is shown truncated in the
                # status table, and the old form spent its first 72 characters on
                # "AI failed to find a verified fix after max attempts. Last
                # attempt error: " -- so the operator saw boilerplate and had to
                # open the logs to learn anything, which is the whole complaint.
                _summary = _failure_summary(last_failure, max_attempts)
                failure_reason = _summary
                if error_context and last_failure.get("kind") != "error":
                    failure_reason += f" | detail: {error_context}"
                elif error_context and not last_failure:
                    failure_reason += f" | detail: {error_context}"

                # Tell the reporter the fix failed.
                try:
                    issue.create_comment(f"🤖 **AppBuilder Failure**\n\nI attempted to fix this issue {max_attempts} times, but I could not find a solution that passed verification.\n\n**Final Error:** `{failure_reason}`")
                except Exception as ce:
                    logger.warning(f"Could not post failure comment to {issue_id}: {ce}")

                # Record the failure with structured details, keeping feature hand-off markers.
                original_body = issue.body
                stamp = datetime.now().isoformat()

                def failed(current):
                    """Replace failed outcome with retained fields from fresh authority."""
                    _prior = current.get(issue_id) or {}
                    current[issue_id] = {
                        # Keep a hand-off's context so the row says how it got here.
                        **{k: _prior[k] for k in ("pipeline", "handoff_reason", "feature_skill", "fix_progress",
                                                 "classifier_reason") if k in _prior},
                        **_retry_budget(_prior),
                        "status": "failed",
                        "timestamp": stamp,
                        "error": failure_reason,
                        # Structured cause fields are rendered directly by the UI.
                        "failure_kind": last_failure.get("kind") or "unknown",
                        "failure_detail": (last_failure.get("detail") or "")[:1000],
                        "failure_confidence": last_failure.get("confidence"),
                        "failure_threshold": last_failure.get("threshold"),
                        "failure_model": last_failure.get("model"),
                        "failure_raw_excerpt": last_failure.get("raw_excerpt"),
                        "attempts": max_attempts,
                        "original_body": original_body,
                    }

                update_processed(failed)
                update_task_state(task_id=issue_id, action="end")
                return False, failure_reason

            # Triage-only mode: discard the generated changes, post a comment, defer fix.
            if _is_triage_only():
                # Throw away the generated changes.
                try:
                    repo_git.git.reset("--hard", "HEAD")
                    repo_git.git.clean("-fd")
                except Exception:
                    pass
                # Tell the issue a fix is ready but held back, and label it.
                try:
                    mode_reason = "Blackout active" if state.get("blackout") else "Triage-only mode enabled"
                    issue.create_comment(
                        f"🔍 **AppBuilder Triage** — A fix has been identified for this issue.\n\n"
                        f"Fix commit is being held back ({mode_reason}). "
                        f"AppBuilder will apply the fix automatically once restrictions are lifted."
                    )
                    issue.add_to_labels("ab-triaged")
                except Exception as ce:
                    logger.warning(f"Could not post triage comment to {issue_id}: {ce}")
                # Record the issue as triaged.
                original_body = issue.body or ""
                stamp = datetime.now().isoformat()

                def triaged(current):
                    """Replace triage outcome while retaining the current retry budget."""
                    current[issue_id] = {
                        **_retry_budget(current.get(issue_id)),
                        "status": "triaged",
                        "timestamp": stamp,
                        "reason": "Fix identified; commit deferred (triage-only mode)",
                        "original_body": original_body,
                    }

                update_processed(triaged)
                update_task_state(task_id=issue_id, action="end")
                return True, "Triaged — fix identified, commit deferred"

            # Stage every change from the fix.
            repo_git.git.add(A=True)

            # Direct push needs the setting on, a trusted repo, and the bot owning the repo.
            confidence_threshold = 0.95
            is_trusted = (repo_name in config["trusted_repos"]) or (repo_name == resolve_self_diagnosis_repo(config))
            bot_user = gh_current.get_user().login
            is_owner = repo_obj.owner.login == bot_user
            direct_push_setting = config.get("direct_push_enabled")
            can_direct_push = direct_push_setting and is_trusted and is_owner

            # Core-systems boundary gate — the SAME feature_boundary check that
            # pr_review._automerge_decision applies to the feature auto-merge
            # path, mirrored here onto the direct-push path so "core systems can
            # never auto-land" holds on BOTH exits. Even a trusted+owned repo
            # with direct_push_enabled and an Approving panel must degrade to a
            # human-reviewed PR when the real staged diff touches an operator-
            # configured boundary path (auth/transport/self-update/RBAC/…). The
            # check is against the actual staged diff (repo_git.git.add(A=True)
            # ran above), never a prediction. Fail-closed: any error forcing a
            # PR is the safe direction for this invariant.
            # The low-confidence fallback can also push to a shared branch, so
            # evaluate boundaries even when trusted direct push is unavailable.
            boundary_forced_pr, boundary_pr_reason = _publication_boundary_requirement(
                repo_git, config, repo_name)
            if boundary_forced_pr:
                can_direct_push = False

            # Log the direct-push decision and its inputs.
            logger.info(f"Deployment decision for {repo_name}: DirectPushSetting={direct_push_setting}, IsTrusted={is_trusted}, IsOwner={is_owner}, BoundaryForcedPR={boundary_forced_pr} -> can_direct_push={can_direct_push}")

            # Last line of defence before any push to a shared branch.
            # base_branch comes from integration_branch() and so should be
            # 'dev', but AppBuilder authenticates as the repo owner's PAT and
            # therefore bypasses every GitHub ruleset -- if that target ever
            # drifts to main, nothing on GitHub's side would reject the push.
            # Refuse it here and fall through to the PR path, which is the
            # outcome the dev -> qa -> main flow wants anyway.
            direct_push_refused_reason = None
            if can_direct_push:
                _dp_ok, _dp_why = may_direct_push(
                    base_branch, config,
                    repo_default_branch=getattr(repo_obj, "default_branch", None))
                if not _dp_ok:
                    logger.warning(
                        f"Direct push REFUSED for {repo_name}: {_dp_why}. Falling back to a pull request.")
                    direct_push_refused_reason = f"Direct push refused: {_dp_why}"
                    can_direct_push = False


            version_bumped = False
            new_v = None
            can_actually_direct_push = False
            new_v = None
            # Only the direct-push attempt below sets this. Stays None when
            # can_direct_push is False (the common case — most repos/fixes go
            # via PR, not direct push), so the else branch's ternary further
            # down doesn't crash trying to read an unassigned local.
            decision_reason = None
            # Approved direct push: bump the repo's version first.
            if can_direct_push and final_verdict == "Approve":
                new_v = bump_repo_version(path)
                if new_v:
                    version_bumped = True
                    logger.info(f"Bumped target repository {repo_name} version to {new_v}")

            # COMMIT the fix (+ any version bump) BEFORE any push. The direct-push
            # path below used to push HEAD *before* this commit ran, so it pushed
# the pre-fix base (a no-op) and the fix commit only ever existed
# LOCALLY — yet the issue was told "pushed to main / Commit <sha>" and
# closed, while nothing landed on origin (the false-fix bug). Commit
# first so the push actually carries the fix.
            commit_msg = f"AI Fix #{issue.number}: {issue.title[:50]}..."
            if version_bumped:
                commit_msg += f" (Version Bump to {new_v})"
            repo_git.git.add(A=True)  # re-stage so a version bump made after the earlier add(A=True) is included
            # Late publication mutations must pass the same gate as the fix itself.
            if not boundary_forced_pr:
                boundary_forced_pr, boundary_pr_reason = _publication_boundary_requirement(
                    repo_git, config, repo_name)
                if boundary_forced_pr:
                    can_direct_push = False
            repo_git.index.commit(f'{commit_msg}')

            # Snapshot lazy metadata before any external publication can succeed.
            publication_context = {
                "title": issue.title, "issue_url": getattr(issue, "html_url", "") or "",
                "commit_msg": commit_msg, "files": list(fixes.keys()),
                "original_body": issue.body, "opened_at": _opened_at(issue),
            }

            # Push straight to the integration branch; on rejection, rebase and try once more.
            if can_direct_push and final_verdict == "Approve":
                try:
                    publication_context["decision_reason"] = "Trusted repo & approved"
                    with _authenticated_remote(repo_git.remotes.origin, repo_obj.clone_url, token):
                        _push_fix_with_evidence(
                            repo_git, f"HEAD:{base_branch}", publication,
                            branch=base_branch, commit_type="Direct Commit")
                    can_actually_direct_push = True
                    decision_reason = "Trusted repo & approved"
                except Exception as pe:
                    if publication:
                        raise
                    logger.warning(f"Direct push failed for {repo_name} ({pe}). Attempting rebase...")
                    try:
                        publication_context["decision_reason"] = "Trusted repo & approved (after rebase)"
                        with _authenticated_remote(repo_git.remotes.origin, repo_obj.clone_url, token):
                            repo_git.remotes.origin.pull(base_branch, rebase=True)
                            _push_fix_with_evidence(
                                repo_git, f"HEAD:{base_branch}", publication,
                                branch=base_branch, commit_type="Direct Commit")
                        can_actually_direct_push = True
                        decision_reason = "Trusted repo & approved (after rebase)"
                        logger.info(f"Push successful after rebase for {repo_name}")
                    except Exception as re_err:
                        if publication:
                            raise
                        logger.warning(f"Direct push failed even after rebase: {re_err}. Falling back to PR.")
                        # A half-done rebase would make the PR fallback's checkout fail.
                        try:
                            repo_git.git.rebase("--abort")
                        except Exception:  # noqa: BLE001 - no rebase in progress
                            pass
                        decision_reason = f"Direct push failed: {re_err}"
                        can_actually_direct_push = False

            # Pushed: report it and get spokes to update.
            pr_url = None
            if can_actually_direct_push:
                logger.info(f"Decision: Direct Commit to {base_branch}. Reason: {decision_reason}")
                commit_type = "Direct Commit"
                _progress(issue_id, "committed to %s — updating spokes" % base_branch, stage="commit")
                detail_msg = f"The fix was verified and pushed directly to the {base_branch} branch. Avg Confidence: {final_confidence:.2%}"
            else:
                # Otherwise open a pull request; explain why there was no direct push.
                reason = "Skeptical Reviewer rejected" if final_verdict != "Approve" else (boundary_pr_reason if boundary_forced_pr else (direct_push_refused_reason if direct_push_refused_reason else (decision_reason if decision_reason is not None else "Trust/Ownership requirements not met")))
                decision_reason = reason
                publication_context["decision_reason"] = reason
                logger.info(f"Decision: Pull Request. Reason: {reason}.")
                # A required human PR always needs a topic branch, regardless of confidence.
                target_branch = (config.get("dev_branch", "dev")
                                 if final_confidence < confidence_threshold and not boundary_forced_pr
                                 else auto_branch_name("bug", issue=issue))
                # Preserve the just-created fix even when this branch already
                # exists from a prior attempt; a plain checkout restores its old HEAD.
                repo_git.git.checkout("-B", target_branch)
                # A low-confidence fix targets the shared dev branch, so this
                # push is NOT always to a throwaway AppBuilder branch. Force-
                # pushing a shared branch rewrites it to whatever this working
                # copy happens to hold, silently discarding anything that landed
                # there in the meantime -- that is how a merged commit vanished
                # from dev. Force only AppBuilder's own branches; on a protected
                # branch push normally and let a rejection surface as an error
                # rather than resolving it by destroying the other commits.
                force_ok, force_why = may_force_push(
                    target_branch, config,
                    repo_default_branch=getattr(repo_obj, "default_branch", None))
                if not force_ok:
                    logger.info(f"fix_engine: pushing {target_branch} without --force — {force_why}")
                base_branch, _ = integration_branch(config, repo_obj)
                published_type = (f"Commit to {base_branch}" if target_branch == base_branch
                                  else "Published branch (PR unconfirmed)")
                with _authenticated_remote(repo_git.remotes.origin, repo_obj.clone_url, token):
                    _push_fix_with_evidence(
                        repo_git, target_branch, publication, branch=target_branch,
                        commit_type=published_type, force=force_ok)
                # Reuse an open PR for this branch, or create one.

                existing_pr = (None if target_branch == base_branch
                               else find_existing_pull_request(repo_obj, target_branch, base_branch))

                if target_branch == base_branch:
                    # Low-confidence fixes are pushed to the integration branch
                    # itself, so there is nothing to open a PR from: GitHub
                    # rejects dev -> dev with "No commits between dev and dev",
                    # which used to fail an issue whose fix had already landed.
                    pr = None
                elif existing_pr:
                    pr = existing_pr
                    publication.update(pr_url=pr.html_url, commit_type="Pull Request")
                    logger.info(f"Found existing open PR for {target_branch} -> {base_branch}: {publication['pr_url']}")
                else:
                    # Create the PR; on a 422 (it probably already exists), look it up again.
                    try:
                        pr = repo_obj.create_pull(
                            title=f"AI Fix #{issue.number}",
                            body=_fix_pr_body(issue, repo_git, base_branch,
                                              final_confidence),
                            head=target_branch,
                            base=base_branch
                        )
                        publication.update(pr_url=pr.html_url, commit_type="Pull Request")
                        logger.info(f"Created new PR for {target_branch} -> {base_branch}: {publication['pr_url']}")
                    except GithubException as ge:
                        if ge.status == 422:
                            logger.warning(
                                f"PR creation returned 422 (likely already exists for "
                                f"{target_branch} -> {base_branch}). Re-checking for existing PR..."
                            )
                            time.sleep(2)
                            existing_pr = find_existing_pull_request(repo_obj, target_branch, base_branch)
                            if existing_pr:
                                pr = existing_pr
                                publication.update(pr_url=pr.html_url, commit_type="Pull Request")
                                logger.info(
                                    f"Found existing open PR after 422 error: {publication['pr_url']}"
                                )
                            else:
                                logger.error(
                                    f"Could not find existing PR after 422 error for "
                                    f"{target_branch} -> {base_branch}. Re-raising."
                                )
                                raise ge
                        else:
                            raise ge

                # Report the PR.
                if pr is None:
                    commit_type = f"Commit to {base_branch}"
                    _progress(issue_id, "committed to %s" % base_branch, stage="commit")
                    detail_msg = (f"The fix was verified and pushed to the {base_branch} integration branch "
                                  f"(confidence below the direct-merge threshold, so it is promoted "
                                  f"{base_branch} -> qa -> main rather than via a PR).")
                else:
                    pr_url = publication["pr_url"]
                    commit_type = "Pull Request"
                    _progress(issue_id, "opened PR #%s" % pr.number, stage="pr")
                    detail_msg = f"The fix was verified and a Pull Request has been created on branch {target_branch}: {pr_url}"


            # Persist the known phase before notifications, fan-out or issue closure.
            _record_fix_publication(
                issue_id, publication, publication_context, was_reopened)
            state["daily_fixes_count"] = state.get("daily_fixes_count", 0) + 1
            publication_counted = True
            if can_actually_direct_push:
                # The fix landed directly on the integration branch — there is
                # no PR to wait for — so file the deferred review follow-ups
                # now. A PR path leaves them pending; the merge sweep files
                # them once the PR merges (or drops them if it closes unmerged).
                _flush_pending_review_followups(gh_current, issue_id)
                _trigger_spoke_updates(config)
                _wait_for_spokes_online(config, min_count=1, timeout=90)

            # Report the publication on the issue. A PR leaves the issue open until it merges.
            files_list = ", ".join(fixes.keys()) if fixes else "No files changed"
            _report_fix_publication(repo_obj, issue, issue_id, commit_type, detail_msg,
                                    files_list, publication["commit"],
                                    awaiting_merge=bool(publication.get("pr_url")))

            # End the task.
            update_task_state(task_id=issue_id, action="end")
            return True, f"Fixed via {commit_type}"

    except llm_client.LmPoolUnavailable as e:
        deferred = isinstance(e, llm_client.LmPoolDeferred)
        import local_requests
        unknown_outcome = isinstance(e, llm_client.LmPoolDispatchUnknown)
        reconcilable = unknown_outcome and bool(local_requests.pending(issue_id))
        stamp = datetime.now().isoformat()
        reason = str(e)
        # Dead-end fix (2026-12-23): this handler used to freeze every
        # non-deferred pool failure at awaiting_human — a status the main scan
        # loop skips forever — so one hub blip could strand a PR (and its place
        # in the backlog) permanently. Every case here is now retryable: a bare
        # LmPoolUnavailable dispatched nothing, a deferred wait is a capacity
        # hold, and a reconcilable unknown is tracked by local_requests. Only an
        # unknown outcome with no tracked receipt risks duplicate work on
        # re-dispatch, so it gets a bounded budget; once the budget is spent it
        # is handed to a person exactly once (notified) rather than looping or
        # freezing silently.
        retry_budget = max(0, int(float(config.get("lm_dispatch_retry_max", 5) or 0)))
        escalated = False

        def record_local_wait(current):
            """Keep queued edits, keep retry accounting exact, freeze only on budget exhaustion."""
            nonlocal escalated
            rec = current.get(issue_id)
            if rec is None:
                return
            if not unknown_outcome and rec.get("_auto_retry_in_flight"):
                # A capacity wait — or a failure that dispatched nothing — is
                # not a real automatic retry, so release its charge.
                rec["auto_retries"] = max(0, int(rec.get("auto_retries") or 0) - 1)
            rec.pop("_auto_retry_in_flight", None)
            rec.pop("_processing_unfinished", None)
            attempts = int(rec.get("local_retry_attempts") or 0)
            if unknown_outcome and not reconcilable:
                attempts += 1
                rec["local_retry_attempts"] = attempts
            if deferred or reconcilable or not unknown_outcome or attempts <= retry_budget:
                rec.update(status="awaiting_local", reason=reason, timestamp=stamp)
            else:
                escalated = True
                rec.update(status="awaiting_human",
                           reason=f"{reason} (after {attempts} automatic retries)",
                           timestamp=stamp)
            if pending_review_fix is not None:
                rec["pending_fix"] = pending_review_fix
            return True

        try:
            saved = update_processed(record_local_wait)
            update_task_state(task_id=issue_id, action="end")
        except ProcessedStoreError as store_error:
            logger.error("%s: failed to persist local wait: %s", issue_id, store_error)
            return False, f"History persistence failed: {store_error}"
        if not saved:
            logger.warning("%s: local wait not saved because the issue record was removed", issue_id)
            return False, "Issue record removed while processing"
        if escalated:
            _notify_human_hold(repo_obj, issue, issue_id)
        logger.warning("%s: %s", issue_id, e)
        return False, str(e)
    except ProcessedStoreError as e:
        message = (f"Published {_fix_publication_outcome(publication)}; History persistence failed: {e}"
                   if publication else f"History persistence failed (external actions may have completed): {e}")
        logger.error(f"{issue_id}: {message}")
        try:
            update_task_state(task_id=issue_id, action="end")
        except Exception as cleanup_err:
            logger.error(f"Failed to clean up task state for {issue_id}: {cleanup_err}")
        return False, message
    except CloneDiskSpaceError as e:
        # The fix checkout filesystem is out of space (#1196-class). Retry
        # cannot help — another clone just fills the disk again — so surface
        # it as a distinct, retry-blocked failure with the disk reclaimed as
        # the remedy, instead of a generic clone error that invites a retry.
        message = (f"Clone blocked: fix-checkout disk full ({e}). "
                   "Reclaim space on the LM-AB /tmp filesystem (see #1196), "
                   "then Retry this issue.")
        logger.error(f"{issue_id}: {message}")
        try:
            update_task_state(task_id=issue_id, action="end")
        except Exception as cleanup_err:
            logger.error(f"Failed to clean up task state for {issue_id}: {cleanup_err}")
        try:
            error = str(e)[:500]
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            def record_clone_disk_full(current):
                """Patch current fields, not the snapshot held by the failed attempt."""
                current[issue_id] = {
                    **current.get(issue_id, {}), "status": "failed",
                    "error": error, "failure_kind": "clone_disk_full",
                    "timestamp": stamp,
                }

            update_processed(record_clone_disk_full)
        except Exception as rec_err:  # noqa: BLE001
            logger.error(f"Failed to record clone-disk-full status for {issue_id}: {rec_err}")
        return False, message
    except Exception as e:
        # Flatten embedded newlines into the single ERROR line — the self-log
        # scanner captures single ERROR-level lines verbatim with no
        # surrounding context, so logger.exception()'s normal multi-line
        # traceback (still emitted below, for a human reading the log file
        # directly) is invisible to it. GitPython's GitCommandError.__str__ in
        # particular spans multiple physical lines (cmdline + full stderr —
        # confirmed live: "Cmd('git') failed...\n  cmdline: ...\n  stderr:
        # '...'"), so a bare f"{e}" here loses exactly the git command and
        # error output a triager needs. Same gap that made #735/#753/#755
        # recur as "non-actionable, please provide more context" instead of
        # ever getting fixed. traceback's last frame pinpoints which of the
        # many git/GitHub calls inside this large function actually raised.
        _tb_frames = traceback.extract_tb(e.__traceback__)
        _origin = (f" (at {_tb_frames[-1].filename.split('/')[-1]}:"
                  f"{_tb_frames[-1].lineno} in {_tb_frames[-1].name})") if _tb_frames else ""
        _flat = str(e).replace("\r", "").replace("\n", " | ")
        logger.error(f"Error in process_single_issue for {repo_name}#{issue_num}: "
                     f"{type(e).__name__}: {_flat}{_origin}")
        logger.debug("process_single_issue full traceback:", exc_info=True)
        # End the task display even on error.
        try:
            update_task_state(task_id=issue_id, action="end")
        except Exception as cleanup_err:
            logger.error(f"Failed to clean up task state for {issue_id}: {cleanup_err}")
        if publication:
            message = f"Published {_fix_publication_outcome(publication)}; completion failed: {_flat}"
            logger.error(f"{issue_id}: {message}")
            try:
                _record_fix_publication(
                    issue_id, publication, publication_context, was_reopened, error=_flat[:500])
                # Completion can fail after this attempt was already recorded and counted.
                if not publication_counted:
                    state["daily_fixes_count"] = state.get("daily_fixes_count", 0) + 1
            except Exception as store_error:
                logger.error(f"Could not persist published outcome for {issue_id}: {store_error}")
                message += f"; History persistence failed: {store_error}"
            return False, message
        # Record the errored issue as `failed` so it stays VISIBLE in the Status table
        # (Failed) and remains retryable. An unhandled exception (e.g. an ollama 400 /
        # timeout mid-fix) otherwise never lands in the processed store, so the issue
        # silently vanishes from the UI — which is exactly what happened to #103.
        try:
            error = str(e)[:500]
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            def record_error(current):
                """Patch current fields, not the snapshot held by the failed attempt."""
                current[issue_id] = {
                    **current.get(issue_id, {}), "status": "failed",
                    "error": error, "timestamp": stamp,
                }

            update_processed(record_error)
        except Exception as rec_err:  # noqa: BLE001
            logger.error(f"Failed to record failed status for {issue_id}: {rec_err}")
        return False, str(e)
    finally:
        # Always release the claim — on success, failure, or exception — so a later
        # legitimate re-trigger (e.g. operator Reopen) isn't permanently blocked.
        _release_issue(issue_id)
        # Reconcile the dashboard counters to the processed store after every run,
        # so any terminal-status change (closed/failed/resolved) is reflected exactly
        # once regardless of which path we took.
        try:
            recompute_issue_counters()
        except Exception:  # noqa: BLE001 — counters are cosmetic, never fail the run
            pass


# Admit issue fixes before any work and retain ownership through final cleanup.
process_single_issue = fix_update_guard.track(process_single_issue)

# Public names exported by this module.
__all__ = [
    'analyze_issue',
    'identify_files_to_fix',
    'prepare_environment',
    'review_fix',
    'apply_ai_fix',
    'parse_and_apply',
    'verify_fix',
    '_qa_service_verify',
    'process_single_issue',
    'run_sandboxed_command',
    '_authenticated_remote',
    '_claim_issue',
    '_release_issue',
    'QueueLocalException',
]
