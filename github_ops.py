"""GitHub API integration: repo resolution, label/version ops, duplicate detection, and automated issue creation (extracted from main.py)."""
# Standard library plus requests for HTTP calls.
import json, os, re, requests
from datetime import datetime, timezone
# Duplicate-detection helpers live in dedup.py; re-exported here under the old names.
from dedup import _is_duplicate_match as _is_duplicate_match_impl, _jaccard as _jaccard_impl, _normalize_for_dedup as _normalize_for_dedup_impl, _token_set as _token_set_impl
from dedup import _body_signal_match, _body_containment_match

# Shared helpers from main.
from main import (
    _in_update_cooldown,
    call_llm,
    load_config,
    logger,
    resolve_self_diagnosis_repo,
    update_processed,
)


def clean_repo_name(name):
    """Converts a full GitHub URL or a 'user/repo' string into 'user/repo' format."""
    # Strip the scheme, the github.com host, a .git suffix and trailing slashes.
    name = name.strip()
    if name.startswith("http"):
        name = name.replace("https://", "").replace("http://", "")
        name = name.replace("github.com/", "")
        if name.endswith(".git"):
            name = name[:-4]
        name = name.rstrip("/")
    return name


def get_monitored_repos(config):
    """Extracts and normalizes a list of monitored repositories from config,
    always including the self-diagnosis repository if it can be resolved.
    """
    # Read the configured repos (a list or a string), splitting on commas and "\n".
    raw_repos = config.get("monitored_repos", [])
    monitored_repos = []
    if isinstance(raw_repos, list):
        for r in raw_repos:
            for split_r in r.replace("\\n", ",").split(","):
                cleaned = clean_repo_name(split_r)
                if cleaned: monitored_repos.append(cleaned)
    elif isinstance(raw_repos, str):
        for split_r in raw_repos.replace("\\n", ",").split(","):
            cleaned = clean_repo_name(split_r)
            if cleaned: monitored_repos.append(cleaned)

    # Always include the self-diagnosis repo.
    sd_repo = resolve_self_diagnosis_repo(config)
    if sd_repo:
        monitored_repos.append(sd_repo)

    # De-duplicate.
    return list(set(monitored_repos))


def repo_in_fix_scope(config, repo_name):
    """The configured 'owner/repo' spelling of repo_name if it is a monitored or
    trusted repo, else None. A chat-proposed fix clones the repo, runs its tests
    and pushes with AB's token, so the repo must be one AB already manages, never
    whatever name the model (or text injected into its context) supplies.
    GitHub names are case-insensitive, so the match is too.

    When the same repo is configured in two spellings, the trusted spelling
    wins, then the self-diagnosis one: fix_engine decides trust with an exact
    ``repo_name in config["trusted_repos"]`` / ``== self-diagnosis repo`` check,
    so returning the monitored spelling would silently demote a trusted repo
    to the PR path."""
    # Normalise a URL or padded name, then look it up among the managed repos.
    wanted = clean_repo_name(str(repo_name or "")).lower()
    if not wanted:
        return None
    trusted = [clean_repo_name(str(r)) for r in (config.get("trusted_repos") or []) if r]
    sd_repo = resolve_self_diagnosis_repo(config)
    for name in trusted + ([sd_repo] if sd_repo else []) + sorted(get_monitored_repos(config)):
        if name and name.lower() == wanted:
            return name
    return None


def resolve_module_repo(module, monitored_repos, config):
    """Maps a Hub log module name to the GitHub repo its issues should be filed in.

    Routing precedence (first match wins):
      1. Explicit 'module_repo_map' config key: {module_name: "owner/repo"}.
         Case-insensitive module lookup; lets the user override auto-matching
         for aliases or modules with no name-matching repo (e.g. "hub" -> "owner/lm").
      2. Auto-match: a monitored repo whose basename (the segment after the final
         '/') equals the module name, case-insensitive. e.g. module "pxmx" ->
         "lbockenstedt/pxmx".
      3. None if nothing matches — the caller should skip filing (NOT dump into
         the self-diagnosis repo, which is the behaviour the user explicitly
         wants to avoid).

    The returned repo is always a member of monitored_repos (auto-match) or a
    user-declared repo (explicit map); it is never invented.
    """
    # No module name: no repo.
    if not module:
        return None
    mod_key = str(module).strip().lower()
    if not mod_key:
        return None

    # 1. Explicit user-provided mapping.
    module_map = config.get("module_repo_map") or {}
    if isinstance(module_map, dict):
        for k, v in module_map.items():
            if str(k).strip().lower() == mod_key and v and str(v).strip():
                resolved = clean_repo_name(str(v).strip())
                if resolved:
                    return resolved

    # 2. Auto-match against monitored repo basenames.
    for repo_name in monitored_repos:
        basename = str(repo_name).strip().split('/')[-1].lower()
        if basename == mod_key:
            return repo_name

    return None


def parse_module_repo_map(value):
    """Normalises a module_repo_map setting into {module: "owner/repo"}.

    Accepts a dict, a JSON object string, or a newline/comma-separated list of
    'module=owner/repo' pairs, so the Settings form can send any of these shapes.
    Values are cleaned via clean_repo_name; entries with empty module or repo are
    dropped. Module keys are stored as-is (case-insensitive lookup happens in
    resolve_module_repo), so callers see the original casing.
    """
    # Pick the input's key/value pairs based on its type.
    result = {}
    if value is None:
        return result
    if isinstance(value, dict):
        pairs = value.items()
    elif isinstance(value, str):
        s = value.strip()
        if not s:
            return result
        # Try JSON object first; fall back to line/separated 'module=repo' pairs.
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                pairs = obj.items()
            else:
                return result
        except Exception:
            pairs = []
            for part in s.replace(",", "\n").split("\n"):
                part = part.strip()
                if not part or "=" not in part:
                    continue
                mod, _, repo = part.partition("=")
                pairs.append((mod.strip(), repo.strip()))
    else:
        return result

    # Keep only entries with both a module and a repo.
    for mod, repo in pairs:
        mod_s = str(mod).strip()
        repo_s = clean_repo_name(str(repo).strip()) if repo else ""
        if mod_s and repo_s:
            result[mod_s] = repo_s
    return result


def discover_labels(gh_current, monitored_repos):
    """Fetches all unique labels from all monitored repositories, including built-in defaults."""
    # Start with built-in labels, then add every label found in each repo.
    all_labels = {"automated-fix", "bug", "Bug", "critical", "high-priority"}
    for repo_name in monitored_repos:
        try:
            repo = gh_current.get_repo(repo_name)
            labels = repo.get_labels()
            for label in labels:
                all_labels.add(label.name)
        except Exception as e:
            logger.error(f"Error discovering labels for {repo_name}: {e}")
    return sorted(list(all_labels))


# Colours used when creating labels that do not exist yet.
_LABEL_COLORS = {
    "automated-fix": "0e8a16",  # green
    "Bug": "b60205",            # red (classic GitHub bug color)
    "bug": "b60205",
    "log-detected": "fbca04",   # yellow
    "review-followup": "fbca04",  # yellow — non-blocking corner case filed from a review
    "critical": "b60205",
    "high-priority": "d93f0b",
    "enhancement": "a2eeef",           # GitHub's own default enhancement blue
    "ab-needs-human": "5319e7",  # purple — feature_drive boundary flag
    "ab-needs-info": "c5def5",   # light blue — feature_drive clarify request
    "ab-feature-drive": "0e8a16",  # green — marks an auto-built feature PR
}


def _ensure_label(gh_repo, name):
    """Create a label on the repo if it doesn't already exist.

    GitHub issue creation raises if a label name is absent, so this is called
    before create_issue for every label we intend to apply. No-op if it exists.
    """
    # Label exists already: done.
    try:
        gh_repo.get_label(name)
        return True
    except Exception:
        # 404 / UnknownObjectException -> create it.
        try:
            color = _LABEL_COLORS.get(name, "ededed")
            gh_repo.create_label(name=name, color=color)
            logger.info(f"Created missing label '{name}' on {gh_repo.full_name}")
            return True
        except Exception as e:
            logger.warning(f"Could not create label '{name}' on {gh_repo.full_name} ({type(e).__name__})")
            return False


def bump_repo_version(repo_path):
    """DISABLED — automatic VERSION bumping has been retired.

    The fleet no longer advances the ``VERSION`` file on every AI fix. Update
    detection is now driven by the git commit HASH (the hub/spoke update pipeline
    compares boot-time HEAD vs on-disk HEAD; a string VERSION compare could never
    distinguish ahead-of-remote from up-to-date). ``VERSION`` is a static
    hand-managed production milestone (``1.00``); an AI fix must not silently
    push it to ``1.02``, ``1.04``, … which is what this function used to do
    (``MAJOR.MINOR`` → ``minor + 2`` on every approved direct-push fix).

    Kept as a no-op returning ``None`` so callers (fix_engine) still treat it as
    "no version change" (``version_bumped`` stays False, the commit message gets
    no ``(Version Bump to …)`` suffix, and the file is left untouched). Restore
    the previous increment logic here if hand-managed versioning is ever
    reinstated."""
    return None


def trigger_infrastructure_update():
    """Ask the configured infrastructure update API to sync; return a short status string."""
    # Skip when the URL is missing or still the placeholder.
    url = os.getenv("UPDATE_API_URL")
    if not url or "your-netbox" in url: return "URL not configured"
    # POST to the API and report the result.
    try:
        resp = requests.post(url, json={}, timeout=10)
        return "SUCCESS: Sync Triggered" if resp.status_code == 200 else f"FAILED: {resp.status_code}"
    except Exception as e: return f"ERROR: {str(e)}"


def _normalize_for_dedup(text):
    """Aggressively normalize text for duplicate comparison.

    Thin wrapper around the strengthened implementation in ``dedup.py`` (which
    additionally strips the automated-issue boilerplate wrapper and applies
    module aliases such as ``opns`` -> ``opnsense``). Kept here as a shim so
    existing call sites that import it from main continue to work.
    """
    return _normalize_for_dedup_impl(text)


def _token_set(text):
    """Return the token set for text (wrapper around dedup._token_set)."""
    # Delegate to dedup.py.
    return _token_set_impl(text)


def _jaccard(a, b):
    """Return the Jaccard similarity of two token sets (wrapper around dedup._jaccard)."""
    # Delegate to dedup.py.
    return _jaccard_impl(a, b)


def _is_duplicate_match(new_title, new_body, ex_title, ex_body):
    """Returns True if a new error matches an existing issue, using normalized +
    fuzzy comparison so LLM rephrasing, timestamp drift, boilerplate wrapper,
    and module-name variants (opns/opnsense) don't defeat dedup."""
    # Delegate to dedup.py.
    return _is_duplicate_match_impl(new_title, new_body, ex_title, ex_body)


# How long a closed issue can still be matched as a recurrence.
DEDUP_CLOSED_WINDOW_DAYS = 60


# Minimum title similarity when matching an issue in a different repo.
GLOBAL_FALLBACK_JACCARD = 0.8


def _llm_confirms_same_issue(new_title, new_body, ex_title, ex_body, ex_number=None):
    """Ask the LLM whether a new error report describes the SAME underlying
    problem as an existing issue, as a fallback when dedup.py's fast text-
    overlap heuristics (_body_signal_match / _body_containment_match) are too
    strict to catch a same-bug-different-wording recurrence — a differing IP/
    PID/line-number/timestamp, or an LLM-rephrased title, can defeat those
    even though a human would obviously call it the same bug. Shared by both
    call sites that currently gate on those heuristics: reopening a recurring
    CLOSED issue, and suppressing a re-filing against a ab-dismissed one.

    Returns (bool same_issue, str reason). FAILS CLOSED on any error (no
    provider available, malformed response, timeout) — returns (False, ...)
    — so an LLM outage can only ever make the system file MORE issues or
    reopen/suppress FEWER, never the reverse. Silently treating a genuinely
    NEW bug as a known recurrence is the one mistake this must never make;
    one extra duplicate issue is a minor annoyance by comparison.

    Routed via requirements=LlmRequirements(complexity="trivial",
    needs_structured_output=True) (LLM Selection Redesign Phase 5, site #16)
    rather than the old task_kind="log_review" pool pin — the capability/cost
    picker now chooses the model itself; "trivial" keeps this from competing
    for the same tier fix generation needs."""
    try:
        # Prompt: both reports, plus guidance that differing values do not make different bugs.
        prompt = (
            "Two error reports from an automated monitoring system. Decide "
            "whether the SECOND (new) report describes the SAME underlying "
            "problem as the FIRST (existing), or a DIFFERENT problem that "
            "merely looks similar.\n\n"
            f"EXISTING issue{f' #{ex_number}' if ex_number else ''}:\n"
            f"Title: {ex_title or '(none)'}\n"
            f"Body:\n{(ex_body or '')[:2000]}\n\n"
            f"NEW error:\n"
            f"Title: {new_title or '(none)'}\n"
            f"Body:\n{(new_body or '')[:2000]}\n\n"
            "Differences in specific VALUES (IP addresses, PIDs, line numbers, "
            "timestamps, hostnames, variable names) do NOT make them different "
            "problems if the underlying cause is the same. A genuinely "
            "different root cause is a different problem even if the wording "
            "looks superficially similar.\n\n"
            'Return ONLY a JSON object: {"same_issue": true or false, "reason": "one short sentence"}'
        )
        # Ask a trivial-tier structured-output model.
        from model_selection import LlmRequirements
        reqs = LlmRequirements(complexity="trivial", needs_structured_output=True,
                               min_context_tokens=len(prompt) // 4)
        res = call_llm(
            prompt,
            system_prompt="You are a precise bug-triage assistant. Only return a JSON object.",
            requirements=reqs, lm_task="classify",
        )
        # Pull out the JSON verdict; anything malformed counts as "different".
        match = re.search(r'\{.*\}', res or "", re.DOTALL)
        if not match:
            return False, "LLM returned no parseable verdict"
        parsed = json.loads(match.group())
        if not isinstance(parsed, dict):
            return False, "LLM verdict was not a JSON object"
        same = bool(parsed.get("same_issue"))
        reason = str(parsed.get("reason") or "")[:300]
        return same, reason
    except Exception as e:  # noqa: BLE001 — fail CLOSED (treat as a different issue)
        return False, f"LLM adjudication failed: {e}"


def find_global_duplicate_issue(gh_current, monitored_repos, error_data):
    """Searches across monitored repositories for an existing issue matching the error.

    Searches OPEN issues AND recently-CLOSED issues (within
    DEDUP_CLOSED_WINDOW_DAYS), because a recurring error whose prior issue was
    closed (the bot merged a "fix") must still be recognised so it can be
    REOPENED rather than re-filed — this is what previously caused the
    opnsense 'time' import storm (#25 -> #55 -> #78 -> #90).

    The target repository (error_data['repo']) is searched first; other
    monitored repos are searched as a fallback with a stricter title-level
    threshold (GLOBAL_FALLBACK_JACCARD) to avoid cross-module false positives.

    Returns a tuple (issue, repo_name, was_closed). ``was_closed`` is True when
    the matched issue is currently closed, signalling the caller to reopen it
    rather than treat it as an open duplicate. Returns (None, None, False) when
    no duplicate is found.

    Safely handles error_data payloads that may be missing the 'title' or 'body'
    keys (the LLM may omit them). Missing fields are treated as empty strings so
    that the deduplication search degrades gracefully instead of raising a
    KeyError.
    """
    # Defensive: ensure error_data is a dict before calling .get()
    if not isinstance(error_data, dict):
        logger.warning(f"find_global_duplicate_issue received non-dict error_data: {type(error_data)}")
        return None, None, False

    # Title and body of the new error; with neither, there is nothing to match.
    new_title = error_data.get('title') or ''
    new_body = error_data.get('body') or ''

    if not str(new_title).strip() and not str(new_body).strip():
        return None, None, False

    # Repo the error is meant for.
    target_repo = error_data.get('repo')

    def _search_repo(repo_name, require_strict_global=False, is_self_diag=False):
        """Search one repo's open and recent closed issues for a match; return (issue, repo, closed)
        or None.
        """
        try:
            repo = gh_current.get_repo(repo_name)
            # state='all' so we see recently-closed recurrences too; newest-first
            # so the most relevant (recently updated) issues are scanned first.
            issues = repo.get_issues(state='all', sort='updated', direction='desc')
            # tz-aware: PyGithub returns tz-aware closed_at/updated_at. A naive
            # utcnow() here raises "can't subtract offset-naive and offset-aware
            # datetimes", which the outer except swallows → the whole dedup search
            # returns None → a CLOSED recurrence (e.g. a resolved bug reopening)
            # is never matched and a duplicate issue is filed instead.
            now = datetime.now(timezone.utc)
            for issue in issues:
                # Skip closed issues older than the recurrence window — they are
                # unlikely to be the same recurrence and would risk stale matches.
                #
                # DISMISSED issues (ab-dismissed) are the one exception: the
                # label's own text promises "will not be reopened", an unconditional
                # claim, so a fixed window anchored to the ORIGINAL close date would
                # quietly break that promise for anything dismissed >60 days ago no
                # matter how often it keeps recurring. Anchor those to updated_at
                # instead — a ROLLING window that RENEWS each time a suppressed match
                # posts its "still recurring" comment (see create_automated_issue), so
                # an issue seen weekly for a year stays suppressed indefinitely, while
                # one dismissed once and silent for the full window ages out and its
                # next occurrence surfaces normally, same as before this change.
                if issue.state == 'closed':
                    is_dismissed = any(
                        getattr(lbl, 'name', None) == 'ab-dismissed'
                        for lbl in (issue.labels or []))
                    if is_dismissed:
                        anchor = getattr(issue, 'updated_at', None) or getattr(issue, 'closed_at', None)
                    else:
                        anchor = getattr(issue, 'closed_at', None) or issue.updated_at
                    if anchor is not None and anchor.tzinfo is None:
                        # Older PyGithub versions returned naive UTC — coerce so the
                        # subtraction below never raises.
                        anchor = anchor.replace(tzinfo=timezone.utc)
                    if anchor and (now - anchor).days > DEDUP_CLOSED_WINDOW_DAYS:
                        continue
                # Body of the existing issue.
                issue_body = issue.body or ""

                # Special case: Self-Diagnosis. Relax the match to rely primarily on title
                # since JSON error messages often vary by exactly one character (line number).
                if is_self_diag:
                    nt = _normalize_for_dedup(new_title)
                    et = _normalize_for_dedup(issue.title or "")
                    if nt and et and _jaccard(set(nt.split()), set(et.split())) >= 0.7:
                        return issue, repo_name, (issue.state == 'closed')

                if _is_duplicate_match(new_title, new_body, issue.title or "", issue_body):
                    is_closed = (issue.state == 'closed')
                    # Reopening a CLOSED issue is expensive (re-triggers an
                    # ai-fix branch) and destructive if wrong, so it demands a
                    # BODY-level signal — a title-only match (e.g. a generic
                    # "NameError in X" title) is not enough to resurrect a closed
                    # issue. An OPEN duplicate can still match on title alone.
                    # The fast heuristic is strict on purpose (containment / high
                    # Jaccard) and misses a same-bug recurrence that merely varies
                    # by IP/PID/line-number/wording — ask the LLM as a second
                    # opinion before giving up on an otherwise-plausible candidate.
                    if is_closed and not _body_signal_match(new_body, issue_body):
                        same, reason = _llm_confirms_same_issue(
                            new_title, new_body, issue.title or "", issue_body, issue.number)
                        if not same:
                            logger.debug(
                                f"LLM declined to confirm recurrence for closed "
                                f"#{issue.number}: {reason}")
                            continue
                        logger.info(
                            f"LLM confirmed recurrence for closed #{issue.number}: {reason}")
                    # Global fallback (non-target repo): require a strong
                    # title-level signal so we don't cross-match unrelated
                    # modules on incidental body-wording overlap.
                    if require_strict_global:
                        nt = _normalize_for_dedup(new_title)
                        et = _normalize_for_dedup(issue.title or "")
                        if not (nt and et and
                                _jaccard(set(nt.split()), set(et.split())) >= GLOBAL_FALLBACK_JACCARD):
                            continue
                    return issue, repo_name, is_closed
        except Exception as e:
            # WARNING (not debug): a swallowed failure here silently defeats
            # dedup — the caller files a duplicate / re-files a dismissed error.
            logger.warning(f"Duplicate search failed for {repo_name}; may file a duplicate: {e}")
        return None

    # 1. Target repo first — the recurrence almost always lands in the same repo.
    if target_repo:
        # Is the target the self-diagnosis repo?
        config = load_config()
        self_diag_repo = config.get("self_diagnosis_repo")
        is_self_diag = (target_repo == self_diag_repo)

        if target_repo in monitored_repos:
            hit = _search_repo(target_repo, is_self_diag=is_self_diag)
            if hit:
                return hit
        elif is_self_diag:
            # If it's the self-diagnosis repo, search it even if it's not explicitly
            # in the monitored_repos list (though it usually is).
            hit = _search_repo(target_repo, is_self_diag=True)
            if hit:
                return hit


    # 2. Global fallback across the other monitored repos, stricter threshold.
    for repo_name in monitored_repos:
        if repo_name == target_repo:
            continue
        hit = _search_repo(repo_name, require_strict_global=True)
        if hit:
            return hit

    return None, None, False


# Text that marks hub security-monitor output: the Security / ThreatMonitor
# loggers and their event wording.
_SECURITY_MONITOR_MARKERS = (" - security - ", " - threatmonitor - ", "security anomaly",
                             "threat block", "honeypot")


# Identity data that must not reach a public issue (fleet rule): UUIDs, IPv4
# addresses, and the short spoke-id fragment the hub appends to spoke names,
# e.g. "lm-agent-netbox (0c647084)".
_UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_SPOKE_ID_RE = re.compile(r" ?\([0-9a-f]{8}\)", re.I)
_IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)")  # not inside an SNMP OID


def redact_identity(text):
    """Text with UUIDs and IPv4 addresses replaced by <id>/<ip> and spoke-id
    fragments like " (0c647084)" removed, so it can go in a public issue."""
    text = _UUID_RE.sub("<id>", str(text or ""))
    text = _SPOKE_ID_RE.sub("", text)
    return _IPV4_RE.sub("<ip>", text)


# Marks AppBuilder's one recurrence comment per issue; JSON counters follow it.
_RECURRENCE_MARKER = "<!-- ab-recurrence "
_LEGACY_RECURRENCE = "Additional instance of this error detected"


def upsert_recurrence_comment(issue, repo_name, body_text, now=None):
    """Record one more occurrence of an issue's error in a single AppBuilder
    comment that is edited in place (count, first/last seen, latest excerpt).
    A new comment per repeat buried issues (nw#211 reached 100 comments).
    Older per-repeat comments are counted (and stripped of identity data)
    once, when the comment is created."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    # Only comments from authors with write access are AppBuilder's: anyone can
    # comment on a public repo's issue, and a copied marker would otherwise
    # steer the counts or make AB edit a stranger's comment.
    from pr_review_score import is_trusted_comment
    comments = [c for c in issue.get_comments() if is_trusted_comment(c)]
    mine = next((c for c in comments if (c.body or "").startswith(_RECURRENCE_MARKER)), None)
    legacy = [c for c in comments if _LEGACY_RECURRENCE in (c.body or "")]
    if mine is None:
        for comment in legacy:
            if redact_identity(comment.body) != comment.body:
                try:
                    comment.edit(redact_identity(comment.body))
                except Exception as e:  # noqa: BLE001 - best effort
                    logger.warning(f"Could not redact an old comment on #{issue.number}: {e}")
    legacy = len(legacy)
    data = {"count": legacy, "first_seen": stamp}
    if mine is not None:
        try:
            data = json.loads(mine.body[len(_RECURRENCE_MARKER):].split(" -->", 1)[0])
        except ValueError:
            pass
    data["count"] = int(data.get("count") or 0) + 1
    data.setdefault("first_seen", stamp)
    data["last_seen"] = stamp
    text = (f"{_RECURRENCE_MARKER}{json.dumps(data)} -->\n"
            f"🔁 **AppBuilder — recurrences** (this comment is updated in place)\n\n"
            f"Seen again **{data['count']}** time(s) since this issue was filed. "
            f"First repeat: {data['first_seen']}. Last: {data['last_seen']}.\n\n"
            f"Latest instance, from **{repo_name}**:\n\n````\n{body_text[:6000]}\n````")
    if mine is not None:
        mine.edit(text)
    else:
        issue.create_comment(text)
    return data["count"]


def note_recurrence(issue_id, now=None):
    """Stamp last_recurrence_at on an issue's AB record (if it has one), so
    RepoScan can retry a failed issue whose error keeps coming back."""
    stamp = (now or datetime.now()).isoformat()

    def stamp_record(processed):
        """Only stamp a record that still exists at commit time."""
        rec = processed.get(issue_id)
        if not isinstance(rec, dict):
            return False
        rec["last_recurrence_at"] = stamp
        return True

    return update_processed(stamp_record)


def _redact_existing_issue(issue):
    """Strip identity data from an older issue's title and body. Best effort."""
    title, body = issue.title or "", issue.body or ""
    if redact_identity(title) != title or redact_identity(body) != body:
        try:
            issue.edit(title=redact_identity(title), body=redact_identity(body))
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Could not redact issue #{issue.number}: {e}")


def _mentions_security_monitor(text):
    """True if ``text`` quotes hub security-monitor output (never filed publicly)."""
    low = str(text or "").lower()
    return any(m in low for m in _SECURITY_MONITOR_MARKERS)


class IssueReopenError(RuntimeError):
    """Raised when a closed duplicate issue cannot be reopened."""


def create_automated_issue(gh_current, monitored_repos, gh_repo, error_data, labels=None, raw=False):
    """Creates a GitHub issue for a log-detected error, deduplicating globally across monitored repos.

    The 'body' field is required to create a meaningful issue. If it is missing or
    empty, the function logs a warning and returns None instead of raising a
    KeyError, which previously crashed automated issue creation with: 'body'.

    Additionally validates that error_data is a dict and that both 'title' and
    'body' are present and non-empty strings before any GitHub API call is made.
    A failed reopen raises IssueReopenError, distinct from a deliberate None/no-op.
    """
    try:
        # Shortly after an update, suppress new issues (restart noise).
        in_cooldown, remaining = _in_update_cooldown()
        if in_cooldown:
            logger.info(
                f"Post-update cooldown active ({remaining / 60:.1f} min remaining) — "
                f"suppressing issue: {error_data.get('title', 'unknown') if isinstance(error_data, dict) else repr(error_data)}"
            )
            return None

        # Defensive: ensure error_data is a dict; if the LLM returned a malformed
        # payload (e.g., a string or None), .get() would itself raise AttributeError.
        if not isinstance(error_data, dict):
            logger.warning(
                f"Skipping automated issue creation: error_data is not a dict "
                f"(type={type(error_data).__name__}). Value: {error_data!r}"
            )
            return None

        # Read the title and body.
        title_text = error_data.get('title')
        body_text = error_data.get('body')

        # Validate body FIRST — this is the field that was causing the KeyError crash.
        # We explicitly check for None, empty string, or whitespace-only strings.
        if body_text is None or not str(body_text).strip():
            logger.warning(
                f"Skipping automated issue creation: 'body' field is missing or empty. "
                f"Title was: {title_text!r}. Full error_data: {error_data}"
            )
            return None

        # Validate title as well — a GitHub issue cannot be created without a title.
        if title_text is None or not str(title_text).strip():
            logger.warning(
                f"Skipping automated issue creation: 'title' field is missing or empty. "
                f"Body was: {str(body_text)[:120]!r}"
            )
            return None

        # Never file security-monitor output: these repos are public, and an issue
        # that quotes a decoy hit or tripwire tells attackers they exist. The hub
        # already withholds these lines from AB; this is the backstop.
        if _mentions_security_monitor(f"{title_text}\n{body_text}"):
            logger.warning(f"Not filing a GitHub issue that quotes security-monitor "
                           f"output (public repo): {str(title_text)[:80]!r}")
            return None

        # Normalise to strings (the LLM might return non-string types) and
        # keep identity data out of the public issue.
        title_text = redact_identity(title_text)
        body_text = redact_identity(body_text)
        error_data = {**error_data, "title": title_text, "body": body_text}

        # Repo the error is for (defaults to the target repo).
        current_repo_name = error_data.get('repo') or gh_repo.full_name

        # Look for an existing open or recent closed issue that matches.
        logger.info(f"[dedup] Checking for an existing issue matching {title_text[:80]!r} "
                    f"(target {current_repo_name}, +{len(monitored_repos)} monitored repos)…")
        existing_issue, duplicate_repo_name, was_closed = find_global_duplicate_issue(
            gh_current, monitored_repos, error_data
        )
        if existing_issue:
            logger.info(f"[dedup] MATCH → #{existing_issue.number} in "
                        f"{duplicate_repo_name or current_repo_name} "
                        f"(state={existing_issue.state}, was_closed={was_closed}) — will "
                        f"{'reopen' if was_closed else 'add evidence to'} it, not file a duplicate.")
            # Signal to callers (scan_bugs) that this issue is a dedup of an existing
            # one, so a File-a-Bug report can be marked "duplicate" (→ same issue),
            # not "filed". Best-effort attribute stamp; harmless if it can't be set.
            try:
                existing_issue._bf_was_duplicate = True
            except Exception:
                pass
        else:
            logger.info(f"[dedup] NO MATCH for {title_text[:80]!r} — filing a NEW issue.")

        # A match was found.
        if existing_issue:
            duplicate_repo_display = duplicate_repo_name or current_repo_name

            # Dismissed issue: suppress only if this is a real recurrence (body match or LLM check).
            # If the matching issue still carries the 'ab-dismissed' label,
            # it was intentionally marked as not a real issue. Only suppress when
            # the NEW error is a genuine recurrence of the dismissed one — first
            # via the fast heuristic (normalized body containment), and if that's
            # too strict (differs by an IP/PID/line-number/wording but is really
            # the same bug), the LLM gets a second opinion. A mere title/0.7-
            # Jaccard match alone is too weak to silence a genuinely-DIFFERENT bug
            # that happens to share a title or some body wording with a dismissed
            # one — that's why this is gated on the LLM call, not the looser match
            # that merely found the candidate. When neither confirms, the dismissed
            # issue is NOT treated as a match and a fresh issue is filed (never
            # reopening the dismissed one). A human removing the label resumes
            # normal handling.
            existing_labels = [lbl.name for lbl in (existing_issue.labels or [])]
            if "ab-dismissed" in existing_labels:
                _same = _body_containment_match(body_text, existing_issue.body or "")
                _llm_reason = ""
                if not _same:
                    _same, _llm_reason = _llm_confirms_same_issue(
                        title_text, body_text, existing_issue.title or "",
                        existing_issue.body or "", existing_issue.number)
                if _same:
                    # Post a small comment so the issue's updated_at advances — this
                    # IS the renewal for the rolling dedup window above: a dismissed
                    # issue matched again today stays inside the window for another
                    # DEDUP_CLOSED_WINDOW_DAYS regardless of how long ago it was
                    # originally closed. Best-effort; the suppression itself must
                    # not depend on the comment succeeding (a transient GitHub
                    # write failure here shouldn't cause a duplicate to be filed).
                    try:
                        existing_issue.create_comment(
                            "🤖 **AppBuilder**: Still recurring — matched again just now. "
                            "Remains dismissed (no new issue filed)."
                        )
                    except Exception as ce:  # noqa: BLE001
                        logger.warning(
                            f"Could not post recurrence comment on dismissed "
                            f"#{existing_issue.number}: {ce}"
                        )
                    logger.info(
                        f"Suppressing new issue for #{existing_issue.number} in "
                        f"{duplicate_repo_display} — 'ab-dismissed' label is "
                        f"still present and "
                        + (f"the LLM confirmed the same issue ({_llm_reason})."
                           if _llm_reason else "the body is near-identical.")
                        + f" Posted a recurrence comment to renew the "
                        f"{DEDUP_CLOSED_WINDOW_DAYS}-day dedup window."
                    )
                    return existing_issue
                logger.info(
                    f"Dismissed issue #{existing_issue.number} in {duplicate_repo_display} "
                    f"matched only weakly and the LLM declined to confirm it as the same "
                    f"issue ({_llm_reason or 'no reason given'}) — treating as a new error "
                    f"and filing a fresh issue instead of suppressing."
                )
                existing_issue = None

            if existing_issue and was_closed:
                # The matching issue was closed (typically the bot merged a "fix"
                # for it). Reopen it and record the recurrence instead of filing a
                # brand-new issue + spawning another bug/* branch. This
                # is the core fix for the recurring-error storm.
                logger.info(
                    f"Recurring CLOSED issue #{existing_issue.number} in "
                    f"{duplicate_repo_display} matched; reopening instead of filing a duplicate."
                )
                try:
                    existing_issue.edit(state='open')
                except Exception as reopen_err:
                    logger.warning(f"Could not reopen issue #{existing_issue.number}: {reopen_err}")
                    raise IssueReopenError(f"Could not reopen issue #{getattr(existing_issue, 'number', '?')}") from reopen_err
                logger.info(f"Reopened issue #{existing_issue.number} for {current_repo_name}")
                try:
                    existing_issue.create_comment(
                        f"🔁 **Recurrence detected — reopening instead of filing a duplicate**\n\n"
                        f"AppBuilder re-detected this error in **{current_repo_name}** after the "
                        f"issue was closed.\n\n"
                        f"```\n{body_text}\n```"
                    )
                except Exception as comment_err:
                    logger.warning(f"Could not add recurrence comment to #{existing_issue.number}: {comment_err}")
                return existing_issue

            # OPEN duplicate — keep the existing evidence-comment behavior.
            # Guarded by existing_issue because the dismissed-label branch above
            # may have cleared it (weak match) to fall through to a fresh issue.
            if existing_issue:
                logger.info(f"Global duplicate issue detected: #{existing_issue.number} in {duplicate_repo_display}. Adding info.")
                _redact_existing_issue(existing_issue)
                count = upsert_recurrence_comment(existing_issue, current_repo_name, body_text)
                logger.info(f"Recorded recurrence #{count} from {current_repo_name} on issue #{existing_issue.number}")
                try:
                    note_recurrence(f"{duplicate_repo_display}:{existing_issue.number}")
                except Exception as e:  # noqa: BLE001 - the retry stamp is best effort
                    logger.warning(f"Could not stamp recurrence on #{existing_issue.number}: {e}")
                return existing_issue

        # No match: build the new issue's title and body.
        full_title = f"🤖 Log Alert: {title_text}"
        # Hidden module marker so the fix step can pull the source module's
        # related logs from the local hub_logs mirror as fix context (see
        # log_scan._module_log_fix_context). Mirrors the File-a-Bug
        # <!-- bug-report-id --> marker pattern. Only on the non-raw path —
        # raw (scan_bugs) carries its own bug-report-id marker instead. The
        # marker is appended AFTER body_text so it never participates in the
        # dedup/containment match (which compares body_text, not full_body).
        module_marker = ""
        _mod = error_data.get("module")
        if not raw and _mod and str(_mod).strip():
            module_marker = f"\n\n<!-- bf-module: {str(_mod).strip()} -->"
        full_body = (
            f"**Automated Error Detection**\n\n"
            f"The AppBuilder Hub analysis detected a potential issue in the logs:\n\n"
            f"### Log Evidence:\n```\n{body_text}\n```\n\n"
            f"This issue has been automatically created for fixing."
            f"{module_marker}"
        )
        # raw=True (used by scan_bugs for user-filed "File a Bug" reports): use
        # the caller-provided title/body verbatim — no "Log Alert" prefix and no
        # Log Evidence wrapping — so the public issue body stays clean (just the
        # user's explanation + context + a hidden bug-report-id reference).
        if raw:
            full_title = title_text
            full_body = body_text
        # Default labels for automated issues.
        applied_labels = labels if labels is not None else ["automated-fix", "log-detected"]
        # Ensure each label exists on the target repo first — create_issue
        # raises UnknownObjectException if a label is absent (e.g. the "Bug"
        # label on a freshly-monitored repo like lbockenstedt/lm).
        for lbl in applied_labels:
            _ensure_label(gh_repo, lbl)
        # Create the issue and mark it as not a duplicate.
        issue = gh_repo.create_issue(
            title=full_title,
            body=full_body,
            labels=applied_labels
        )
        logger.info(f"Created automated issue #{issue.number} for {current_repo_name}")
        try:
            issue._bf_was_duplicate = False
        except Exception:
            pass
        return issue
    # Keep a failed reopen distinct from benign suppression and legacy failures.
    except IssueReopenError:
        raise
    except Exception as e:
        logger.error(f"Failed to handle automated issue creation: {e}")
        logger.debug(f"create_automated_issue error_data was: {error_data!r}")
        return None


def find_existing_pull_request(repo_obj, target_branch, base_branch):
    """Checks whether an open pull request already exists for the given head/base pair."""
    existing_pr = None

    # GitHub's head filter needs "owner:branch".
    owner = repo_obj.owner.login
    head_param = f"{owner}:{target_branch}"

    # Ask GitHub for open PRs with this head and base.
    try:
        existing_prs = repo_obj.get_pulls(state='open', head=head_param, base=base_branch)
        for pr_item in existing_prs:
            existing_pr = pr_item
            break
    except Exception as e:
        logger.warning(f"Filtered PR check failed for {target_branch} -> {base_branch}: {e}")

    # Fallback: scan every open PR manually.
    if not existing_pr:
        try:
            all_open_prs = repo_obj.get_pulls(state='open')
            for pr_item in all_open_prs:
                if pr_item.head.ref == target_branch and pr_item.base.ref == base_branch:
                    existing_pr = pr_item
                    break
        except Exception as e:
            logger.warning(f"Manual PR scan failed for {target_branch} -> {base_branch}: {e}")

    return existing_pr


# Strict publication lookup used by feature_build before it creates or finalizes a PR.
_PUBLICATION_SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_PUBLICATION_REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class PublicationLookupError(RuntimeError):
    """Raised when a publication pull request cannot be proven to be the exact expected one.
    An unknown, malformed, missing or ambiguous result is an error, never absence or success."""


def _validate_publication_identity(head_repo, head_ref, base_repo, base_ref, commit_sha):
    """Checks the expected publication identity before any GitHub call and returns the head owner.
    Raises PublicationLookupError on any malformed argument."""
    # Repos must be 'owner/name'; refs must be non-empty git-safe strings with no padding.
    for label, value in (("head_repo", head_repo), ("base_repo", base_repo)):
        if not isinstance(value, str) or not _PUBLICATION_REPO_RE.fullmatch(value):
            raise PublicationLookupError(f"{label} must be 'owner/name'")
    for label, value in (("head_ref", head_ref), ("base_ref", base_ref)):
        if (not isinstance(value, str) or not value or value != value.strip()
                or any(c.isspace() for c in value) or ":" in value):
            raise PublicationLookupError(f"{label} must be a non-empty ref without whitespace or ':'")
    # The SHA must be the full lowercase hex commit id; it is compared exactly, never case-folded.
    if not isinstance(commit_sha, str) or not _PUBLICATION_SHA_RE.fullmatch(commit_sha):
        raise PublicationLookupError("commit_sha must be 40 or 64 lowercase hex characters")
    return head_repo.split("/", 1)[0]


def _publication_identity_mismatch(pr, head_repo, head_ref, base_repo, base_ref, commit_sha):
    """Returns the name of the first identity field of pr that differs from the expected values,
    or None when all of them match. Repo names compare case-insensitively; refs and the SHA exactly.
    The state must be exactly 'open': a closed, missing or malformed state proves nothing open."""
    # Read the identity fields; a missing head or base repo (None) has no full_name, so it is missing.
    # Any other exception from a lazy property read is sanitized and chained, never swallowed.
    try:
        observed = [
            ("head repository", pr.head.repo.full_name, head_repo, True),
            ("head ref", pr.head.ref, head_ref, False),
            ("head commit SHA", pr.head.sha, commit_sha, False),
            ("base repository", pr.base.repo.full_name, base_repo, True),
            ("base ref", pr.base.ref, base_ref, False),
            ("state", pr.state, "open", False),
        ]
    except AttributeError as e:
        raise PublicationLookupError("pull request identity is missing") from e
    except Exception as e:
        raise PublicationLookupError("pull request identity could not be read") from e
    # Compare each field; a non-string value is malformed, not a match.
    for label, got, want, is_repo in observed:
        if not isinstance(got, str):
            raise PublicationLookupError(f"pull request {label} is malformed")
        same = got.casefold() == want.casefold() if is_repo else got == want
        if not same:
            return label
    return None


def find_exact_open_pull_request(repo_obj, *, head_repo, head_ref, base_repo, base_ref, commit_sha):
    """Returns the single open PR whose head and base identity exactly match the expected values,
    or None only after a successful, complete query that found no PR at all.
    Any query failure, lazy-iteration failure, extra or mismatched candidate, or multiple
    candidates raises PublicationLookupError."""
    # Validate every argument before the first API call.
    head_owner = _validate_publication_identity(head_repo, head_ref, base_repo, base_ref, commit_sha)

    # The queried repo must be the requested base repo; an empty query against a wrong repo proves nothing.
    try:
        repo_name = repo_obj.full_name
    except AttributeError as e:
        raise PublicationLookupError("repository object has no full_name") from e
    except Exception as e:
        raise PublicationLookupError("repository full_name could not be read") from e
    if not isinstance(repo_name, str) or not _PUBLICATION_REPO_RE.fullmatch(repo_name):
        raise PublicationLookupError("repository full_name is malformed")
    if repo_name.casefold() != base_repo.casefold():
        raise PublicationLookupError("repository object is not the requested base repository")

    get_pulls = getattr(repo_obj, "get_pulls", None)
    if not callable(get_pulls):
        raise PublicationLookupError("repository object has no get_pulls")

    # Query open PRs filtered by head 'owner:ref' and base; collect candidates while iterating.
    # Any ordinary exception from the query or lazy iteration is sanitized and chained (never BaseException).
    candidates = []
    try:
        for pr in get_pulls(state="open", head=f"{head_owner}:{head_ref}", base=base_ref):
            candidates.append(pr)
            # A second candidate already makes the result ambiguous; stop reading.
            if len(candidates) > 1:
                break
    except Exception as e:
        raise PublicationLookupError("open pull request query failed") from e

    # Zero candidates after a complete query is verified absence.
    if not candidates:
        return None
    if len(candidates) > 1:
        raise PublicationLookupError("multiple open pull requests match the publication identity")

    # The one candidate must match every identity field, or the lookup is not confirmed.
    mismatch = _publication_identity_mismatch(candidates[0], head_repo, head_ref, base_repo, base_ref, commit_sha)
    if mismatch:
        raise PublicationLookupError(f"open pull request {mismatch} does not match the publication identity")
    return candidates[0]


def verify_publication_pull_request(pr, *, head_repo, head_ref, base_repo, base_ref, commit_sha):
    """Returns pr only when it is present and its head and base identity exactly match the
    expected values, as checked for a pull request returned by create_pull. Otherwise raises
    PublicationLookupError."""
    # Validate the expected values before touching any property of pr.
    _validate_publication_identity(head_repo, head_ref, base_repo, base_ref, commit_sha)
    if pr is None:
        raise PublicationLookupError("create response has no pull request")
    mismatch = _publication_identity_mismatch(pr, head_repo, head_ref, base_repo, base_ref, commit_sha)
    if mismatch:
        raise PublicationLookupError(f"created pull request {mismatch} does not match the publication identity")
    return pr


def _ensure_ab_closed_label(repo):
    """Ensure the `ab-closed` label exists in repo (create if missing). Best-effort.
    Mirrors the ab-dismissed ensure-pattern used in delete_issue."""
    # Exists already: nothing to do.
    try:
        repo.get_label("ab-closed")
    except Exception:
        try:
            repo.create_label("ab-closed", "6b7280",
                               "Issue resolved and closed by AppBuilder")
        except Exception as e:
            logger.warning(f"Could not create ab-closed label: {e}")


def _apply_closed_label(repo, issue, issue_id):
    """Best-effort add the `ab-closed` label to an issue being closed (existing
    labels are kept). Failure to label is non-fatal — the close + local transition still
    proceed."""
    # Create the label if needed, then add it.
    try:
        _ensure_ab_closed_label(repo)
        issue.add_to_labels("ab-closed")
    except Exception as e:
        logger.warning(f"Could not apply ab-closed label to {issue_id}: {e}")


# Public names exported by this module.
__all__ = [
    'clean_repo_name',
    'get_monitored_repos',
    'resolve_module_repo',
    'parse_module_repo_map',
    'discover_labels',
    '_ensure_label',
    'bump_repo_version',
    'trigger_infrastructure_update',
    'find_global_duplicate_issue',
    'create_automated_issue',
    'IssueReopenError',
    'redact_identity',
    'upsert_recurrence_comment',
    'note_recurrence',
    'find_existing_pull_request',
    '_ensure_ab_closed_label',
    '_apply_closed_label',
    '_normalize_for_dedup',
    '_token_set',
    '_jaccard',
    '_is_duplicate_match',
    '_LABEL_COLORS',
    'DEDUP_CLOSED_WINDOW_DAYS',
    'GLOBAL_FALLBACK_JACCARD',
]
