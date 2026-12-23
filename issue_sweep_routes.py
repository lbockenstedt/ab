"""WebUI page and API for the triage sweep (see issue_sweep).

The login middleware in main covers every route here. POSTs require a JSON body,
which a cross-site form cannot send.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

import issue_sweep

router = APIRouter()


def require_enabled():
    """Refuse the page and its API while the feature is switched off."""
    if not issue_sweep.enabled():
        raise HTTPException(404, "The triage sweep is switched off in Settings")


_GATED = [Depends(require_enabled)]


async def _json_body(request):
    """The request's JSON object; anything else is rejected."""
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "Send application/json")
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Invalid JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "Invalid JSON")
    return body


async def _run(operation, *args):
    """Run a blocking sweep call off the event loop; refusals become a 409."""
    try:
        return await run_in_threadpool(operation, *args)
    except issue_sweep.SweepError as e:
        raise HTTPException(409, str(e))


@router.get("/triage-sweep", dependencies=_GATED)
async def sweep_page(request: Request):
    """The Triage Sweep page; its data comes from /api/triage-sweep."""
    from routes import templates
    from app_state import state
    return templates.TemplateResponse(request=request, name="index.html",
                                      context={"view": "sweep", "state": state})


@router.get("/api/triage-sweep", dependencies=_GATED)
async def sweep_status():
    """The last sweep: progress and a verdict per issue."""
    return await _run(issue_sweep.status)


@router.post("/api/triage-sweep", dependencies=_GATED)
async def sweep_start(request: Request):
    """Start a sweep. It only reads GitHub."""
    from main import load_config
    await _json_body(request)
    return {"sweep_id": await _run(issue_sweep.start, load_config())}


@router.post("/api/triage-sweep/cancel")
async def sweep_cancel(request: Request):
    """Stop a running sweep after its current issue."""
    await _json_body(request)
    issue_sweep.cancel()
    return {"status": "cancelling"}


@router.post("/api/triage-sweep/close", dependencies=_GATED)
async def sweep_close(request: Request):
    """Close the issues the operator selected from the named sweep."""
    from main import load_config
    body = await _json_body(request)
    ids = body.get("issue_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        raise HTTPException(400, "Select at least one issue")
    results = await _run(issue_sweep.close_selected, load_config(), str(body.get("sweep_id") or ""), ids)
    return {"results": results}
