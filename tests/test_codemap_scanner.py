"""Smoke test for tools/codemap_scanner.py.

Runs the scanner against a small temporary fixture tree and checks that it
exits cleanly, prints a summary, and writes a non-empty CODEMAP markdown file.
"""
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCANNER = REPO_ROOT / "tools" / "codemap_scanner.py"


def _make_fixture_tree(root: Path) -> None:
    """A tiny package with one submodule: enough to exercise parsing,
    call-resolution and the markdown render."""
    pkg = root / "mypkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "from .core import helper\n", encoding="utf-8")
    (pkg / "core.py").write_text(
        "def helper(x):\n"
        "    '''Return x doubled.'''\n"
        "    return x * 2\n", encoding="utf-8")
    (pkg / "main.py").write_text(
        "from mypkg.core import helper\n"
        "\n"
        "def run():\n"
        "    return helper(2)\n", encoding="utf-8")


def test_codemap_scanner_smoke(tmp_path):
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    _make_fixture_tree(fixture)

    out_md = tmp_path / "CODEMAP.md"
    proc = subprocess.run(
        [sys.executable, str(SCANNER), str(fixture), "--out", str(out_md)],
        capture_output=True, text=True, timeout=120,
    )

    assert proc.returncode == 0, (
        f"scanner exited {proc.returncode}\nstdout: {proc.stdout}\n"
        f"stderr: {proc.stderr}")
    assert proc.stdout.strip(), "scanner printed no summary on stdout"
    assert out_md.exists(), "scanner did not write the CODEMAP markdown"
    text = out_md.read_text(encoding="utf-8")
    assert text.strip(), "CODEMAP markdown is empty"
    # Spot-check the map actually saw the fixture's definitions.
    assert "helper" in text