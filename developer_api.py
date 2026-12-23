"""Private developer API factory; never mounted on AppBuilder's public app."""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from developer_authorization import AuthorizationDenied, authorize_developer
from developer_operations import OperationError
from submission_routes import _credential, _json_body

logger = logging.getLogger("AppBuilder")


def _operation_response(record):
    """Make failures and uncertain writes distinguishable from success."""
    status = {"created": 200, "pending": 202, "writing": 202,
              "conflict": 409, "unknown": 409, "failed": 503}.get(record.get("status"), 503)
    return JSONResponse(record, status_code=status, headers={"Cache-Control": "no-store"})


def create_developer_app(*, load_config, graph_config, resolve_repository, github_client,
                         operations, review_ready, reviewer):
    """Build a dedicated app; callers must serve it only via the pinned mTLS server."""

    def authorize(token, action, repository):
        """Recheck the live service switch, managed repo and delegated permission."""
        config = load_config()
        settings = config.get("developer_api") or {}
        if settings.get("enabled") is not True:
            raise AuthorizationDenied("Developer operations are disabled")
        managed = resolve_repository(config, repository)
        if not managed or managed.lower() != repository.lower():
            raise AuthorizationDenied("Repository is not authorized")
        return asyncio.run(authorize_developer(
            token, tenant=settings.get("tenant"), audience=settings.get("audience"),
            scope=settings.get("scope"), client_id=settings.get("client_id"),
            repository=managed, action=action, policy=settings.get("policy"),
            graph_config=graph_config(),
        ))

    def ready(repository):
        """Do not dispatch work after the feature or required reviewers are disabled."""
        config = load_config()
        managed = resolve_repository(config, repository)
        return bool((config.get("developer_api") or {}).get("enabled") is True
                    and managed and managed.lower() == repository.lower()
                    and review_ready(config, repository))

    async def work():
        """Dispatch persisted review work off the request event loop."""
        while True:
            try:
                processed = await asyncio.to_thread(
                    operations.process_review_once, review_ready=ready, reviewer=reviewer)
                await asyncio.sleep(0 if processed else 10)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - worker failures must stay visible
                logger.error("Developer review worker failed: %s", type(error).__name__)
                await asyncio.sleep(10)

    @asynccontextmanager
    async def lifespan(app):
        """Keep the review worker scoped to this dedicated app."""
        await asyncio.to_thread(operations.recover_reviews)
        task = asyncio.create_task(work())
        try:
            yield
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def require_verified_service(request, call_next):
        """Reject accidental mounting outside the dedicated verified transport."""
        if request.scope.get("developer_mtls_verified") is not True:
            return JSONResponse({"detail": "Verified service transport required"}, status_code=403)
        return await call_next(request)

    async def run(fn):
        """Map expected failures without exposing tokens or upstream errors."""
        try:
            return await run_in_threadpool(fn)
        except AuthorizationDenied:
            raise HTTPException(403, "Developer operation is not authorized")
        except OperationError:
            raise HTTPException(409, "Developer operation was refused")
        except Exception as error:  # noqa: BLE001 - sanitize untrusted upstream errors
            logger.error("Developer operation failed: %s", type(error).__name__)
            raise HTTPException(503, "Developer operation is unavailable")

    @app.get("/v1/developer-environments/dev-head")
    async def dev_head(request: Request, repository: str):
        """Return the exact dev snapshot only after current actor authorization."""
        token = _credential(request)

        def lookup():
            authorize(token, "create_branch", repository)
            client = github_client()
            try:
                return {"repository": repository, "base": "dev",
                        "base_sha": client.get_repo(repository).get_branch("dev").commit.sha}
            finally:
                client.close()

        return JSONResponse(await run(lookup), headers={"Cache-Control": "no-store"})

    @app.post("/v1/developer-environments/branches")
    async def create_branch(request: Request):
        """Create only the requested branch from the specified dev SHA."""
        token = _credential(request)
        body = await _json_body(request, 16384)

        def create():
            repository = body.get("repository")
            if not isinstance(repository, str) or body.get("base") != "dev":
                raise OperationError("Invalid repository or base")
            authorize(token, "create_branch", repository)
            client = github_client()
            try:
                return operations.create_branch(
                    request_id=body.get("request_id"), repository=repository,
                    branch=body.get("branch"), base_sha=body.get("base_sha"),
                    repo=client.get_repo(repository), config=load_config(),
                    authorize=lambda action, repo: authorize(token, action, repo),
                )
            finally:
                client.close()

        return _operation_response(await run(create))

    @app.post("/v1/developer-environments/pull-requests")
    async def create_pr(request: Request):
        """Open an explicitly requested PR to dev and queue review."""
        token = _credential(request)
        body = await _json_body(request, 16384)

        def create():
            repository = body.get("repository")
            if not isinstance(repository, str):
                raise OperationError("Invalid repository")
            authorize(token, "create_pr", repository)
            client = github_client()
            try:
                return operations.create_pr(
                    request_id=body.get("request_id"), branch_operation_id=body.get("branch_operation_id"),
                    repository=repository, expected_head_sha=body.get("expected_head_sha"),
                    title=body.get("title"), intent_text=body.get("intent"),
                    repo=client.get_repo(repository),
                    authorize=lambda action, repo: authorize(token, action, repo),
                    review_ready=ready,
                )
            finally:
                client.close()

        return _operation_response(await run(create))

    @app.get("/v1/developer-environments/operations/{request_id}")
    async def status(request_id: str, request: Request, repository: str, action: str):
        """Return one actor-owned operation after checking its repository and action."""
        token = _credential(request)
        if action not in ("create_branch", "create_pr"):
            raise HTTPException(400, "Invalid action")

        def lookup():
            authorize(token, action, repository)
            record = operations.status(
                request_id=request_id, authorize=lambda kind, repo: authorize(token, kind, repo))
            if (not record or record["intent"].get("repository") != repository.lower()
                    or record["intent"].get("action") != action):
                return None
            return record

        record = await run(lookup)
        if record is None:
            raise HTTPException(404, "Operation not found")
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    return app
