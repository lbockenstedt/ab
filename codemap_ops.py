"""Nightly CODEMAP refresh for AppBuilder.

AppBuilder ships a stdlib-only codebase mapper (``tools/codemap_scanner.py``)
that walks the repo once and renders a single consolidated ``CODEMAP.md``:
every function/class definition, every resolved call site, and the cross-module
import / call graph. This module turns that scanner into a built-in *nightly*
background job so the map stays current with no external cron or manual step.

``workers.codemap_worker`` is the loop; it wakes on a fixed cadence and, when
the map is due, regenerates ``tools/CODEMAP.md`` by running the scanner as a
subprocess (so a scanner crash can never take down AppBuilder). The decision of
*when* a refresh is due lives in the pure :func:`codemap_due` below so it is
unit-testable with no I/O at all (see tests/test_codemap_ops.py).

Config (config.json, read with ``.get`` defaults so an older config still works
-- nothing has to be registered for the job to run):

  codemap_nightly_enabled   bool   master switch                        (default True)
  codemap_nightly_hour      int    local hour (0-23) the job runs at. When set,
                                  the refresh happens once per day at that hour
                                  instead of on a plain interval. Absent or out
                                  of range -> plain interval cadence.
  codemap_interval_hours    int    hours between refreshes when no nightly
                                  hour is set                           (default 24)

The "last run" is deliberately NOT a separate state file: it is the output
file's own mtime. That keeps the job self-healing (a missing or stale
CODEMAP.md is due on the next wake) and restart-proof (a process that boots does
not re-scan unless the map is genuinely older than the cadence).

All times are local (``datetime.now``): "nightly hour" means the host's clock,
which is what an operator means by "run at 3am".
"""
# logging reports refresh activity and failures on their own channel.
import logging
# os builds the scanner/output paths and stats the output for its mtime.
import os
# subprocess runs the scanner as an isolated child process.
import subprocess
# sys supplies the interpreter used to launch that child process.
import sys
# datetime does the due arithmetic and the local mtime timestamp.
from datetime import datetime, timedelta

# Named logger so nightly-codemap messages can be filtered on their own.
logger = logging.getLogger("appbuilder.codemap")

# This module sits at the repo root beside tools/; derive every path from
# __file__ so the job behaves the same regardless of the working directory.
_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
#: Absolute path of the scanner script the job runs.
SCANNER_PATH = os.path.join(_REPO_ROOT, "tools", "codemap_scanner.py")
#: Canonical map the job refreshes (the committed tools/CODEMAP.md).
DEFAULT_OUT = os.path.join(_REPO_ROOT, "tools", "CODEMAP.md")

#: Hours between refreshes when no nightly hour is configured.
DEFAULT_INTERVAL_HOURS = 24
#: Seconds the worker sleeps between due-checks. 30 minutes matches the promote
#: scheduler's wake cadence -- ample precision for a once-a-day job.
CHECK_INTERVAL_S = 1800
#: Ceiling on one scanner run so a hung child can never wedge the worker.
CODEMAP_SCAN_TIMEOUT_S = 600


def _as_int(val, default):
    """Return ``val`` as an int, or ``default`` when it is missing/not numeric."""
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def codemap_due(cfg, last_run, now):
    """True if CODEMAP.md should be refreshed at ``now``.

    Pure decision (no I/O), so it is unit-tested directly. ``last_run`` is the
    output file's last-modified time (naive local) or None when the file is
    missing / never written.

    * Disabled (``codemap_nightly_enabled`` falsy) -> never due.
    * A valid ``codemap_nightly_hour`` (0-23) makes the job daily at that local
      hour: due once the clock has passed today's target and the map is older
      than that target (or absent).
    * Otherwise a plain cadence: due when the map is absent or at least
      ``codemap_interval_hours`` (default 24) old.
    """
    if not cfg.get("codemap_nightly_enabled", True):
        return False
    hour = _as_int(cfg.get("codemap_nightly_hour"), None)
    if hour is not None and 0 <= hour <= 23:
        target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if now < target:
            return False
        return last_run is None or last_run < target
    interval_h = _as_int(cfg.get("codemap_interval_hours"),
                         DEFAULT_INTERVAL_HOURS)
    if interval_h <= 0:
        interval_h = DEFAULT_INTERVAL_HOURS
    if last_run is None:
        return True
    return (now - last_run) >= timedelta(hours=interval_h)


def codemap_last_run(out_path=DEFAULT_OUT):
    """The output file's mtime as a naive local datetime, or None if absent."""
    try:
        return datetime.fromtimestamp(os.path.getmtime(out_path))
    except OSError:
        return None


def run_codemap_refresh(root=None, out=None, cwd=None,
                        timeout=CODEMAP_SCAN_TIMEOUT_S):
    """Regenerate the codemap by running the scanner as a subprocess.

    By default this refreshes the AppBuilder map in place: the repo is scanned
    from its own root (``.``) and written to ``tools/CODEMAP.md``, launched with
    the repo root as the working directory so the map's title stays ``.`` and no
    absolute paths leak into the committed file. ``root`` / ``out`` / ``cwd``
    are overridable for tests.

    Returns ``{ok, returncode, out, stdout, stderr}``. A scanner failure is
    reported (``ok`` False), never raised -- the worker must survive it.
    """
    if root is None:
        root = "."
    if out is None:
        out = DEFAULT_OUT
    if cwd is None:
        cwd = _REPO_ROOT
    cmd = [sys.executable, SCANNER_PATH, root, "--out", out]
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True,
                              text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        logger.error("codemap refresh timed out after %ss", timeout)
        return {"ok": False, "returncode": None, "out": out,
                "stdout": "", "stderr": f"timed out after {timeout}s"}
    except OSError as e:
        logger.error("codemap refresh could not start the scanner: %s", e)
        return {"ok": False, "returncode": None, "out": out,
                "stdout": "", "stderr": str(e)}
    ok = proc.returncode == 0
    if ok:
        logger.info("codemap refresh: %s", (proc.stdout or "").strip())
    else:
        logger.error("codemap refresh failed (rc=%s): %s", proc.returncode,
                     (proc.stderr or proc.stdout or "").strip())
    return {"ok": ok, "returncode": proc.returncode, "out": out,
            "stdout": proc.stdout, "stderr": proc.stderr}