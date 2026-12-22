"""Observational request lifetimes; never used for admission, retries or holds."""
from contextvars import ContextVar
from functools import wraps

import requests

import model_registry
import worker_activity

_CURRENT = ContextVar("worker_activity_request", default=None)
_CLOUD = {"openai", "anthropic", "google", "groq", "openrouter", "nvidia",
          "copilot", "claude_cli", "ollama_cloud"}


def _owner(task_id):
    """Freeze a scan's current subject before its next PR can replace that subject."""
    if not task_id:
        return None
    import main
    task = (getattr(main, "state", {}).get("active_tasks") or {}).get(task_id) or {}
    return task.get("subject") or (None if task_id == "PRReview" else str(task_id))


def _category(provider):
    """Classify execution location, not cost: free hosted APIs are still cloud."""
    provider = (provider or "").lower().strip()
    if model_registry.is_local_provider(provider):
        return "local"
    return "cloud" if provider in _CLOUD else "unknown"


def candidate(function):
    """Track each selected seat while its per-model lock or provider call waits."""
    @wraps(function)
    def observed(candidate, messages, tools, effective_stream, task_id, config, **kwargs):
        """Retain one seat identity across the underlying provider attempt."""
        provider, model = candidate["provider"], candidate["model"]
        if provider == "lm_pool":
            return function(candidate, messages, tools, effective_stream, task_id, config, **kwargs)
        token = worker_activity.begin(_owner(task_id), provider, model, state="waiting",
                                      category=_category(provider))
        context = _CURRENT.set((token, task_id, provider, model))
        unknown = False
        try:
            result = function(candidate, messages, tools, effective_stream, task_id, config, **kwargs)
            # A timeout ends AB's wait, not necessarily the remote request.
            unknown = isinstance(result[1], (TimeoutError, requests.Timeout, requests.ConnectionError))
            return result
        except (TimeoutError, requests.Timeout, requests.ConnectionError):
            unknown = True
            raise
        finally:
            _CURRENT.reset(context)
            worker_activity.finish(token, unknown=unknown)
    return observed


def provider(function):
    """Track actual provider-call lifetimes without counting LM pool calls twice."""
    @wraps(function)
    def observed(provider, model, api_key, base_url, messages, tools, effective_stream,
                 task_id, config, **kwargs):
        """Never put endpoint URLs, credentials or message contents into telemetry."""
        if provider == "lm_pool":
            return function(provider, model, api_key, base_url, messages, tools,
                            effective_stream, task_id, config, **kwargs)
        # Preserve the selected seat across lock waiting and the provider call.
        current = _CURRENT.get()
        reused = current is not None and current[1:] == (task_id, provider, model)
        token = current[0] if reused else worker_activity.begin(
            _owner(task_id), provider, model, category=_category(provider))
        if reused:
            worker_activity.update(token, {"state": "requesting"})
        unknown = False
        try:
            return function(provider, model, api_key, base_url, messages, tools,
                            effective_stream, task_id, config, **kwargs)
        except (TimeoutError, requests.Timeout, requests.ConnectionError):
            unknown = True
            raise
        finally:
            if not reused:
                worker_activity.finish(token, unknown=unknown)
    return observed


def pool(function):
    """Associate progress only with the exact LM call that receives its callback."""
    @wraps(function)
    def observed(task, prompt=None, response_format=None, request_scope=None, *,
                 task_id=None, on_progress=None, chat=None):
        """Legacy running means assigned; only new worker proof means executing."""
        # Bind each proof to this call's frozen owner, not a mutable scan subject.
        token = worker_activity.begin(_owner(task_id or request_scope), "lm_pool",
                                      category="local")

        def progress(info):
            """Record only this call's allowlisted progress fields."""
            worker_activity.update(token, info)
            if callable(on_progress):
                on_progress(info)

        unknown = True
        try:
            reply = function(task, prompt, response_format, request_scope, task_id=task_id,
                             on_progress=progress, chat=chat)
            unknown = not isinstance(reply, dict) or (
                reply.get("request_state") in ("running", "unknown")
                or reply.get("code") in ("dispatch_outcome_unknown", "request_running",
                                         "request_status_unavailable"))
            return reply
        finally:
            worker_activity.finish(token, unknown=unknown)
    return observed
