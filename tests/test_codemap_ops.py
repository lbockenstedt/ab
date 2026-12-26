"""Unit tests for the built-in nightly codemap job (codemap_ops).

``codemap_due`` is a pure decision function, so the scheduling tests run with no
I/O and no app imports. ``run_codemap_refresh`` is exercised end-to-end against
a tiny fixture tree (the same approach as test_codemap_scanner.py). Nothing here
starts a worker, touches the network, or imports main/workers.
"""
from datetime import datetime, timedelta
from pathlib import Path

import codemap_ops
from codemap_ops import codemap_due, codemap_last_run, run_codemap_refresh

# --- codemap_due: the pure scheduling decision -----------------------------

def test_disabled_never_due():
    cfg = {"codemap_nightly_enabled": False}
    assert codemap_due(cfg, None, datetime(2026, 1, 1, 3, 0)) is False


def test_enabled_defaults_to_true_on_empty_config():
    # An older config with none of the codemap keys must still schedule the job.
    assert codemap_due({}, None, datetime(2026, 1, 1, 3, 0)) is True


def test_interval_mode_never_run_is_due():
    cfg = {"codemap_interval_hours": 24}
    assert codemap_due(cfg, None, datetime(2026, 1, 1, 3, 0)) is True


def test_interval_mode_elapsed_is_due():
    cfg = {"codemap_interval_hours": 24}
    now = datetime(2026, 1, 2, 3, 0)
    assert codemap_due(cfg, now - timedelta(hours=24), now) is True


def test_interval_mode_not_elapsed_is_not_due():
    cfg = {"codemap_interval_hours": 24}
    now = datetime(2026, 1, 1, 12, 0)
    assert codemap_due(cfg, now - timedelta(hours=1), now) is False


def test_interval_mode_default_cadence_is_24h():
    # No codemap_interval_hours key -> the 24h default applies.
    now = datetime(2026, 1, 2, 3, 0)
    assert codemap_due({}, now - timedelta(hours=23), now) is False
    assert codemap_due({}, now - timedelta(hours=25), now) is True


def test_nightly_hour_before_target_not_due():
    cfg = {"codemap_nightly_hour": 3}
    assert codemap_due(cfg, None, datetime(2026, 1, 1, 2, 0)) is False


def test_nightly_hour_at_target_never_run_is_due():
    cfg = {"codemap_nightly_hour": 3}
    assert codemap_due(cfg, None, datetime(2026, 1, 1, 3, 0)) is True


def test_nightly_hour_already_ran_today_not_due():
    cfg = {"codemap_nightly_hour": 3}
    now = datetime(2026, 1, 1, 3, 30)
    last = datetime(2026, 1, 1, 3, 0)  # ran at today's target
    assert codemap_due(cfg, last, now) is False


def test_nightly_hour_ran_yesterday_is_due():
    cfg = {"codemap_nightly_hour": 3}
    now = datetime(2026, 1, 2, 3, 30)
    last = datetime(2026, 1, 1, 3, 0)  # ran yesterday
    assert codemap_due(cfg, last, now) is True


def test_nightly_hour_out_of_range_falls_back_to_interval():
    cfg = {"codemap_nightly_hour": 25}  # invalid hour -> plain interval mode
    assert codemap_due(cfg, None, datetime(2026, 1, 1, 12, 0)) is True


def test_nightly_hour_non_numeric_falls_back_to_interval():
    cfg = {"codemap_nightly_hour": "not-a-number"}
    now = datetime(2026, 1, 2, 3, 0)
    assert codemap_due(cfg, now - timedelta(hours=25), now) is True


def test_bad_interval_falls_back_to_24():
    cfg = {"codemap_interval_hours": 0}  # <=0 -> the 24h default
    now = datetime(2026, 1, 2, 3, 0)
    assert codemap_due(cfg, now - timedelta(hours=23), now) is False
    assert codemap_due(cfg, now - timedelta(hours=25), now) is True


# --- codemap_last_run: mtime is the last-run signal -------------------------

def test_codemap_last_run_missing_file_is_none(tmp_path):
    assert codemap_last_run(str(tmp_path / "nope.md")) is None


def test_codemap_last_run_reads_mtime(tmp_path):
    f = tmp_path / "CODEMAP.md"
    f.write_text("# CODEMAP\n", encoding="utf-8")
    assert isinstance(codemap_last_run(str(f)), datetime)


# --- run_codemap_refresh: end-to-end against a fixture ----------------------

def _make_fixture_tree(root: Path) -> None:
    """A tiny package with one submodule: enough to exercise the scanner."""
    pkg = root / "mypkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "from .core import helper\n", encoding="utf-8")
    (pkg / "core.py").write_text(
        "def helper(x):\n"
        "    '''Return x doubled.'''\n"
        "    return x * 2\n", encoding="utf-8")


def test_run_codemap_refresh_writes_map(tmp_path):
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    _make_fixture_tree(fixture)
    out_md = tmp_path / "CODEMAP.md"
    summary = run_codemap_refresh(root=str(fixture), out=str(out_md))
    assert summary["ok"], f"scanner failed: {summary['stderr']}"
    assert out_md.exists(), "refresh did not write CODEMAP.md"
    text = out_md.read_text(encoding="utf-8")
    assert text.strip(), "CODEMAP markdown is empty"
    assert "helper" in text


def test_run_codemap_refresh_reports_failure_without_raising(tmp_path, monkeypatch):
    # A broken scanner path must be reported (ok=False), never raised: the
    # worker has to survive a bad refresh.
    monkeypatch.setattr(codemap_ops, "SCANNER_PATH",
                        str(tmp_path / "does-not-exist.py"))
    summary = run_codemap_refresh(root=str(tmp_path),
                                  out=str(tmp_path / "out.md"))
    assert summary["ok"] is False
    assert summary["returncode"] != 0