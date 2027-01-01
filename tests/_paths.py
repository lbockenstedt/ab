"""Repo-root path helpers shared by the tests (#1259 review follow-up).

Several test modules read sources at the repo root (fix_engine.py,
scripts/local_review.py, ...) and each rebuilt the same
``os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ...)``
/ ``os.path.join(os.path.dirname(__file__), "..", ...)`` expression. This
module owns that construction once.

It is a plain helper module rather than a conftest fixture because some of
the call sites (``importlib.util.spec_from_file_location``) run at module
import time, where no fixture exists yet. It imports nothing but ``os`` so
it is safe to import from anywhere, including before the heavy app modules.
"""
import os

#: Absolute path of the repo root (the parent of tests/).
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def repo_path(*parts):
    """Absolute path inside the repo root, e.g. ``repo_path("fix_engine.py")``."""
    return os.path.join(REPO_ROOT, *parts)


#: The engine under test, at the repo root.
FIX_ENGINE = repo_path("fix_engine.py")

#: AB's local PR-review script, under scripts/.
LOCAL_REVIEW = repo_path("scripts", "local_review.py")