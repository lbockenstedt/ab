"""The grep tool's candidate scan must not wander into ignored or hidden trees.

Review follow-up for #1281: the old os.walk had a hardcoded skip-list
(``.venv``, ``venv``, ``__pycache__``, ``node_modules``), so ``.tox``, ``.eggs``,
``.mypy_cache``, build artifacts and custom venv names were all scanned --
false positives and slow scans. Git checkouts now enumerate through
``git ls-files --exclude-standard`` (which honors .gitignore, .git/info/exclude
and the global ignore file), and the non-git fallback prunes hidden dirs plus
the known junk dirs in place.
"""
import json
import subprocess

import repo_tools


def _git(args, cwd):
    subprocess.run(["git"] + args, cwd=str(cwd), check=True, capture_output=True)


def _grep_paths(tmp_path, pattern="NEEDLE", **kwargs):
    """Return the paths grep matched, in match order."""
    ex = repo_tools.RepoToolExecutor(str(tmp_path))
    return [m["path"] for m in json.loads(ex.grep(pattern, **kwargs))["matches"]]


def test_git_checkout_skips_ignored_and_hidden_dirs(tmp_path):
    """Gitignored trees (custom venv name, build output) and hidden dirs
    (.tox, .mypy_cache) are never scanned; tracked source is."""
    (tmp_path / "app.py").write_text("NEEDLE = 1\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("myenv/\nbuild/\n", encoding="utf-8")
    (tmp_path / "myenv").mkdir()
    (tmp_path / "myenv" / "lib.py").write_text("NEEDLE = 2\n", encoding="utf-8")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "out.py").write_text("NEEDLE = 3\n", encoding="utf-8")
    (tmp_path / ".tox").mkdir()
    (tmp_path / ".tox" / "env.py").write_text("NEEDLE = 4\n", encoding="utf-8")
    (tmp_path / ".mypy_cache").mkdir()
    (tmp_path / ".mypy_cache" / "c.py").write_text("NEEDLE = 5\n", encoding="utf-8")
    _git(["init", "-q"], tmp_path)
    _git(["add", "app.py", ".gitignore"], tmp_path)

    assert _grep_paths(tmp_path) == ["app.py"]


def test_tracked_files_under_hidden_dirs_are_still_searched(tmp_path):
    """A hidden dir that git tracks (.github/) is real source and stays visible."""
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "ci.yml").write_text("NEEDLE: workflow\n", encoding="utf-8")
    _git(["init", "-q"], tmp_path)
    _git(["add", ".github"], tmp_path)

    assert _grep_paths(tmp_path) == [".github/ci.yml"]


def test_non_git_fallback_prunes_junk_and_hidden_dirs(tmp_path):
    """Without git the walk still skips the junk dirs and every hidden dir."""
    (tmp_path / "app.py").write_text("NEEDLE = 1\n", encoding="utf-8")
    for junk in (".tox", ".eggs", ".mypy_cache", "venv", "node_modules",
                 "build", "dist", "__pycache__", ".hidden_venv"):
        (tmp_path / junk).mkdir()
        (tmp_path / junk / "x.py").write_text("NEEDLE = 2\n", encoding="utf-8")

    assert _grep_paths(tmp_path) == ["app.py"]


def test_path_glob_still_filters_a_git_checkout(tmp_path):
    """The glob argument keeps working on the git-enumerated candidate set."""
    (tmp_path / "app.py").write_text("NEEDLE = 1\n", encoding="utf-8")
    (tmp_path / "other.txt").write_text("NEEDLE = 1\n", encoding="utf-8")
    _git(["init", "-q"], tmp_path)
    _git(["add", "app.py", "other.txt"], tmp_path)

    assert _grep_paths(tmp_path, path_glob="*.py") == ["app.py"]