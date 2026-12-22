"""Restricted code-submission API; patches are quarantined, not executed."""

import json
import logging
import os
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from submission_store import SubmissionStore

router = APIRouter()
logger = logging.getLogger("AppBuilder")


def _store():
    """Open the private submission store alongside AB's other state."""
    from config_store import CONFIG_DIR
    return SubmissionStore(os.path.join(CONFIG_DIR, "code_submissions.json"))


def _require_admin(request):
    """Do not rely solely on router placement for administrative operations."""
    _require_tls(request)
    if not getattr(request.state, "user", None):
        raise HTTPException(401, "Administrator session required")


def _require_tls(request):
    """Never accept submission credentials over a plaintext connection."""
    if request.url.scheme != "https":
        raise HTTPException(403, "HTTPS is required")


def _credential(request):
    """Extract the restricted key without accepting credentials in URLs."""
    _require_tls(request)
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token or " " in token:
        raise HTTPException(401, "Invalid submission key")
    return token


async def _json_body(request, limit):
    """Read a bounded JSON object without buffering an unlimited request."""
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "Content-Type must be application/json")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > limit:
            raise HTTPException(413, "Request too large")
        raw.extend(chunk)
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "Invalid JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "JSON object required")
    return body


def _managed_repo(repository):
    """Resolve only a repository already configured for AppBuilder."""
    from github_ops import repo_in_fix_scope
    from main import load_config
    return repo_in_fix_scope(load_config(), repository)


def _dev_head(repository):
    """Fetch the exact dev head; never substitute the default branch."""
    from github import Github, GithubException

    from main import load_config
    config = load_config()
    token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")
    if not token:
        raise HTTPException(503, "GitHub connection is unavailable")
    github = Github(token, timeout=10)
    try:
        return github.get_repo(repository).get_branch("dev").commit.sha
    except GithubException as error:
        if error.status == 404:
            raise HTTPException(409, "Repository or dev branch is unavailable")
        logger.warning("Code submission dev lookup failed: GitHub HTTP %s", error.status)
        raise HTTPException(503, "GitHub connection is unavailable")
    except Exception as error:  # noqa: BLE001 - fail closed on API and network errors
        logger.warning("Code submission dev lookup failed: %s", type(error).__name__)
        raise HTTPException(503, "GitHub connection is unavailable")
    finally:
        github.close()


@router.get("/api/code-submission/repositories")
def list_repositories(request: Request):
    """List managed repositories available for scoped keys."""
    _require_admin(request)
    from github_ops import clean_repo_name, get_monitored_repos
    from main import load_config
    config = load_config()
    trusted = config.get("trusted_repos") or []
    if not isinstance(trusted, list):
        trusted = []
    return sorted({clean_repo_name(repo) for repo in get_monitored_repos(config) + trusted
                   if isinstance(repo, str) and clean_repo_name(repo)})


@router.get("/api/code-submission/review-settings")
def get_review_settings(request: Request):
    """Return whether private preliminary reviews are enabled."""
    _require_admin(request)
    return {"enabled": _store().review_enabled()}


@router.post("/api/code-submission/review-settings")
async def set_review_settings(request: Request):
    """Enable or disable private preliminary reviews."""
    _require_admin(request)
    body = await _json_body(request, 1024)
    if not isinstance(body.get("enabled"), bool):
        raise HTTPException(400, "A boolean enabled value is required")
    await run_in_threadpool(_store().set_review_enabled, body["enabled"], request.state.user)
    return {"enabled": body["enabled"]}


@router.get("/api/code-submission/publication-settings")
def get_publication_settings(request: Request):
    """Return whether automatic PR publication is enabled."""
    _require_admin(request)
    return {"enabled": _store().publication_enabled()}


@router.post("/api/code-submission/publication-settings")
async def set_publication_settings(request: Request):
    """Enable or disable automatic PR publication."""
    _require_admin(request)
    body = await _json_body(request, 1024)
    if not isinstance(body.get("enabled"), bool):
        raise HTTPException(400, "A boolean enabled value is required")
    await run_in_threadpool(_store().set_publication_enabled, body["enabled"], request.state.user)
    return {"enabled": body["enabled"]}


@router.post("/api/code-submission/keys", status_code=201)
async def create_key(request: Request):
    """Register a caller-generated key without returning it."""
    # Validate the administrator session and resolve every permitted repository.
    _require_admin(request)
    body = await _json_body(request, 32_000)
    repos = body.get("repositories")
    if (not isinstance(repos, list) or not repos or len(repos) > 100
            or any(not isinstance(r, str) for r in repos)):
        raise HTTPException(400, "An explicit repository list is required")
    resolved = await run_in_threadpool(lambda: [_managed_repo(repo) for repo in repos])
    if not all(resolved):
        raise HTTPException(403, "Repository is not managed by AppBuilder")
    try:
        key_id = await run_in_threadpool(_store().create_key, body.get("name"), resolved,
                                         body.get("key_sha256"), request.state.user)
    except ValueError as error:
        raise HTTPException(400, str(error))
    return JSONResponse({"id": key_id}, status_code=201,
                        headers={"Cache-Control": "no-store"})


@router.get("/api/code-submission/keys")
def list_keys(request: Request):
    """List key metadata for administrators."""
    _require_admin(request)
    return JSONResponse(_store().list_keys(), headers={"Cache-Control": "no-store"})


@router.post("/api/code-submission/keys/{key_id}/revoke")
async def revoke_key(key_id: str, request: Request):
    """Immediately revoke a submission key."""
    _require_admin(request)
    await _json_body(request, 1024)
    if not await run_in_threadpool(_store().revoke_key, key_id, request.state.user):
        raise HTTPException(404, "Key not found")
    return {"revoked": True}


@router.get("/api/code-submission/submissions")
def list_submissions(request: Request):
    """List quarantined submissions for administrators."""
    _require_admin(request)
    return JSONResponse(_store().admin_list(), headers={"Cache-Control": "no-store"})


@router.get("/api/code-submission/submissions/{submission_id}")
def get_submission(submission_id: str, request: Request):
    """Show an administrator the exact unexecuted patch."""
    _require_admin(request)
    submission = _store().admin_get(submission_id)
    if submission is None:
        raise HTTPException(404, "Submission not found")
    return JSONResponse(submission, headers={"Cache-Control": "no-store"})


@router.post("/api/code-submission/submissions/{submission_id}/reject")
async def reject_submission(submission_id: str, request: Request):
    """Reject an unprocessed patch without executing it."""
    _require_admin(request)
    await _json_body(request, 1024)
    result = await run_in_threadpool(_store().reject, submission_id, request.state.user)
    if result == "missing":
        raise HTTPException(404, "Submission not found")
    if result == "conflict":
        raise HTTPException(409, "Submission is no longer quarantined")
    return {"status": result}


@router.post("/v1/code-submissions", status_code=202)
async def submit(request: Request):
    """Accept an authenticated patch into quarantine, never execute it."""
    # Authenticate before buffering a bounded submission body.
    token = _credential(request)
    store = _store()
    if not await run_in_threadpool(store.authenticate, token):
        raise HTTPException(401, "Invalid submission key")
    body = await _json_body(request, 2_000_000)
    if body.get("base", "dev") != "dev":
        raise HTTPException(400, "Only dev submissions are permitted")
    repository = body.get("repository")
    resolved = await run_in_threadpool(_managed_repo, repository) if isinstance(repository, str) else None
    if not resolved:
        raise HTTPException(403, "Repository is not managed by AppBuilder")
    base_sha = body.get("base_sha")
    if not isinstance(base_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", base_sha):
        raise HTTPException(400, "A lowercase dev base SHA is required")
    args = (token, resolved, body.get("title"), body.get("description"),
            body.get("patch"), body.get("request_id"), base_sha)
    try:
        # Idempotent retries remain valid even if dev moved after acceptance.
        existing = await run_in_threadpool(store.existing, *args)
        if existing:
            submission_id, created, status = existing
        else:
            head = await run_in_threadpool(_dev_head, resolved)
            if head != base_sha:
                existing = await run_in_threadpool(store.existing, *args)
                if not existing:
                    raise HTTPException(409, "The dev branch moved; refresh your patch against its current head")
                submission_id, created, status = existing
            else:
                submission_id, created, status = await run_in_threadpool(store.submit, *args)
    except PermissionError:
        raise HTTPException(403, "Key does not permit this submission")
    except ValueError as error:
        raise HTTPException(400, str(error))
    except OverflowError as error:
        raise HTTPException(503, str(error))
    return {"id": submission_id, "status": status, "created": created}


@router.get("/v1/code-submissions/dev-head")
async def submission_dev_head(request: Request, repository: str):
    """Expose the current dev SHA only for a key's managed repository."""
    token = _credential(request)
    store = _store()
    if not await run_in_threadpool(store.authenticate, token):
        raise HTTPException(401, "Invalid submission key")
    resolved = await run_in_threadpool(_managed_repo, repository)
    if not resolved:
        raise HTTPException(403, "Repository is not managed by AppBuilder")
    try:
        await run_in_threadpool(store.permits_repository, token, resolved)
    except PermissionError:
        raise HTTPException(403, "Key does not permit this repository")
    head = await run_in_threadpool(_dev_head, resolved)
    return JSONResponse({"repository": resolved, "base": "dev", "base_sha": head},
                        headers={"Cache-Control": "no-store"})


@router.get("/v1/code-submissions/{submission_id}")
def status(submission_id: str, request: Request):
    """Return the caller's submission and last observed PR merge state."""
    try:
        result = _store().status(_credential(request), submission_id)
    except PermissionError:
        raise HTTPException(401, "Invalid submission key")
    if result is None:
        raise HTTPException(404, "Submission not found")
    if result.get("status") == "published":
        from app_state import submission_pr_snapshot
        prefix = "https://github.com/" + result["repository"] + "/pull/"
        url = result.get("pr_url") or ""
        number = url[len(prefix):] if url.lower().startswith(prefix.lower()) else ""
        if re.fullmatch(r"[1-9][0-9]*", number):
            result.update(submission_pr_snapshot(result["repository"], number))
        else:
            result["merge_status"] = "unknown"
    return JSONResponse(result, headers={"Cache-Control": "no-store"})
