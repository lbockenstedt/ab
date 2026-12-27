"""Publish restricted submissions as ordinary dev PRs without executing their code."""

import base64
import html
import logging
import os
import re
import subprocess
import tempfile
from urllib.parse import urlsplit

from github import Github, GithubException

import pr_template

logger = logging.getLogger("AppBuilder")


class PublicationError(Exception):
    """A submission cannot be published; uncertain writes must not be replayed."""

    def __init__(self, message, status="publication_failed"):
        """Retain a safe operator message without command output or credentials."""
        super().__init__(message)
        self.status = status


def _clone_url(repo):
    """Allow credentials only to GitHub's HTTPS URL for the resolved repository."""
    url = repo.clone_url
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.netloc.lower() != "github.com"
            or parts.query or parts.fragment
            or parts.path.lower() != "/" + repo.full_name.lower() + ".git"):
        raise PublicationError("GitHub returned an unexpected repository URL")
    return url


def _git(command, git_dir, env, *, patch=None, timeout=60, failure_status="publication_failed"):
    """Run Git without a shell or repository checkout; never log its output."""
    try:
        result = subprocess.run(
            ["git", "--git-dir", git_dir, *command], input=patch,
            capture_output=True, env=env,
            timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PublicationError("Git is unavailable or timed out", "quarantined") from error
    if result.returncode:
        raise PublicationError("Git could not prepare the submitted patch", failure_status)
    return result.stdout.decode("utf-8", errors="replace").strip()


def _git_environment(directory, token, identity):
    """Isolate Git configuration and provide credentials only to its child process."""
    auth = base64.b64encode(("x-access-token:" + token).encode()).decode("ascii")
    return {
        "PATH": os.defpath, "HOME": directory, "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0", "GIT_INDEX_FILE": os.path.join(directory, "index"),
        "GIT_CONFIG_COUNT": "3", "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": os.devnull, "GIT_CONFIG_KEY_1": "http.extraHeader",
        "GIT_CONFIG_VALUE_1": "Authorization: Basic " + auth,
        "GIT_CONFIG_KEY_2": "http.followRedirects", "GIT_CONFIG_VALUE_2": "false",
        "GIT_AUTHOR_NAME": identity[0], "GIT_AUTHOR_EMAIL": identity[1],
        "GIT_COMMITTER_NAME": identity[0], "GIT_COMMITTER_EMAIL": identity[1],
    }


def _prepare_commit(directory, url, token, identity, claim):
    """Apply the patch to an index only, without checking out or running code."""
    git_dir = os.path.join(directory, "repo.git")
    env = _git_environment(directory, token, identity)
    _git(["init", "--bare", "--template="], git_dir, env)
    _git(["fetch", "--depth=1", url, "refs/heads/dev"], git_dir, env,
         timeout=120, failure_status="quarantined")
    if _git(["rev-parse", "FETCH_HEAD"], git_dir, env) != claim["base_sha"]:
        raise PublicationError("The dev branch moved; submit a fresh patch")
    _git(["read-tree", claim["base_sha"]], git_dir, env)
    _git(["apply", "--cached", "--binary", "-"], git_dir, env, patch=claim["patch"].encode())
    tree = _git(["write-tree"], git_dir, env)
    base_tree = _git(["rev-parse", claim["base_sha"] + "^{tree}"], git_dir, env)
    if tree == base_tree:
        raise PublicationError("The submitted patch contains no changes")
    summary = _git(["diff", "--cached", "--stat", "--no-ext-diff", claim["base_sha"]], git_dir, env)
    commit = _git(["commit-tree", tree, "-p", claim["base_sha"], "-m",
                   "External code submission " + claim["id"]], git_dir, env)
    return git_dir, env, commit, summary


def _pr_body(claim, summary):
    """Render the fleet template without trusting submitted Markdown as metadata."""
    description = "\n".join("> " + html.escape(line) for line in claim["description"].splitlines())
    return pr_template.render(
        intent=description,
        solution=("Patch submitted through an AppBuilder repository-scoped API key.\n\n"
                  + "\n".join("> " + html.escape(line) for line in summary[:10_000].splitlines())),
        guardrails=("Targets dev only. The submission was not executed on the AppBuilder host. "
                    "GitHub workflows can execute the submitted code."),
        verification=("Not tested before publication. Repository CI and the configured "
                      "AppBuilder PR review run on the pull request."),
    )


def _review_configured(config, repository):
    """Require the ordinary PR reviewer and both panels for a monitored repo."""
    from github_ops import get_monitored_repos

    monitored = {name.lower() for name in get_monitored_repos(config)}
    return bool(config.get("pr_review_enabled") and config.get("pr_review_llm_enabled")
                and config.get("pr_review_state_logic_enabled") and repository.lower() in monitored)


def publish(store, claim):
    """Open one dev PR through AB's GitHub identity; never run submitted code."""
    from main import load_config
    from submission_routes import _managed_repo

    config = load_config()
    if not _review_configured(config, claim["repository"]):
        raise PublicationError("Enable both AppBuilder PR review panels for this monitored repository",
                               "quarantined")
    if not _managed_repo(claim["repository"]) or not store.publication_authorized(claim):
        raise PublicationError("Submission is no longer authorized")
    token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")
    if not token:
        raise PublicationError("GitHub connection is unavailable", "quarantined")
    if not re.fullmatch(r"[0-9a-f]{32}", claim["id"]):
        raise PublicationError("Invalid submission identifier")
    github = Github(token, timeout=20)
    write_attempted = False
    try:
        repo = github.get_repo(claim["repository"])
        url = _clone_url(repo)
        user = github.get_user()
        identity = (user.login, f"{user.id}+{user.login}@users.noreply.github.com")
        if repo.get_branch("dev").commit.sha != claim["base_sha"]:
            raise PublicationError("The dev branch moved; submit a fresh patch")
        with tempfile.TemporaryDirectory(prefix="ab-submission-") as directory:
            git_dir, env, commit, summary = _prepare_commit(directory, url, token, identity, claim)
            if not store.publication_authorized(claim) or not _managed_repo(claim["repository"]):
                raise PublicationError("Submission is no longer authorized")
            if not _review_configured(load_config(), claim["repository"]):
                raise PublicationError("Enable both AppBuilder PR review panels for this monitored repository",
                                       "quarantined")
            if repo.get_branch("dev").commit.sha != claim["base_sha"]:
                raise PublicationError("The dev branch moved; submit a fresh patch")
            branch = "ab-submission/" + claim["id"]
            # A timeout can occur after GitHub accepted the push. Hold it rather than replay.
            write_attempted = True
            _git(["push", url, commit + ":refs/heads/" + branch], git_dir, env, timeout=120)
        if (repo.get_branch("dev").commit.sha != claim["base_sha"]
                or repo.get_branch(branch).commit.sha != commit
                or not store.publication_authorized(claim)
                or not _managed_repo(claim["repository"])
                or not _review_configured(load_config(), claim["repository"])):
            raise PublicationError("The branch or submission changed after publication; inspect GitHub",
                                   "publication_unknown")
        pr = repo.create_pull(title=claim["title"], body=_pr_body(claim, summary), head=branch, base="dev")
        if pr.head.sha != commit or pr.base.ref != "dev":
            raise PublicationError("The PR identity could not be verified; inspect GitHub",
                                   "publication_unknown")
        return pr.html_url
    except PublicationError as error:
        if write_attempted and error.status != "publication_unknown":
            raise PublicationError("GitHub publication outcome is unknown; inspect the branch",
                                   "publication_unknown") from error
        raise
    except (GithubException, OSError, TimeoutError) as error:
        status = "publication_unknown" if write_attempted else "quarantined"
        detail = ""
        if isinstance(error, GithubException):
            detail = "GitHub HTTP %s" % error.status
        else:
            detail = type(error).__name__
        logger.warning("Publication attempt failed (%s): %s", status, detail)
        raise PublicationError("GitHub publication could not be confirmed: " + detail, status) from error
    finally:
        github.close()


def process_one(store):
    """Publish one eligible submission and persist its result."""
    claim = store.claim_publication()
    if not claim:
        return False
    try:
        pr_url = publish(store, claim)
    except PublicationError as error:
        store.finish_publication(claim["id"], claim["publication_attempt"],
                                 error.status, message=str(error))
    except Exception as error:  # noqa: BLE001 - unknown outcomes must never be replayed
        logger.error("Submission publication failed: %s", type(error).__name__)
        store.finish_publication(claim["id"], claim["publication_attempt"], "publication_unknown",
                                 message="Publication outcome is unknown; inspect GitHub")
    else:
        store.finish_publication(claim["id"], claim["publication_attempt"], "published", pr_url=pr_url)
    return True
