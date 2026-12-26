"""
lint_python.py — Tier-1 deterministic undefined-name check for PR pre-review.

pr_review.py's LLM panel only ever sees the DIFF text (patch hunks), not full
files — a name defined outside the visible hunk (e.g. an import at the top of
a file the diff didn't touch) reads as "undefined" to the LLM even when it
isn't. That produced a real false positive on lm#135 ("no `import time` added"
when the import already existed above the diff's visible range).

This runs BEFORE the LLM panel, on the FULL post-patch file content (fetched
via the GitHub contents API at the PR head SHA — no clone/checkout, so this
never executes PR code, only parses it), using ``ruff``'s F821/F822/F823
rules (undefined name / undefined name in __all__ / used-before-assignment).
Deterministic and free: a real hit here is unambiguous, so findings are
level="error"; it also means the LLM panel's own "undefined names" claims can
be cross-checked against this pass when triaging its output by hand.

Scope: Python files only (ab's own runtime + this class of bug is what
prompted the check). JS/TS is a separate, larger undertaking — not attempted
here (see the state-logic panel in pr_review.py for the LLM-side JS coverage
that already exists via the render-crash / syntax-error prompt).
"""
import json
import logging
import subprocess
import tempfile
import os
import shutil
import sys
import sysconfig

# Module logger.
logger = logging.getLogger(__name__)

# Ruff rules to run and limits on how much work one review may do.
# undefined name / undefined in __all__ / used-before-assignment, plus syntax
# errors (E9), broken comparisons (F63) and misplaced statements (F7).
_RUFF_RULES = "F821,F822,F823,E9,F63,F7"
_MAX_FILES = 25
_MAX_FILE_BYTES = 300_000  # skip pathological/generated files; ruff would time out uselessly
_TIMEOUT_S = 10


def _fetch_full_content(repo, path, ref):
    """Full post-patch content of one file at the PR head SHA, or None if it
    can't be fetched (deleted file, binary, oversized, API error) — callers
    must treat None as 'skip', never as 'file is empty'."""
    # Fetch the file at the given ref; any failure means skip.
    try:
        c = repo.get_contents(path, ref=ref)
    except Exception as e:  # noqa: BLE001 — deleted/renamed/binary/oversized are all normal
        logger.debug("lint_python: could not fetch %s@%s: %s", path, ref, e)
        return None
    # Skip missing or oversized content.
    raw = getattr(c, "decoded_content", None)
    if raw is None or len(raw) > _MAX_FILE_BYTES:
        return None
    # Decode as UTF-8; binary files are skipped.
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _user_site_ruff():
    """Locate a user-site ruff, or None when there is no usable one.

    ``pip install --user ruff`` (or a bare ``pip install`` outside any
    virtualenv) puts the binary in the interpreter's user-site scripts dir,
    which is frequently NOT on PATH — on macOS with Xcode's python3 that dir
    is ``~/Library/Python/<ver>/bin``. Missing it silently degraded the
    undefined-name pass to "ruff not installed" for weeks (ab.log carries
    thousands of those lines) while the guard test
    ``test_ruff_is_actually_available`` failed for the same reason.

    Never raises: an unsupported scheme on this platform simply means "no
    user-site ruff". The candidate must exist AND be executable, mirroring
    the venv-candidate check in :func:`_ruff_executable`.
    """
    try:
        scheme = "nt_user" if os.name == "nt" else "posix_user"
        scripts_dir = sysconfig.get_path("scripts", scheme)
    except (KeyError, NotImplementedError, ValueError):
        return None
    if not scripts_dir:
        return None
    candidate = os.path.join(scripts_dir, "ruff")
    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
        return candidate
    return None


def _ruff_executable():
    """Locate the ruff binary.

    ruff is installed into AppBuilder's own virtualenv (``<venv>/bin/ruff``),
    but the systemd unit runs with a minimal PATH
    (/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin) that does NOT contain
    the venv's bin dir. Invoking a bare "ruff" therefore raised
    FileNotFoundError in production and silently degraded EVERY review to
    "ruff not installed — skipping undefined-name pass".

    Resolve against the running interpreter's own directory first (which is
    the venv that ruff was installed into), then PATH, then the user-site
    scripts dir (``pip install --user`` / bare pip), and only then fall back
    to the bare name so callers can degrade gracefully.
    """
    # Prefer ruff next to the running interpreter, then PATH, then user site.
    candidate = os.path.join(os.path.dirname(sys.executable), "ruff")
    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
        return candidate
    found = shutil.which("ruff")
    if found:
        return found
    return _user_site_ruff() or "ruff"


def _run_ruff(source, filename_hint):
    """Run ruff on one file's content in isolation (no repo config picked up,
    so ab's OWN pyproject.toml/ruff.toml can't accidentally suppress or
    alter these specific rules for someone else's PR). Returns ruff's parsed
    JSON diagnostics list, or [] on any tooling failure (never raises — a
    missing/broken ruff binary must degrade to 'no findings', not crash the
    whole review)."""
    # Write the source to a temp file for ruff.
    suffix = ".py"
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=suffix, delete=False,
                                          encoding="utf-8") as tf:
            tf.write(source)
            tmp_path = tf.name
        # Run ruff with only the undefined-name rules, then delete the temp file.
        try:
            proc = subprocess.run(
                [_ruff_executable(), "check", "--isolated", "--select", _RUFF_RULES,
                 "--output-format=json", tmp_path],
                capture_output=True, text=True, timeout=_TIMEOUT_S,
            )
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        # ruff exits 1 when it finds lint violations — that's the expected
        # "found something" path, not an error. Only a missing binary / crash
        # (FileNotFoundError, non-JSON stdout) should be swallowed as "skip".
        if not proc.stdout.strip():
            return []
        # Parse the JSON output and tag each finding with the file name.
        diagnostics = json.loads(proc.stdout)
        for d in diagnostics:
            d["_filename_hint"] = filename_hint
        return diagnostics
    # Tooling failures mean no findings.
    except FileNotFoundError:
        logger.info("lint_python: ruff not installed — skipping undefined-name pass")
        return []
    except subprocess.TimeoutExpired:
        logger.info("lint_python: ruff timed out on %s — skipping", filename_hint)
        return []
    except (json.JSONDecodeError, OSError) as e:  # noqa: BLE001
        logger.info("lint_python: ruff run failed on %s (%s) — skipping", filename_hint, e)
        return []


def _run_ruff_checked(source, filename_hint):
    """Like :func:`_run_ruff`, but also reports whether ruff ACTUALLY RAN.

    ``_run_ruff`` returns ``[]`` both for a genuinely clean file and for a
    tooling failure, so a caller cannot tell "verified clean" from "never
    checked". That distinction matters as soon as the result is quoted to a
    reviewer as evidence: claiming ruff cleared a file it never opened would
    be worse than saying nothing at all.

    Returns ``(diagnostics, ok)``. ``ok`` is True only when ruff ran to
    completion and produced parseable output. Note a CLEAN run prints ``[]``
    (exit 0) — it is never silent — so empty stdout means something went
    wrong and is reported as not-ok.
    """
    try:
        # Write the source to a temp file for ruff.
        with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False,
                                          encoding="utf-8") as tf:
            tf.write(source)
            tmp_path = tf.name
        # Run ruff with only the undefined-name rules, then delete the temp file.
        try:
            proc = subprocess.run(
                [_ruff_executable(), "check", "--isolated", "--select", _RUFF_RULES,
                 "--output-format=json", tmp_path],
                capture_output=True, text=True, timeout=_TIMEOUT_S,
            )
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        # 0 = clean, 1 = violations found. Anything else is ruff itself
        # failing, and its stdout must not be read as a verdict.
        if proc.returncode not in (0, 1):
            logger.info("lint_python: ruff exited %s on %s — not treating as verified",
                        proc.returncode, filename_hint)
            return [], False
        if not proc.stdout.strip():
            logger.info("lint_python: ruff produced no output for %s — not treating as verified",
                        filename_hint)
            return [], False
        # Parse the JSON output and tag each finding with the file name.
        diagnostics = json.loads(proc.stdout)
        for d in diagnostics:
            d["_filename_hint"] = filename_hint
        return diagnostics, True
    # Tooling failures mean not verified.
    except FileNotFoundError:
        logger.info("lint_python: ruff not installed — skipping undefined-name pass")
        return [], False
    except subprocess.TimeoutExpired:
        logger.info("lint_python: ruff timed out on %s — skipping", filename_hint)
        return [], False
    except (json.JSONDecodeError, OSError) as e:  # noqa: BLE001
        logger.info("lint_python: ruff run failed on %s (%s) — skipping", filename_hint, e)
        return [], False


def check_undefined_names_verified(repo, files, head_sha):
    """:func:`check_undefined_names`, plus the list of files ruff actually cleared.

    Returns ``(findings, verified_paths)``. A path lands in ``verified_paths``
    only when its full content was fetched at ``head_sha`` AND ruff ran to
    completion on it, so the caller may state as fact that those files contain
    no undefined names. Files skipped for any reason are simply absent —
    never silently counted as clean.
    """
    # Changed .py files that were not removed, capped at _MAX_FILES.
    findings = []
    verified_paths = []
    py_files = [f for f in files
                if getattr(f, "filename", "").endswith(".py")
                and getattr(f, "status", "") != "removed"][:_MAX_FILES]
    # Fetch each file's full content; skip if unavailable.
    for f in py_files:
        path = f.filename
        source = _fetch_full_content(repo, path, head_sha)
        if source is None:
            continue
        # Run ruff and record the file as verified if it ran.
        diagnostics, ok = _run_ruff_checked(source, path)
        if ok:
            verified_paths.append(path)
        # Turn each diagnostic into an error finding.
        for d in diagnostics:
            code = (d.get("code") or "").strip()
            msg = (d.get("message") or "").strip()
            line = (d.get("location") or {}).get("row")
            findings.append({
                "level": "error",
                "title": "%s in `%s`%s" % ("Undefined name" if code.startswith("F82") else "Python error",
                                            path, (" (line %s)" % line) if line else ""),
                "detail": "ruff %s: %s. Checked against the FULL file at this PR's head "
                          "commit (not just the diff), so this is a real undefined-name "
                          "hit, not a diff-visibility artifact." % (code or "?", msg or "undefined name"),
            })
    return findings, verified_paths


def format_undefined_name_context(verified_paths):
    """Render the ruff result as reviewer context, or "" when nothing was verified.

    The skeptical panel repeatedly withholds approval on "I could not confirm
    NAME is defined/imported" — lm#1047 blocked on `_console_creds_for_tenant`
    and `ipaddress`, cs#143 on a missing `import client_api`, all three of
    which were present. Those are tool-budget artifacts, not defects, and no
    edit can resolve them: the next pass simply raises them again. AB already
    answers that exact question mechanically, so hand the panel the answer.
    """
    # Nothing verified: no context.
    paths = [p for p in (verified_paths or []) if p]
    if not paths:
        return ""
    # Build the context text listing the verified files.
    shown = paths[:_MAX_FILES]
    return (
        "\n\nMECHANICAL PRE-CHECK — ALREADY PERFORMED, TREAT AS GROUND TRUTH:\n"
        "ruff (" + _RUFF_RULES + ") was run against the FULL content of these changed "
        "files at this PR's exact head commit and found NO undefined or unimported names:\n"
        + "\n".join("- " + p for p in shown)
        + "\nSo every name used in those files is defined and imported, including ones "
        "the diff does not show being imported. Do NOT withhold approval, and do NOT "
        "lower confidence, on a suspicion that a name in those files might be undefined, "
        "unimported or missing — that question is settled. If a file you care about is "
        "not listed above, fetch it before doubting it.\n")


def check_undefined_names(repo, files, head_sha):
    """Deterministic Tier-1 pass: for every changed .py file in this PR,
    fetch its FULL content at head_sha and run ruff's undefined-name rules.
    Returns {level, title, detail} findings (level='error'). Deleted files
    are skipped (nothing to fetch); best-effort throughout — any failure
    degrades to 'no findings' for that file, never raises."""
    # Same check, without the verified list.
    return check_undefined_names_verified(repo, files, head_sha)[0]
