"""FastAPI HTTP routes exposed via an APIRouter, included by main.app (extracted from main.py)."""
# Standard modules, FastAPI, GitHub and AppBuilder PR/branch helpers.
import asyncio, fnmatch, git, json, os, re, shutil, subprocess, threading, time, traceback, uuid
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from dotenv import load_dotenv
from fastapi import Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from github import Github
from app_state import (ReviewPersistenceError, activity_feed_items, approve_pr_override,
                       mark_pr_approved, pr_approval_snapshot, pr_override_snapshot, update_pr_review)
from pr_actions import approve_pr, merge_pr
from branch_policy import parse_names as parse_branch_names
from fix_engine import _claim_issues, _release_issues
from config_store import set_autonomous_paused, normalize_provider_priority_order
import ai_spend
import fix_outcomes
import mission_control
from fastapi import APIRouter

# Router that main.app includes.
router = APIRouter()


def _model_stage_rows(config, model_options):
    """Rows for Settings -> Models & Ladders: one checkbox pattern list per stage.

    Each row carries the stage's active patterns split into the three checkbox
    groups the tab renders: ``family_boxes`` (model-family wildcards like
    "Opus*"), ``model_boxes`` (exact configured model ids) and ``custom_boxes``
    (saved patterns that are neither -- globs or models not configured yet --
    so a save round-trips every value the operator can see). ``value``/
    ``default``/``models`` remain for the ladder table and existing callers.
    """
    import stage_models
    import model_families
    rows = []
    for key, (cfg_key, default, label, help_) in stage_models.STAGES.items():
        pats = tuple(stage_models.patterns(config, key))
        family_boxes = [{"pattern": model_families.family_pattern(f), "label": f,
                         "checked": model_families.family_pattern(f) in pats or f.lower() in pats}
                        for f in model_families.FAMILIES]
        model_boxes = [{"model": m, "checked": str(m).strip().lower() in pats}
                       for m in (model_options or [])]
        _fam_pats = {fb["pattern"] for fb in family_boxes}
        _model_names = {str(m).strip().lower() for m in (model_options or [])}
        # Saved patterns that are neither a family wildcard nor a configured
        # model id (globs like "claude-opus-5*", pool tasks, unconfigured
        # models): rendered as checked boxes so saving cannot drop them.
        custom_boxes = [{"pattern": p, "checked": True} for p in pats
                        if p not in _model_names and p not in _fam_pats]
        rows.append({"stage": key, "field": f"model_stage_{key}", "label": label, "help": help_,
                     "value": ", ".join(pats),
                     "default": ", ".join(default), "models": model_options,
                     "overridden": pats != tuple(default),
                     "suited": stage_models.SUITED.get(key, ""),
                     "ladder": stage_models.ladder(config, key),
                     "family_boxes": family_boxes, "model_boxes": model_boxes,
                     "custom_boxes": custom_boxes})
    return rows


# Shared config, state, helpers and workers re-exported by main.
from log_scan import _explicit_log_level  # main re-exports only public names
from main import (
    CHAT_CONFIG_DEFAULTS,
    ConfigConflictError,
    CONFIG_DIR,
    ENV_FILE,
    STARTUP_STAMP_FILE,
    _PROVIDER_CREDIT_CB,
    _PROVIDER_CREDIT_CB_LOCK,
    _apply_closed_label,
    _chat_lock,
    _diag_origin_head,
    _diag_origin_version,
    _fetch_models_for_provider,
    _get_hub_agent_client,
    _get_provider_config,
    _ALL_SLOTS,
    _get_provider_rpm,
    _log_restart_event,
    _persist_config_key,
    _probe_client_ip,
    _provider_configured,
    _provider_credit_cb_snapshot,
    _reset_llm_semaphore,
    _schedule_check,
    _start_hub_agent,
    _task_state_lock,
    _trigger_spoke_updates,
    app,
    append_chat_message,
    check_for_updates,
    clean_repo_name,
    create_conversation,
    delete_conversation,
    get_conversation,
    get_hub_logs,
    hub_log_line_count,
    CHAT_HUB_LOG_LINES_PER_MODULE,
    get_log_path,
    get_version,
    load_chats,
    load_config,
    load_processed,
    load_update_state,
    logger,
    parse_module_repo_map,
    process_single_issue,
    rename_conversation,
    run_chat_reply,
    run_local_llm_setup,
    run_local_llm_pull,
    _ollama_models_detailed,
    _ollama_delete,
    OLLAMA_BASE_URL,
    run_scan_cycle,
    save_chats,
    update_processed,
    ProcessedStoreError,
    set_active_chat,
    state,
    templates,
    update_config,
    update_task_state,
    validate_llm_config_on_startup,
)


@router.get("/api/hub-agent/status")
async def hub_agent_status():
    """Current Hub agent connection/approval status + config (for the Settings UI badge)."""
    # Build the status from state and config.
    cfg = load_config()
    return JSONResponse({
        "status": state.get("hub_agent_status", "not_registered"),
        "connected": bool(state.get("hub_agent_connected", False)),
        "last_disconnect": state.get("hub_agent_last_disconnect", ""),
        "message": state.get("hub_agent_message", ""),
        "last_seen": state.get("hub_agent_last_seen", ""),
        "hub_ws_url": (cfg.get("HUB_WS_URL") or "").strip(),
        "hub_agent_id": (cfg.get("HUB_AGENT_ID") or "ab").strip(),
        "has_secret": bool((cfg.get("HUB_AGENT_SECRET") or "").strip()),
        "has_hub_secret": bool((cfg.get("HUB_SECRET") or "").strip()),
    })


@router.post("/api/hub-agent/reregister")
async def hub_agent_reregister():
    """Force re-onboarding: clear the stored session secret and restart the agent.

    Used after a key revoke/re-approval, or to re-trigger the pending-approval
    flow. Local setup finishes before the response; approval remains background work.
    """
    # The worker must retain admission if the HTTP await is cancelled.
    return await asyncio.to_thread(
        _run_issue_action, "hub-agent:reregister", _reregister_hub_agent,
        busy_message="Hub agent re-registration already in progress")


def _reregister_hub_agent():
    """Finish the original local stop/pause/setup workflow under its worker-owned claim."""
    try:
        # Clear the secret and stop the running client.
        _persist_config_key("HUB_AGENT_SECRET", "")
        client = _get_hub_agent_client()
        if client:
            try:
                client.stop()
            except Exception:
                pass
        # Brief pause so the old loop closes before we start a fresh one.
        time.sleep(1)
        _start_hub_agent()
        return JSONResponse({"status": "restarted", "message": "Hub agent re-registering (approve ab in the Hub WebUI)"})
    # Report any failure.
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)


# ── Auth: login / logout / first-run setup ───────────────────────────────────
# These paths are in main.py's middleware exempt list; everything else requires a
# session. Note /api/health is exempt too — the watchdog polls it to verify a
# restart, and gating it would make every restart look like a failure.

def _login_redirect_path(value: str) -> str:
    """Keep redirects local, rejecting browser-normalized separators and controls."""
    target = value.strip() if isinstance(value, str) else ""
    if (not target.startswith("/") or target.startswith("//") or "\\" in target
            or any(ord(char) < 32 or ord(char) == 127 for char in target)):
        return "/"
    return target


@router.get("/login")
async def login_page(request: Request, next: str = "", error: str = ""):
    """Show the login page (or setup, or go straight in if already signed in)."""
    # Imported here to avoid an import cycle with main.
    import auth as _a
    # No accounts yet: go to first-run setup.
    if not _a.any_users():
        return RedirectResponse("/setup-admin", status_code=303)
    # Already signed in: go on.
    if _a.verify_session(request.cookies.get(_a.SESSION_COOKIE) or ""):
        return RedirectResponse(_login_redirect_path(next), status_code=303)
    # Show the login form.
    return templates.TemplateResponse(request=request, name="login.html", context={
        "setup_mode": False, "error": error, "next_url": _login_redirect_path(next),
        "min_len": _a.MIN_PASSWORD_LEN})


@router.post("/login")
async def login_submit(request: Request):
    """Check the login form; on success set the session cookie and redirect."""
    # Imported here to avoid an import cycle with main.
    import auth as _a
    # Read the submitted form.
    form = await request.form()
    username = (form.get("username") or "").strip()
    password = form.get("password") or ""
    nxt = _login_redirect_path(form.get("next"))
    # Where the request came from, for the logs.
    src = (request.client.host if request.client else "?")
    # Wrong user or password: log it, report it, and show the form again.
    session_token = await asyncio.to_thread(_a.authenticate_session, username, password)
    if not session_token:
        logger.warning("auth: failed login for %r from %s", username, src)
        # Relay to the hub's threat monitor so repeat attempts against THIS
        # box count toward the same brute-force threshold/NSG block as the
        # hub's own /login (best-effort telemetry; never gates the response).
        try:
            client = _get_hub_agent_client()
            if client is not None:
                client.report_login_failure(_probe_client_ip(request), username)
        except Exception:  # noqa: BLE001 — telemetry must never break login
            logger.debug("login failure report failed", exc_info=True)
        return templates.TemplateResponse(
            request=request, name="login.html", status_code=401,
            context={"setup_mode": False, "error": "Invalid username or password.",
                     "next_url": nxt, "min_len": _a.MIN_PASSWORD_LEN})
    # Success: set the session cookie and redirect.
    logger.info("auth: %r signed in from %s", username, src)
    resp = RedirectResponse(nxt, status_code=303)
    resp.set_cookie(_a.SESSION_COOKIE, session_token,
                    max_age=_a.SESSION_TTL_S, httponly=True, samesite="lax",
                    secure=request.url.scheme == "https", path="/")
    return resp


@router.get("/logout")
async def logout(request: Request):
    """Clear the session cookie and go back to the login page."""
    resp = RedirectResponse("/login", status_code=303)
    import auth as _a
    resp.delete_cookie(_a.SESSION_COOKIE, path="/")
    return resp


@router.get("/setup-admin")
async def setup_admin_page(request: Request, error: str = ""):
    """First-run account creation. 404s once ANY account exists, so it is a
    one-shot bootstrap rather than a permanent unauthenticated endpoint."""
    # Imported here to avoid an import cycle with main.
    import auth as _a
    # Only available before the first account exists.
    if _a.any_users():
        raise HTTPException(status_code=404, detail="Setup already completed")
    # Show the form in setup mode.
    return templates.TemplateResponse(request=request, name="login.html", context={
        "setup_mode": True, "error": error, "next_url": "",
        "min_len": _a.MIN_PASSWORD_LEN})


@router.post("/setup-admin")
async def setup_admin_submit(request: Request):
    """Create the first admin account from the setup form."""
    # Imported here to avoid an import cycle with main.
    import auth as _a
    # Only available before the first account exists.
    if _a.any_users():
        raise HTTPException(status_code=404, detail="Setup already completed")
    # Read the submitted form.
    form = await request.form()
    username = (form.get("username") or "").strip()
    p1, p2 = form.get("password") or "", form.get("password2") or ""

    def _again(msg):
        """Show the setup form again with an error."""
        return templates.TemplateResponse(
            request=request, name="login.html", status_code=400,
            context={"setup_mode": True, "error": msg, "next_url": "",
                     "min_len": _a.MIN_PASSWORD_LEN})

    # Passwords must match and the account must be valid.
    if p1 != p2:
        return _again("Passwords do not match.")
    ok, msg, session_token = await asyncio.to_thread(
        _a.create_first_user_and_issue_session, username, p1)
    if not ok:
        if msg == "Setup already completed.":
            raise HTTPException(status_code=404, detail="Setup already completed")
        return _again(msg)
    # Log the new account, then sign the user in.
    logger.warning("auth: FIRST ACCOUNT %r created from %s — setup is now closed.",
                   username, request.client.host if request.client else "?")
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(_a.SESSION_COOKIE, session_token,
                    max_age=_a.SESSION_TTL_S, httponly=True, samesite="lax",
                    secure=request.url.scheme == "https", path="/")
    return resp


# ── Auth: Azure Entra ID (OIDC) single sign-on ──────────────────────────────
# These three endpoints are in main.py's middleware exempt list (a user has no
# session yet while signing in). /setup/oidc-config requires a session (admin).

def _sso_error_page(message: str, status: int = 400):
    """A styled HTML page for an SSO failure (browsers land here mid-redirect,
    so a JSON body would be unreadable)."""
    # Escape the message so it cannot inject HTML.
    from fastapi.responses import HTMLResponse
    safe = (message or "Single sign-on failed.").replace("<", "&lt;").replace(">", "&gt;")
    # A simple page with the error and a link back to login.
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Sign-in failed — AppBuilder</title><script src="https://cdn.tailwindcss.com"></script>
<style>body{{background:#0f172a}}.card{{background:#fff;border-radius:.75rem;
box-shadow:0 20px 45px rgba(0,0,0,.35)}}.btn{{background:#01A982}}.btn:hover{{background:#018f6f}}</style>
</head><body class="min-h-screen flex items-center justify-center p-6">
<div class="card w-full max-w-md p-8">
<h1 class="text-xl font-bold text-[#263040] mb-2">Sign-in failed</h1>
<div class="mb-5 p-3 rounded-lg bg-red-50 border border-red-200 text-sm text-red-700">{safe}</div>
<a href="/login" class="btn inline-block py-2 px-4 rounded-lg text-white font-bold text-sm">Back to sign in</a>
</div></body></html>"""
    return HTMLResponse(content=html, status_code=status)


@router.get("/auth/oidc/enabled")
async def oidc_enabled():
    """Cheap probe the login page uses to decide whether to show the Microsoft
    button. ``ready`` means enough is configured for a login to succeed."""
    # Report whether SSO is on and fully configured.
    import oidc as _o
    cfg = _o.get_oidc_config()
    return {"enabled": bool(cfg.enabled and cfg.ready)}


@router.get("/auth/oidc/login")
async def oidc_login(request: Request):
    """Mint PKCE + state + nonce, stash them in a signed cookie, and redirect the
    browser to Entra's authorize endpoint."""
    # Imported here to keep oidc optional.
    import oidc as _o
    cfg = _o.get_oidc_config()
    # SSO must be on and configured.
    if not (cfg.enabled and cfg.ready):
        return _sso_error_page("Microsoft sign-in is not configured on this server.")
    # Look up Entra's endpoints and build the sign-in URL with new PKCE values.
    try:
        doc = await _o.discover(cfg)
        state, nonce, verifier, challenge = _o.new_pkce()
        url = _o.authorize_url(cfg, doc, state, nonce, challenge)
    except Exception as e:  # noqa: BLE001
        logger.exception("oidc: could not start login")
        return _sso_error_page(f"Could not start Microsoft sign-in: {e}", status=502)
    # Save the PKCE values in a signed cookie and redirect.
    resp = RedirectResponse(url, status_code=303)
    resp.set_cookie(_o.STATE_COOKIE, _o.sign_state_cookie(state, nonce, verifier),
                    max_age=_o._STATE_TTL_S, httponly=True, samesite="lax",
                    secure=request.url.scheme == "https", path="/")
    return resp


@router.get("/auth/oidc/callback")
async def oidc_callback(request: Request, code: str = "", state: str = "",
                        error: str = "", error_description: str = ""):
    """Validate the state cookie, exchange the code, verify the id-token, enforce
    the optional group gate, provision the user, and open a session."""
    # Imported here to keep oidc optional; Entra may report an error directly.
    import oidc as _o
    if error:
        return _sso_error_page(f"Microsoft returned an error: {error_description or error}")
    # SSO must be on and configured.
    cfg = _o.get_oidc_config()
    if not (cfg.enabled and cfg.ready):
        return _sso_error_page("Microsoft sign-in is not configured on this server.")
    # The state cookie must be valid and match the returned state.
    cookie = request.cookies.get(_o.STATE_COOKIE) or ""
    parsed = _o.verify_state_cookie(cookie)
    if not parsed:
        return _sso_error_page("Sign-in expired or the state was tampered with. "
                               "Please try again.")
    exp_state, nonce, verifier = parsed
    if not code or not _o.hmac_eq(state, exp_state):
        return _sso_error_page("State mismatch — sign-in cannot be trusted. Please try again.")
    # Exchange the code, verify the id-token, check the group, and get the user.
    try:
        doc = await _o.discover(cfg)
        tokens = await _o.exchange_code(cfg, doc, code, verifier)
        id_token = tokens.get("id_token")
        if not id_token:
            raise _o.OidcError("token response had no id_token")
        jwks = await _o.fetch_jwks(doc.get("jwks_uri"))
        claims = _o.verify_id_token(cfg, id_token, nonce, jwks)
        _o.enforce_allowed_group(cfg.allowed_group, _o.extract_member_groups(claims))
        username, session_token = await asyncio.to_thread(
            _o.provision_entra_user_and_issue_session, claims)
    except _o.OidcError as e:
        logger.warning("oidc: login rejected — %s", e)
        return _sso_error_page(str(e), status=403)
    except Exception as e:  # noqa: BLE001
        logger.exception("oidc: callback failed")
        return _sso_error_page(f"Microsoft sign-in failed: {e}", status=502)
    # Use only the token signed in the account-store provisioning transaction.
    import auth as _a
    src = (request.client.host if request.client else "?")
    logger.info("auth: %r signed in via Entra from %s", username, src)
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(_a.SESSION_COOKIE, session_token,
                    max_age=_a.SESSION_TTL_S, httponly=True, samesite="lax",
                    secure=request.url.scheme == "https", path="/")
    resp.delete_cookie(_o.STATE_COOKIE, path="/")
    return resp


@router.get("/setup/oidc-config")
async def oidc_config_get():
    """Return the stored OIDC config (secret redacted) for the Settings UI."""
    # Load the stored settings, hide the secret, and add the ready flag.
    import oidc as _o
    cfg = _o.get_oidc_config()
    try:
        from config_store import load_config
        stored = (load_config() or {}).get("oidc", {}) or {}
    except Exception:  # noqa: BLE001
        stored = {}
    out = _o.redact_config(stored)
    out["ready"] = bool(cfg.ready)
    return out


@router.get("/setup/oidc/groups")
async def oidc_groups_list():
    """List the tenant's Entra groups (id + displayName) for the allowed-group
    picker, so an admin chooses a group by NAME instead of pasting a GUID.

    ``allowed_group`` only ever matches group OBJECT IDs, so hand-entry is the
    main way to lock every user out of AppBuilder; the picker removes that.
    Degrades to ``{groups: [], warning}`` rather than erroring so the UI can
    fall back to manual entry. Behind the normal session gate (``/setup/*`` is
    not in the auth-exempt list)."""
    # Need tenant, client and a credential before calling Graph.
    import oidc as _o
    cfg = _o.get_oidc_config()
    if not (cfg.tenant_id and cfg.client_id):
        return {"groups": [],
                "warning": "Set the tenant ID and client ID first, then save."}
    if not cfg.has_credential:
        return {"groups": [],
                "warning": "Set a client secret or certificate first, then save."}

    def _friendly(msg: str) -> str:
        """Turn a Graph error into a helpful hint for the admin."""
        low = msg.lower()
        if ("authorization_requestdenied" in low or "insufficient privileges" in low
                or " 403" in low):
            return ("The app registration is missing the Microsoft Graph "
                    "Group.Read.All (Application) permission with admin consent "
                    "— add it under API permissions, grant admin consent, then "
                    "retry. You can still type the group object ID by hand. "
                    "(raw: " + msg[:160] + ")")
        if " 401" in low or "invalid_client" in low:
            return ("Entra rejected the app token — check the client secret, or "
                    "that the certificate is uploaded and its thumbprint "
                    "matches. (raw: " + msg[:160] + ")")
        return msg

    # Fetch the groups sorted by name; errors become a warning.
    try:
        groups = await _o.fetch_directory_groups(cfg)
        groups.sort(key=lambda g: (g.get("displayName") or "").lower())
        return {"groups": groups}
    except _o.OidcError as e:
        return {"groups": [], "warning": _friendly(str(e))}
    except Exception as e:  # noqa: BLE001
        logger.exception("oidc: could not list directory groups")
        return {"groups": [], "warning": _friendly(str(e))}


@router.post("/setup/oidc-config")
async def oidc_config_set(request: Request):
    """Persist the operator-editable OIDC config from the Settings UI."""
    # Read the JSON body (empty if invalid).
    import oidc as _o
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    # Save it and return the stored copy.
    try:
        stored = await asyncio.to_thread(_o.save_oidc_config, body or {})
    except Exception as e:  # noqa: BLE001
        logger.exception("oidc: could not save config")
        return {"status": "error", "message": str(e)}
    return {"status": "ok", "config": stored}


# ── Auth: account management (every account is an admin) ─────────────────────

@router.get("/api/auth/users")
async def auth_list_users():
    """List the accounts."""
    import auth as _a
    return {"users": _a.list_users()}


@router.post("/api/auth/users")
async def auth_create_user(request: Request):
    """Create an account from the JSON body."""
    import auth as _a
    data = await request.json()
    try:
        ok, msg = await asyncio.to_thread(
            _a.create_user_for_actor,
            (data.get("username") or "").strip(), data.get("password") or "",
            request.cookies.get(_a.SESSION_COOKIE) or "")
    except _a.SessionExpiredError:
        response = JSONResponse(
            {"status": "error", "message": "Session expired; sign in again."},
            status_code=401)
        response.delete_cookie(_a.SESSION_COOKIE, path="/")
        return response
    return {"status": "ok" if ok else "error", "message": msg}


@router.post("/api/auth/password")
async def auth_set_password(request: Request):
    """Change an account's password."""
    import auth as _a
    data = await request.json()
    try:
        ok, msg, session_token = await asyncio.to_thread(
            _a.set_password_and_issue_actor_session,
            (data.get("username") or "").strip(), data.get("password") or "",
            request.cookies.get(_a.SESSION_COOKIE) or "")
    except _a.SessionExpiredError:
        response = JSONResponse(
            {"status": "error", "message": "Session expired; sign in again."},
            status_code=401)
        response.delete_cookie(_a.SESSION_COOKIE, path="/")
        return response
    result = {"status": "ok" if ok else "error", "message": msg}
    # Mutation and caller refresh shared a lock; no later key lookup can revive a stale cookie.
    if ok and session_token:
        result_response = JSONResponse(result)
        result_response.set_cookie(
            _a.SESSION_COOKIE, session_token, max_age=_a.SESSION_TTL_S,
            httponly=True, samesite="lax", secure=request.url.scheme == "https", path="/")
        return result_response
    return result


@router.post("/api/auth/users/delete")
async def auth_delete_user(request: Request):
    """Delete an account (but not your own)."""
    import auth as _a
    # Read the requested target; the mutation validates the original cookie atomically.
    data = await request.json()
    username = (data.get("username") or "").strip()
    try:
        ok, msg, session_token = await asyncio.to_thread(
            _a.delete_user_and_issue_actor_session, username,
            request.cookies.get(_a.SESSION_COOKIE) or "")
    except _a.SessionExpiredError:
        response = JSONResponse(
            {"status": "error", "message": "Session expired; sign in again."},
            status_code=401)
        response.delete_cookie(_a.SESSION_COOKIE, path="/")
        return response
    result = {"status": "ok" if ok else "error", "message": msg}
    # Deletion and caller refresh share a lock; self/final-user checks are in that transaction.
    if ok and session_token:
        result_response = JSONResponse(result)
        result_response.set_cookie(
            _a.SESSION_COOKIE, session_token, max_age=_a.SESSION_TTL_S,
            httponly=True, samesite="lax", secure=request.url.scheme == "https", path="/")
        return result_response
    return result


@router.get("/api/health")
async def health_check():
    """Heartbeat endpoint for the watchdog service."""
    return {"status": "ok"}


@router.get("/api/hub-health-check")
async def hub_health_check_last():
    """Dashboard payload from the last hub health review: findings, filed issues, host
    gauges, worst routes/commands, status, schedule and recent history."""
    import health_check as _hc
    from main import load_config
    return _hc.dashboard(load_config())


@router.get("/health")
async def health_dashboard_page(request: Request):
    return templates.TemplateResponse(request=request, name="index.html", context={"view": "health", "state": state})


@router.post("/api/hub-health-check")
async def hub_health_check_run():
    """Run the hub health review now (ignores the interval) and file issues."""
    import health_check as _hc
    from main import load_config
    import threading
    threading.Thread(target=_hc.scan_health, args=(load_config(), True), daemon=True).start()
    return {"status": "started"}


@router.post("/api/llm/diag")
async def llm_diag_run(request: Request):
    """Dry-run the model picker for every requirement preset and report which
    endpoint it would choose, and why every other one is an alternative or
    excluded — WITHOUT spending a token.

    Routing is capability/cost-aware over the enumerated endpoint set (the 8
    provider slots are gone), so "can slot N answer a prompt" is no longer the
    useful question. This reports, purely, the ranked resolution the live picker
    (model_selection.select_model) produces for each preset — the same inputs,
    no network calls — making real routing legible and auditable for free.

    Body (all optional): ``preset`` (restrict to one preset label; default all),
    ``overrides`` (dict of LlmRequirements field overrides applied to every
    preset — lets the UI build a custom requirement set).

    Free and fast (the picker is pure), but still run off-thread since
    _enumerate_candidates reads config/live env.
    """
    # Read the optional preset and overrides from the body.
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 — body is optional
        body = {}
    body = body or {}
    preset = body.get("preset") or None
    overrides = body.get("overrides") if isinstance(body.get("overrides"), dict) else None
    # Run the dry-run off the event loop and summarise how many presets resolved.
    try:
        from main import llm_diag  # re-exported from llm_client
        started = time.time()
        report = await asyncio.to_thread(llm_diag, preset=preset, overrides=overrides)
        presets = report.get("presets") or []
        resolved = sum(1 for p in presets if p.get("selected"))
        return {
            "presets": presets,
            "candidate_count": report.get("candidate_count", 0),
            "summary": {"resolved": resolved, "total": len(presets),
                        "candidates": report.get("candidate_count", 0),
                        "elapsed_ms": int((time.time() - started) * 1000)},
        }
    except Exception as e:  # noqa: BLE001 — a diag must report, never 500
        logger.error(f"llm_diag failed: {e}")
        return JSONResponse(status_code=200,
                            content={"presets": [], "summary": None, "error": str(e)[:400]})


# Serializes Stop/Resume toggles, so each one flips the state the previous one committed.
_pause_toggle_lock = threading.Lock()


def _toggle_pause_committed():
    """Flip the pause state: commit the flag to disk first, then publish it in memory.

    Runs in a worker thread. If the save raises, the in-memory state is left unchanged,
    so the pause chip never shows a state that a restart would lose.
    """
    with _pause_toggle_lock:
        desired = not state["paused"]
        set_autonomous_paused(desired)
        state["paused"] = desired
        return desired


@router.post("/api/toggle-pause")
async def toggle_pause():
    """Pause or resume AppBuilder's automatic work."""
    try:
        paused = await asyncio.to_thread(_toggle_pause_committed)
    except Exception as e:  # noqa: BLE001 — a failed save must answer, not silently succeed
        logger.error(f"AppBuilder could not save the pause state; it is unchanged: {e}")
        raise HTTPException(status_code=500, detail="Could not save the pause state. It is unchanged; try again.")
    logger.info(f"AppBuilder autonomous operations {'PAUSED' if paused else 'RESUMED'}")
    return {"status": "success", "paused": paused}


@router.post("/api/toggle-blackout")
async def toggle_blackout():
    """Turn blackout (triage-only) mode on or off."""
    state["blackout"] = not state.get("blackout", False)
    logger.info(f"AppBuilder blackout mode {'ON (triage only)' if state['blackout'] else 'OFF (fixes resumed)'}")
    return {"status": "success", "blackout": state["blackout"]}


@router.get("/api/pr-review/override-preview")
async def pr_review_override_preview(repo: str, number: int):
    """Return the reviewed findings and identity for a human override."""
    import pr_override_gate
    config = await asyncio.to_thread(load_config)
    if config.get("pr_review_human_override_enabled") is not True:
        raise HTTPException(403, "Human review overrides are disabled")

    def snapshot():
        """Read a settled review while new review and fix work is excluded."""
        with pr_override_gate.claim(repo, number):
            if not pr_override_gate.settled(repo, number):
                raise HTTPException(409, "Review or fix work is unresolved")
            return pr_override_snapshot(repo, number)

    try:
        preview = await asyncio.to_thread(snapshot)
    except pr_override_gate.OverrideBusy as exc:
        raise HTTPException(409, "A review or fix is in progress") from exc
    if not preview:
        raise HTTPException(409, "No current review is available to override")
    return preview


@router.post("/api/pr-review/override")
async def pr_review_override(request: Request):
    """Record an explicit, head-bound human override without merging the PR."""
    import auth
    import pr_override_gate
    # Validate the explicit decision against the review shown to the operator.
    config = await asyncio.to_thread(load_config)
    if config.get("pr_review_human_override_enabled") is not True:
        raise HTTPException(403, "Human review overrides are disabled")
    data = await request.json()
    if not isinstance(data, dict):
        raise HTTPException(400, "Invalid override request")
    repo, head = data.get("repo"), data.get("head")
    fingerprint, reason = data.get("fingerprint"), data.get("reason")
    actor = getattr(request.state, "user", None)
    if (not isinstance(repo, str) or not repo.strip()
            or not isinstance(data.get("number"), int) or isinstance(data.get("number"), bool)
            or data["number"] <= 0 or not isinstance(head, str) or not head
            or not isinstance(fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", fingerprint)
            or not isinstance(reason, str) or not reason.strip() or len(reason) > 2000
            or not isinstance(actor, str) or not actor or data.get("confirmed") is not True):
        raise HTTPException(400, "A reviewed head, confirmation and reason are required")
    number, repo, reason = data["number"], repo.strip(), reason.strip()
    token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN", "")
    if not token:
        raise HTTPException(400, "No GitHub token configured")
    cookie = request.cookies.get(auth.SESSION_COOKIE) or ""

    def grant():
        """Audit and grant the decision while review and fix work is excluded."""
        import pr_panel_receipts
        with pr_override_gate.claim(repo, number):
            if not pr_override_gate.settled(repo, number):
                raise HTTPException(409, "Review or fix work is unresolved")
            preview = pr_override_snapshot(repo, number)
            if not preview or preview["fingerprint"] != fingerprint or preview["review"]["head"] != head:
                raise HTTPException(409, "The review changed; refresh and review it again")
            pr = Github(token).get_repo(repo).get_pull(number)
            identity = preview["review"].get("review_identity")
            if (getattr(getattr(pr, "head", None), "sha", None) != head or pr.state != "open" or pr.merged
                    or not identity or pr_panel_receipts.identity(pr, head) != identity):
                raise HTTPException(409, "The PR changed; refresh and review it again")
            audit_data = json.dumps({"head": head, "operator": actor, "reason": reason,
                                     "review_fingerprint": fingerprint}, ensure_ascii=True).replace("`", "\\u0060")
            pr.create_issue_comment(
                "Human review override requested via AppBuilder (not a merge or automated approval):\n\n"
                "```json\n%s\n```" % audit_data)
            if auth.verify_session(cookie) != actor:
                raise HTTPException(401, "Session expired; sign in again")
            if load_config().get("pr_review_human_override_enabled") is not True:
                raise HTTPException(403, "Human review overrides are disabled")
            if not approve_pr_override(repo, number, head=head, fingerprint=fingerprint,
                                       actor=actor, reason=reason):
                raise HTTPException(409, "The review changed; refresh and review it again")

    try:
        await asyncio.to_thread(grant)
    except pr_override_gate.OverrideBusy as exc:
        raise HTTPException(409, "A review or fix is in progress") from exc
    except ReviewPersistenceError as exc:
        raise HTTPException(503, "Override could not be saved") from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("pr_review: override audit failed for %s #%s", repo, number)
        raise HTTPException(502, "Could not record override on GitHub") from exc
    logger.info("pr_review: human override recorded for %s #%s by %s", repo, number, actor)
    return {"status": "success", "message": "Override recorded. Merge separately."}


@router.post("/api/pr-review/approve")
async def pr_review_approve(request: Request):
    """Human 'Approve' for a pre-reviewed PR (from the PRs Reviewed list). Adds a
    'ab-approved' label + an approval comment and flags it in state. Does
    NOT merge — the human merges/pulls after. This is the human-click path;
    the ONLY other caller of approve_pr is feature auto-drive's own narrow,
    opt-in auto-merge exception (pr_review._maybe_auto_merge — see that
    module's docstring), which never touches human-authored PRs."""
    # Read the repo and PR number.
    try:
        data = await request.json()
        repo_name = (data.get("repo") or "").strip()
        number = int(data.get("number"))
        rendered_head = data.get("head")
    except Exception:
        return JSONResponse(status_code=400, content={"status": "error", "message": "repo + number required"})
    # The click authorizes exactly the head displayed, not a later review.
    expected_head = (await asyncio.to_thread(pr_approval_snapshot, repo_name, number))["head"]
    if (not isinstance(rendered_head, str) or not rendered_head.strip() or
            rendered_head != expected_head):
        return JSONResponse(status_code=409, content={"status": "error", "needs_approval": True,
                            "head_moved": True,
                            "message": "The displayed review is stale or missing; refresh and review again."})
    # Need a GitHub token.
    config = load_config()
    token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN", "")
    if not token:
        return JSONResponse(status_code=400, content={"status": "error", "message": "No GitHub token configured"})

    def _do_approve():
        # Shared with feature auto-drive's auto-merge path (pr_review.py) —
        # see pr_actions.py's module docstring for why there is exactly one
        # approve implementation, not two.
        """Approve the PR on GitHub."""
        _, pr = approve_pr(Github(token), repo_name, number, actor="human")
        return getattr(getattr(pr, "head", None), "sha", None)

    # Approve off the event loop, then record and log it.
    try:
        # PyGithub is synchronous — every call in _do_approve is a blocking
        # HTTP request to the GitHub API. Running it inline on this coroutine
        # blocked the ENTIRE app (uvicorn runs single-process/single-event-
        # loop, no workers=) for however long GitHub took to respond — same
        # class of bug as hub_logs_raw's request_sync. A slow GitHub response
        # (or a client-side timeout mid-stall) surfaced as a network failure
        # ("TypeError: Load failed" in Safari) rather than a slow success.
        github_head = await asyncio.get_event_loop().run_in_executor(None, _do_approve)
        if github_head != expected_head:
            await asyncio.to_thread(mark_pr_approved, repo_name, number, False,
                                    expected_head=expected_head)
            return JSONResponse(status_code=409, content={"status": "error", "needs_approval": True,
                                "head_moved": True,
                                "message": "The PR head changed; review and approve again."})
        if not await asyncio.to_thread(mark_pr_approved, repo_name, number, True,
                                       expected_head=expected_head):
            return JSONResponse(status_code=409, content={"status": "error", "needs_approval": True,
                                "head_moved": True,
                                "message": "The review or PR head changed; review and approve again."})
        logger.info("pr_review: %s #%s APPROVED via UI", repo_name, number)
        return {"status": "success", "repo": repo_name, "number": number}
    except ReviewPersistenceError:
        logger.warning("pr_review approve deferred for %s#%s: review storage unavailable", repo_name, number)
        return JSONResponse(status_code=503, content={"status": "error",
                            "message": "Approval could not be saved: review storage unavailable. Try again."})
    # Report any failure.
    except Exception as e:  # noqa: BLE001
        logger.error("pr_review approve failed for %s#%s: %s", repo_name, number, e)
        return JSONResponse(status_code=500, content={"status": "error", "message": str(e)})


@router.post("/api/pr-review/merge")
async def pr_review_merge(request: Request):
    """Human 'Merge to Main' for a reviewed PR — merges it on GitHub now (the
    human's explicit action from the UI). This is the human-click path; the
    ONLY other caller of merge_pr is feature auto-drive's own narrow, opt-in
    auto-merge exception (pr_review._maybe_auto_merge — see that module's
    docstring), which never touches human-authored PRs and still goes
    through this SAME "must be Approved first" guard, not around it. Returns
    the GitHub error if the PR isn't mergeable (conflicts / required checks)."""
    # Read the repo and PR number.
    try:
        data = await request.json()
        repo_name = (data.get("repo") or "").strip()
        number = int(data.get("number"))
    except Exception:
        return JSONResponse(status_code=400, content={"status": "error", "message": "repo + number required"})
    # Need a GitHub token.
    config = load_config()
    token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN", "")
    if not token:
        return JSONResponse(status_code=400, content={"status": "error", "message": "No GitHub token configured"})

    def _do_merge():
        # Shared with feature auto-drive's auto-merge path — see pr_actions.py.
        """Merge the PR on GitHub and return (status code, result)."""
        return merge_pr(Github(token), repo_name, number)

    # Merge off the event loop and pass GitHub's answer back.
    try:
        # See pr_review_approve's identical note: PyGithub is synchronous, so
        # every call inside _do_merge blocks — offload it so a slow GitHub
        # response can't stall the whole app.
        status_code, content = await asyncio.get_event_loop().run_in_executor(None, _do_merge)
        return content if status_code == 200 else JSONResponse(status_code=status_code, content=content)
    # Report any failure.
    except Exception as e:  # noqa: BLE001
        logger.error("pr_review merge failed for %s#%s: %s", repo_name, number, e)
        return JSONResponse(status_code=500, content={"status": "error", "message": str(e)})


@router.post("/api/pr-review/deny")
async def pr_review_deny(request: Request):
    """Human 'Deny' for a reviewed PR — closes it on GitHub (no merge) + labels it
    'ab-denied' + a comment, and flags it DENIED in the list (kept, badged).
    Only a human denies; AppBuilder never does."""
    # Read the repo and PR number.
    try:
        data = await request.json()
        repo_name = (data.get("repo") or "").strip()
        number = int(data.get("number"))
    except Exception:
        return JSONResponse(status_code=400, content={"status": "error", "message": "repo + number required"})
    # Need a GitHub token.
    config = load_config()
    token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN", "")
    if not token:
        return JSONResponse(status_code=400, content={"status": "error", "message": "No GitHub token configured"})

    def _do_deny():
        """Label, comment on and close the PR."""
        # Fetch the PR.
        gh = Github(token)
        repo = gh.get_repo(repo_name)
        pr = repo.get_pull(number)
        # Make sure the denied label exists, then add it.
        label = "ab-denied"
        try:
            repo.get_label(label)
        except Exception:
            try:
                repo.create_label(label, "B60205")
            except Exception:
                pass
        try:
            pr.add_to_labels(label)
        except Exception:
            pass
        # Leave a comment saying why.
        try:
            pr.create_issue_comment("⛔ **Denied** via AppBuilder (human review) — closing without merge.")
        except Exception:
            pass
        # Close it if still open.
        if not pr.merged and pr.state == "open":
            pr.edit(state="closed")

    # Deny off the event loop, then record and log it.
    try:
        # See pr_review_approve's identical note: PyGithub is synchronous, so
        # every call inside _do_deny blocks — offload it so a slow GitHub
        # response can't stall the whole app.
        await asyncio.get_event_loop().run_in_executor(None, _do_deny)
        update_pr_review(repo_name, number, denied=True)
        logger.info("pr_review: %s #%s DENIED via UI", repo_name, number)
        return {"status": "success", "repo": repo_name, "number": number}
    # Report any failure.
    except Exception as e:  # noqa: BLE001
        logger.error("pr_review deny failed for %s#%s: %s", repo_name, number, e)
        return JSONResponse(status_code=500, content={"status": "error", "message": str(e)})


# ---------------------------------------------------------------------------
# Branch promotion (dev -> qa -> main), driven from the Release Management view.
#
# These endpoints only ever DISPATCH .github/workflows/promote.yml, which
# prepares a `promote/<src>-to-<tgt>` branch and OPENS a pull request. Nothing
# here merges, and nothing here pushes to a branch: the repo owner still
# reviews and merges every promotion PR. (AppBuilder's unattended auto-merge
# is a separate, opt-in path gated on `feature_automerge_target_branches` in
# pr_review._automerge_decision -- untouched by this feature.)
#
# PROMOTE_ROUTES is the allowlist. It is checked here as well as in promote.yml
# because AppBuilder's token is the repo owner's PAT and bypasses GitHub
# rulesets -- server-side validation is the enforcement, not a convenience.
# ---------------------------------------------------------------------------

# (source, target) -> is this the qa-skipping override?
PROMOTE_ROUTES = {
    ("dev", "qa"): False,
    ("qa", "main"): False,
    ("dev", "main"): True,   # override: skips qa, still only opens a PR
}

#: Sentinel repo value meaning "every promotable repo". Deliberately not a
#: valid GitHub name (no slash), so it can never collide with a real repo and
#: cannot be mistaken for one by clean_repo_name().
PROMOTE_ALL = "__all__"


def _promotable_repos(cfg):
    """(repos, default) — the repos the promotion controls may target.

    Shared by the GET and the POST so the list the user picked from is exactly
    the list a fan-out dispatches to; two copies of this would drift and the
    'All' button would silently cover a different set than the dropdown showed.
    """
    # Monitored repos, cleaned and sorted.
    from github_ops import get_monitored_repos
    repos = sorted({clean_repo_name(r) for r in (get_monitored_repos(cfg) or []) if r})
    # Add AppBuilder's own repo if known.
    try:
        from main import resolve_self_diagnosis_repo
        self_repo = clean_repo_name(resolve_self_diagnosis_repo(cfg) or "")
    except Exception:  # noqa: BLE001
        self_repo = ""
    if self_repo and self_repo not in repos:
        repos.append(self_repo)
    return repos, self_repo


@router.get("/api/promote/repos")
async def promote_repos():
    """Repos the promotion buttons can target: everything AppBuilder already
    monitors, plus its own self-diagnosis repo.

    The default is the "all repos" sentinel — promotions are normally run
    across the whole platform, and defaulting to a single repo made the common
    case a per-repo chore that is easy to do half of."""
    # Return the repos with "all" as the default.
    try:
        cfg = load_config()
        repos, self_repo = _promotable_repos(cfg)
        return {"status": "success", "repos": repos, "self_repo": self_repo,
                "all_value": PROMOTE_ALL, "default": PROMOTE_ALL}
    # Report any failure.
    except Exception as e:  # noqa: BLE001
        logger.error("promote: could not list repos: %s", e)
        return JSONResponse(status_code=500, content={"status": "error", "message": str(e)})


@router.post("/api/promote")
async def promote_branch(request: Request):
    """Dispatch promote.yml for one repo to OPEN a promotion PR.

    Body: {repo, source, target}. `repo` may be the PROMOTE_ALL sentinel to
    fan out across every promotable repo. Only the three routes in
    PROMOTE_ROUTES are accepted; anything else is a 400 rather than a dispatch,
    so this endpoint can never be used to aim an arbitrary branch at main.
    """
    # Read the repo, source and target.
    try:
        data = await request.json()
        raw_repo = (data.get("repo") or "").strip()
        source = (data.get("source") or "").strip().lower()
        target = (data.get("target") or "").strip().lower()
    except Exception:
        return JSONResponse(status_code=400,
                            content={"status": "error", "message": "repo + source + target required"})

    # "all" means every promotable repo.
    is_all = raw_repo == PROMOTE_ALL
    repo_name = "" if is_all else clean_repo_name(raw_repo)

    # Need a repo, and the route must be on the allowlist.
    if not is_all and not repo_name:
        return JSONResponse(status_code=400, content={"status": "error", "message": "No repository selected"})
    if (source, target) not in PROMOTE_ROUTES:
        allowed = ", ".join(f"{s} -> {t}" for s, t in PROMOTE_ROUTES)
        return JSONResponse(status_code=400, content={
            "status": "error",
            "message": f"'{source} -> {target}' is not a permitted promotion route (allowed: {allowed})"})

    # Is this the qa-skipping override?
    is_override = PROMOTE_ROUTES[(source, target)]

    # Need a GitHub token.
    config = load_config()
    token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN", "")
    if not token:
        return JSONResponse(status_code=400, content={"status": "error", "message": "No GitHub token configured"})

    # The repos to dispatch to.
    if is_all:
        targets, _ = _promotable_repos(config)
        if not targets:
            return JSONResponse(status_code=400, content={
                "status": "error", "message": "No repositories are configured to promote"})
    else:
        targets = [repo_name]

    def _do_dispatch(repo_name):
        """Start promote.yml on one repo and return the workflow's URL."""
        # Find the promote workflow.
        repo = Github(token).get_repo(repo_name)
        wf = repo.get_workflow("promote.yml")
        # workflow_dispatch always runs the workflow file as it exists on the
        # ref it is dispatched from; the promotion logic lives on the default
        # branch, which is also what promote.yml's concurrency note assumes.
        ref = repo.default_branch
        # Send `target` ONLY for the override. promote.yml in the sibling repos
        # still has just the `source` input, and GitHub rejects a dispatch that
        # carries an input the workflow does not declare -- so always sending
        # `target` would break the ordinary dev->qa / qa->main buttons on every
        # repo except this one. Omitting it reproduces the historical call
        # exactly, and those repos keep working; dev->main is the only route
        # that genuinely requires the newer workflow.
        #
        # NOTE: promote_ops.dispatch_promote_workflow is the byte-for-byte twin
        # of this block for the scheduled-promotion path (it cannot reuse this
        # nested closure). Keep the two in lockstep -- both are covered by tests
        # (test_promote_routes.py here, test_promote_ops.py there).
        inputs = {"source": source}
        if is_override:
            inputs["target"] = target
        ok = wf.create_dispatch(ref, inputs)
        # PyGithub returns False rather than raising when GitHub rejects the
        # dispatch. Treat that as a failure instead of reporting a false
        # success -- for the override the likeliest cause is a promote.yml on
        # that repo that predates the `target` input.
        if ok is False:
            extra = (" This repo's promote.yml may predate the 'target' input "
                     "that the dev -> main override requires.") if is_override else ""
            raise RuntimeError(
                f"GitHub rejected the workflow dispatch for {repo_name} (ref '{ref}').{extra}")
        return f"https://github.com/{repo_name}/actions/workflows/promote.yml"

    async def _dispatch(name):
        # PyGithub is synchronous — see pr_review_approve's note; offload so a
        # slow GitHub response can't stall the whole single-event-loop app.
        """Run the dispatch off the event loop."""
        return await asyncio.get_event_loop().run_in_executor(None, _do_dispatch, name)

    # Single repo: dispatch and report.
    if not is_all:
        try:
            url = await _dispatch(repo_name)
            logger.warning(
                "promote: %s %s -> %s dispatched via UI%s",
                repo_name, source, target, " (OVERRIDE, skips qa)" if is_override else "")
            return {"status": "success", "repo": repo_name, "source": source, "target": target,
                    "override": is_override, "url": url,
                    "message": (f"Promotion {source} → {target} started for {repo_name}. "
                                f"It opens a pull request; it does not merge.")}
        except Exception as e:  # noqa: BLE001
            logger.error("promote failed for %s (%s -> %s): %s", repo_name, source, target, e)
            return JSONResponse(status_code=500, content={"status": "error", "message": str(e)})

    # Fan-out. One repo's failure must not abort the rest: a half-applied
    # promotion across the platform is exactly the divergence these buttons
    # exist to prevent, so every repo is attempted and the per-repo outcome is
    # reported rather than collapsed into a single pass/fail.
    results = []
    for name in targets:
        try:
            url = await _dispatch(name)
            results.append({"repo": name, "ok": True, "url": url})
        except Exception as e:  # noqa: BLE001
            if getattr(e, "status", None) == 404:
                # No promote.yml (or an empty repo such as lbockenstedt/amt):
                # nothing to promote, as in promote_ops.run_scheduled_promotions.
                logger.info("promote: %s has no promote.yml — skipped", name)
                results.append({"repo": name, "ok": False, "skipped": True, "error": "no promote.yml"})
                continue
            logger.error("promote failed for %s (%s -> %s): %s", name, source, target, e)
            results.append({"repo": name, "ok": False, "error": str(e)})

    # Split the results and log the totals.
    done = [r for r in results if r["ok"]]
    failed = [r for r in results if not r["ok"] and not r.get("skipped")]
    logger.warning("promote: %s -> %s dispatched via UI for %d/%d repos%s",
                   source, target, len(done), len(results),
                   " (OVERRIDE, skips qa)" if is_override else "")

    # Overall status: all failed, some failed, or all started.
    if not done:
        status, msg = "error", (
            f"Promotion {source} → {target} failed for all {len(failed)} repositories.")
    elif failed:
        status, msg = "partial", (
            f"Promotion {source} → {target} started for {len(done)} of {len(results)} "
            f"repositories; {len(failed)} failed ({', '.join(r['repo'] for r in failed)}). "
            f"It opens pull requests; it does not merge.")
    else:
        status, msg = "success", (
            f"Promotion {source} → {target} started for all {len(done)} repositories. "
            f"It opens pull requests; it does not merge.")

    # Return the per-repo results (500 if everything failed).
    content = {"status": status, "repo": PROMOTE_ALL, "all": True, "source": source,
               "target": target, "override": is_override, "results": results,
               "succeeded": len(done), "failed": len(failed), "total": len(results),
               "message": msg}
    return content if status != "error" else JSONResponse(status_code=500, content=content)


@router.post("/api/pr-review/reprocess")
async def pr_review_reprocess(request: Request):
    """Human 'Reprocess' for a reviewed PR — immediately re-runs the full
    pre-review (parity/secrets/lint findings + panel(s)) for this ONE PR,
    bypassing the head-SHA cache so a code change that doesn't move the PR's
    own head (a twin-repo fix, e.g.) or simple impatience with the poll
    cadence doesn't mean waiting up to an hour. Refuses on an already-merged
    PR — nothing to reprocess, the code is final. Runs off-thread (an LLM
    panel pass can take a while) so the request returns immediately."""
    # Read the repo and PR number.
    try:
        data = await request.json()
        repo_name = (data.get("repo") or "").strip()
        number = int(data.get("number"))
    except Exception:
        return JSONResponse(status_code=400, content={"status": "error", "message": "repo + number required"})
    # Refuse a merged PR.
    rec = (state.get("pr_reviews") or {}).get("%s#%s" % (repo_name, number)) or {}
    if rec.get("merged"):
        return JSONResponse(status_code=409, content={"status": "error",
            "message": f"PR #{number} is already merged — nothing to reprocess."})

    def run_reprocess():
        """Re-review the PR, logging any failure."""
        try:
            from pr_review import reprocess_one_pr
            reprocess_one_pr(repo_name, number)
            logger.info("pr_review: %s #%s reprocessed via UI", repo_name, number)
        except Exception as e:  # noqa: BLE001
            logger.error("pr_review reprocess failed for %s#%s: %s", repo_name, number, e)

    # Run it in the background and return straight away.
    threading.Thread(target=run_reprocess, daemon=True).start()
    return {"status": "triggered", "message": f"Reprocessing {repo_name}#{number}…"}


@router.post("/api/pr-review/acknowledge-local-hold")
async def pr_review_acknowledge_local_hold(request: Request):
    """Clear a specific PR hold only after an operator confirms the request stopped."""
    try:
        data = await request.json()
        repo_name = (data.get("repo") or "").strip()
        number = int(data.get("number"))
        marker_id = data.get("marker_id")
        if not repo_name or number <= 0 or not isinstance(marker_id, str) or not marker_id:
            raise ValueError("missing PR or marker")
        if data.get("request_stopped") is not True:
            raise ValueError("confirmation required")
    except (TypeError, ValueError, AttributeError):
        return JSONResponse(status_code=400, content={"status": "error",
            "message": "PR, marker and confirmation that the request has stopped are required."})

    def acknowledge():
        """Serialize acknowledgement against every PR fix."""
        from fix_engine import _claim_issue, _release_issue
        from pr_local_hold import acknowledge_pr_hold

        lock_id = "pr-fix:%s#%s" % (repo_name, number)
        if not _claim_issue(lock_id):
            return False
        try:
            import local_requests
            from pr_panel_receipts import acknowledge_panel_hold
            if acknowledge_panel_hold(repo_name, number, marker_id):
                return True
            if (local_requests.pending(lock_id)
                    and local_requests.status(lock_id) in ("running", "unavailable")):
                return False
            acknowledge_pr_hold(repo_name, number, marker_id)
            local_requests.acknowledge_stopped(lock_id)
            return True
        finally:
            _release_issue(lock_id)

    try:
        if not await asyncio.to_thread(acknowledge):
            return JSONResponse(status_code=409, content={"status": "error",
                "message": "A PR fix is still in progress; the hold was not cleared."})
    except ReviewPersistenceError as e:
        logger.warning("PR local hold acknowledgement failed for %s#%s: %s", repo_name, number, e)
        return JSONResponse(status_code=409, content={"status": "error",
            "message": "The hold changed or could not be saved; refresh and try again."})
    return {"status": "success", "message": "Local request hold cleared."}


@router.post("/api/pr-review/fix")
async def pr_review_fix(request: Request):
    """Human 'Fix' for a reviewed PR — the ONLY trigger for this; AppBuilder never
    applies a PR fix on its own. Generates an AI fix for this PR's pre-review
    findings, gates it through the same skeptical-panel review the bug/issue fix
    pipeline uses, and on approval pushes it as a new commit onto the PR's OWN
    branch (never a new branch/PR). Refuses on an already-merged/closed PR.
    Runs off-thread (LLM fix + review + QA verify can take a while); result is
    posted as a PR comment and the review is reprocessed automatically, so the
    UI picks it up on the next refresh."""
    # Read the repo and PR number.
    try:
        data = await request.json()
        repo_name = (data.get("repo") or "").strip()
        number = int(data.get("number"))
    except Exception:
        return JSONResponse(status_code=400, content={"status": "error", "message": "repo + number required"})
    # Refuse a merged PR.
    rec = (state.get("pr_reviews") or {}).get("%s#%s" % (repo_name, number)) or {}
    if rec.get("merged"):
        return JSONResponse(status_code=409, content={"status": "error",
            "message": f"PR #{number} is already merged — nothing to fix."})

    def run_fix():
        """Try to fix the PR, logging the outcome."""
        try:
            from pr_review import fix_one_pr
            ok, message = fix_one_pr(repo_name, number)
            logger.info("pr_review: %s #%s fix %s — %s", repo_name, number,
                        "applied" if ok else "not applied", message)
        except Exception as e:  # noqa: BLE001
            logger.error("pr_review fix failed for %s#%s: %s", repo_name, number, e)

    # Run it in the background and return straight away.
    threading.Thread(target=run_fix, daemon=True).start()
    return {"status": "triggered", "message": f"Generating a fix for {repo_name}#{number}…"}


@router.get("/")
async def dashboard(request: Request):
    """Show the dashboard with recent issues and the sorted PR reviews."""
    recent_processed = activity_feed_items(state["processed"])

    # Sort PR reviews by priority: Not Approved -> Approved -> Terminal (Merged/Denied)
    # Stable two-pass sort to maintain recency within each group.
    #
    # Records can be PARTIAL, in two ways: pr_remediate._remediate opens an empty
    # {} placeholder when remediation starts (before any review fields exist), and
    # records persisted before a field was added load from disk without it. The
    # template reads them with Jinja subscript/attribute access, where a missing
    # key falls back to the dict's own METHOD of that name — pr['items'] yields
    # the items() bound method, which is truthy and un-iterable, crashing the whole
    # page ('builtin_function_or_method' object is not iterable; every KPI tile
    # links to /history, so every tile click 500'd). Fill the display-critical
    # fields with safe defaults and skip the empty placeholders — a PR with no
    # repo yet has nothing reviewable to show.
    _pr_display_defaults = {"repo": "", "number": 0, "title": "", "url": "",
                            "summary": "", "items": []}
    pr_items = []
    for _key, _rec in (state.get("pr_reviews") or {}).items():
        if not isinstance(_rec, dict) or not _rec.get("repo"):
            continue  # remediation placeholder / malformed: nothing to render yet
        pr_items.append((_key, {**_pr_display_defaults, **_rec}))
    pr_items.sort(key=lambda x: x[1].get("reviewed_at", ""), reverse=True)

    def get_priority(item):
        """Not approved first, then approved, then merged or denied."""
        pr = item[1]
        if pr.get("merged") or pr.get("denied"):
            return 2
        if not pr.get("approved"):
            return 0
        return 1

    # Group by priority (newest first within each group).
    pr_items.sort(key=get_priority)

    # Whether a local Claude CLI provider slot is configured — the per-issue
    # "Claude" fix button is hidden when it isn't, since triggerFix(..., 'claude')
    # would otherwise fail with "no claude_cli provider is configured".
    config = load_config()
    try:
        from llm_client import _find_claude_cli_slot
        claude_enabled = _find_claude_cli_slot(config) is not None
    except Exception:
        claude_enabled = False
    # Mission Control (KPIs, Needs your attention, Recent outcomes); Settings can switch it off.
    # Working on now is always shown; with Mission Control off the dashboard also
    # carries the All activity table (otherwise it lives on /history).
    mission = _mission(config)
    history = request.url.path == "/history"

    # Render the dashboard.
    return templates.TemplateResponse(request=request, name="index.html", context={
        "view": "history" if history else "status",
        "state": {**state, "processed": recent_processed},
        "sorted_pr_reviews": pr_items,
        "claude_enabled": claude_enabled,
        "human_review_override_enabled": config.get("pr_review_human_override_enabled", False),
        "mission": mission if config.get("dashboard_mission_control", True) or history else None,
        "working": mission,
    })


def _mission(config=None):
    """mission_control.build() over the live state and the caches the workers keep
    (head CI counts, the next poll time, the remediation ceiling, monitored repos)."""
    config = config if config is not None else load_config()
    try:
        from pr_actions import CI_SEEN
        ci_seen = dict(CI_SEEN)
    except Exception:
        ci_seen = {}
    try:
        from github_ops import get_monitored_repos
        repos = get_monitored_repos(config)
    except Exception:
        repos = []
    return mission_control.build(
        state["processed"], state.get("pr_reviews"), state["active_tasks"], ci_seen=ci_seen,
        next_poll_at=None if state.get("paused") else state.get("next_poll_at"),
        max_attempts=int(config.get("pr_auto_remediate_max_attempts", 3) or 3), repos=repos,
        worker_activity_enabled=config.get("dashboard_mission_control", True))


# /history: the All activity table (every issue and PR, with filters and actions).
router.add_api_route("/history", dashboard, methods=["GET"])


@router.get("/api/mission-control")
async def mission_control_summary():
    """The dashboard's Mission Control data: KPIs, what needs a person (with why),
    what AppBuilder is working on and what is in flight, and recent outcomes."""
    return _mission()


@router.get("/api/mission-control/working")
async def mission_control_working(request: Request):
    """The Working on now section as an HTML fragment; the dashboard swaps it in every 5s."""
    return templates.TemplateResponse(request=request, name="_working.html",
                                      context={"working": _mission()})


def _duration_str(seconds):
    """Format seconds as "Xh Ym Zs"."""
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m {seconds % 60}s"


def _current_step(stream):
    """Last non-blank line of a task's streamed reasoning, trimmed for display.
    Lets the Active Tasks list show a one-line 'what is it doing right now'
    without the caller having to poll/parse the full (often multi-KB) stream."""
    # Return the last non-empty line, cut to 160 characters.
    if not stream:
        return ""
    for line in reversed(stream.strip().splitlines()):
        line = line.strip()
        if line:
            return line[:160]
    return ""


@router.get("/api/task-details")
async def get_task_details(task_id: str = None):
    """Return one task's full details, or a short summary of every active task."""
    # One task: 404 if it has finished.
    if task_id:
        if task_id not in state["active_tasks"]:
            return JSONResponse(status_code=404, content={"error": "Task not found or no longer active"})

        # Its run time so far.
        task = state["active_tasks"][task_id]
        duration = datetime.now() - task["start_time"]
        # task["step"] is the explicit "doing X right now" line (set_task_step);
        # the streamed-reasoning tail is only the fallback for LLM-only stages.
        current_step = task.get("step") or _current_step(task.get("stream"))

        # Return the task's details with its full stream.
        return {
            "status": state["status"],
            "task": task["name"],
            "duration": _duration_str(duration.total_seconds()),
            "elapsed_seconds": int(duration.total_seconds()),
            "phase": task["name"],
            "step": current_step,
            "log": mission_control.task_log(task),
            "stream": task["stream"]
        }

    # Summary list for the dashboard's live-refreshing "Active Tasks" card.
    # Kept deliberately small per task (no full stream) so this can be polled
    # every few seconds without the payload growing with reasoning length.
    now = datetime.now()
    tasks = {}
    # Short entry per task.
    for tid, task in state["active_tasks"].items():
        start_time = task.get("start_time") or now
        # phase_start tracks the CURRENT sub-step; start_time spans the whole job.
        phase_start = task.get("phase_start") or start_time
        current_step = task.get("step") or _current_step(task.get("stream"))
        tasks[tid] = {
            "name": task.get("name", "Unknown Task"),
            "kind": task.get("kind", "scan"),
            "start_time": mission_control.iso_utc(start_time),
            "duration": _duration_str((now - start_time).total_seconds()),
            "elapsed_seconds": int((now - start_time).total_seconds()),
            "phase_duration": _duration_str((now - phase_start).total_seconds()),
            "step": current_step,
            # Retained under its original name for the existing dashboard JS.
            "current_step": current_step,
        }

    # Return the list and count.
    return {
        "active_tasks": tasks,
        "count": len(tasks)
    }


@router.get("/api/models")
async def get_models():
    """Fetches available models from both configured LLM providers."""
    # Slot 1 (local) and slot 2 (cloud) settings.
    config = load_config()
    p1_provider, p1_key, _, p1_url = _get_provider_config(1, config)
    p2_provider, p2_key, _, p2_url = _get_provider_config(2, config)
    # _fetch_models_for_provider makes a BLOCKING requests.get to the provider
    # (up to 10-15s each). Run inline, the two sequential calls froze the whole
    # single-process/single-event-loop app for up to ~30s — long enough for the
    # watchdog's 2s health probe to fail (→ rollback/flapping) and for the
    # browser fetch to time out mid-stall ("TypeError: Load failed"). Offload
    # both to threads and run them concurrently so the loop stays responsive.
    p1, p2 = await asyncio.gather(
        asyncio.to_thread(_fetch_models_for_provider, p1_provider, p1_key, p1_url),
        asyncio.to_thread(_fetch_models_for_provider, p2_provider, p2_key, p2_url),
    )
    # Return both lists, their errors and the enabled models.
    return {
        "local_models": p1["models"],
        "cloud_models": p2["models"],
        "local_error": p1["error"],
        "cloud_error": p2["error"],
        "enabled_models": config.get("enabled_models", []),
    }


@router.post("/api/fetch-models")
async def fetch_models_live(request: Request):
    """Fetch available models for a provider.

    Accepts explicit api_key/base_url (for live testing), or just provider name
    to look up credentials already saved in the vault.
    """
    # Read the provider, key and URL.
    try:
        data = await request.json()
        provider = (data.get("provider") or "openai").strip()
        api_key = (data.get("api_key") or "").strip()
        base_url = (data.get("base_url") or "").strip()

        # If no key supplied, try the vault.
        if not api_key:
            cfg = load_config()
            cred = (cfg.get("llm_credentials") or {}).get(provider.lower()) or {}
            api_key = (cred.get("api_key") or "").strip()
            base_url = base_url or (cred.get("base_url") or "").strip()

        # Blocking requests.get — offload so a slow/unreachable provider can't
        # freeze the event loop (see get_models' note; that stall surfaced as
        # "TypeError: Load failed" when enabling an LLM in Settings).
        result = await asyncio.to_thread(_fetch_models_for_provider, provider, api_key, base_url)
        return {"models": result["models"], "error": result["error"]}
    # Report any failure.
    except Exception as e:
        logger.error(f"fetch-models error: {e}")
        return JSONResponse(status_code=500, content={"error": str(e), "models": []})


@router.get("/api/scheduler/status")
async def scheduler_status():
    """Return the scheduler's current status."""
    config = load_config()
    return _schedule_check(config)


def _hub_connection_diag():
    """Hub-connection + mTLS cert state from the running HubAgentClient (module
    global), so the Diagnostics page can show whether log/update access works and
    whether the WebUI is still self-signed — the cert data we otherwise SSH for."""
    # Ask the running hub client; never fail.
    try:
        import hub_agent
        client = hub_agent.hub_agent_client
        if client is None:
            return {"available": False, "reason": "hub agent not started"}
        return client.cert_diagnostics()
    except Exception as e:  # noqa: BLE001 - diagnostics must never 500
        return {"available": False, "error": str(e)}


def _endpoint_perf_rows(config):
    """Per-endpoint perf + availability for the Diagnostics providers table and
    the Settings "Model Performance" panel, keyed by ModelKey
    (provider|base_url|model) rather than slot number — the picker ranks
    endpoints, not slots, and the same model on two boxes is two rows. Sourced
    from llm_perf.py's ModelKey-keyed snapshot (median tok/s + wire latency)
    joined against the live candidate enumeration, so credit/rate/dead-model
    exhaustion shows up as an explicit column instead of a silent skip. Never
    raises — a stats field must never 500 the page."""
    # Load the candidate endpoints and perf stats; on error return nothing.
    try:
        import llm_client
        import model_registry
        cands = llm_client._enumerate_candidates(config)
        perf = llm_client.get_llm_perf_snapshot()  # {(provider, base_url, model): {n, tps, latency_ms}}
    except Exception:
        return []
    # One row per endpoint with its perf and availability.
    rows = []
    for c in cands:
        p = perf.get(c.get("key")) or {}
        tps = p.get("tps")
        latency = p.get("latency_ms")
        rows.append({
            "key": "|".join((c.get("provider") or "", c.get("base_url") or "", c.get("model") or "")),
            "provider": c.get("provider"),
            "model": c.get("model"),
            "base_url": c.get("base_url"),
            "tier": (c.get("caps") or {}).get("cost_tier"),
            "speed": model_registry.speed_tier(c.get("caps") or {}),
            "capability_rank": model_registry.capability_rank(c.get("caps") or {}),
            "n": p.get("n") or 0,
            "tps": round(tps, 1) if tps is not None else None,
            "latency_ms": round(latency, 1) if latency is not None else None,
            "available": bool(c.get("available")),
            "exhausted": not c.get("available"),
            "exhausted_reason": c.get("unavailable_reason"),
        })
    # Fastest first; unmeasured endpoints sink to the bottom.
    rows.sort(key=lambda r: (r["tps"] is None, -(r["tps"] or 0.0)))
    return rows


def _llm_tps_table():
    """Per-model generation throughput, fastest first.

    Each entry: model, avg, min, max, n. Only models with at least one completed
    generation appear -- an entry with no samples would imply a measurement that
    never happened.
    """
    # One row per model with samples: average, min, max and count, fastest first.
    try:
        import main
        rows = []
        for model, samples in (main.state.get("llm_tps") or {}).items():
            if not samples:
                continue
            rows.append({
                "model": model,
                "avg": round(sum(samples) / len(samples), 1),
                "min": round(min(samples), 1),
                "max": round(max(samples), 1),
                "n": len(samples),
            })
        rows.sort(key=lambda r: r["avg"], reverse=True)
        return rows
    except Exception:  # noqa: BLE001 — a stats field must never 500 the endpoint
        return []


def _llm_tps_avg(model):
    """Mean tok/s over the recent generations recorded for *model*.

    Returns None when nothing has been measured yet, so the UI can show a dash
    rather than a misleading 0 -- "no data" and "zero throughput" are different
    states and conflating them would make a healthy idle box look broken.
    """
    # Average the samples; none means no data.
    try:
        import main
        samples = (main.state.get("llm_tps") or {}).get(str(model or ""), [])
        if not samples:
            return None
        return round(sum(samples) / len(samples), 1)
    except Exception:  # noqa: BLE001 — a stats field must never 500 the endpoint
        return None


def _system_stats():
    """Live host + process + LLM telemetry for the Diagnostics page. Never raises —
    every field degrades to None/[] so the panel can render partial data. psutil is
    used when present; load average + core count fall back to os primitives."""
    # Imported locally under the same name.
    import time
    # Empty result sections to fill in.
    out = {"cpu": {}, "memory": {}, "disk": {}, "processes": [], "llm": {}, "uptime": {}}
    # Core count.
    try:
        out["cpu"]["cores"] = os.cpu_count()
    except Exception:
        pass
    # Load average and load as a percent of cores.
    try:
        la = os.getloadavg()  # 1/5/15 min; unavailable on some platforms
        out["cpu"]["load_avg"] = [round(x, 2) for x in la]
        if out["cpu"].get("cores"):
            out["cpu"]["load_pct_1m"] = round(100.0 * la[0] / out["cpu"]["cores"], 1)
    except Exception:
        pass

    # psutil is optional.
    try:
        import psutil
    except Exception:
        psutil = None

    # With psutil: CPU percent, memory, disk and processes.
    if psutil is not None:
        try:
            out["cpu"]["percent"] = psutil.cpu_percent(interval=0.15)
        except Exception:
            pass
        try:
            vm = psutil.virtual_memory()
            out["memory"] = {
                "total_gb": round(vm.total / 1073741824, 1),
                "used_gb": round((vm.total - vm.available) / 1073741824, 1),
                "available_gb": round(vm.available / 1073741824, 1),
                "percent": vm.percent,
            }
        except Exception:
            pass
        # Disk usage for the working directory.
        try:
            du = psutil.disk_usage(os.getcwd())
            out["disk"] = {
                "total_gb": round(du.total / 1073741824, 1),
                "used_gb": round(du.used / 1073741824, 1),
                "free_gb": round(du.free / 1073741824, 1),
                "percent": du.percent,
            }
        except Exception:
            pass
        # Host uptime.
        try:
            boot = psutil.boot_time()
            out["uptime"]["host_seconds"] = int(time.time() - boot)
        except Exception:
            pass
        # Processes of interest: this app + any ollama/llm runtimes.
        try:
            me = psutil.Process().pid
            procs = []
            for p in psutil.process_iter(["pid", "name", "cmdline", "memory_info", "cpu_percent", "create_time"]):
                try:
                    nm = (p.info.get("name") or "").lower()
                    cmd = " ".join(p.info.get("cmdline") or []).lower()
                    is_me = p.info["pid"] == me
                    if not (is_me or "ollama" in nm or "ollama" in cmd
                            or "ab" in cmd or "llama" in nm):
                        continue
                    mi = p.info.get("memory_info")
                    procs.append({
                        "pid": p.info["pid"],
                        "name": p.info.get("name"),
                        "label": "ab" if is_me else (p.info.get("name") or "proc"),
                        "rss_mb": round(mi.rss / 1048576, 1) if mi else None,
                        "cpu_percent": p.info.get("cpu_percent"),
                        "self": is_me,
                    })
                except Exception:
                    continue
            out["processes"] = sorted(procs, key=lambda x: (x["rss_mb"] or 0), reverse=True)[:20]
        except Exception:
            pass

    # LLM endpoints — provider/model + availability + throughput, keyed by
    # ModelKey (the picker ranks endpoints, not slots). Exhausted endpoints
    # (credit/rate cooldown, dead model) stay visible with a reason rather
    # than silently vanishing.
    try:
        cfg = load_config()
        perf_rows = _endpoint_perf_rows(cfg)
        active_model = state.get("active_llm")
        active_provider = state.get("active_llm_provider")
        active_row = next(
            (r for r in perf_rows
             if r["model"] == active_model
             and (active_provider is None or r["provider"] == active_provider)),
            None,
        )
        out["llm"] = {
            "endpoints": perf_rows,
            "circuit_breaker": state.get("llm_circuit_breaker"),
            "active_llm": active_model,
            "active_llm_provider": active_provider,
            "active_llm_at": state.get("active_llm_at"),
            "daily_fixes_count": state.get("daily_fixes_count"),
            # Rolling generation throughput for the endpoint currently/last
            # serving, from the ModelKey-keyed perf snapshot (median tok/s over
            # completed generations only, so idle time never dilutes it).
            "tps_avg": (active_row or {}).get("tps"),
            "tps_samples": (active_row or {}).get("n") or 0,
            # EVERY configured endpoint, fastest first — the point is comparing
            # endpoints against each other on this box, which a single
            # active-endpoint figure cannot answer.
            "perf_by_key": perf_rows,
        }
    except Exception:
        pass

    # AppBuilder process uptime from the startup stamp.
    try:
        with open(STARTUP_STAMP_FILE, "r") as f:
            started = json.load(f).get("started_at")
        if started:
            out["uptime"]["started_at"] = started
    except Exception:
        pass
    return out


@router.get("/api/settings/module-repo-map/suggest")
def module_repo_map_suggest():
    """Suggest module_repo_map entries from the repos already being monitored.

    Only ALIASES are suggested. resolve_module_repo already auto-matches a module
    whose name equals a monitored repo's basename ("pxmx" -> "owner/pxmx"), so an
    entry for those is redundant clutter. The map earns its keep where the Hub's
    module_type differs from the repo name — firewall/opnsense, nac/cppm, hub/lm,
    ipam/netbox, directory/ldap, simulation/cs, certificates/le, storage/truenas.

    Repos are never invented: a type is only suggested when a MONITORED repo shares
    the basename of its known repo, and the owner is taken from that monitored repo
    rather than the hardcoded default — so a fork or a different org maps correctly.
    Existing entries are reported separately and never overwritten; the operator's
    own mapping always wins.
    """
    # The default repo for each module type.
    try:
        from main import MODULE_TYPE_REPO  # re-exported from log_scan
    except Exception as e:  # noqa: BLE001
        return {"error": f"module type map unavailable: {e}", "suggested": {}}
    # Monitored repos, indexed by lower-case basename.
    cfg = load_config()
    # Imported here rather than at module scope to match _promotable_repos, the
    # only other caller. Without it this name resolves to a module global that
    # does not exist, so every request to this endpoint raised NameError.
    from github_ops import get_monitored_repos
    monitored = [clean_repo_name(r) for r in (get_monitored_repos(cfg) or []) if r]
    by_base = {}
    for r in monitored:
        by_base.setdefault(str(r).split("/")[-1].lower(), r)

    # The operator's existing map entries.
    existing = cfg.get("module_repo_map") or {}
    if not isinstance(existing, dict):
        existing = {}
    existing_keys = {str(k).strip().lower() for k in existing}

    # Sort each module type into kept, redundant, suggested or unmapped.
    suggested, kept, redundant, unmapped = {}, {}, [], []
    for mtype, default_repo in sorted(MODULE_TYPE_REPO.items()):
        base = str(default_repo).split("/")[-1].lower()
        mkey = str(mtype).strip().lower()
        if mkey in existing_keys:
            kept[mtype] = existing.get(mtype, existing.get(mkey))
            continue
        if mkey == base:
            # Auto-match already resolves this one; an entry would add nothing.
            redundant.append(mtype)
            continue
        target = by_base.get(base)
        if target:
            suggested[mtype] = target
        else:
            unmapped.append({"module_type": mtype, "needs_repo": default_repo})

    # Show the existing map with the suggestions added, as text.
    merged = dict(existing)
    merged.update(suggested)
    as_text = ", ".join(f"{k}={v}" for k, v in sorted(merged.items()))
    return {
        "suggested": suggested,
        "kept_existing": kept,
        "redundant_auto_matched": sorted(redundant),
        "unmapped": unmapped,
        "monitored_count": len(monitored),
        "merged_text": as_text,
    }


@router.get("/api/system-stats")
async def system_stats():
    """Host/process/LLM telemetry for the Diagnostics → System panel."""
    return _system_stats()


@router.get("/api/diagnostics")
def diagnostics():
    """Surfaces running-vs-disk-vs-origin versions, stale-code state, per-provider
    status (including the previously-silent skip reasons), and update/restart state,
    so the user can see what is wrong from the UI instead of reading CLI logs."""
    # Load the config.
    config = load_config()

    # Startup stamp — which commit this process booted on.
    running_commit, running_version, started_at, pid, main_mtime = None, None, None, None, None
    try:
        with open(STARTUP_STAMP_FILE, "r") as f:
            stamp = json.load(f)
        running_commit = stamp.get("commit")
        if running_commit == "unknown":
            running_commit = None
        running_version = stamp.get("version")
        started_at = stamp.get("started_at")
        pid = stamp.get("pid")
        main_mtime = stamp.get("main_mtime")
    except Exception:
        pass

    # On-disk HEAD.
    disk_commit = None
    try:
        disk_commit = git.Repo(os.getcwd()).head.commit.hexsha
    except Exception:
        pass

    # Origin's HEAD.
    origin_commit = _diag_origin_head()

    # Update state and whether an update is pending.
    update_state = load_update_state()
    update_pending_exists = os.path.exists(os.path.join(CONFIG_DIR, "update_pending"))

    # Resolve the last-known-good commit's VERSION so the UI can show a
    # version label instead of a raw commit SHA.
    lkg_commit = update_state.get("last_known_good_commit")
    lkg_version = None
    if lkg_commit:
        try:
            lkg_version = git.Repo(os.getcwd()).git.show(f"{lkg_commit}:VERSION").strip() or None
        except Exception:
            lkg_version = None

    # Per-endpoint provider rows.
    providers = _endpoint_perf_rows(config)

    # Return everything grouped for the page.
    return {
        "versions": {
            "running": running_commit,
            "disk": disk_commit,
            "origin": origin_commit,
            "label": get_version(),
            "running_version": running_version,
            "disk_version": get_version(),
            "origin_version": _diag_origin_version(),
            "stale": bool(disk_commit and running_commit and disk_commit != running_commit),
        },
        "process": {"pid": pid, "started_at": started_at, "main_mtime": main_mtime},
        "update": {
            "pending": update_pending_exists,
            "restart_pending": bool(state.get("restart_pending")),
            "last_known_good_commit": update_state.get("last_known_good_commit"),
            "last_known_good_version": lkg_version,
            "failed_commits": update_state.get("failed_commits", []),
            "restart_log": state.get("restart_log", []),
        },
        "providers": providers,
        "watchdog_signal": update_pending_exists,
        "hub_connection": _hub_connection_diag(),
        "bug_ingest": state.get("bug_ingest", {}),
        "feature_ingest": state.get("feature_ingest", {}),
        "heartbeat": {
            "agent_status": state.get("hub_agent_status", "not_registered"),
            "approved": state.get("hub_agent_status") == "approved",
            "approved_at": state.get("hub_agent_approved_at", ""),
            "suppressed": bool(state.get("heartbeat_suppression")),
            "suppression_reason": (state.get("heartbeat_suppression") or {}).get("reason"),
            "suppression_at": (state.get("heartbeat_suppression") or {}).get("at"),
        },
    }


# Files the host-side Claude CLI installer reads and writes.
CLAUDE_INSTALL_REQUEST = os.path.join(CONFIG_DIR, "claude_install_request.json")
CLAUDE_INSTALL_STATUS = os.path.join(CONFIG_DIR, "claude_install_status.json")


def _request_claude_install():
    """Ask ab-watchdog to install the Claude Code CLI for the service user.

    This service is cap-locked and cannot escalate, so installation is delegated
    the same way ollama-setup is: drop a request file, the watchdog runs the root
    helper. The helper installs AS the service user because `claude` uses per-user
    session auth — a root-owned install would resolve on PATH and still never
    authenticate for the account that runs it.
    """
    # Write the request file for the watchdog.
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CLAUDE_INSTALL_REQUEST, "w") as f:
            json.dump({"svc_user": os.environ.get("USER") or os.environ.get("LOGNAME") or "svc_bg",
                       "at": time.time()}, f)
        return True
    except Exception as e:  # noqa: BLE001
        logger.error(f"claude-install: could not write request: {e}")
        return False


@router.post("/api/claude-cli/install")
def claude_cli_install():
    """Trigger the Claude Code CLI install (delegated to the privileged watchdog)."""
    # Already installed?
    if _claude_bin_rt() != "claude":
        return {"status": "already_installed", "detail": f"claude is already at {_claude_bin_rt()}"}
    # Queue the install.
    if not _request_claude_install():
        return {"status": "error", "detail": "could not queue the install request"}
    return {"status": "queued",
            "detail": "Installing Claude Code for the service user — this takes up to a minute."}


@router.get("/api/claude-cli/install-status")
def claude_cli_install_status():
    """Progress of a delegated Claude Code install (written by the watchdog)."""
    # Read the watchdog's status file.
    try:
        with open(CLAUDE_INSTALL_STATUS, "r") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001 — absent until the first install runs
        return {"state": "idle", "stream": "", "returncode": None}


def _claude_bin_rt():
    """Resolved absolute path to the ``claude`` CLI for the subprocess calls below.

    Falls back to the bare name when unresolved so subprocess still raises
    FileNotFoundError and the existing not_found handlers report it — the UI
    message then names the override rather than just saying "not in PATH".
    """
    # Ask main for the resolved path.
    try:
        from main import claude_bin  # re-exported from llm_client
        return claude_bin() or "claude"
    except Exception:  # noqa: BLE001 — resolution must never break the endpoint
        return "claude"


# Help text shown when the claude binary cannot be found.
_CLAUDE_NOT_FOUND = ("'claude' binary not found. The service runs as its own user with "
                     "systemd's minimal PATH, so a binary that works in your shell can still "
                     "be invisible here. Set 'claude_binary' in Settings to the absolute path "
                     "(e.g. /root/.local/bin/claude), or symlink it into /usr/local/bin.")


@router.get("/api/claude-cli/status")
def claude_cli_status():
    """Check whether the local claude CLI is installed and authenticated.
    Runs as a sync handler so FastAPI threads it — avoids blocking the event loop.
    """
    # Imported here because only this route needs it.
    import subprocess
    try:
        # Send a test prompt and read the JSON reply.
        probe = subprocess.run(
            [_claude_bin_rt(), "--output-format", "json"],
            input="ping", capture_output=True, text=True, timeout=15,
        )
        output = probe.stdout.strip()
        try:
            # Not logged in, an error, or ready.
            data = json.loads(output)
            result_text = data.get("result", "")
            if "Not logged in" in result_text or "/login" in result_text:
                return {"status": "needs_auth",
                        "detail": "Claude CLI installed but not authenticated. Use 'Start Login Flow' to log in."}
            if data.get("is_error") and data.get("result"):
                return {"status": "error", "detail": result_text[:300]}
            return {"status": "authenticated", "detail": "Claude CLI authenticated and ready."}
        except (json.JSONDecodeError, KeyError):
            # No JSON: fall back to checking the version.
            r = subprocess.run([_claude_bin_rt(), "--version"], capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                return {"status": "ok", "version": r.stdout.strip() or r.stderr.strip()}
            return {"status": "error", "detail": (r.stderr or r.stdout).strip()[:300]}
    except FileNotFoundError:
        return {"status": "not_found", "detail": _CLAUDE_NOT_FOUND}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "detail": "CLI probe timed out — may be authenticating"}
    except Exception as e:
        return {"status": "error", "detail": str(e)}


@router.post("/api/claude-cli/auth/start")
def claude_cli_auth_start():
    """Start 'claude auth login' as a background process and capture the OAuth URL.

    Uses a throwaway shell script as BROWSER so the URL is written to a temp file
    AND printed to claude's stderr — two independent capture paths.  The process
    stays alive (stdin=PIPE) so the approval code can be piped back later.
    """
    # Imported here because only this route needs them.
    import subprocess, select as _select, tempfile, stat

    # Pre-flight: there is nothing to log into if the CLI isn't installed. Queue
    # the install (delegated to the privileged watchdog) and tell the operator to
    # retry, instead of failing with a bare FileNotFoundError they then have to
    # decode. Installing here — rather than only at install time — is what makes
    # "Start Login Flow" work on a box where Claude Code was never installed.
    if _claude_bin_rt() == "claude" and not shutil.which("claude"):
        queued = _request_claude_install()
        return {"status": "installing" if queued else "error",
                "detail": ("Claude Code isn't installed. Installing it for the service user now "
                           "(up to a minute) — then click Start Login Flow again."
                           if queued else
                           "Claude Code isn't installed and the install request could not be "
                           "queued. Check that ab-watchdog is running.")}

    # Kill any existing auth process first.
    # Stop any running login and clear the old login state.
    old = state.get("claude_auth_proc")
    if old and old.poll() is None:
        try:
            old.terminate()
        except Exception:
            pass
    state["claude_auth_proc"] = None
    state["claude_auth_url"] = ""
    state["claude_auth_done"] = False

    try:
        # Write a tiny browser-wrapper script.  When claude calls $BROWSER URL it:
        #   1. Writes the URL to a temp file (readable even if pipe buffering delays it)
        #   2. Prints it to stdout (inherited from claude → our pipe)
        url_file = "/tmp/_claude_auth_url.txt"
        browser_script = "/tmp/_claude_browser.sh"
        try:
            with open(url_file, "w") as f:
                f.write("")
            with open(browser_script, "w") as f:
                f.write(f'#!/bin/sh\nprintf "%s\\n" "$@" | tee "{url_file}" >&2\n')
            os.chmod(browser_script, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
        except Exception:
            browser_script = "/bin/echo"   # fallback to original approach

        # Run claude with our script as the browser and no display.
        env = os.environ.copy()
        env["BROWSER"] = browser_script
        # Some distributions also check BROWSER_OPENER / OPENER
        env["BROWSER_OPENER"] = browser_script
        # Suppress any DISPLAY so electron-based openers fall back to $BROWSER
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)

        # Start the login process and remember it.
        proc = subprocess.Popen(
            [_claude_bin_rt(), "auth", "login"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        state["claude_auth_proc"] = proc

        # If claude prompts "Open browser? [y/N]" we answer yes immediately.
        # This is non-blocking — if stdin isn't being read, write() still returns.
        try:
            proc.stdin.write("y\n")
            proc.stdin.flush()
        except Exception:
            pass

        # Read stdout+stderr for up to 25 s, scanning every half-second for a URL.
        # Also poll the temp file as a second capture path.
        # Look for the login URL in the output and the URL file for up to 25 seconds.
        lines = []
        url_found = ""
        deadline = time.time() + 25
        while time.time() < deadline:
            ready, _, _ = _select.select([proc.stdout, proc.stderr], [], [], 0.5)
            for stream in ready:
                line = stream.readline()
                if line:
                    lines.append(line)
                    for u in re.findall(r'https?://\S+', line):
                        u = u.rstrip(".,;)\"'")
                        if "claude.ai" in u or "anthropic.com" in u or "oauth" in u.lower() or "auth" in u.lower():
                            url_found = u
                            break
            if url_found:
                break
            # Check the temp file written by the browser script
            try:
                with open(url_file) as f:
                    raw = f.read().strip()
                if raw:
                    url_found = raw.splitlines()[0].strip()
                    break
            except Exception:
                pass
            if proc.poll() is not None:
                break

        # Final pass: scan everything captured for any URL (less targeted)
        # Join the output.
        combined = "".join(lines)
        if not url_found:
            for u in re.findall(r'https?://\S+', combined):
                u = u.rstrip(".,;)\"'")
                if u:
                    url_found = u
                    break
        # Also try the temp file one more time
        if not url_found:
            try:
                with open(url_file) as f:
                    raw = f.read().strip()
                if raw:
                    url_found = raw.splitlines()[0].strip()
            except Exception:
                pass

        # Save the URL.
        state["claude_auth_url"] = url_found

        # Finished already means logged in.
        if proc.poll() == 0:
            state["claude_auth_done"] = True
            return {"status": "authenticated", "url": "", "output": combined[:3000]}

        # Otherwise wait for the user.
        return {
            "status": "pending",
            "url": url_found,
            "output": combined[:3000] or "(no output yet — process is running, waiting for claude auth login…)",
        }

    except FileNotFoundError:
        return {"status": "not_found", "detail": _CLAUDE_NOT_FOUND}
    except Exception as e:
        return {"status": "error", "detail": str(e)}


@router.get("/api/claude-cli/auth/poll")
def claude_cli_auth_poll():
    """Check whether the background auth process has completed."""
    # The login process and its URL.
    proc = state.get("claude_auth_proc")
    url = state.get("claude_auth_url", "")

    # Already logged in.
    if state.get("claude_auth_done"):
        return {"status": "authenticated", "url": url}

    if proc is None:
        # No process — check live whether CLI is authenticated.
        try:
            r = subprocess.run(
                [_claude_bin_rt(), "--output-format", "json"],
                input="ping", capture_output=True, text=True, timeout=10,
            )
            try:
                data = json.loads(r.stdout.strip())
                if "Not logged in" in data.get("result", ""):
                    return {"status": "needs_auth", "url": ""}
                return {"status": "authenticated", "url": ""}
            except Exception:
                pass
        except Exception:
            pass
        return {"status": "no_process", "url": ""}

    # Has the login process finished?
    rc = proc.poll()
    if rc is None:
        # Still running — drain any new output and look for a URL.
        extra = []
        try:
            import select as _select
            while True:
                ready, _, _ = _select.select([proc.stdout, proc.stderr], [], [], 0)
                if not ready:
                    break
                for s in ready:
                    line = s.readline()
                    if line:
                        extra.append(line)
        except Exception:
            pass
        # Look for the URL in the new output.
        combined = "".join(extra)
        if not url:
            for u in re.findall(r'https?://\S+', combined):
                u = u.rstrip(".,;)\"'")
                if u:
                    url = u
                    state["claude_auth_url"] = url
                    break
        # Also check the temp file written by the browser wrapper script.
        if not url:
            try:
                with open("/tmp/_claude_auth_url.txt") as f:
                    raw = f.read().strip()
                if raw:
                    url = raw.splitlines()[0].strip()
                    state["claude_auth_url"] = url
            except Exception:
                pass
        # Re-send "y\n" in case claude is still prompting for browser confirmation.
        if not url:
            try:
                proc.stdin.write("y\n")
                proc.stdin.flush()
            except Exception:
                pass
        return {"status": "pending", "url": url, "output": combined[:500]}

    # Process exited.
    if rc == 0:
        state["claude_auth_done"] = True
        state["claude_auth_proc"] = None
        return {"status": "authenticated", "url": url}
    # Non-zero exit — collect remaining stderr.
    try:
        remaining, _ = proc.communicate(timeout=2)
    except Exception:
        remaining = ""
    # Forget the process and report the error.
    state["claude_auth_proc"] = None
    return {"status": "error", "detail": f"auth login exited {rc}: {remaining[:300]}", "url": url}


@router.post("/api/claude-cli/auth/submit-code")
async def claude_cli_auth_submit_code(request: Request):
    """Send an authorization code to the waiting 'claude auth login' process via stdin.

    After the user visits the OAuth URL, claude.ai shows an approval code.
    The user pastes it here and we forward it to the subprocess's stdin.
    Blocking subprocess I/O runs in a thread via asyncio.to_thread so the
    event loop is never blocked.
    """
    # Read the code.
    data = await request.json()
    code = (data.get("code") or "").strip()
    if not code:
        return {"status": "error", "detail": "No code provided."}

    # Need a running login process.
    proc = state.get("claude_auth_proc")
    if proc is None or proc.poll() is not None:
        return {"status": "error", "detail": "No active auth process — click 'Start Login Flow' first."}

    def _blocking_submit(proc, code):
        """Send the code, read the output for up to 8 seconds and return the result."""
        import select as _select
        try:
            proc.stdin.write(code + "\n")
            proc.stdin.flush()
        except Exception as e:
            return {"status": "error", "detail": f"Failed to send code to auth process: {e}"}

        # Read the output until the process ends or 8 seconds pass.
        lines = []
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                ready, _, _ = _select.select([proc.stdout, proc.stderr], [], [], 0.5)
                for s in ready:
                    line = s.readline()
                    if line:
                        lines.append(line)
            except Exception:
                break
            if proc.poll() is not None:
                break

        # Exit code 0 means logged in; any other exit is an error.
        rc = proc.poll()
        output = "".join(lines)
        if rc == 0:
            state["claude_auth_done"] = True
            state["claude_auth_proc"] = None
            return {"status": "authenticated", "output": output}
        if rc is not None:
            state["claude_auth_proc"] = None
            return {"status": "error", "detail": f"Auth process exited {rc}: {output[:300]}"}
        return {"status": "pending", "output": output,
                "message": "Code submitted — authentication in progress. Click 'Check Status' in a moment."}

    # Run it in a thread.
    return await asyncio.to_thread(_blocking_submit, proc, code)


@router.post("/api/toggle-model")
async def toggle_model(request: Request):
    """Toggles a model's enabled status in the configuration."""
    try:
        # Read the model and its new state.
        data = await request.json()
        model_name = data.get("model")
        enabled = data.get("enabled")

        if not model_name or enabled is None:
            return JSONResponse(status_code=400, content={"error": "Missing model or enabled status"})

        def edit(config):
            """Set membership in the current enabled-model list."""
            enabled_list = config.setdefault("enabled_models", [])
            if enabled and model_name not in enabled_list:
                enabled_list.append(model_name)
            elif not enabled and model_name in enabled_list:
                enabled_list.remove(model_name)
            return enabled_list

        enabled_list = await asyncio.to_thread(update_config, edit)
        return {"status": "success", "enabled_models": enabled_list}
    except Exception as e:
        logger.error(f"Error toggling model: {e}")
        return JSONResponse(status_code=500, content={"error": str(e)})


_LOG_LINE = re.compile(
    r"^(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)\S*\s+-\s+(.+?)\s+-\s+"
    r"(CRITICAL|FATAL|ERROR|WARNING|WARN|NOTICE|INFO|DEBUG|TRACE)\s+-\s?([\s\S]*)$")
_LOG_TS = re.compile(r"^(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)\S*\s*([\s\S]*)$")
# The viewer's filters know these levels; the rest map onto them.
_LOG_LEVEL_ALIAS = {"warn": "warning", "fatal": "critical", "notice": "info", "trace": "debug"}


def log_entry(line, module=""):
    """Split one "TS - logger - LEVEL - msg" log line for the log viewer.

    A timestamped line in another shape keeps its time with no level; a line
    with no timestamp keeps its text as the message, with no time or level.
    """
    m = _LOG_LINE.match(line)
    if m:
        ts, logger_name, level, msg = m.groups()
        level = _LOG_LEVEL_ALIAS.get(level.lower(), level.lower())
        return {"module": module or logger_name, "ts": ts, "level": level, "msg": msg}
    m = _LOG_TS.match(line)
    if m:
        level = (_explicit_log_level(line) or "").lower()  # e.g. "[ERROR]"
        return {"module": module, "ts": m.group(1), "level": level, "msg": m.group(2)}
    return {"module": module, "ts": "", "level": "", "msg": line}


def group_log_lines(lines):
    """Turn log lines (oldest first) into viewer entries, newest first.

    Lines without a timestamp (tracebacks, multi-line banners) belong to the entry
    above them, so they join its message instead of becoming rows of their own.
    """
    entries = []
    for line in lines:
        if not line.strip():
            continue
        entry = log_entry(line)
        # Only a timestamped entry has continuation lines; a source with no
        # timestamps at all keeps one row per line.
        if not entry["ts"] and entries and entries[-1]["ts"]:
            above = entries[-1]
            above["msg"] = above["msg"] + "\n" + line if above["msg"] else line
        else:
            entries.append(entry)
    return entries[::-1]


@router.get("/logs")
async def get_logs(request: Request):
    """Show the last 100 lines of AppBuilder's own log, newest first."""
    logs = ""
    log_rows = []
    # Read the log's last 100 lines.
    try:
        current_log = get_log_path()
        with open(current_log, "r") as f:
            lines = f.readlines()
        # Start the last 100 lines at an entry's first line, so a traceback
        # that crosses the cut is not shown without its entry.
        start = max(len(lines) - 100, 0)
        while start > 0 and not _LOG_TS.match(lines[start]):
            start -= 1
        tail = [l.rstrip("\n") for l in lines[start:]]
        logs = "\n".join(reversed(tail))  # raw string kept for the Copy button
        log_rows = group_log_lines(tail)
    except Exception as e:
        logs = f"Error reading logs from {get_log_path()}: {e}"
        log_rows = [{**log_entry(logs), "level": "error"}]  # never hidden by the Errors filter
    # Render the logs view.
    return templates.TemplateResponse(request=request, name="index.html",
                                      context={"view": "logs", "logs": logs,
                                               "log_rows": log_rows, "state": state})


#: get_hub_logs() reads + sorts EVERY line of the local per-module mirror
#: (each file capped at HUB_LOG_MAX_LINES=20000, but there's no cap on how
#: many module files exist — a fleet of ~40 agents was observed holding
#: 575K+ total lines / 66MB). The page only ever displays "newest first", so
#: there's no reason to render more than this many rows.
HUB_LOGS_PAGE_LIMIT = 500


@router.get("/hub-logs")
async def get_hub_logs_page(request: Request):
    """Show the Hub logs page from the local mirror."""
    # Hub URL for display.
    config = load_config()
    hub_url = (config.get("HUB_QUERY_URL") or "").strip()
    fetch_error = None
    fetch_status = None
    # Sync model: the Hub Logs page reads the LOCAL mirror only — no live
    # GET_LOGS pull on every page view. The poller's scan_hub_logs →
    # sync_hub_logs refreshes the mirror once per cycle; this page just shows
    # the latest synced snapshot. Connectivity is reflected by whether the
    # mirror has recent data (and the Diagnostics card's hub status dot),
    # not by a per-view live probe.
    #
    # get_hub_logs() reads + sorts the WHOLE local mirror (hundreds of
    # thousands of lines on a large fleet) — same class of bug the
    # /api/hub-logs/raw docstring below already describes for a different
    # call: uvicorn runs single-process/single-event-loop (no workers=), so
    # calling this synchronously in the route froze EVERY concurrent
    # request — not just this page — for as long as the read+sort+render
    # took (observed: multiple minutes). run_in_executor moves the blocking
    # work to a pool thread so the event loop stays free; the page itself
    # still only ever needed the newest HUB_LOGS_PAGE_LIMIT rows, so the
    # (still large) result is truncated to that after the sort rather than
    # handing Jinja an unbounded table to render.
    loop = asyncio.get_event_loop()
    all_logs = await loop.run_in_executor(None, get_hub_logs, HUB_LOGS_PAGE_LIMIT, True)
    total_logs = await loop.run_in_executor(None, hub_log_line_count)
    # Keep the newest rows, or explain why there are none.
    logs = [log_entry(row["log"], row["module"]) for row in all_logs[:HUB_LOGS_PAGE_LIMIT]]
    if logs:
        fetch_status = 200
    else:
        fetch_error = ("No synced logs yet — waiting for the first scan cycle. "
                       "If this persists, confirm ab is approved+connected "
                       "in the Hub WebUI (Setup → Spokes).")
    # Render the page.
    fetch_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return templates.TemplateResponse(
        request=request, name="index.html",
        context={"view": "hub-logs", "hub_logs": logs, "state": state,
                 "hub_fetch_time": fetch_time, "hub_fetch_error": fetch_error,
                 "hub_fetch_status": fetch_status, "hub_url": hub_url,
                 "hub_logs_total": total_logs, "hub_logs_limit": HUB_LOGS_PAGE_LIMIT},
    )


@router.get("/api/hub-logs/raw")
async def hub_logs_raw():
    """Return the raw Hub logs (via the authenticated agent) for debugging."""
    # Need the hub agent.
    client = _get_hub_agent_client()
    if not client:
        return JSONResponse({"error": "Hub agent not configured"}, status_code=400)
    # client.request_sync() is a THREAD-BLOCKING bridge (future.result()) meant
    # for plain-def callers running on their own worker thread (see
    # _trigger_spoke_updates / _wait_for_spokes_online in workers.py). Calling
    # it directly here blocked THIS route's coroutine for up to 25s — and since
    # uvicorn runs single-process/single-event-loop (no workers=), that froze
    # EVERY concurrent request on the server, not just this one. Worse while
    # the hub connection is flapping (request() times out at the full 20s
    # instead of failing fast), which is exactly when an operator reaches for
    # this debug endpoint. run_in_executor moves the blocking wait to a pool
    # thread so the event loop — and every other page/request — stays free.
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(
        None, lambda: client.request_sync("GET_LOGS", {}, timeout=20))
    # No dict back means the agent isn't connected.
    if not isinstance(result, dict):
        return JSONResponse({"error": "Hub agent not approved/connected"}, status_code=503)
    # Return a preview of the reply plus the log rows.
    return JSONResponse({
        "status_code": 200,
        "content_type": "application/json",
        "body_preview": json.dumps(result)[:5000],
        "body_length": len(json.dumps(result)),
        "logs": result.get("logs", []),
    })


# One analysis at a time, its task id, the text size limit and the default window.
_LOG_ANALYSIS_LOCK = threading.Lock()
_LOG_ANALYSIS_TASK = "LogAnalysis"
_LOG_ANALYSIS_MAX_CHARS = 16000
_LOG_ANALYSIS_WINDOW_DEFAULT = 30      # default window (min) — configurable via Settings


def _log_analysis_window_min():
    """Configured log-analysis window / precompute interval in minutes (Settings →
    log_analysis_interval_min; default 30). Governs both how far back the LLM looks AND
    how often the idle precompute runs."""
    # Read the setting; use the default if it is bad.
    try:
        return max(1, int(load_config().get("log_analysis_interval_min", _LOG_ANALYSIS_WINDOW_DEFAULT)))
    except (TypeError, ValueError):
        return _LOG_ANALYSIS_WINDOW_DEFAULT


def _parse_log_ts(line):
    """Parse the leading 'YYYY-MM-DD HH:MM:SS' of a log line, or None."""
    try:
        # Read the first 19 characters as a timestamp.
        return datetime.strptime((line or "")[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def _window_lines_since(lines, minutes, get_text=lambda x: x, newest_first=False):
    """Keep only lines within the last `minutes`. `lines` may be strings or dicts
    (via get_text). Chronological (oldest-first) by default; set newest_first for
    a top-down list (e.g. hub rows). Continuation lines with no timestamp inherit
    the current keep state. Empty result → caller should fall back to a line tail."""
    # Imported here because only this function needs it.
    from datetime import timedelta
    # Lines older than this are dropped.
    cutoff = datetime.now() - timedelta(minutes=minutes)
    out = []
    # Newest first: stop at the first old line, then put the rest in time order.
    if newest_first:
        for item in lines:
            ts = _parse_log_ts(get_text(item))
            if ts is not None and ts < cutoff:
                break
            out.append(item)
        out.reverse()
    else:
        # Oldest first: keep lines from the first recent timestamp onward.
        keeping = False
        for item in lines:
            ts = _parse_log_ts(get_text(item))
            if ts is not None:
                keeping = ts >= cutoff
            if keeping:
                out.append(item)
    return out


def _collect_logs_for_analysis(source, window_minutes=None):
    """Return (title, text) of recent logs for `source` ('self' | 'hub'). With
    window_minutes, restrict to that trailing time window (falling back to a line
    tail if too little is in-window); else the last lines. Char-capped for the LLM."""
    # Hub: the mirrored rows, windowed or cut, then joined as text.
    if source == "hub":
        rows = get_hub_logs(CHAT_HUB_LOG_LINES_PER_MODULE) or []
        if window_minutes:
            win = _window_lines_since(rows, window_minutes,
                                      get_text=lambda r: r.get("log", "") if isinstance(r, dict) else str(r),
                                      newest_first=True)
            rows = win if len(win) >= 3 else rows[:400]
        else:
            rows = rows[:600]
        lines = [f"[{r.get('module', '?')}] {r.get('log', '')}" if isinstance(r, dict) else str(r) for r in rows]
        text = "\n".join(lines)
        title = f"Hub logs (last {window_minutes} min)" if window_minutes else "Hub logs (mirrored)"
    else:
        # Self: AppBuilder's own log, windowed or cut.
        try:
            with open(get_log_path(), "r") as f:
                all_lines = f.readlines()
        except Exception as e:  # noqa: BLE001
            return "AppBuilder service logs", f"(could not read AppBuilder log: {e})"
        if window_minutes:
            win = _window_lines_since(all_lines, window_minutes)
            all_lines = win if len(win) >= 5 else all_lines[-400:]
        else:
            all_lines = all_lines[-400:]
        text = "".join(all_lines)
        title = f"AppBuilder service logs (last {window_minutes} min)" if window_minutes else "AppBuilder service logs"
    # Keep the newest characters within the limit.
    if len(text) > _LOG_ANALYSIS_MAX_CHARS:
        text = text[-_LOG_ANALYSIS_MAX_CHARS:]
    return title, text


def _run_log_analysis(source, window_minutes=None, precomputed=False):
    """Read the current logs and ask AppBuilder's own LLM whether anything is wrong,
    what it means, and what to check. Streams into the LogAnalysis task (live
    'thought process') and stores the final answer in state['log_analysis']."""
    # Imported here to avoid a circular import.
    from main import analyze_logs, parse_log_verdict, is_llm_cooldown_error  # re-exported from llm_client
    from model_selection import LlmRequirements
    # Collect the logs and start the task.
    title, log_text = _collect_logs_for_analysis(source, window_minutes=window_minutes)
    update_task_state(task_id=_LOG_ANALYSIS_TASK, task_name=f"Analyzing {title}", action="start")
    try:
        # Ask a quick, cloud-first LLM for a verdict and store it.
        reqs = LlmRequirements(complexity="small", latency_sensitive=True,
                               deprioritize_local=True,
                               min_context_tokens=len(log_text) // 4)
        raw = analyze_logs(log_text, title=f"{title} for the AppBuilder system",
                           task_id=_LOG_ANALYSIS_TASK, requirements=reqs)
        verdict, result = parse_log_verdict(raw)  # strip the machine VERDICT line for display
        state["log_analysis"] = {
            "running": False, "source": source, "title": title, "precomputed": precomputed,
            "verdict": verdict,
            "result": result, "error": None, "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    except Exception as e:  # noqa: BLE001
        # On failure, store the error.
        msg = str(e)
        if is_llm_cooldown_error(e):
            msg = f"All LLM providers are cooling down / unavailable: {e}"
        logger.warning(f"log-analysis failed: {e}")
        state["log_analysis"] = {
            "running": False, "source": source, "title": title, "precomputed": precomputed,
            "result": "", "error": msg, "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    finally:
        update_task_state(task_id=_LOG_ANALYSIS_TASK, action="end")


def _log_analysis_busy():
    """True if the system is doing LLM-heavy work (a fix build/review/triage/chat) —
    the idle pre-compute must not compete with that for the single LLM slot."""
    # Any active task whose name sounds LLM-heavy?
    for t in (state.get("active_tasks") or {}).values():
        name = (t.get("name") or "").lower()
        if any(k in name for k in ("build", "review", "triag", "fix attempt", "verif", "chat", "identify")):
            return True
    return False


def log_health_worker():
    """When AppBuilder is idle, pre-compute a health snapshot of the last N minutes of its
    own logs so the Log Analysis panel shows a ready answer on page open. Cheap, respects
    the single LLM slot (skips while a fix/chat is running), and refreshes at most every
    N minutes — N = log_analysis_interval_min (Settings, default 30). The user's Refresh
    button (runLogAnalysis) always overrides with a live run."""
    # Imported here to avoid a circular import.
    import time as _t
    from main import _startup_grace_remaining  # re-exported from workers
    # Last run time.
    last = 0.0
    while True:
        try:
            # Check once a minute.
            _t.sleep(60)
            # Skip while paused, starting up, recently run, busy or already running.
            if state.get("paused") or state.get("blackout"):
                continue
            if _startup_grace_remaining():
                continue  # let ollama/services finish starting before precomputing
            window_min = _log_analysis_window_min()
            if (_t.time() - last) < window_min * 60:
                continue
            if _log_analysis_busy():
                continue
            if not _LOG_ANALYSIS_LOCK.acquire(blocking=False):
                continue
            # Mark it running, analyse, and record the time.
            try:
                state["log_analysis"] = {"running": True, "source": "self", "title": None,
                                         "result": "", "error": None, "at": None, "precomputed": True}
                _run_log_analysis("self", window_minutes=window_min, precomputed=True)
                last = _t.time()
            finally:
                _LOG_ANALYSIS_LOCK.release()
        # Log any error and wait a bit.
        except Exception as e:  # noqa: BLE001
            logger.debug(f"log_health_worker cycle error: {e}")
            _t.sleep(30)


@router.post("/api/log-analysis/run")
async def log_analysis_run(request: Request):
    """Kick off an LLM analysis of the current logs. Body: {"source": "self"|"hub"}.
    Non-blocking — the UI polls /api/log-analysis for progress + the final result."""
    # Read the body.
    try:
        body = await request.json()
    except Exception:
        body = {}
    # Pick the source; only one analysis at a time.
    source = "hub" if str((body or {}).get("source")) == "hub" else "self"
    if not _LOG_ANALYSIS_LOCK.acquire(blocking=False):
        return JSONResponse({"ok": False, "error": "An analysis is already running."}, status_code=409)
    try:
        # Seed a running marker the UI can poll immediately.
        state["log_analysis"] = {"running": True, "source": source, "title": None,
                                 "result": "", "error": None, "at": None}

        def _worker():
            """Run the analysis and release the lock."""
            try:
                # Analyze only the recent window (same as the idle precompute), so the
                # LLM sees just the last-N-min of activity, not the whole tail.
                _run_log_analysis(source, window_minutes=_log_analysis_window_min())
            finally:
                _LOG_ANALYSIS_LOCK.release()

        # Run it in the background.
        threading.Thread(target=_worker, name="log-analysis", daemon=True).start()
    except Exception as e:  # noqa: BLE001
        # On error, release the lock and report.
        _LOG_ANALYSIS_LOCK.release()
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)
    return {"ok": True, "task_id": _LOG_ANALYSIS_TASK}


@router.get("/api/log-analysis")
async def log_analysis_status():
    """Current log-analysis state: running flag, the live partial (LLM tokens streamed
    so far), and the final result/error once done."""
    # Copy the current state.
    la = dict(state.get("log_analysis") or {"running": False, "result": "", "error": None})
    # While running, surface the live streamed tokens as the partial.
    if la.get("running"):
        task = (state.get("active_tasks") or {}).get(_LOG_ANALYSIS_TASK) or {}
        la["partial"] = task.get("stream", "")
    return la


# Default config values for a new install.
DEFAULT_ENV = {
    "GITHUB_TOKEN": "",
    "LLM_PROVIDER_1": "openai",
    "LLM_API_KEY_1": "",
    "LLM_MODEL_1": "gpt-4o",
    "LLM_BASE_URL_1": "",
    "LLM_PROVIDER_2": "anthropic",
    "LLM_API_KEY_2": "",
    "LLM_MODEL_2": "claude-opus-4-5",
    "LLM_BASE_URL_2": "",
    "LLM_PROVIDER_3": "google",
    "LLM_API_KEY_3": "",
    "LLM_MODEL_3": "gemini-1.5-pro",
    "LLM_BASE_URL_3": "",
    "LLM_PROVIDER_4": "ollama",
    "LLM_API_KEY_4": "",
    "LLM_MODEL_4": "",
    "LLM_BASE_URL_4": "",
    "QA_API_URL": "",
    "QA_REPO": "",
    "QA_TEST_COMMAND": "pytest",
    "POLL_INTERVAL_SECONDS": "3600",
    "UPDATE_API_URL": "",
    "HUB_QUERY_URL": "",
    "HUB_WS_URL": "",
    "HUB_AGENT_ID": "ab",
    "POST_UPDATE_COOLDOWN_MINUTES": "10",
    "LOG_FILE_PATH": "/var/log/ab.log",
    "DEV_BRANCH": "dev",
    "LLM_TIMEOUT": "900",
    "MAX_CONCURRENT_FIXES": "5",
    "TRIAGE_STRICTNESS": "Moderate",
    "LLM_RPM_1": "0",
    "LLM_RPM_2": "0",
    "LLM_RPM_3": "0",
    "LLM_RPM_4": "0",
    "LLM_MAX_RETRIES": "5",
    "LLM_BACKOFF_BASE": "2.0",
    "LLM_BACKOFF_MAX": "600.0",
    "LLM_MAX_CONCURRENT": "1",
    "PROD_VERIFICATION_DAYS": "7",
    "post_deploy_window_h": "6",
    "failed_retry_hours": "24",
    "failed_retry_max": "2",
    "MAX_ISSUES_PER_CYCLE": "15",
    "POLL_INTERVAL_SECONDS": "3600",
    "CHAT_SYSTEM_PROMPT": "",
    "CHAT_HISTORY_WINDOW": "20",
    "LLM_LOG_MAX_ENTRIES": "200",
    "LLM_LOG_MAX_CHARS": "60000",
    "SCHEDULER_WORK_START_HOUR": "7",
    "SCHEDULER_WORK_END_HOUR": "18",
    "SCHEDULER_DAILY_BUDGET": "50",
    "SCHEDULER_WORK_CAP_PCT": "25",
    "SCHEDULER_WORK_POLL_INTERVAL": "3600",
    "SCHEDULER_CRITICAL_LABEL": "critical",
    "SCHEDULER_BUG_LABEL": "bug",
}


# Live GitHub repo list for the settings "Monitored Repositories" multi-select.
# Cached in `state` with a TTL so we don't hit GitHub on every /settings load;
# a failed/missing-token fetch returns [] and the template falls back to the
# free-text "additional repos" input alone.
_GITHUB_REPOS_TTL = 300


def _fetch_github_repos_sync(token: str) -> list:
    """Best-effort list of the configured token's accessible GitHub repos
    (``owner/repo``). Filters to non-archived repos the user can push to (where
    AppBuilder could actually file/fix issues), sorted by name, capped at 200 so
    the settings page stays snappy. Returns ``[]`` on any failure."""
    # No token, no repos.
    if not token:
        return []
    try:
        # Collect pushable, non-archived repos, up to 200.
        gh = Github(token)
        repos = []
        for r in gh.get_user().get_repos(affiliation="owner,organization_member"):
            try:
                if getattr(r, "archived", False):
                    continue
                perms = getattr(r, "permissions", None)
                # Keep repos we can push to; skip read-only collaborator repos.
                if perms is not None and not getattr(perms, "push", False):
                    continue
                repos.append(r.full_name)
            except Exception:
                continue
            if len(repos) >= 200:
                break
        # Sort by name.
        repos.sort(key=lambda s: s.lower())
        return repos
    except Exception as e:
        logger.warning("settings: GitHub repo list fetch failed: %s", e)
        return []


def ensure_config_defaults(config):
    """Ensure runtime defaults for config options including PR auto-remediation."""
    # Local import: pr_remediate pulls in fix_engine, and routes.py is imported
    # very early in app start-up — keep it off the module-level import chain.
    from pr_remediate import DEFAULT_TARGET_SCORE as PR_REMEDIATE_DEFAULT_TARGET
    # PR auto-fix on, up to 3 tries.
    config.setdefault("pr_auto_remediate_enabled", True)
    config.setdefault("pr_auto_remediate_max_attempts", 3)
    # Promotion-PR fast lane: review new promotion-PR heads every 5 min (0 = off).
    config.setdefault("pr_review_fast_interval_s", 300)
    # Premium escalation: one extra remediation turn, past the ordinary
    # ceiling above, restricted to the top-tier models. Capped by a COUNT
    # because cost -- not capability -- is the binding constraint here.
    # 0 disables the extra turn entirely. See pr_remediate.premium_turn_available.
    config.setdefault("pr_remediate_premium_attempts", 1)
    # Review thrash (pr_remediate.remediation_stalled, review_progress): this
    # many heads in a row without a gain of pr_remediate_min_gain is thrash,
    # answered by pr_remediate_rework_limit consolidated reworks, then a human.
    config.setdefault("pr_remediate_stall_limit", 2)
    config.setdefault("pr_remediate_min_gain", 0.03)
    config.setdefault("pr_remediate_rework_limit", 1)
    # A rework that no model can run yet waits this many hours, at most, for one.
    config.setdefault("pr_remediate_rework_defer_hours", 24)
    config.setdefault("pr_remediate_fail_limit", 2)
    # AppBuilder's remediation OBJECTIVE, in one number: keep repairing a PR
    # until BOTH panels Approve at or above this confidence. See
    # pr_remediate.should_remediate — the single choke point that reads it.
    config.setdefault("pr_remediate_target_score", PR_REMEDIATE_DEFAULT_TARGET)
    # Remediate on ANY unresolved reviewer concern, not just an outright panel
    # denial: a single dissenting reviewer, or a low individual confidence,
    # is enough to ask for a repair.
    config.setdefault("pr_remediate_address_all_concerns", True)
    # Documentation PRs are reviewed but not accuracy-gated: a docs-only diff
    # skips the panels' verdict/confidence gate, and is not auto-remediated to
    # satisfy a critique nothing is waiting on. Containment gates (release
    # branch, locks, secrets/Tier-1, boundaries) still apply.
    config.setdefault("feature_automerge_docs_bypass_panel", True)
    # Opt out of the structural "never auto-merge into main/master" refusal.
    # OFF by default: merges into the release branch are owner-only unless the
    # operator deliberately turns this on (rapid-development mode). Enabling it
    # is NOT sufficient — the branch must also appear in
    # feature_automerge_target_branches.
    config.setdefault("feature_automerge_allow_release_branch", False)
    # Skip docs-only PRs by default.
    config.setdefault("pr_auto_remediate_skip_docs_only", True)
    # Promotion PRs (promote/*, backmerge/*) are skipped by default: a fix
    # committed onto a promotion branch reaches qa/main without ever having been
    # on dev. Turning this OFF is safe now that backmerge.yml carries qa back to
    # dev, and is required for an unattended dev -> qa -> main flow — otherwise a
    # panel that denies a promotion PR stalls the chain with nothing to repair it.
    config.setdefault("pr_auto_remediate_skip_promotion", True)
    # Panel 2 (state-logic) waits for panel 1's Approve (pr_review._state_panel_after);
    # off runs both panels on every pass.
    config.setdefault("pr_review_state_panel_waits", True)
    # How many times fix_one_pr may regenerate a fix, each retry told exactly why
    # the previous one failed (parse reason / panel critique / verification
    # error). Capped at pr_review.MAX_FIX_ATTEMPTS_CAP in pr_review.fix_one_pr;
    # the registered default is pr_review.DEFAULT_PR_FIX_MAX_ATTEMPTS (#1110),
    # imported lazily for the same start-up reason as pr_remediate above.
    from pr_review import DEFAULT_PR_FIX_MAX_ATTEMPTS
    config.setdefault("pr_fix_max_attempts", DEFAULT_PR_FIX_MAX_ATTEMPTS)
    # Return the same dict.
    return config


@router.get("/settings")
async def settings_page(request: Request):
    """Show the settings page with current values and defaults filled in."""
    # Imported here to keep it off the start-up import chain.
    from pr_remediate import DEFAULT_TARGET_SCORE as PR_REMEDIATE_DEFAULT_TARGET
    # Start from the defaults, overridden by .env values.
    load_dotenv(override=True)
    settings = DEFAULT_ENV.copy()
    for k in DEFAULT_ENV:
        val = os.getenv(k)
        if val: settings[k] = val
    # Load the config and fill in its defaults.
    config = load_config()
    ensure_config_defaults(config)
    # Self-log scan defaults ON (self-diagnosis) until explicitly turned off
    # via the Settings toggle; display-only default so the checkbox renders
    # checked on a never-saved install.
    # claude_binary lives in config (not DEFAULT_ENV), so expose it on `settings`
    # for the Settings form field to round-trip its saved value.
    settings["claude_binary"] = config.get("claude_binary", "")
    # LLM router routing bounds — display-only defaults so the Settings form
    # fields round-trip on a never-saved install (saved values ride in via
    # the **config merge below).
    settings.setdefault("llm_proxy_restrict", "")
    settings.setdefault("llm_proxy_pin", "")
    settings["dashboard_mission_control"] = config.get("dashboard_mission_control", True)
    # Ollama preload settings.
    settings["ollama_preload_timeout_s"] = config.get("ollama_preload_timeout_s", 3600)
    settings["gate_scans_on_model_preload"] = config.get("gate_scans_on_model_preload", True)
    settings["model_gate_max_wait_s"] = config.get("model_gate_max_wait_s", 3600)
    # Pretty-printed for the textarea editor; save_settings re-parses it back
    # to a list on save (feature_boundaries itself, not this string, is the
    # value everything else reads).
    settings["feature_boundaries_json"] = json.dumps(config.get("feature_boundaries") or [], indent=2)
    # Self-log scan on by default.
    config.setdefault("self_log_scan_enabled", True)
    config.setdefault("dismiss_no_code_change", True)
    # PR pre-review defaults OFF (opt-in); display-only default so the checkbox renders.
    config.setdefault("pr_review_enabled", False)
    config.setdefault("pr_review_human_override_enabled", False)
    config.setdefault("pr_review_lm_summary_repos", [])
    # Skeptical reviewer panel on PR pre-review (advisory) — OFF (opt-in sub-option).
    config.setdefault("pr_review_llm_enabled", False)
    # Narrow state-logic/control-flow panel on PR pre-review (advisory) — a SECOND,
    # independent opt-in sub-option (see pr_review._state_logic_review).
    config.setdefault("pr_review_state_logic_enabled", False)
    # Promotion-PR fast lane cadence (pr_review.scan_promotion_prs); 0 = off.
    config.setdefault("pr_review_fast_interval_s", 300)
    # Same PR defaults as ensure_config_defaults.
    config.setdefault("pr_auto_remediate_enabled", True)
    config.setdefault("pr_auto_remediate_max_attempts", 3)
    config.setdefault("pr_remediate_premium_attempts", 1)
    config.setdefault("pr_remediate_stall_limit", 2)
    config.setdefault("pr_remediate_min_gain", 0.03)
    config.setdefault("pr_remediate_rework_limit", 1)
    config.setdefault("pr_remediate_rework_defer_hours", 24)
    config.setdefault("pr_remediate_fail_limit", 2)
    config.setdefault("pr_remediate_target_score", PR_REMEDIATE_DEFAULT_TARGET)
    config.setdefault("pr_remediate_address_all_concerns", True)
    config.setdefault("feature_automerge_docs_bypass_panel", True)
    config.setdefault("feature_automerge_allow_release_branch", False)
    config.setdefault("pr_auto_remediate_skip_docs_only", True)
    config.setdefault("pr_auto_remediate_skip_promotion", True)
    # Panel 2 (state-logic) waits for panel 1's Approve (pr_review._state_panel_after);
    # off runs both panels on every pass.
    config.setdefault("pr_review_state_panel_waits", True)
    # Attested local review (scripts/local_review.py) replaces AB's paid panels for dev PRs.
    config.setdefault("pr_review_trust_local_review", True)
    config.setdefault("pr_review_local_review_branches", ["dev"])
    # Default owned by pr_review (#1110); lazy import keeps pr_review off the
    # start-up chain, same as ensure_config_defaults above.
    from pr_review import DEFAULT_PR_FIX_MAX_ATTEMPTS
    config.setdefault("pr_fix_max_attempts", DEFAULT_PR_FIX_MAX_ATTEMPTS)
    # Batch API off, prompt caching on.
    config.setdefault("batch_enabled", False)
    config.setdefault("prompt_caching_enabled", True)
    # Already-resolved verification: when a fix run produces no accepted change,
    # check whether the reported problem is already fixed in the tree and mark the
    # issue RESOLVED (not "failed") if so. Default ON. Threshold is the minimum
    # verifier confidence required before auto-resolving/closing.
    config.setdefault("verify_already_resolved", True)
    config.setdefault("precheck_landed_fix", True)
    config.setdefault("resolved_confidence_threshold", 0.85)
    # Source knobs (default ON keeps the LM bug-fix pipeline working; the per-
    # module log grid + fix-log-detected are opt-in, default OFF, so the operator
    # enables noisy sources one at a time).
    config.setdefault("bug_reports_enabled", True)
    config.setdefault("feature_requests_enabled", True)
    config.setdefault("fix_logdetected_enabled", False)
    config.setdefault("ghost_close_enabled", True)
    config.setdefault("held_requeue_enabled", True)
    config.setdefault("perf_reject_to_ops", True)
    config.setdefault("slow_findings_to_ops", True)
    config.setdefault("ops_alerts_auto_dismiss", True)
    config.setdefault("fix_frontier_last_attempt", True)
    config.setdefault("openrouter_free_first", True)
    # FIFO dispatch: when the per-cycle cap truncates the queue, the longest-
    # waiting issues go first (GitHub returns newest-first, so without this the
    # oldest stuck records never get a slot). On by default.
    config.setdefault("fix_fifo_oldest_first", True)
    config.setdefault("escalation_specific_titles", True)
    # Project skills (skills_loader.py) — repo-committed recipes (add-simulation,
    # dual-copy-guard, ...) AppBuilder follows for fix/build work. Feature
    # auto-drive's build stage depends entirely on these loading; previously
    # configurable only by editing config.json directly.
    config.setdefault("skills_enabled", True)
    config.setdefault("skills_repo", "lbockenstedt/lm")
    config.setdefault("skills_path", ".claude/skills")
    config.setdefault("skills_ttl_s", 3600)
    # Feature auto-drive (feature_drive.py / feature_build.py / pr_review.py's
    # _automerge_decision). Off by default; feature_boundaries seeds from
    # feature_boundary.DEFAULT_BOUNDARIES on first save (see save_settings)
    # rather than here, so an install that never opens this tab still gets a
    # sane starting list the moment it's turned on.
    config.setdefault("feature_drive_enabled", False)
    config.setdefault("feature_drive_label", "enhancement")
    config.setdefault("feature_drive_require_marker", True)
    config.setdefault("feature_drive_repos", [])
    config.setdefault("feature_drive_max_per_cycle", 1)
    # Per-cycle cap for the close/ship sweeps (close_merged_ai_fixes /
    # close_shipped_features). Default 20/cycle; raise it (close_sweep_per_cycle)
    # so a large merged-but-unclosed tail drains faster than the default without
    # a code change — the BACKLOG_NOT_CLOSING remedy the monitor names. Invalid or
    # missing values fall back to the default in workers._close_sweep_limit.
    from workers import SHIPPED_CHECK_PER_CYCLE
    config.setdefault("close_sweep_per_cycle", SHIPPED_CHECK_PER_CYCLE)
    config.setdefault("feature_build_timeout_s", 1800)
    config.setdefault("feature_require_docs", True)
    # Seed the feature boundaries.
    if "feature_boundaries" not in config:
        from feature_boundary import DEFAULT_BOUNDARIES
        config["feature_boundaries"] = DEFAULT_BOUNDARIES
    # Auto-merge — the deliberate, narrowly-scoped invariant exception (see
    # pr_review.py's module docstring + _automerge_decision). Several
    # independent gates, all default-closed: this toggle, feature_drive_enabled,
    # the per-repo allowlist, the per-target-branch allowlist, and the
    # confidence threshold (defaults to 1.0) — effectively OFF until an
    # operator deliberately enables it AND opts a repo in AND opts a target
    # branch in AND lowers the threshold. Global, not per-repo, to start.
    config.setdefault("feature_automerge_enabled", False)
    config.setdefault("feature_automerge_repos", [])
    # Opt-in allowlist of target branches auto-merge is permitted onto —
    # defaults to empty, same philosophy as feature_automerge_repos. Since
    # 2026-08-29 this (not PR authorship) is what keeps main structurally
    # ineligible: ANY PR (human or bot) targeting an allowlisted branch (e.g.
    # "dev") can clear _automerge_decision if both review panels approve at
    # threshold; a PR targeting main, or any branch not listed here, never
    # can. See pr_review._automerge_decision.
    config.setdefault("feature_automerge_target_branches", [])
    config.setdefault("feature_automerge_min_confidence", 1.0)
    config.setdefault("feature_automerge_require_clean", True)
    # DEFAULT-DENY allowlist gate (feature_allowlist): even a clean, high-
    # confidence, boundary-free PR only auto-merges if its diff is a provably-
    # additive shape (docs-only / log-only / tooltip-only). On by default so
    # the safe fallback for anything behaviour-changing is human approval.
    # `feature_automerge_allowlist` = None means "use feature_allowlist's
    # DEFAULT_ALLOWLIST"; an operator may narrow it to a subset.
    config.setdefault("feature_automerge_require_allowlist", True)
    config.setdefault("feature_automerge_allowlist", None)
    # Azure fleet access for the chat agent (az_console). OFF by default; when
    # on, the chat can diagnose the live LM servers via the secretless SP login
    # helper. Mutation is separately gated and defaults OFF (read-only), so the
    # safe default is diagnosis-only. Only available on LM-AB where the helper
    # exists; elsewhere the tools report Azure access as unavailable.
    config.setdefault("CHAT_AZURE_ENABLED", False)
    config.setdefault("CHAT_AZURE_ALLOW_MUTATION", False)
    config.setdefault("AZURE_LM_RESOURCE_GROUP", "LM")
    config.setdefault("AZURE_LOGIN_HELPER", "/usr/local/bin/lm-az-login")
    # No per-module log filing until chosen.
    config.setdefault("enabled_log_modules", [])
    # Module list for the per-module log-filing grid = the operator's module→repo
    # map keys (a module must map to a repo before its logs can be filed).
    _mrm = config.get("module_repo_map") or {}
    log_module_options = sorted(_mrm.keys()) if isinstance(_mrm, dict) else []
    # Per-repo test commands as text.
    repo_tests = config.get("repo_tests", {})
    repo_tests_str = ", ".join([f"{k}:{v}" for k, v in repo_tests.items()])
    # NEVER put the PAT itself in the render context. type="password" only masks
    # the field on screen — the value still ships in the HTML, so it was
    # readable via View Source, the DOM inspector, and anything that caches the
    # page. Blanking it HERE is only the first layer and is not sufficient on
    # its own: the context below merges **config AFTER **settings, so
    # config["GITHUB_TOKEN"] would reinstate the raw value. The authoritative
    # blanking lives in that merged dict, next to llm_proxy_api_key.
    settings["GITHUB_TOKEN"] = ""
    # Three distinct states, not two: stored in config.json, supplied only via
    # the environment, or absent. Every consumer resolves config-or-env
    # (pr_actions, fix_engine, llm_proxy, ...), so an env-only install has a
    # working token with nothing in config — the form must not claim it is
    # "stored", and must not imply a Clear here would revoke it.
    settings["GITHUB_TOKEN_configured"] = bool(
        config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN", ""))
    settings["GITHUB_TOKEN_from_env"] = bool(
        not config.get("GITHUB_TOKEN") and os.getenv("GITHUB_TOKEN", ""))
    # LLM timeout: config first, then the env setting.
    settings["LLM_TIMEOUT"] = config.get("LLM_TIMEOUT") or settings.get("LLM_TIMEOUT", "900")
    # Monitored labels as text.
    labels = config.get("monitored_labels", ["automated-fix"])
    settings["monitored_labels_str"] = ", ".join(labels)

    # Live multi-select options: cached GitHub repo list (TTL-bounded) UNION the
    # currently-monitored repos so any repo already monitored but not in the
    # fetched list (e.g. a fork the token can't enumerate) still shows as a
    # pre-checked checkbox the user can toggle off.
    cache = state.get("github_repos_cache") or {}
    # Use the cached list if fresh, else fetch it in a thread.
    now = time.time()
    if cache and (now - cache.get("ts", 0)) < _GITHUB_REPOS_TTL:
        github_repos = cache.get("repos", []) or []
    else:
        token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN", "")
        github_repos = await asyncio.to_thread(_fetch_github_repos_sync, token) if token else []
        state["github_repos_cache"] = {"ts": now, "repos": github_repos}
    # Monitored repo options.
    monitored = list(config.get("monitored_repos") or [])
    monitored_set = set(monitored)
    lm_summary_repos_set = {repo.casefold() for repo in (config.get("pr_review_lm_summary_repos") or [])
                            if isinstance(repo, str)}
    extra_monitored = [r for r in monitored if r not in set(github_repos)]
    repo_options = list(github_repos) + extra_monitored  # union, monitored last
    # Trusted repos use the same checkbox treatment: fetched GitHub list UNION
    # any already-trusted repos not in that list, so an external trusted repo
    # still shows as a toggleable pre-checked box.
    trusted = list(config.get("trusted_repos") or [])
    trusted_set = set(trusted)
    extra_trusted = [r for r in trusted if r not in set(github_repos)]
    trusted_options = list(github_repos) + extra_trusted
    # feature_drive_repos: empty list means "all monitored repos" (the
    # classifier's own default), same checkbox treatment as monitored/trusted.
    feature_drive_repos = list(config.get("feature_drive_repos") or [])
    feature_drive_repos_set = set(feature_drive_repos)
    extra_fd_repos = [r for r in feature_drive_repos if r not in set(github_repos)]
    feature_drive_repo_options = list(github_repos) + extra_fd_repos
    # feature_automerge_repos: SEPARATE opt-in list from feature_drive_repos —
    # a repo can build features without ever being allowed to auto-merge them.
    # Defaults to empty (nothing auto-merges); see routes.py's config.setdefault
    # above and pr_review._automerge_decision.
    feature_automerge_repos = list(config.get("feature_automerge_repos") or [])
    feature_automerge_repos_set = set(feature_automerge_repos)
    extra_am_repos = [r for r in feature_automerge_repos if r not in set(github_repos)]
    feature_automerge_repo_options = list(github_repos) + extra_am_repos
    # feature_automerge_target_branches: same checkbox pattern as the repo
    # selector above. The old free-text box carried a comment claiming there
    # was no cheap way to enumerate branches — but the promotion chain itself
    # (PROMOTE_ROUTES) is that enumeration, locally, with no GitHub API call.
    # Release branches are deliberately EXCLUDED from the options: pr_review
    # refuses main/master/default_branch structurally, so offering them as a
    # tickable box would advertise a choice that can never take effect.
    # Branches in the promotion chain, plus the dev branch.
    _am_release = {"main", "master", (config.get("default_branch") or "main")}
    _am_chain = []
    for _pr_src, _pr_dst in PROMOTE_ROUTES:
        for _pr_b in (_pr_src, _pr_dst):
            if _pr_b not in _am_chain:
                _am_chain.append(_pr_b)
    _am_dev = config.get("dev_branch") or "dev"
    if _am_dev not in _am_chain:
        _am_chain.append(_am_dev)
    # Offer release branches only if allowed.
    _am_allow_release = bool(config.get("feature_automerge_allow_release_branch", False))
    if _am_allow_release:
        # The opt-out is on, so main/master CAN now take effect — offer them
        # rather than hiding a choice that is currently real.
        feature_automerge_branch_options = list(_am_chain)
    else:
        feature_automerge_branch_options = [b for b in _am_chain if b not in _am_release]
    # The chosen target branches.
    feature_automerge_target_branches = parse_branch_names(
        config.get("feature_automerge_target_branches"))
    # Keep any already-configured branch visible even if it isn't in the chain,
    # so opening Settings can never silently drop a value the operator set.
    for _am_b in feature_automerge_target_branches:
        if _am_b not in feature_automerge_branch_options and (
                _am_allow_release or _am_b not in _am_release):
            feature_automerge_branch_options.append(_am_b)
    # As a set, for ticking boxes.
    feature_automerge_target_branches_set = set(feature_automerge_target_branches)

    # ── Premium escalation models ────────────────────────────────────────
    # Which models count as "top tier" changes faster than AppBuilder ships
    # (fable and gpt-6 arrived mid-cycle), so this is operator-editable rather
    # than a constant only a code change can move. Options come from the
    # configured llm_entries -- no API call, same spirit as the branch
    # selector -- and the effective allowlist (config value, else
    # fix_engine.DEFAULT_PREMIUM_FIX_ALLOWLIST) decides what renders ticked.
    #
    # Pre-ticking the defaults is load-bearing, not cosmetic: an unticked
    # checkbox submits nothing, so a form rendered with everything clear would
    # save an EMPTY allowlist on the next unrelated Settings save. Empty means
    # "no model is premium", which silently removes the reservation and lets
    # the cost-first picker spend the most expensive models on routine work --
    # exactly the failure this tier exists to prevent.
    from fix_engine import _premium_allowlist as _prem_patterns  # local: heavy import chain
    import model_families as _mf
    # Current premium patterns.
    _premium_patterns = list(_prem_patterns(config))
    # Configured model names, and which of them are premium.
    premium_model_options = sorted({
        (e.get("model") or "").strip()
        for e in (config.get("llm_entries") or [])
        if isinstance(e, dict) and (e.get("model") or "").strip()
    })
    premium_models_set = {
        m for m in premium_model_options
        if any(_mf.pattern_matches(p, m) for p in _premium_patterns)
    }
    # Any pattern that is a glob (or names a model not currently configured)
    # has no configured-model checkbox to live in. The Models & Ladders rebuild
    # renders those as checked "other pattern" boxes (premium_custom_boxes) so
    # opening Settings cannot silently drop a value the operator set; the old
    # free-text field is gone from the template, and premium_models_extra stays
    # computed here for the save path's backward-compatible merge and for any
    # caller/API that still reads it.
    _prem_model_names = {m.lower() for m in premium_models_set}
    premium_models_extra = ", ".join(
        p for p in _premium_patterns if p not in _prem_model_names)
    # Model-family wildcard checkboxes ("Opus*", "Nemotron*", ...): one tick
    # covers the whole family across OpenRouter :free, NVIDIA NIM, LM pool and
    # Claude. Checked when the family pattern is itself in the allowlist.
    premium_family_boxes = [
        {"pattern": _mf.family_pattern(f), "label": f,
         "checked": _mf.family_pattern(f) in _premium_patterns or f.lower() in _premium_patterns}
        for f in _mf.FAMILIES]
    # Saved patterns that are neither a configured model nor a family wildcard:
    # checked boxes, so a save round-trips them (replaces the old text field).
    _prem_family_pats = {fb["pattern"] for fb in premium_family_boxes}
    premium_custom_boxes = [
        {"pattern": p, "checked": True} for p in _premium_patterns
        if p not in _prem_model_names and p not in _prem_family_pats]

    # SECURITY: llm_credentials/llm_entries carry plaintext api_key values.
    # They used to flow into the template raw via the **config merge below,
    # which embedded every configured key directly in the served HTML
    # (readable via view-source, cached by any proxy, no JS required) — the
    # same class of leak GET /api/llm/config already guards against for API
    # consumers via safe_creds. Redact api_key to a presence flag here too;
    # the edit forms show a "•••• already set" placeholder instead of the
    # real value, and only send a NEW key back on save when the operator
    # actually types into the field (see saveCredential/saveEntry JS +
    # save_llm_credential/update_llm_entry's "only overwrite if present in
    # the payload" handling).
    _safe_llm_credentials = {
        p: {"base_url": v.get("base_url", ""), "has_key": bool(v.get("api_key"))}
        for p, v in (config.get("llm_credentials") or {}).items()
    }
    # health: per-entry "is this failing right now" for the Settings badge —
    # resolves the same provider/model/base_url an actual call would use (an
    # entry's own base_url overrides its provider's shared credential, same
    # fallback llm_client._iter_configured_endpoints applies) so the lookup
    # key matches what _call_provider_timed records against. See
    # llm_client.get_llm_entry_health's docstring for why this surfaces at
    # all (lm#452/#469/#444 found stuck on a permanently-broken entry with
    # no visible signal in the UI).
    import llm_client as _llm_client
    # Shared credentials, used to find each entry's URL.
    _llm_creds = config.get("llm_credentials") or {}
    _safe_llm_entries = [
        {**_public_llm_entry(e),
         "health": _llm_client.get_llm_entry_health(
             e.get("provider") or "openai", e.get("base_url") or (_llm_creds.get((e.get("provider") or "openai").lower().strip()) or {}).get("base_url", ""),
             e.get("model") or "")}
        for e in (config.get("llm_entries") or [])
    ]

    # Model Registry editor data — the curated rules as editable JSON (always
    # re-rendered from current config so a save from any tab round-trips it),
    # a read-only preview of the effective merged registry (curated rules +
    # auto-discovered stubs), and the unclassified auto stubs an operator
    # should promote to curated. See Phase 7c / plan §8.
    import model_registry as _registry
    # Curated rules from config, or the defaults.
    _curated = config.get("model_registry") or _registry.DEFAULT_MODEL_RULES
    # Lazy top-up: an existing config frozen before ollama2 (or any local/free
    # provider) gained a DEFAULT rule gets the missing rule appended here so it
    # shows in the JSON editor + preview and round-trips into persistence on the
    # next save. Idempotent, append-only — never reorders the operator's rules.
    _curated, _mr_added = _registry.upgrade_local_free_rules(_curated)
    _curated, _mr_added_cap = _registry.upgrade_capable_local_rules(_curated)
    _curated, _mr_claude_paid = _registry.reclassify_claude_cli_paid(_curated)
    _curated, _mr_claude_models = _registry.upgrade_claude_cli_model_rules(_curated)
    _curated, _mr_copilot_models = _registry.upgrade_copilot_model_rules(_curated)
    _curated, _mr_pool = _registry.upgrade_lm_pool_rule(_curated)
    _curated, _mr_pool_chat = _registry.upgrade_lm_pool_chat_support(_curated)
    _curated, _mr_oc_models = _registry.upgrade_ollama_cloud_model_rules(_curated)
    _curated, _mr_oc_tools = _registry.enable_ollama_cloud_tools(_curated)
    _curated, _mr_or_router = _registry.upgrade_openrouter_free_router_rule(_curated)
    _curated, _mr_or_nemotron = _registry.upgrade_openrouter_nemotron_free_rules(_curated)
    _curated, _mr_nvidia = _registry.upgrade_nvidia_model_rules(_curated)
    _curated, _mr_cp_tools = _registry.enable_copilot_tools(_curated)
    _curated, _mr_ranks = _registry.backfill_capability_ranks(_curated)
    _curated, _mr_speeds = _registry.backfill_speed_tiers(_curated)
    # The rules as JSON for the editor.
    _registry_rules_json = json.dumps(_curated, indent=2)
    # Auto-discovered rules.
    _auto = config.get("model_registry_auto") or []
    # Preview: curated rules, then auto ones.
    _registry_preview = (
        [{"provider": r.get("provider"), "match": r.get("match"),
          "cost_tier": r.get("cost_tier"), "max_complexity": r.get("max_complexity"),
          "context_window": r.get("context_window"),
          "speed_tier": _registry.speed_tier(r),
          "capability_rank": _registry.capability_rank(r),
          "supports_tools": r.get("supports_tools"),
          "native_agentic_tools": r.get("native_agentic_tools"),
          "supports_structured_output": r.get("supports_structured_output"),
          "supports_batch": r.get("supports_batch"),
          "source": "curated", "enabled": r.get("enabled", True)}
         for r in _curated] +
        [{"provider": r.get("provider"), "match": r.get("model"),
          "cost_tier": r.get("cost_tier"), "max_complexity": r.get("max_complexity"),
          "context_window": r.get("context_window"),
          "speed_tier": _registry.speed_tier(r),
          "capability_rank": _registry.capability_rank(r),
          "supports_tools": r.get("supports_tools"),
          "native_agentic_tools": r.get("native_agentic_tools"),
          "supports_structured_output": r.get("supports_structured_output"),
          "supports_batch": r.get("supports_batch"),
          "source": "auto", "enabled": True}
         for r in _auto]
    )
    # Auto rules that have no cost tier yet.
    _registry_unclassified = [
        {"provider": r.get("provider"), "model": r.get("model")}
        for r in _auto if (r.get("cost_tier") or "unknown") == "unknown"
    ]

    # Render the page, with all keys blanked.
    return templates.TemplateResponse(request=request, name="index.html", context={
        "view": "settings",
        "settings": {**settings, **config, "repo_tests_str": repo_tests_str, "monitored_labels_str": settings["monitored_labels_str"],
                     "llm_credentials": _safe_llm_credentials, "llm_entries": _safe_llm_entries,
                     # SECURITY: same rule as llm_credentials above -- the raw
                     # proxy key must never be embedded in the served HTML, so
                     # the field renders from a presence flag only.
                     "llm_proxy_api_key": "",
                     "llm_proxy_api_key_configured": bool(config.get("llm_proxy_api_key")),
                     # SECURITY: **config is merged AFTER **settings above, so
                     # config["GITHUB_TOKEN"] silently reinstates the raw PAT
                     # that settings_page blanked. This merged dict is what the
                     # template actually sees, so it is the only place the
                     # blanking is authoritative.
                     "GITHUB_TOKEN": "",
                     "GITHUB_TOKEN_configured": settings["GITHUB_TOKEN_configured"],
                     "GITHUB_TOKEN_from_env": settings["GITHUB_TOKEN_from_env"]},
        "registry_rules_json": _registry_rules_json,
        "registry_preview": _registry_preview,
        "registry_unclassified": _registry_unclassified,
        "available_labels": state.get("available_labels", []),
        "repo_options": repo_options,
        "monitored_set": monitored_set,
        "lm_summary_repos_set": lm_summary_repos_set,
        "trusted_options": trusted_options,
        "trusted_set": trusted_set,
        "feature_drive_repo_options": feature_drive_repo_options,
        "feature_drive_repos_set": feature_drive_repos_set,
        "feature_automerge_repo_options": feature_automerge_repo_options,
        "feature_automerge_branch_options": feature_automerge_branch_options,
        "feature_automerge_target_branches_set": feature_automerge_target_branches_set,
        "feature_automerge_repos_set": feature_automerge_repos_set,
        "premium_model_options": premium_model_options,
        "premium_models_set": premium_models_set,
        "premium_models_extra": premium_models_extra,
        "premium_family_boxes": premium_family_boxes,
        "premium_custom_boxes": premium_custom_boxes,
        "model_stages": _model_stage_rows(config, premium_model_options),
        "log_module_options": log_module_options,
        "health_check_fields": [
            {"key": k, "value": config.get(k, v), "step": "any" if isinstance(v, float) else "1"}
            for k, v in {**__import__("health_check").DEFAULTS,
                         **__import__("gh_actions_health").DEFAULTS,
                         **__import__("auto_scale").DEFAULTS}.items()
            if k not in ("health_check_enabled", "health_check_interval_s",
                         "gh_outage_backoff_enabled", "autoscale_enabled")],
        "autoscale_enabled": bool(config.get("autoscale_enabled", True)),
        "autoscale_catalog": __import__("auto_scale").CATALOG,
        "autoscale_vms": __import__("auto_scale").known_vms(config),
        "autoscale_allowed": config.get("autoscale_allowed") or {},
        "gh_outage_backoff_enabled": bool(config.get("gh_outage_backoff_enabled", True)),
        "fleet_checks_enabled": bool(config.get("fleet_checks_enabled", True)),
        "health_check_interval_min": round(float(config.get("health_check_interval_s", 1800)) / 60, 1),
        "health_check_enabled": bool(config.get("health_check_enabled", True)),
        "state": state,
    })


@router.get("/diagnostics")
async def diagnostics_page(request: Request):
    """Diagnostics view — versions, stale-code state, per-provider status, and
    update/restart state. Data is fetched live via /api/diagnostics by refreshDiagnostics()."""
    return templates.TemplateResponse(request=request, name="index.html", context={
        "view": "diagnostics",
        "state": state,
    })


@router.get("/release")
async def release_management_page(request: Request):
    """Release Management view — the dev -> qa -> main promotion controls.

    Moved out of the footer action bar: promotion is a deliberate release
    decision, not a one-click global op sitting next to Restart/Blackout, and
    the override needs room to explain itself. Every control here DISPATCHES
    promote.yml, which opens a pull request; nothing on this page merges or
    pushes to a branch."""
    return templates.TemplateResponse(request=request, name="index.html", context={
        "view": "release",
        "state": state,
    })


@router.post("/save_settings")
async def save_settings(request: Request):
    """Save the settings form into the config."""
    # Read the form and the current config.
    form_data = await request.form()
    data = dict(form_data)

    config_data = load_config()
    baseline = deepcopy(config_data)

    # Labels: any, none, or the chosen ones.
    labels_mode = data.get("label_mode", "SPECIFIC")
    if labels_mode == "ANY":
        labels = ["ANY"]
    elif labels_mode == "NONE":
        labels = ["NONE"]
    else:
        # ------------------------------------------------------------------
        # BUGFIX: 'dict' object has no attribute 'getlist'
        #
        # The previous code called form_data.getlist("monitored_labels")
        # inside a try/except AttributeError. However, if form_data is a
        # plain dict (not a Starlette FormData / MultiDict), calling
        # .getlist() raises an UNCAUGHT AttributeError in some code paths,
        # producing the log error: "'dict' object has no attribute 'getlist'".
        #
        # Fix: Use hasattr() to explicitly check whether the object supports
        # getlist() before calling it. If it does (Starlette FormData), use
        # getlist() to retrieve all checked checkbox values. If it does not
        # (plain dict), fall back to dict.get() with manual list handling so
        # we never raise an AttributeError.
        # ------------------------------------------------------------------
        if hasattr(form_data, "getlist"):
            labels_list = form_data.getlist("monitored_labels")
        else:
            # form_data is a plain dict — use .get() with manual list handling.
            val = form_data.get("monitored_labels", [])
            if isinstance(val, list):
                labels_list = val
            elif isinstance(val, str) and val:
                labels_list = [val]
            else:
                labels_list = []

        # Add any typed-in labels.
        custom_labels_raw = data.get("custom_labels", "")
        if custom_labels_raw:
            custom_labels = [x.strip() for x in custom_labels_raw.split(",") if x.strip()]
            labels_list.extend(custom_labels)

        # Use the default label if none were chosen.
        if not labels_list:
            labels = ["automated-fix"]
        else:
            labels = list(set(labels_list))

    # Save the labels if the form sent them.
    if "label_mode" in data or "monitored_labels" in form_data or "custom_labels" in data:
        config_data["monitored_labels"] = labels

    # Monitored repos now arrive as repeated checkbox values (getlist) plus an
    # optional free-text "additional repos" field for repos not in the fetched
    # GitHub list. Merge + dedup (preserve order). Handled here, NOT in the
    # `updates` dict below — dict(form_data) collapses multi-values to the last
    # checkbox, which would silently drop the rest.
    if hasattr(form_data, "getlist"):
        checked_repos = form_data.getlist("monitored_repos")
    else:
        checked_repos = [data["monitored_repos"]] if data.get("monitored_repos") else []
    # Merge in the typed-in repos and remove duplicates.
    extra_raw = data.get("monitored_repos_extra", "") or ""
    extra_repos = [clean_repo_name(x.strip()) for x in extra_raw.replace("\\n", ",").split(",") if x.strip()]
    monitored_repos = [clean_repo_name(x) for x in checked_repos if x and str(x).strip()]
    for r in extra_repos:
        if r and r not in monitored_repos:
            monitored_repos.append(r)
    config_data["monitored_repos"] = list(dict.fromkeys(monitored_repos))
    summary_repos = {clean_repo_name(repo).casefold()
                     for repo in form_data.getlist("pr_review_lm_summary_repos")}
    config_data["pr_review_lm_summary_repos"] = [
        repo for repo in config_data["monitored_repos"] if repo.casefold() in summary_repos
    ]

    # Trusted repos: same checkbox + free-text treatment as monitored.
    if hasattr(form_data, "getlist"):
        checked_trusted = form_data.getlist("trusted_repos")
    else:
        checked_trusted = [data["trusted_repos"]] if data.get("trusted_repos") else []
    # Merge in the typed-in trusted repos and remove duplicates.
    extra_trusted_raw = data.get("trusted_repos_extra", "") or ""
    extra_trusted = [clean_repo_name(x.strip()) for x in extra_trusted_raw.replace("\\n", ",").split(",") if x.strip()]
    trusted_repos = [clean_repo_name(x) for x in checked_trusted if x and str(x).strip()]
    for r in extra_trusted:
        if r and r not in trusted_repos:
            trusted_repos.append(r)
    config_data["trusted_repos"] = list(dict.fromkeys(trusted_repos))

    # Settings copied from the form, each with a clean-up function. The thrash
    # knobs reuse review_progress's clamps (imported here, as the settings tests
    # run this function on its own) so the form and the readers cannot disagree.
    import review_progress as _rp
    updates = {
        "default_branch": lambda v: v,
        "dev_branch": lambda v: v,
        # Branch-cleanup policy. Stored as lists so branch_policy can consume
        # them directly; the form supplies a comma-separated string.
        "protected_branches": parse_branch_names,
        "auto_branch_prefixes": parse_branch_names,
        # Release lock: branches AppBuilder must NOT auto-merge into until
        # unlocked (review still runs; PRs stack up). Stored as a list so
        # branch_policy.is_release_locked can consume it directly.
        "release_locked_branches": parse_branch_names,
        # GITHUB_TOKEN is handled after this loop: the form no longer renders
        # the saved PAT, so an empty field means "unchanged", not "clear it".
        # Leaving it here would let a plain Save wipe the token.
        "LLM_PROVIDER_1": lambda v: v,
        "LLM_API_KEY_1": lambda v: v,
        "LLM_MODEL_1": lambda v: v,
        "LLM_BASE_URL_1": lambda v: v,
        "LLM_PROVIDER_2": lambda v: v,
        "LLM_API_KEY_2": lambda v: v,
        "LLM_MODEL_2": lambda v: v,
        "LLM_BASE_URL_2": lambda v: v,
        "LLM_PROVIDER_3": lambda v: v,
        "LLM_API_KEY_3": lambda v: v,
        "LLM_MODEL_3": lambda v: v,
        "LLM_BASE_URL_3": lambda v: v,
        "LLM_PROVIDER_4": lambda v: v,
        "LLM_API_KEY_4": lambda v: v,
        "LLM_MODEL_4": lambda v: v,
        "LLM_BASE_URL_4": lambda v: v,
        "LLM_TIMEOUT": lambda v: v,
        "MAX_CONCURRENT_FIXES": lambda v: v,
        "TRIAGE_STRICTNESS": lambda v: v,
        "LLM_RPM_1": lambda v: v,
        "LLM_RPM_2": lambda v: v,
        "LLM_RPM_3": lambda v: v,
        "LLM_RPM_4": lambda v: v,
        "LLM_MAX_RETRIES": lambda v: v,
        "LLM_BACKOFF_BASE": lambda v: v,
        "LLM_BACKOFF_MAX": lambda v: v,
        "LLM_MAX_CONCURRENT": lambda v: v,
        "PROD_VERIFICATION_DAYS": lambda v: v,
        "post_deploy_window_h": lambda v: v,
        "failed_retry_hours": lambda v: v,
        "failed_retry_max": lambda v: v,
        "MAX_ISSUES_PER_CYCLE": lambda v: v,
        "POLL_INTERVAL_SECONDS": lambda v: v,
        "self_diagnosis_repo": lambda v: clean_repo_name(v.strip()) if v and v.strip() else "",
        # File-a-Bug: which repo ab files user-submitted WebUI bug reports
        # into (and where the fix pipeline then runs). Defaults to lbockenstedt/lm.
        "bug_report_repo": lambda v: clean_repo_name(v.strip()) if v and v.strip() else "",
        "module_repo_map": lambda v: parse_module_repo_map(v),
        # Chat-agent numeric settings (stored as strings by the form; coerce to int).
        "CHAT_TOOL_MAX_ITERATIONS": lambda v: int(v) if str(v).strip().isdigit() else CHAT_CONFIG_DEFAULTS["CHAT_TOOL_MAX_ITERATIONS"],
        "CHAT_TOOL_MAX_TOKENS": lambda v: int(v) if str(v).strip().isdigit() else CHAT_CONFIG_DEFAULTS["CHAT_TOOL_MAX_TOKENS"],
        "CHAT_INDEX_ISSUE_LIMIT": lambda v: int(v) if str(v).strip().isdigit() else CHAT_CONFIG_DEFAULTS["CHAT_INDEX_ISSUE_LIMIT"],
        "CHAT_INDEX_CACHE_TTL": lambda v: int(v) if str(v).strip().isdigit() else CHAT_CONFIG_DEFAULTS["CHAT_INDEX_CACHE_TTL"],
        "CHAT_FIX_PROPOSAL_TTL": lambda v: int(v) if str(v).strip().isdigit() else CHAT_CONFIG_DEFAULTS["CHAT_FIX_PROPOSAL_TTL"],
        "FIX_MAX_FILES": lambda v: max(1, int(v)) if str(v).strip().isdigit() else CHAT_CONFIG_DEFAULTS["FIX_MAX_FILES"],
        "FIX_MAX_FILE_CHARS": lambda v: max(1, int(v)) if str(v).strip().isdigit() else CHAT_CONFIG_DEFAULTS["FIX_MAX_FILE_CHARS"],
        "FIX_MAX_CONTEXT_CHARS": lambda v: max(1, int(v)) if str(v).strip().isdigit() else CHAT_CONFIG_DEFAULTS["FIX_MAX_CONTEXT_CHARS"],
        "FIX_MAX_OUTPUT_TOKENS": lambda v: max(1, int(v)) if str(v).strip().isdigit() else CHAT_CONFIG_DEFAULTS["FIX_MAX_OUTPUT_TOKENS"],
        "HEARTBEAT_STALE_S": lambda v: max(30, int(v)) if str(v).strip().isdigit() else CHAT_CONFIG_DEFAULTS["HEARTBEAT_STALE_S"],
        "heartbeat_exclude": lambda v: [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else ([s.strip() for s in str(v).replace(",", "\n").splitlines() if s.strip()] if v else []),
        "CHAT_SYSTEM_PROMPT": lambda v: v.strip() if v else "",
        "CHAT_HISTORY_WINDOW": lambda v: int(v) if str(v).strip().isdigit() else 20,
        "LLM_LOG_MAX_ENTRIES": lambda v: int(v) if str(v).strip().isdigit() else 200,
        "LLM_LOG_MAX_CHARS": lambda v: int(v) if str(v).strip().isdigit() else 60000,
        "SCHEDULER_WORK_START_HOUR": lambda v: int(v) if str(v).strip().isdigit() else 7,
        "SCHEDULER_WORK_END_HOUR": lambda v: int(v) if str(v).strip().isdigit() else 18,
        "SCHEDULER_DAILY_BUDGET": lambda v: int(v) if str(v).strip().isdigit() else 50,
        "SCHEDULER_WORK_CAP_PCT": lambda v: int(v) if str(v).strip().isdigit() else 25,
        "SCHEDULER_WORK_POLL_INTERVAL": lambda v: int(v) if str(v).strip().isdigit() else 3600,
        "SCHEDULER_CRITICAL_LABEL": lambda v: v.strip() if v else "critical",
        "SCHEDULER_BUG_LABEL": lambda v: v.strip() if v else "bug",
        "QA_API_URL": lambda v: v.strip() if v else "",
        "QA_REPO": lambda v: v.strip() if v else "",
        "QA_TEST_COMMAND": lambda v: v.strip() if v else "pytest",
        "HUB_QUERY_URL": lambda v: v.strip() if v else "",
        "HUB_WS_URL": lambda v: v.strip() if v else "",
        "HUB_AGENT_ID": lambda v: v.strip() if v else "ab",
        "POST_UPDATE_COOLDOWN_MINUTES": lambda v: max(0, int(v)) if str(v).isdigit() else 10,
        # Scheduled promotion cadence (promote_ops / promote_scheduler_worker).
        # Hours between auto-opening a promotion PR for each hop; 0 = that hop is
        # off. qa->main defaults to 0 so production is never promoted on a timer
        # unless explicitly turned on.
        "promote_schedule_dev_to_qa_hours": lambda v: max(0, int(v)) if str(v).strip().lstrip("-").isdigit() else 24,
        "promote_schedule_qa_to_main_hours": lambda v: max(0, int(v)) if str(v).strip().lstrip("-").isdigit() else 0,
        "promote_schedule_check_interval_min": lambda v: max(1, int(v)) if str(v).strip().isdigit() else 30,
        "promote_schedule_repo": lambda v: (v.strip() if v and v.strip() else "__all__"),
        # Promotion-PR fast lane cadence in seconds (pr_review.scan_promotion_prs); 0 = off.
        "pr_review_fast_interval_s": lambda v: max(0, int(v)) if str(v).strip().isdigit() else 300,
        # Remediation soft stop (pr_remediate.remediation_stalled); 0 = off.
        "pr_remediate_stall_limit": lambda v: max(0, int(v)) if str(v).strip().isdigit() else 2,
        # Review-thrash knobs, clamped by the same helpers that read them.
        "pr_remediate_min_gain": lambda v: _rp.min_gain({"pr_remediate_min_gain": v}),
        "pr_remediate_rework_limit": lambda v: _rp.rework_limit({"pr_remediate_rework_limit": v}),
        "pr_remediate_rework_defer_hours": lambda v: _rp.rework_defer_hours({"pr_remediate_rework_defer_hours": v}),
        "pr_remediate_fail_limit": lambda v: _rp.fail_limit({"pr_remediate_fail_limit": v}),
    }


    # Apply each setting the form sent; a blank repo list becomes empty.
    for key, transform in updates.items():
        if key in data:
            val = data[key]
            if "repos" in key and not val:
                config_data[key] = []
            else:
                config_data[key] = transform(val)

    # Provider priority order (Settings -> Models & Ladders): an explicit choice
    # persists as the group list; the "Default" option (blank / unrecognized)
    # REMOVES the key so the picker keeps its legacy performance ordering —
    # absence is the backward-compatible state, handled here rather than in the
    # updates dict because the transform must be able to delete the key.
    if "provider_priority_order" in data:
        _prio = normalize_provider_priority_order(data.get("provider_priority_order"))
        if _prio:
            config_data["provider_priority_order"] = list(_prio)
        else:
            config_data.pop("provider_priority_order", None)

    # Secret field, write-only in the UI. A blank submit means "the operator did
    # not retype it" and must KEEP the stored PAT — otherwise saving any
    # unrelated setting would silently break every GitHub call. Revoking is
    # explicit, via the same __CLEAR__ sentinel llm_proxy_api_key and the OIDC
    # client secret use, so "unchanged" and "clear" remain distinct states.
    if "GITHUB_TOKEN" in data:
        _submitted_token = str(data.get("GITHUB_TOKEN") or "").strip()
        if _submitted_token == "__CLEAR__":
            config_data["GITHUB_TOKEN"] = ""
        elif _submitted_token:
            config_data["GITHUB_TOKEN"] = _submitted_token

    # Checkbox settings: "on" means enabled.
    config_data["direct_push_enabled"] = data.get("direct_push_enabled") == "on"
    # Scheduled-promotion master switch (default OFF). When on, the
    # promote_scheduler_worker opens dev->qa (and, if its cadence > 0, qa->main)
    # promotion PRs on the configured interval. It only OPENS PRs — merging still
    # goes through every existing gate.
    config_data["promote_schedule_enabled"] = data.get("promote_schedule_enabled") == "on"
    # Unchecked checkboxes are simply absent from the form, so an explicit
    # comparison is what distinguishes "off" from "not submitted".
    config_data["delete_merged_branches"] = data.get("delete_merged_branches") == "on"
    config_data["dashboard_mission_control"] = data.get("dashboard_mission_control") == "on"
    # Agentic LLM router (/v1/messages) toggles. agentic_default (OFF): route
    # every proxy request through AppBuilder's agent loop, not just model=
    # ab-agent. autofix_enabled (OFF, a second gate behind the required key):
    # let the agentic router trigger real fixes — still panel + boundary gated.
    config_data["llm_proxy_agentic_default"] = data.get("llm_proxy_agentic_default") == "on"
    config_data["llm_proxy_autofix_enabled"] = data.get("llm_proxy_autofix_enabled") == "on"
    # LLM router routing bounds (normal, non-agentic mode): restrict to an
    # endpoint class (local/cloud/claude; blank = no restriction) and/or pin one
    # exact endpoint ("provider|base_url|model"). Pointing the claude CLI at this
    # router with restrict=local keeps the whole loop on the LM pool.
    config_data["llm_proxy_restrict"] = str(data.get("llm_proxy_restrict") or "").strip().lower()
    config_data["llm_proxy_pin"] = str(data.get("llm_proxy_pin") or "").strip()
    # LLM router API key. /v1/* bypasses the WebUI session middleware and does
    # its own key check, and llm_proxy._authorized now FAILS CLOSED, so this is
    # the only thing standing between the router (and the agentic fix pipeline
    # behind it) and anyone who can reach the host.
    #
    # Same secret discipline as the OIDC client_secret and the llm_credentials
    # api_keys: the field is never rendered with its real value, so a blank
    # submit means "operator did not retype it" and must KEEP the stored key
    # rather than wipe it -- otherwise saving any other Automation setting
    # would silently disable authentication. Clearing is explicit.
    if "llm_proxy_api_key" in data:
        _pk = str(data.get("llm_proxy_api_key") or "")
        if _pk.strip() == "__CLEAR__":
            config_data["llm_proxy_api_key"] = ""
        elif _pk.strip():
            config_data["llm_proxy_api_key"] = _pk.strip()
    # PR pre-review toggle (default OFF): comment parity/drift findings on open PRs.
    config_data["pr_review_enabled"] = data.get("pr_review_enabled") == "on"
    if "pr_review_human_override_present" in data:
        config_data["pr_review_human_override_enabled"] = data.get("pr_review_human_override_enabled") == "on"
    # Advisory skeptical-panel sub-option (unifies PR review with the AI-fix reviewer).
    config_data["pr_review_llm_enabled"] = data.get("pr_review_llm_enabled") == "on"
    # Advisory state-logic/control-flow panel sub-option (independent of the above).
    config_data["pr_review_state_logic_enabled"] = data.get("pr_review_state_logic_enabled") == "on"
    # Panel 2 waits for panel 1's Approve (pr_review._state_panel_after); default on.
    config_data["pr_review_state_panel_waits"] = data.get("pr_review_state_panel_waits") == "on"
    # Trust a local review attested in the PR body (pr_review._local_review); branches default to dev.
    config_data["pr_review_trust_local_review"] = data.get("pr_review_trust_local_review") == "on"
    config_data["pr_review_local_review_branches"] = parse_branch_names(
        data.get("pr_review_local_review_branches")) or ["dev"]
    # Test-regression sub-option (default OFF): actually clones + runs the repo's
    # test suite for a PR's head vs. base branch and flags NEW failures — real
    # code execution against PR-authored content, opt-in per install (see
    # check_test_regressions.py for why this is a different risk/cost class
    # from the other, pure-static Tier-1 checks).
    config_data["pr_test_regression_enabled"] = data.get("pr_test_regression_enabled") == "on"
    # Batch API and prompt caching.
    config_data["batch_enabled"] = data.get("batch_enabled") == "on"
    config_data["prompt_caching_enabled"] = data.get("prompt_caching_enabled") == "on"
    # Mark already-fixed issues RESOLVED instead of "failed" when a run produces no
    # accepted change and the problem is verified already-present in the tree.
    config_data["verify_already_resolved"] = data.get("verify_already_resolved") == "on"
    config_data["precheck_landed_fix"] = data.get("precheck_landed_fix") == "on"
    # File-a-Bug toggle (defaults on so the footer button works out of the box).
    config_data["bug_report_enabled"] = data.get("bug_report_enabled") != "off"
    # QA and review options.
    config_data["qa_enabled"] = data.get("qa_enabled") == "on"
    config_data["skip_review"] = data.get("skip_review") == "on"
    # Log Analysis window / idle-precompute interval in minutes (default 30). Governs
    # both how far back the LLM looks and how often the idle snapshot refreshes.
    _lai = str(data.get("log_analysis_interval_min") or "").strip()
    try:
        config_data["log_analysis_interval_min"] = max(1, int(_lai)) if _lai else 30
    except (TypeError, ValueError):
        config_data["log_analysis_interval_min"] = 30
    # Post-boot grace (seconds) before AppBuilder runs LLM/scan work — lets ollama +
    # services finish starting after a reboot so it doesn't 404 on /api/chat. 0 = off.
    _sg = str(data.get("startup_grace_seconds") or "").strip()
    try:
        config_data["startup_grace_seconds"] = max(0, int(_sg)) if _sg else 300
    except (TypeError, ValueError):
        config_data["startup_grace_seconds"] = 300
    # Hold scans until the ensemble models are resident (default on). Ollama
    # serialises requests, so a scan that starts first queues the preload behind a
    # multi-minute CPU build.
    config_data["gate_scans_on_model_preload"] = bool(data.get("gate_scans_on_model_preload"))
    # Cap on that wait, so a preload that can never succeed cannot wedge scanning.
    _mg = str(data.get("model_gate_max_wait_s") or "").strip()
    try:
        config_data["model_gate_max_wait_s"] = max(60, int(_mg)) if _mg else 3600
    except (TypeError, ValueError):
        config_data["model_gate_max_wait_s"] = 3600
    # How long to allow a MODEL LOAD (preload) before giving up. Separate from
    # LLM_TIMEOUT, which bounds inference: a cold load is disk -> RAM plus a
    # num_ctx-sized KV allocation, and on a CPU-only box a 14B at 32k context can
    # exceed the old hardcoded 900s. Default 3600.
    _pt = str(data.get("ollama_preload_timeout_s") or "").strip()
    try:
        config_data["ollama_preload_timeout_s"] = max(60, int(_pt)) if _pt else 3600
    except (TypeError, ValueError):
        config_data["ollama_preload_timeout_s"] = 3600
    # Absolute path to the `claude` CLI. The service runs as its own user with
    # systemd's minimal PATH, so a binary that resolves in an operator's shell can
    # be invisible here; claude_bin() probes the usual install dirs, and this is
    # the escape hatch when it lives somewhere else. Blank = auto-detect.
    config_data["claude_binary"] = str(data.get("claude_binary") or "").strip()
    # Ollama context window (num_ctx). Default 16384 so fix/log prompts don't 400 with
    # "prompt is longer than the context length". Raise for very large prompts.
    _nc = str(data.get("ollama_num_ctx") or "").strip()
    try:
        config_data["ollama_num_ctx"] = max(2048, int(_nc)) if _nc else 32768
    except (TypeError, ValueError):
        config_data["ollama_num_ctx"] = 32768
    # Ollama CPU threads (num_thread). 0 = ollama default (~physical cores). Raise on a
    # CPU box to speed the big models — set to your allocated physical core count.
    _nt = str(data.get("ollama_num_thread") or "").strip()
    try:
        config_data["ollama_num_thread"] = max(0, int(_nt)) if _nt else 0
    except (TypeError, ValueError):
        config_data["ollama_num_thread"] = 0
    # Keep ollama models resident (keep_alive; -1 = forever) + preload them at startup so
    # the ensemble doesn't reload big models from disk on every switch.
    config_data["ollama_keep_alive"] = (str(data.get("ollama_keep_alive") or "").strip() or "-1")
    # Preload models unless turned off.
    config_data["ollama_preload_models"] = data.get("ollama_preload_models") != "off"
    # OLLAMA_MAX_LOADED_MODELS — how many models the ollama SERVER keeps resident at once.
    # Written to ollama's systemd env by Local LLM Setup (set >= ensemble size to hold all
    # models loaded). Server-side setting, not per-request.
    _ml = str(data.get("ollama_max_loaded_models") or "").strip()
    try:
        config_data["ollama_max_loaded_models"] = max(1, int(_ml)) if _ml else 3
    except (TypeError, ValueError):
        config_data["ollama_max_loaded_models"] = 3
    # Heartbeat triage files issues for modules with a missing/stale heartbeat
    # but NO error in the logs. Off by default (error-log-only filing); opt-in
    # if you want dead-module detection independent of the error log.
    config_data["heartbeat_triage_enabled"] = data.get("heartbeat_triage_enabled") == "on"
    # ── Source noise-control knobs ────────────────────────────────────────────
    # BugFixes from LM (default ON — keeps the bug-fix pipeline working).
    config_data["bug_reports_enabled"] = data.get("bug_reports_enabled") != "off"
    # Feature Requests from LM (default ON; independently toggleable).
    config_data["feature_requests_enabled"] = data.get("feature_requests_enabled") != "off"
    # Project skills (skills_loader.py). Default-ON via config.setdefault above
    # (settings_page), so a genuine uncheck on THIS save is trustworthy — unlike
    # the != "off" idiom used just above, which needs a hidden "off" companion
    # input that doesn't exist for this field, so it's read the unambiguous way.
    config_data["skills_enabled"] = data.get("skills_enabled") == "on"
    # Where to load skills from, and how long to cache them.
    config_data["skills_repo"] = (data.get("skills_repo") or "lbockenstedt/lm").strip()
    config_data["skills_path"] = (data.get("skills_path") or ".claude/skills").strip()
    _skills_ttl = str(data.get("skills_ttl_s") or "").strip()
    config_data["skills_ttl_s"] = int(_skills_ttl) if _skills_ttl.isdigit() else 3600

    # ── Feature auto-drive (Phase 1: classify only) ─────────────────────────
    _save_warnings = []
    # Feature drive switches and per-cycle limit.
    config_data["feature_drive_enabled"] = data.get("feature_drive_enabled") == "on"
    config_data["feature_drive_label"] = (data.get("feature_drive_label") or "enhancement").strip()
    config_data["feature_drive_require_marker"] = data.get("feature_drive_require_marker") == "on"
    _fdmpc = str(data.get("feature_drive_max_per_cycle") or "").strip()
    config_data["feature_drive_max_per_cycle"] = int(_fdmpc) if _fdmpc.isdigit() else 1
    # List-type, same getlist-merge pattern as monitored_repos (routes.py's own
    # BUGFIX comment above explains why this must live OUTSIDE the `updates`
    # dict: dict(form_data) collapses repeated values to the last one).
    if hasattr(form_data, "getlist"):
        _fd_checked = form_data.getlist("feature_drive_repos")
    else:
        _v = data.get("feature_drive_repos")
        _fd_checked = [_v] if _v else []
    # Merge in the typed-in repos and remove duplicates.
    _fd_extra_raw = data.get("feature_drive_repos_extra", "") or ""
    _fd_extra = [clean_repo_name(x.strip()) for x in _fd_extra_raw.replace("\n", ",").split(",") if x.strip()]
    _fd_repos = [clean_repo_name(x) for x in _fd_checked if x and str(x).strip()]
    for _r in _fd_extra:
        if _r and _r not in _fd_repos:
            _fd_repos.append(_r)
    config_data["feature_drive_repos"] = list(dict.fromkeys(_fd_repos))

    # Boundary list — a JSON textarea, always re-rendered with the CURRENT
    # value on every page load (settings_page: settings["feature_boundaries_json"]),
    # so a save from any OTHER tab round-trips it unchanged rather than wiping
    # it. Bad JSON / wrong shape here is a mistake worth telling the operator
    # about, but must never silently discard their already-saved list — on any
    # validation failure this branch simply doesn't touch config_data, so the
    # value load_config() already put there (a few lines up) survives.
    if "feature_boundaries_json" in data:
        _fb_raw = data.get("feature_boundaries_json") or "[]"
        try:
            _fb_parsed = json.loads(_fb_raw)
            if not isinstance(_fb_parsed, list):
                raise ValueError("must be a JSON array")
            for _b in _fb_parsed:
                if not isinstance(_b, dict) or not _b.get("id"):
                    raise ValueError("every boundary needs at least an \"id\"")
            config_data["feature_boundaries"] = _fb_parsed
        except Exception as _fbe:
            _save_warnings.append(f"feature_boundaries JSON was invalid ({_fbe}) — kept the previous value")

    # Model Registry — the curated capability/cost rules, a JSON textarea always
    # re-rendered from current config (settings_page: registry_rules_json) so a
    # save from any OTHER tab round-trips it unchanged. Same boundary discipline
    # as feature_boundaries above: validate HERE in the imperative block (never
    # the `updates` table, which also writes .env), and on any failure leave
    # config_data["model_registry"] untouched so the previous rules survive.
    if "model_registry_json" in data:
        _mr_raw = data.get("model_registry_json") or "[]"
        try:
            _mr_parsed = json.loads(_mr_raw)
            if not isinstance(_mr_parsed, list):
                raise ValueError("must be a JSON array")
            for _r in _mr_parsed:
                if not isinstance(_r, dict) or not _r.get("id"):
                    raise ValueError("every rule needs at least an \"id\"")
                if not _r.get("provider") or not _r.get("match"):
                    raise ValueError("every rule needs a \"provider\" and a \"match\" glob")
            config_data["model_registry"] = _mr_parsed
        except Exception as _mre:
            _save_warnings.append(f"model_registry JSON was invalid ({_mre}) — kept the previous rules")
        else:
            # Belt-and-suspenders top-up on save too: if a save arrives whose
            # rules predate a local/free default (e.g. ollama2), append the
            # missing local/free rule so the persisted list is complete.
            # Idempotent + append-only. Mirrors the settings_page read top-up.
            import model_registry as _registry_save
            config_data["model_registry"], _ = _registry_save.upgrade_local_free_rules(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.upgrade_capable_local_rules(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.reclassify_claude_cli_paid(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.upgrade_claude_cli_model_rules(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.upgrade_copilot_model_rules(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.upgrade_lm_pool_rule(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.upgrade_lm_pool_chat_support(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.upgrade_ollama_cloud_model_rules(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.enable_ollama_cloud_tools(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.upgrade_openrouter_free_router_rule(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.upgrade_openrouter_nemotron_free_rules(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.upgrade_nvidia_model_rules(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.enable_copilot_tools(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.backfill_capability_ranks(
                config_data["model_registry"])
            config_data["model_registry"], _ = _registry_save.backfill_speed_tiers(
                config_data["model_registry"])

    # Feature build time limit and the docs requirement.
    config_data["feature_build_timeout_s"] = int(data.get("feature_build_timeout_s")) \
        if str(data.get("feature_build_timeout_s") or "").strip().isdigit() else 1800
    config_data["feature_require_docs"] = data.get("feature_require_docs") == "on"

    # ── Auto-merge (the deliberate invariant exception — see pr_review.py) ──
    config_data["feature_automerge_enabled"] = data.get("feature_automerge_enabled") == "on"
    config_data["feature_automerge_require_clean"] = data.get("feature_automerge_require_clean") == "on"
    # The DEFAULT-DENY additive allowlist. Previously had no save handler at all,
    # so it was pinned on and the only way to change it was hand-editing
    # /etc/ab/config.json. Turning it OFF widens auto-merge from "docs/log/
    # tooltip-only diffs" to ANY diff that clears the other gates, so it is the
    # single most consequential switch in this block. main stays owner-only
    # regardless — pr_review refuses release branches structurally.
    config_data["feature_automerge_require_allowlist"] = data.get("feature_automerge_require_allowlist") == "on"
    # Opt out of the structural release-branch refusal (rapid-development mode).
    # Deliberately a separate switch from the branch list below: unlocking the
    # invariant and choosing the branch stay two distinct acts, so no single
    # stray edit can put main back in scope.
    config_data["feature_automerge_allow_release_branch"] = \
        data.get("feature_automerge_allow_release_branch") == "on"
    # Minimum confidence, kept between 0 and 1.
    _amc = str(data.get("feature_automerge_min_confidence") or "").strip()
    try:
        config_data["feature_automerge_min_confidence"] = max(0.0, min(1.0, float(_amc))) if _amc else 1.0
    except (TypeError, ValueError):
        config_data["feature_automerge_min_confidence"] = 1.0
    # Same list pattern as feature_drive_repos above — a SEPARATE opt-in list,
    # deliberately not unioned with it (a repo can build without ever being
    # allowed to auto-merge).
    if hasattr(form_data, "getlist"):
        _am_checked = form_data.getlist("feature_automerge_repos")
    else:
        _v2 = data.get("feature_automerge_repos")
        _am_checked = [_v2] if _v2 else []
    # Merge in the typed-in repos and remove duplicates.
    _am_extra_raw = data.get("feature_automerge_repos_extra", "") or ""
    _am_extra = [clean_repo_name(x.strip()) for x in _am_extra_raw.replace("\n", ",").split(",") if x.strip()]
    _am_repos = [clean_repo_name(x) for x in _am_checked if x and str(x).strip()]
    for _r2 in _am_extra:
        if _r2 and _r2 not in _am_repos:
            _am_repos.append(_r2)
    config_data["feature_automerge_repos"] = list(dict.fromkeys(_am_repos))
    # Target-branch allowlist — checkbox selector (options come from the
    # promotion chain; see the GET above) plus a free-text field for anything
    # outside it, mirroring the repo selector directly above. Release branches
    # are stripped here as well as being excluded from the options and refused
    # in pr_review: the form is not the only caller of this endpoint, so the
    # invariant is re-asserted rather than assumed.
    if hasattr(form_data, "getlist"):
        _am_b_checked = form_data.getlist("feature_automerge_target_branches")
    else:
        _v3 = data.get("feature_automerge_target_branches")
        _v3 = [_v3] if isinstance(_v3, str) else (_v3 or [])
        _am_b_checked = list(_v3)
    # Add any typed-in branch names.
    _am_branches_raw = data.get("feature_automerge_target_branches_extra", "") or ""
    _am_branches = [b.strip() for b in _am_b_checked if b and str(b).strip()]
    for _b3 in parse_branch_names(_am_branches_raw):
        if _b3 not in _am_branches:
            _am_branches.append(_b3)
    # Release branches are stripped unless the operator has explicitly opted
    # out above — otherwise ticking main could never persist and the knob would
    # unlock a gate the UI can't actually aim at.
    if not config_data.get("feature_automerge_allow_release_branch"):
        _am_release_save = {"main", "master", (config_data.get("default_branch") or "main")}
        _am_branches = [b for b in _am_branches if b not in _am_release_save]
    # Save the branches without duplicates.
    config_data["feature_automerge_target_branches"] = list(dict.fromkeys(_am_branches))

    # ── Premium escalation tier ──────────────────────────────────────────
    # Budget first. Clamped 0..3 rather than trusted: this is the number of
    # calls AppBuilder may make to the most expensive models on the roster,
    # so a typo here is a bill, not a bug. 0 disables the extra turn.
    _prem_n = str(data.get("pr_remediate_premium_attempts") or "").strip()
    try:
        config_data["pr_remediate_premium_attempts"] = (
            max(0, min(3, int(float(_prem_n)))) if _prem_n else 1)
    except (TypeError, ValueError):
        config_data["pr_remediate_premium_attempts"] = 1
    # Allowlist: checkboxes only -- configured models, model-family wildcards
    # ("Opus*", "Nemotron*") and saved custom patterns (globs like
    # claude-fable-*, models not configured yet) all post under the same
    # "premium_models" name. The old free-text field is gone from the template;
    # premium_models_extra is still merged when an API client posts it.
    # Same shape as the branch selector above.
    if hasattr(form_data, "getlist"):
        _prem_checked = form_data.getlist("premium_models")
    else:
        _v4 = data.get("premium_models")
        _v4 = [_v4] if isinstance(_v4, str) else (_v4 or [])
        _prem_checked = list(_v4)
    # Merge in the typed-in names, lower-cased.
    _prem_extra_raw = data.get("premium_models_extra", "") or ""
    _prem = [str(m).strip().lower() for m in _prem_checked if m and str(m).strip()]
    for _p4 in _prem_extra_raw.replace("\n", ",").split(","):
        _p4 = _p4.strip().lower()
        if _p4 and _p4 not in _prem:
            _prem.append(_p4)
    # An empty result is saved as-is and genuinely disables the reservation --
    # that is the documented meaning of an empty allowlist, and the operator
    # can reach it deliberately by clearing every box. It is safe to persist
    # only because the GET renders the effective defaults ALREADY TICKED, so
    # saving an unrelated setting cannot empty this by omission.
    config_data["pr_remediate_premium_model_allowlist"] = list(dict.fromkeys(_prem))
    # Model policy: the diagnostic-stage ladders are checkbox groups now (family
    # wildcards + exact configured models + saved custom patterns, every box
    # named model_stage_<stage>), replacing the old free-text field. A blank
    # selection or one equal-to-default clears the override so new defaults
    # flow. The historic comma-separated string is still accepted (API clients,
    # old cached pages). Presence is checked against `data` (dict(form_data))
    # because getlist() cannot distinguish "absent" from "unchecked".
    import stage_models as _sm
    # normalize_model_patterns comes from model_families, NOT config_store:
    # model_families imports nothing from the repository, so this import is
    # safe even in the AST-extraction test harnesses that exec save_settings
    # in a namespace where main has never been imported (importing
    # config_store there would trip config_store -> main -> llm_client ->
    # main as a circular import).
    import model_families as _mfam
    for _k, (_ck, _dflt, _l, _h) in _sm.STAGES.items():
        _fname = f"model_stage_{_k}"
        # An all-unticked stage posts no checkbox values; the hidden
        # "_present" marker (rendered with the checkbox group) is what tells
        # "unticked everything -> back to the default" apart from "an older
        # form / API client never touched this stage -> keep the saved list".
        if _fname not in data and f"{_fname}_present" not in data:
            continue
        _raw = form_data.getlist(_fname) if hasattr(form_data, "getlist") else data.get(_fname, "")
        _pats = list(_mfam.normalize_model_patterns(_raw))
        if not _pats or tuple(_pats) == tuple(_mfam.normalize_model_patterns(_dflt)):
            config_data.pop(_ck, None)
        else:
            config_data[_ck] = _pats

    # Auto-FIX log-detected / automated-fix issues (default OFF; Bug + Critical
    # always fix). Stops the fixer churning on log-scraped issues.
    config_data["fix_logdetected_enabled"] = data.get("fix_logdetected_enabled") == "on"
    config_data["ghost_close_enabled"] = data.get("ghost_close_enabled") == "on"
    config_data["held_requeue_enabled"] = data.get("held_requeue_enabled") == "on"
    config_data["perf_reject_to_ops"] = data.get("perf_reject_to_ops") == "on"
    config_data["slow_findings_to_ops"] = data.get("slow_findings_to_ops") == "on"
    config_data["ops_alerts_auto_dismiss"] = data.get("ops_alerts_auto_dismiss") == "on"
    config_data["fix_frontier_last_attempt"] = data.get("fix_frontier_last_attempt") == "on"
    config_data["openrouter_free_first"] = data.get("openrouter_free_first") == "on"
    # FIFO dispatch: longest-waiting issues go first when the per-cycle cap
    # truncates the queue (default on; see scan_repo_issues).
    config_data["fix_fifo_oldest_first"] = data.get("fix_fifo_oldest_first", "on") == "on"
    # Title hub-escalated log issues after the actual problem (log_scan, default on).
    config_data["escalation_specific_titles"] = data.get("escalation_specific_titles") == "on"
    # Hub health check (health_check.py): on/off plus every threshold. A blank or
    # malformed number falls back to the built-in default instead of failing the save.
    import health_check as _hc
    config_data["health_check_enabled"] = data.get("health_check_enabled") == "on"
    # GitHub Actions outage backoff (gh_actions_health.py): on/off + its minutes.
    import gh_actions_health as _gha
    config_data["gh_outage_backoff_enabled"] = data.get("gh_outage_backoff_enabled") == "on"
    # Fleet code rules gate (fleet_checks.py) for fixes, PR reviews and features.
    config_data["fleet_checks_enabled"] = data.get("fleet_checks_enabled") == "on"
    # Platform Auto Scale (auto_scale.py): on/off and, per VM, the sizes it may
    # use, sent as "VM|size" checkbox values.
    import auto_scale as _as
    config_data["autoscale_enabled"] = data.get("autoscale_enabled") == "on"
    _allowed = {}
    for _v in (form_data.getlist("autoscale_allowed") if hasattr(form_data, "getlist") else []):
        _vm, _, _size = str(_v).partition("|")
        if _vm and _size:
            _allowed.setdefault(_vm, []).append(_size)
    config_data["autoscale_allowed"] = _allowed
    for _k, _dv in {**_hc.DEFAULTS, **_gha.DEFAULTS, **_as.DEFAULTS}.items():
        if _k in ("health_check_enabled", "gh_outage_backoff_enabled", "autoscale_enabled"):
            continue
        _src, _mul = (("health_check_interval_min", 60) if _k == "health_check_interval_s" else (_k, 1))
        try:
            _n = float(str(data.get(_src) or "").strip()) * _mul
            if _n <= 0:
                raise ValueError
            config_data[_k] = _n if isinstance(_dv, float) else int(_n)
        except ValueError:
            config_data[_k] = baseline.get(_k, _dv)
    # Per-module hub-log auto-filing: only CHECKED modules have their errors
    # filed as issues. Empty = OFF for every module (the default) → enable one at
    # a time. getlist so repeated checkbox values aren't collapsed by dict(form_data).
    if hasattr(form_data, "getlist"):
        config_data["enabled_log_modules"] = list(dict.fromkeys(form_data.getlist("enabled_log_modules")))
    else:
        _elm = form_data.get("enabled_log_modules", [])
        config_data["enabled_log_modules"] = _elm if isinstance(_elm, list) else ([_elm] if _elm else [])
    # Self-log scan: scan AppBuilder's OWN logs for internal errors + file them
    # as GitHub issues in self_diagnosis_repo. On by default (self-diagnosis);
    # turn OFF to stop AppBuilder from monitoring/filing its own logs.
    config_data["self_log_scan_enabled"] = data.get("self_log_scan_enabled") == "on"
    config_data["dismiss_no_code_change"] = data.get("dismiss_no_code_change") == "on"
    # Chat tools on or off.
    config_data["CHAT_TOOLS_ENABLED"] = data.get("CHAT_TOOLS_ENABLED") == "on"
    # Daily AI spend gate on or off (fleet rule 1.10).
    config_data["AI_SPEND_GATE"] = data.get("AI_SPEND_GATE") == "on"
    # Fix model ladder on or off (fix_engine._ladder_exclusions).
    config_data["FIX_MODEL_LADDER"] = data.get("FIX_MODEL_LADDER") == "on"
    # Review model ladder on or off (fix_engine._review_ladder).
    config_data["REVIEW_MODEL_LADDER"] = data.get("REVIEW_MODEL_LADDER") == "on"
    if "LM_REPO_TOOLS_present" in data:
        config_data["LM_REPO_TOOLS"] = data.get("LM_REPO_TOOLS") == "on"
    if "LOCAL_FIX_EDIT_TOOLS_present" in data:
        config_data["LOCAL_FIX_EDIT_TOOLS"] = data.get("LOCAL_FIX_EDIT_TOOLS") == "on"
    # Model-policy overrides (blank = use .github/model-policy.json): who reviews, who
    # writes, and the bar. A bad confidence is dropped, never saved.
    for _k in ("REVIEW_FRONTIER_FOR_CLAUDE", "REVIEW_FRONTIER_FOR_OTHER", "FIX_LADDER_MODELS"):
        config_data[_k] = str(data.get(_k) or "").strip()[:300]
    try:
        _pc = str(data.get("REVIEW_PASS_CONFIDENCE") or "").strip()
        config_data["REVIEW_PASS_CONFIDENCE"] = str(max(0.9, min(1.0, float(_pc)))) if _pc else ""
    except ValueError:
        config_data["REVIEW_PASS_CONFIDENCE"] = ""
    # Per-model PR fix result recording on or off (fix_outcomes.enabled).
    config_data["FIX_OUTCOMES_ENABLED"] = data.get("FIX_OUTCOMES_ENABLED") == "on"
    # Azure fleet access (chat tools + the Azure VM health check) and its mutation gate.
    config_data["CHAT_AZURE_ENABLED"] = data.get("CHAT_AZURE_ENABLED") == "on"
    config_data["CHAT_AZURE_ALLOW_MUTATION"] = data.get("CHAT_AZURE_ALLOW_MUTATION") == "on"
    # Multi-agent orchestration (default off): a chat request is planned into a
    # sub-task DAG whose independent parts run in parallel across distinct
    # endpoints, then merged. The two bounds are clamped to >=1.
    config_data["ORCHESTRATOR_ENABLED"] = data.get("ORCHESTRATOR_ENABLED") == "on"
    config_data["ORCHESTRATOR_MAX_PARALLEL"] = max(1, int(data.get("ORCHESTRATOR_MAX_PARALLEL"))) \
        if str(data.get("ORCHESTRATOR_MAX_PARALLEL") or "").strip().isdigit() else 3
    config_data["ORCHESTRATOR_MAX_TASKS"] = max(1, int(data.get("ORCHESTRATOR_MAX_TASKS"))) \
        if str(data.get("ORCHESTRATOR_MAX_TASKS") or "").strip().isdigit() else 5
    # Planner/router model: a ModelKey pin (provider|base_url|model) for the
    # planning turn, or "" for the automatic smart+fast pick. Stored verbatim.
    config_data["ORCHESTRATOR_PLANNER_PIN"] = str(data.get("ORCHESTRATOR_PLANNER_PIN") or "").strip()
    # chat_pin: a hard ModelKey pin (provider|base_url|model) for chat, or ""
    # for the auto picker. Replaces the old int chat_slot; stored verbatim.
    config_data["chat_pin"] = str(data.get("chat_pin") or "").strip()
    # Scheduler and triage-only switches.
    config_data["SCHEDULER_ENABLED"] = data.get("SCHEDULER_ENABLED") == "on"
    config_data["SCHEDULER_WEEKEND_FULL"] = data.get("SCHEDULER_WEEKEND_FULL") == "on"
    config_data["TRIAGE_ONLY_MODE"] = data.get("TRIAGE_ONLY_MODE") == "on"

    # Per-repo test commands from "repo:command" pairs.
    repo_tests_raw = data.get("repo_tests", "")
    if repo_tests_raw:
        new_tests = {}
        for pair in repo_tests_raw.split(","):
            if ":" in pair:
                repo, cmd = pair.split(":", 1)
                new_tests[repo.strip()] = cmd.strip()
        config_data["repo_tests"] = new_tests

    # Commit the whole validated form only if nothing changed since parsing began.
    def replace(latest):
        """Replace the matching snapshot with the validated form."""
        latest.clear()
        latest.update(config_data)

    wants_json = "application/json" in (request.headers.get("accept") or "")
    try:
        await asyncio.to_thread(update_config, replace, expected=baseline)
    except ConfigConflictError as exc:
        if wants_json:
            return JSONResponse(status_code=409, content={"status": "error", "message": str(exc)})
        return HTMLResponse(status_code=409, content="""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Settings changed — AppBuilder</title></head>
<body><main><h1>Settings changed</h1>
<p>Your changes were not saved. <a href="/settings">Reload the Settings page</a> and retry.</p>
</main></body></html>""")

    # Read the current .env file.
    env_vars = {}
    if os.path.exists(ENV_FILE):
        with open(ENV_FILE, "r") as f:
            for line in f:
                if "=" in line:
                    k, v = line.strip().split("=", 1)
                    env_vars[k] = v

    # Update the form's .env settings and write the file back.
    for k, v in data.items():
        if k in updates:
            env_vars[k] = v

    with open(ENV_FILE, "w") as f:
        for k, v in env_vars.items():
            f.write(f"{k}={v}\n")

    # Rebuild the LLM limiter and re-check the LLM settings.
    _reset_llm_semaphore()

    try:
        validate_llm_config_on_startup()
    except Exception as ve:
        logger.warning(f"Post-save LLM validation failed (non-fatal): {ve}")

    # AJAX saves (Settings tabs) request JSON + a toast instead of a full
    # redirect/reload. Honor that when the client signals Accept: application/json.
    # Reply with JSON for AJAX saves, otherwise redirect.
    _save_msg = "Settings saved"
    if _save_warnings:
        _save_msg += " (" + "; ".join(_save_warnings) + ")"
    if wants_json:
        return {"status": "ok", "message": _save_msg}
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/api/llm/credentials")
async def save_llm_credential(request: Request):
    """Save or update a provider credential in the vault."""
    # Read the provider.
    data = await request.json()
    provider = (data.get("provider") or "").lower().strip()
    if not provider:
        return JSONResponse(status_code=400, content={"error": "provider required"})
    def edit(config):
        """Upsert this provider's credential without clearing an omitted key."""
        creds = config.setdefault("llm_credentials", {})
        existing = creds.get(provider) or {}
        # The key field isn't populated in the UI. Omission keeps the fresh
        # stored key; an explicit blank clears it.
        creds[provider] = {
            "api_key": (data.get("api_key") if "api_key" in data else existing.get("api_key")) or "",
            "base_url": (data.get("base_url") or "").strip(),
        }

    await asyncio.to_thread(update_config, edit)
    return {"status": "ok", "provider": provider}


@router.delete("/api/llm/credentials")
async def delete_llm_credential(request: Request):
    """Deconfigure a provider: drop its stored credential (api_key + base_url)
    from the vault. Existing llm_entries that reference the provider are left
    intact (they may still work via a per-entry key/url) — the response reports
    how many still point at it so the operator can decide whether to clean them
    up."""
    # Read the provider.
    try:
        data = await request.json()
    except Exception:
        data = {}
    provider = (data.get("provider") or "").lower().strip()
    if not provider:
        return JSONResponse(status_code=400, content={"error": "provider required"})
    def edit(config):
        """Remove the provider credential and count its remaining references."""
        creds = config.get("llm_credentials") or {}
        removed = provider in creds
        creds.pop(provider, None)
        config["llm_credentials"] = creds
        if provider == "copilot":
            config.pop("copilot_device", None)
        entries_using = sum(1 for e in (config.get("llm_entries") or [])
                            if (e.get("provider") or "").lower().strip() == provider)
        return removed, entries_using

    removed, entries_using = await asyncio.to_thread(update_config, edit)
    # Copilot stores an OAuth token, not a pasted key — clear the in-flight
    # device code + cached API token too so a deconfigure is a full sign-out.
    if provider == "copilot":
        state.pop("copilot_auth", None)
        state.pop("copilot_device", None)
    logger.info("LLM credential deconfigured for '%s' (removed=%s, %d entr%s still reference it).",
                provider, removed, entries_using, "y" if entries_using == 1 else "ies")
    return {"status": "ok", "provider": provider, "removed": removed, "entries_using": entries_using}


def _copilot_poll_loop(device_code, interval, provider):
    """SERVER-SIDE device-flow poll: after the user authorizes in GitHub, poll for the
    token here (independent of the browser, so a page reload/restart can't strand it),
    store it as the copilot credential, and report progress via state['copilot_auth']."""
    # Imported here to avoid a circular import.
    import requests as _rq, time as _t
    from urllib.parse import parse_qs
    from main import COPILOT_CLIENT_ID, GITHUB_OAUTH_TOKEN_URL
    # Poll interval and a 15-minute deadline.
    poll = max(5, int(interval or 5))
    deadline = _t.time() + 900  # GitHub device codes live ~15 min
    # Tell the UI we are waiting.
    state["copilot_auth"] = {"status": "pending", "message": "Waiting for you to authorize in GitHub…"}
    # Poll until authorised, failed or expired.
    while _t.time() < deadline:
        _t.sleep(poll)
        # Ask GitHub for the token; the reply may be JSON or form data.
        try:
            r = _rq.post(GITHUB_OAUTH_TOKEN_URL, headers={"Accept": "application/json"},
                         data={"client_id": COPILOT_CLIENT_ID, "device_code": device_code,
                               "grant_type": "urn:ietf:params:oauth:grant-type:device_code"}, timeout=20)
            if r.headers.get("content-type", "").startswith("application/json"):
                d = r.json()
            else:
                d = {k: v[0] for k, v in parse_qs(r.text).items()}
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Copilot poll request error: {e}")
            continue
        # Got a token: save it and finish.
        if d.get("access_token"):
            def edit(cfg):
                """Store the authorized token and remove the pending device code."""
                cfg.setdefault("llm_credentials", {})[provider] = {"api_key": d["access_token"], "base_url": ""}
                cfg.pop("copilot_device", None)

            # An unsaveable config.json (unreadable, or no space / read-only) makes
            # update_config raise. This thread has no caller to report that to, so the
            # UI would sit on "pending" for a token GitHub already issued, or show
            # "authorized" for one that was never stored; end the flow with an error.
            try:
                update_config(edit)
            except Exception as e:  # noqa: BLE001
                logger.error(f"Copilot device flow: authorized, but the credential could not be stored: {e}")
                state["copilot_auth"] = {"status": "error",
                                         "message": "Authorized in GitHub, but the credential could not be "
                                                    "saved. Check the AB log and config.json, then sign in again."}
                return
            state["copilot_auth"] = {"status": "authorized", "message": "Copilot connected."}
            logger.info(f"Copilot device flow: authorized + stored credential for '{provider}'.")
            return
        # Still waiting, or asked to slow down.
        err = d.get("error")
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            poll += 5
            continue
        # Any other error ends the flow.
        logger.warning(f"Copilot poll: GitHub error={err!r} desc={d.get('error_description')!r}")
        state["copilot_auth"] = {"status": "error",
                                 "message": (f"{err}: {d.get('error_description') or ''}".strip(": ")
                                             or "authorization failed")}
        return
    # Timed out.
    state["copilot_auth"] = {"status": "error", "message": "Device code expired — click Sign in again."}


@router.post("/api/copilot/device-start")
async def copilot_device_start():
    """Begin GitHub Copilot OAuth device flow: get a device+user code and kick off a
    SERVER-SIDE poll loop that completes the auth once the user authorizes in GitHub."""
    # Imported here to avoid a circular import.
    import requests as _rq
    from main import COPILOT_CLIENT_ID, GITHUB_DEVICE_CODE_URL
    # Ask GitHub for a device code.
    try:
        r = _rq.post(GITHUB_DEVICE_CODE_URL, headers={"Accept": "application/json"},
                     data={"client_id": COPILOT_CLIENT_ID, "scope": "read:user"}, timeout=20)
        d = r.json()
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=502, content={"error": str(e)})
    # Need a device code back.
    if not d.get("device_code"):
        return JSONResponse(status_code=502,
                            content={"error": d.get("error_description") or "device code request failed"})
    # Start polling in the background and return the codes.
    interval = int(d.get("interval", 5))
    logger.info("Copilot device flow: issued user code %s (verify at %s)",
                d.get("user_code"), d.get("verification_uri"))
    threading.Thread(target=_copilot_poll_loop, args=(d["device_code"], interval, "copilot"),
                     daemon=True, name="copilot-auth").start()
    return {"user_code": d.get("user_code"), "verification_uri": d.get("verification_uri"),
            "expires_in": d.get("expires_in"), "interval": interval}


@router.get("/api/copilot/status")
async def copilot_status():
    """Progress of the in-flight Copilot device-flow auth (polled by the UI)."""
    return state.get("copilot_auth") or {"status": "idle", "message": ""}


@router.post("/api/copilot/signout")
async def copilot_signout(request: Request):
    """Clear a stored Copilot authorization: drop the credential (GitHub token) + any
    in-flight device code, and evict the cached Copilot API token."""
    # Read the provider.
    try:
        body = await request.json()
    except Exception:
        body = {}
    provider = (body.get("provider") or "copilot").lower().strip() or "copilot"
    def edit(config):
        """Remove the authorization and return the token for cache eviction."""
        creds = config.get("llm_credentials") or {}
        gh = (creds.pop(provider, None) or {}).get("api_key")
        config["llm_credentials"] = creds
        config.pop("copilot_device", None)
        return gh

    gh = await asyncio.to_thread(update_config, edit)
    # Clear the auth state.
    state.pop("copilot_auth", None)
    state.pop("copilot_device", None)
    # Drop the cached Copilot API token.
    try:
        from main import _COPILOT_TOKEN_CACHE
        if gh:
            _COPILOT_TOKEN_CACHE.pop(gh, None)
    except Exception:  # noqa: BLE001
        pass
    logger.info(f"Copilot: signed out '{provider}' (cleared credential + token cache).")
    return {"status": "ok"}


@router.get("/api/copilot/models")
async def copilot_models(provider: str = "copilot"):
    """List models available to this Copilot subscription (for the model dropdown)."""
    # Imported here to avoid a circular import.
    import requests as _rq
    from main import _copilot_api_token, _copilot_headers, COPILOT_API_BASE
    # Need a stored GitHub token.
    cred = (load_config().get("llm_credentials") or {}).get((provider or "copilot").lower()) or {}
    gh = cred.get("api_key")
    if not gh:
        return {"models": [], "error": "not authenticated — sign in with GitHub first"}
    try:
        # _copilot_api_token + the models GET are blocking HTTP (up to 20s) —
        # offload so a slow Copilot response can't freeze the event loop.
        def _fetch():
            """Get a Copilot token and return the sorted model ids."""
            tok = _copilot_api_token(gh)
            r = _rq.get(f"{COPILOT_API_BASE}/models", headers=_copilot_headers(tok), timeout=20)
            data = r.json()
            return sorted({m.get("id") for m in (data.get("data") or []) if m.get("id")})
        # Fetch in a thread.
        models = await asyncio.to_thread(_fetch)
        return {"models": models}
    except Exception as e:  # noqa: BLE001
        return {"models": [], "error": str(e)}


def _public_llm_entry(entry: dict) -> dict:
    """Expose endpoint metadata and key presence without returning the stored key."""
    return {**entry, "api_key": "", "has_key": bool(entry.get("api_key"))}


def _refresh_llm_endpoints():
    """Kick an immediate re-probe of the configured LLM endpoints.

    Without this, `state["llm_endpoints_online"]` — which the header Providers
    chip renders from — was only rebuilt by connectivity_worker's 15-minute
    tick, so a just-added provider/model did not appear until then. Imported
    lazily because workers imports main, and a module-level import here would
    close an import cycle. Best-effort: never let a refresh failure break the
    save that triggered it.
    """
    # Imported here to avoid an import cycle.
    try:
        from workers import refresh_llm_endpoints_async
        refresh_llm_endpoints_async()
    except Exception as e:  # noqa: BLE001
        logger.debug(f"_refresh_llm_endpoints failed: {e}")


@router.post("/api/llm/entries")
async def create_llm_entry(request: Request):
    """Create a new named provider/model entry."""
    # Build the new entry from the body.
    data = await request.json()
    entry = {
        "id": str(uuid.uuid4())[:12],
        "label": (data.get("label") or "").strip(),
        "provider": (data.get("provider") or "openai").lower().strip(),
        "model": (data.get("model") or "").strip(),
        "rpm": int(data.get("rpm") or 0),
        # Per-entry base_url / api_key override the shared per-provider credential,
        # so e.g. three `ollama` entries can independently target local CPU
        # (http://localhost:11434), a remote-GPU box on the LAN, and Ollama Cloud.
        "base_url": (data.get("base_url") or "").strip(),
        "api_key": (data.get("api_key") or "").strip(),
        # Enabled endpoints are ranked by the capability/cost picker for every
        # call; a disabled entry stays configured but out of routing. Missing =
        # enabled (the default for a freshly added endpoint).
        "enabled": bool(data.get("enabled", True)),
    }
    # Need a model.
    if not entry["model"]:
        return JSONResponse(status_code=400, content={"error": "model required"})
    # Add it, save and re-probe.
    def edit(config):
        """Append the new entry to the current endpoint list."""
        config.setdefault("llm_entries", []).append(entry)

    await asyncio.to_thread(update_config, edit)
    _refresh_llm_endpoints()
    return {"status": "ok", "entry": _public_llm_entry(entry)}


@router.put("/api/llm/entries/{entry_id}")
async def update_llm_entry(entry_id: str, request: Request):
    """Update an existing named provider/model entry."""
    # Read the changes; find the matching entry in the transaction's fresh list.
    data = await request.json()

    def edit(config):
        """Update the matching entry and return it, or None if absent."""
        for e in config.get("llm_entries") or []:
            if e.get("id") != entry_id:
                continue
            e["label"] = (data.get("label") or e.get("label") or "").strip()
            e["provider"] = (data.get("provider") or e.get("provider") or "openai").lower().strip()
            e["model"] = (data.get("model") or e.get("model") or "").strip()
            # rpm=0 means UNLIMITED, and 0 is falsy -- chaining `or` through the
            # stored value made unlimited unsettable: saving 0 silently restored
            # the previous limit. Fall back only when the key is absent, matching
            # the partial-update convention used for the fields below.
            if "rpm" in data:
                try:
                    e["rpm"] = max(0, int(data.get("rpm") or 0))
                except (TypeError, ValueError):
                    e["rpm"] = 0
            # Per-entry overrides. Only overwrite when the key is present in the
            # payload so a partial update doesn't wipe an existing value.
            if "base_url" in data:
                e["base_url"] = (data.get("base_url") or "").strip()
            if "api_key" in data:
                e["api_key"] = (data.get("api_key") or "").strip()
            if "enabled" in data:
                e["enabled"] = bool(data.get("enabled"))
            return e
        return None

    entry = await asyncio.to_thread(update_config, edit)
    if entry is None:
        return JSONResponse(status_code=404, content={"error": "entry not found"})
    _refresh_llm_endpoints()
    return {"status": "ok", "entry": _public_llm_entry(entry)}


@router.delete("/api/llm/entries/{entry_id}")
async def delete_llm_entry(entry_id: str):
    """Delete a named endpoint entry."""
    # Remove it, save and re-probe.
    def edit(config):
        """Remove the entry if present and report whether it was removed."""
        entries = config.get("llm_entries") or []
        remaining = [e for e in entries if e.get("id") != entry_id]
        if len(remaining) == len(entries):
            return False
        config["llm_entries"] = remaining
        return True

    if await asyncio.to_thread(update_config, edit):
        _refresh_llm_endpoints()
    return {"status": "ok"}


# Test prompt with a fixed expected reply.
_TEST_ENTRY_PROMPT = [{"role": "user", "content":
    "Reply with exactly this line and nothing else: AppBuilder model test OK"}]


@router.post("/api/llm/entries/{entry_id}/test")
async def test_llm_entry(entry_id: str):
    """Send ONE real prompt to a single configured entry and report whether it
    actually completes, plus wall-clock latency and tokens/sec.

    connectivity_worker's periodic probe only confirms the PROVIDER endpoint is
    reachable (e.g. a bare /models list) — it does not confirm that THIS
    specific model serves a real chat completion. That gap is exactly how
    gpt-5.6-sol sat "online" while every real reviewer call 400'd with
    unsupported_api_for_model. This is an on-demand, per-model equivalent a
    human can trigger from Settings.

    Routes through llm_client._call_provider_timed directly (bypassing the
    capability/cost picker and any credit/rate/health cooldown) so it always
    tests the EXACT candidate the operator picked, whether or not the picker
    would currently select it — and reuses the same wire-latency + tok/s
    telemetry _call_provider_timed already records for every real call, so a
    manual test also refreshes the perf numbers shown elsewhere in Settings."""
    # Imported here because only this route needs it.
    import llm_client
    # Find the enabled entry by id.
    config = load_config()
    match = next(((eid, provider, api_key, model, base_url)
                  for eid, provider, api_key, model, base_url, _rpm in llm_client._iter_configured_endpoints(config)
                  if eid == entry_id), None)
    if match is None:
        return JSONResponse(status_code=404, content={"error": "entry not found or disabled"})
    # Need a model and, for most providers, a key.
    _eid, provider, api_key, model, base_url = match
    no_key_needed = (llm_client._is_ollama(provider) or llm_client._is_lmstudio(provider)
                     or llm_client._is_lm_pool(provider)
                     or (provider or "").lower().strip() == "claude_cli")
    if not model or (not api_key and not no_key_needed):
        return JSONResponse(status_code=400, content={"error": "entry is missing a model or credential"})

    def _run():
        """Send the prompt and return the result, latency and speed."""
        t0 = time.monotonic()
        try:
            text = llm_client._call_provider_timed(
                provider, model, api_key, base_url, _TEST_ENTRY_PROMPT, None, False, None, config)
            latency_ms = (time.monotonic() - t0) * 1000.0
            key = llm_client._model_key(provider, base_url, model)
            perf = llm_client.get_llm_perf_snapshot().get(key) or {}
            return {"ok": True, "response": str(text or "")[:300], "latency_ms": round(latency_ms),
                    "tps": round(perf["tps"], 1) if perf.get("tps") else None}
        except Exception as e:  # noqa: BLE001 — reported to the caller, not raised
            return {"ok": False, "error": str(e)[:500], "latency_ms": round((time.monotonic() - t0) * 1000.0)}

    # Run it in a thread.
    return await asyncio.to_thread(_run)


@router.get("/api/llm/config")
async def get_llm_config():
    """Return current vault credentials (keys redacted) and entries (keys redacted)."""
    # Load credentials; show only whether each has a key.
    config = load_config()
    creds = config.get("llm_credentials") or {}
    safe_creds = {p: {"configured": bool(v.get("api_key")), "base_url": v.get("base_url", "")}
                  for p, v in creds.items()}
    # SECURITY: entries carry a per-entry plaintext api_key override — never
    # return it. Mirrors safe_creds' configured-flag treatment above.
    safe_entries = [_public_llm_entry(e)
                    for e in (config.get("llm_entries") or [])]
    # Return both.
    return {
        "credentials": safe_creds,
        "entries": safe_entries,
    }


@router.get("/api/console/accounts")
async def get_console_accounts():
    """Get available usernames from vault and current console account selection."""
    # Imported here because only this route needs it.
    import auth as _a
    config = load_config()

    # Get all available usernames
    users = _a.list_users()

    # Get current selection
    selected = (config.get("console_accounts") or []).copy()

    # Return both lists.
    return {
        "available": users,
        "selected": selected,
    }


@router.post("/api/console/accounts")
async def save_console_accounts(request: Request):
    """Save selected console account usernames and push to LM hub."""
    # Read the chosen usernames.
    try:
        data = await request.json()
    except Exception:
        data = {}
    selected = (data.get("selected") or []).copy()

    # Validate all selected usernames exist
    import auth as _a
    all_users = {u["username"] for u in _a.list_users()}
    invalid = [u for u in selected if u not in all_users]
    if invalid:
        return JSONResponse(
            status_code=400,
            content={"error": f"Invalid usernames: {', '.join(invalid)}"},
        )

    def edit(config):
        """Save the validated console account selection."""
        config["console_accounts"] = selected

    await asyncio.to_thread(update_config, edit)

    # Relay to the LM hub, which owns the console module. Persisted above, so a
    # dropped relay is never data loss — the next save re-pushes it.
    try:
        from hub_agent import hub_agent_client
        if hub_agent_client:
            hub_agent_client.send_console_accounts(selected)
    except Exception as e:  # noqa: BLE001
        logger.debug("Failed to push console accounts to hub: %s", e)

    return {"status": "ok", "selected": selected}


@router.post("/api/local-llm/setup")
async def local_llm_setup(request: Request):
    """Kick off the one-click local (CPU-only) LLM setup in the background.

    Body (all optional, defaults applied): {model, num_ctx, cores}. The model is
    registered as an enabled endpoint (routing is capability/cost-aware now — no
    slot to assign). Returns immediately with the task_id the UI polls.
    """
    # Read the body; every field has a default.
    try:
        data = await request.json()
    except Exception:
        data = {}
    model = (data.get("model") or "qwen2.5-coder:14b").strip()
    try:
        num_ctx = int(data.get("num_ctx") or 32768)
    except (TypeError, ValueError):
        num_ctx = 32768
    try:
        cores = int(data.get("cores") or state.get("cpu_count") or os.cpu_count() or 4)
    except (TypeError, ValueError):
        cores = os.cpu_count() or 4
    # One setup at a time.
    if "LocalLLMSetup" in state.get("active_tasks", {}):
        return JSONResponse(status_code=409, content={"status": "busy", "message": "A local LLM setup is already running."})
    # Run it in the background.
    threading.Thread(target=run_local_llm_setup, args=(model, num_ctx, cores), daemon=True).start()
    return {"status": "started", "task_id": "LocalLLMSetup"}


@router.get("/api/local-llm/status")
async def local_llm_status():
    """Whether a setup is running + the last-run summary + detected core count."""
    return {
        "running": "LocalLLMSetup" in state.get("active_tasks", {}),
        "last": state.get("local_llm_setup") or {},
        "cpu_count": state.get("cpu_count") or os.cpu_count() or 4,
    }


@router.get("/api/local-llm/models")
async def local_llm_models(base_url: str = ""):
    """List the models on an ollama endpoint (defaults to the local server).
    Pass ?base_url=http://<host>:11434 to manage a remote instance (e.g. the M4)."""
    # Use the given URL or the local server.
    url = (base_url or OLLAMA_BASE_URL).strip() or OLLAMA_BASE_URL
    # _ollama_models_detailed makes a blocking HTTP call — offload it so a slow
    # or unreachable ollama endpoint can't stall the whole event loop.
    models = await asyncio.to_thread(_ollama_models_detailed, url)
    return {"base_url": url, "models": models}


@router.post("/api/local-llm/pull")
async def local_llm_pull(request: Request):
    """Pull a model in the background. Body: {model, base_url?}. Poll progress via
    /api/task-details?task_id=LocalLLMPull."""
    # Read the model and endpoint.
    try:
        data = await request.json()
    except Exception:
        data = {}
    model = (data.get("model") or "").strip()
    if not model:
        return JSONResponse(status_code=400, content={"message": "model required"})
    base_url = (data.get("base_url") or OLLAMA_BASE_URL).strip() or OLLAMA_BASE_URL
    # One pull at a time.
    if "LocalLLMPull" in state.get("active_tasks", {}):
        return JSONResponse(status_code=409, content={"message": "A model pull is already running."})
    # Run it in the background.
    threading.Thread(target=run_local_llm_pull, args=(model, base_url), daemon=True).start()
    return {"status": "started", "task_id": "LocalLLMPull"}


@router.post("/api/local-llm/delete")
async def local_llm_delete(request: Request):
    """Delete a model. Body: {model, base_url?}."""
    # Read the model and endpoint.
    try:
        data = await request.json()
    except Exception:
        data = {}
    model = (data.get("model") or "").strip()
    if not model:
        return JSONResponse(status_code=400, content={"message": "model required"})
    base_url = (data.get("base_url") or OLLAMA_BASE_URL).strip() or OLLAMA_BASE_URL
    # Delete it and report.
    ok, msg = _ollama_delete(model, base_url)
    if not ok:
        return JSONResponse(status_code=502, content={"message": f"Delete failed: {msg}"})
    return {"status": "ok", "message": f"{model}: {msg}"}


@router.post("/clear_history")
async def clear_history():
    """Clears all processed issues and resets success/failure counters."""
    return await asyncio.to_thread(_clear_issue_history, False)


class _IssueActionBusy(RuntimeError):
    """Abort a history mutation before writing when one of its issues is claimed."""


def _issue_busy_response(issue_ids, *, message=None):
    """Report refused operator work without pretending it was queued or applied."""
    if message is None:
        message = "Issue action refused; still being processed: " + ", ".join(issue_ids)
    logger.info(message)
    return JSONResponse(status_code=409, content={"status": "error", "message": message})


def _run_issue_action(issue_id, operation, *args, busy_message=None):
    """Own the whole synchronous operator workflow, even if its HTTP await is cancelled."""
    claimed, busy = _claim_issues([issue_id])
    if not claimed:
        return _issue_busy_response(busy, message=busy_message)
    try:
        return operation(*args)
    finally:
        _release_issues([issue_id])


def _clear_issue_history(close_on_github):
    """Reserve committed-current rows through clearing and any background dismissals."""
    claimed = []
    transferred = False

    def clear(current):
        """Reserve all current identities or abort without a local write."""
        issue_ids = list(current)
        acquired, busy = _claim_issues(issue_ids)
        if not acquired:
            raise _IssueActionBusy(busy)
        claimed.extend(issue_ids)
        current.clear()
        return issue_ids

    try:
        try:
            removed = update_processed(clear)
        except _IssueActionBusy as conflict:
            return _issue_busy_response(conflict.args[0])
        except ProcessedStoreError as e:
            return _history_failure(e)
        if not close_on_github:
            logger.info("Cleared all issue history and reset counters.")
            return {"status": "success", "message": "All history and tasks have been cleared."}
        if not removed:
            return {"status": "no_issues", "message": "No issues in history to delete."}

        def bulk_close():
            """Keep the batch reserved until its final GitHub side effect finishes."""
            closed = failed = 0
            try:
                for issue_id in removed:
                    try:
                        ok, _msg = _close_issue_on_github(issue_id)
                        if ok:
                            closed += 1
                        else:
                            failed += 1
                    except Exception as e:
                        failed += 1
                        logger.warning(f"delete_all: could not close {issue_id} on GitHub: {e}")
                logger.info(f"delete_all_issues: closed {closed}/{len(removed)} on GitHub, {failed} failed.")
            finally:
                _release_issues(claimed)

        # Transfer only after a successful start; otherwise the local finally releases.
        try:
            threading.Thread(target=bulk_close, daemon=True).start()
        except Exception as e:
            logger.error(f"History cleared, but GitHub dismissal thread could not start: {e}")
            return JSONResponse(status_code=500, content={
                "status": "error", "message": f"History cleared, but GitHub closes could not start: {e}"})
        transferred = True
        return {"status": "success", "message":
                f"Cleared {len(removed)} issue(s) from history. Closing them on GitHub in the background."}
    finally:
        # A failed write/start must never strand a process-local reservation.
        if not transferred:
            _release_issues(claimed)


def _history_failure(error, external=""):
    """Report failed local persistence without concealing completed external actions."""
    logger.error(f"Processed history persistence failed: {error}")
    return JSONResponse(status_code=500, content={
        "status": "error", "message": f"{external}History persistence failed: {error}"})


def _close_issue_on_github(issue_id: str):
    """Close one issue on GitHub with the ``ab-dismissed`` label + an
    explanatory comment. Returns (ok, message). Best-effort per step — label
    create/apply and the comment never raise. Shared by the single-issue
    delete and the bulk delete-all sweep so the close logic isn't duplicated."""
    # Split "owner/repo:number".
    if ":" not in issue_id:
        raise ValueError("Invalid issue_id")
    repo_name, issue_num_str = issue_id.rsplit(":", 1)
    issue_num = int(issue_num_str)
    # Need a GitHub token.
    config = load_config()
    token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN", "")
    if not token:
        raise ValueError("No GitHub token configured")
    # Find the issue.
    gh = Github(token)
    repo = gh.get_repo(repo_name)
    issue = repo.get_issue(issue_num)

    # Ensure the dismissal label exists in the repo; create it if not.
    label_name = "ab-dismissed"
    try:
        repo.get_label(label_name)
    except Exception:
        try:
            repo.create_label(label_name, "b60205",
                              "Marked by AppBuilder as not a real issue — will not be reopened")
        except Exception as le:
            logger.warning(f"Could not create label '{label_name}': {le}")
    # Label it.
    try:
        issue.add_to_labels(label_name)
    except Exception as le:
        logger.warning(f"Could not apply label '{label_name}' to #{issue_num}: {le}")
    # Leave a comment.
    try:
        issue.create_comment(
            "🤖 **AppBuilder**: This issue has been marked as **not a real issue** and dismissed. "
            "It will not be automatically reopened or processed again."
        )
    except Exception:
        pass
    # Close it if still open.
    if issue.state != "closed":
        issue.edit(state="closed")
        return True, f"Issue #{issue_num} labelled '{label_name}' and closed on GitHub."
    return True, f"Issue #{issue_num} labelled '{label_name}' (was already closed)."


# How many times to try closing an issue.
_DISMISS_MAX_RETRIES = 5


def _close_issue_on_github_with_retry(issue_id: str):
    """Runs _close_issue_on_github with up to _DISMISS_MAX_RETRIES attempts
    (short exponential backoff between tries), recording the outcome in
    state["dismiss_jobs"][issue_id] so the WebUI can poll for completion and
    toast the result instead of blocking the request on the GitHub round trip."""
    # Changes the shared state.
    global state
    last_err = None
    # Try up to the limit, waiting longer each time; record success.
    for attempt in range(1, _DISMISS_MAX_RETRIES + 1):
        try:
            ok, msg = _close_issue_on_github(issue_id)
            state["dismiss_jobs"][issue_id] = {"status": "done", "message": msg}
            logger.info(f"Dismissed issue {issue_id} on GitHub (attempt {attempt}): {msg}")
            return
        except Exception as e:
            last_err = e
            logger.warning(f"Dismiss {issue_id}: GitHub close attempt {attempt}/{_DISMISS_MAX_RETRIES} failed: {e}")
            if attempt < _DISMISS_MAX_RETRIES:
                time.sleep(min(2 ** (attempt - 1), 10))
    # All tries failed: record the error.
    state["dismiss_jobs"][issue_id] = {
        "status": "error",
        "message": f"GitHub close failed after {_DISMISS_MAX_RETRIES} attempts: {last_err}",
    }
    logger.error(f"Dismiss {issue_id}: gave up after {_DISMISS_MAX_RETRIES} attempts: {last_err}")


@router.post("/delete_issue")
async def delete_issue(request: Request):
    """Remove an issue from local history immediately; close it on GitHub in a
    background thread (retried up to _DISMISS_MAX_RETRIES times) so the button
    doesn't block on the GitHub round trip. The WebUI polls /dismiss_status/
    to toast the real outcome once the background job finishes."""
    # Changes the shared state.
    global state
    # Read and check the issue id.
    data = await request.json()
    issue_id = data.get("issue_id", "").strip()
    if not issue_id or ":" not in issue_id:
        return JSONResponse(status_code=400, content={"status": "error", "message": "Invalid issue_id"})

    # The number must be numeric.
    repo_name, issue_num_str = issue_id.rsplit(":", 1)
    try:
        issue_num = int(issue_num_str)
    except ValueError:
        return JSONResponse(status_code=400, content={"status": "error", "message": "Invalid issue number"})
    return await asyncio.to_thread(_delete_issue_and_close, issue_id)


def _delete_issue_and_close(issue_id):
    """Transfer an admitted dismissal's claim through its background retries."""
    claimed, busy = _claim_issues([issue_id])
    if not claimed:
        return _issue_busy_response(busy)
    transferred = False
    try:
        def remove(current):
            """Return whether the committed-current history contained the dismissed row."""
            was_present = issue_id in current
            current.pop(issue_id, None)
            return was_present

        try:
            was_in_history = update_processed(remove)
        except ProcessedStoreError as e:
            return _history_failure(e)
        state["dismiss_jobs"][issue_id] = {"status": "pending", "message": ""}

        def close():
            """Release only after every background dismissal effect has stopped."""
            try:
                _close_issue_on_github_with_retry(issue_id)
            finally:
                _release_issues([issue_id])

        try:
            threading.Thread(target=close, daemon=True).start()
        except Exception as e:
            message = f"Local history removed, but GitHub dismissal could not start: {e}"
            logger.error(f"{issue_id}: {message}")
            state["dismiss_jobs"][issue_id] = {"status": "error", "message": message}
            return JSONResponse(status_code=500, content={"status": "error", "message": message})
        transferred = True
        return {
            "status": "success",
            "message": f"{'Removed from history. ' if was_in_history else ''}Closing on GitHub in the background…",
            "issue_id": issue_id, "background": True,
        }
    finally:
        if not transferred:
            _release_issues([issue_id])


# Statuses of a parked feature request (feature_needs_info: the requester was
# asked questions; Re-evaluate once they answer).
_REEVALUATE_FEATURE_STATUSES = {"feature_flagged", "feature_failed", "feature_classify_retry",
                                "feature_needs_info"}


@router.post("/reevaluate_feature")
async def reevaluate_feature(request: Request):
    """Re-queue a parked feature request for classification on the next
    feature-drive cycle. Writes it back as feature_classify_retry (attempts=0)
    rather than dropping the record, so feature_drive treats it as a retry:
    it clears a stale ab-needs-human label if the new verdict isn't a flag and
    re-posts the boundary comment if it is. Nothing is built here — the
    request goes back through the same classify -> build -> PR review path."""
    # Changes the shared state.
    global state
    # Read and check the issue id.
    data = await request.json()
    issue_id = (data.get("issue_id") or "").strip()
    if not issue_id or ":" not in issue_id:
        return JSONResponse(status_code=400, content={"status": "error", "message": "Invalid issue_id"})
    stamp = datetime.now().isoformat()

    def requeue(current):
        """Check eligibility and intentionally replace the parked record together."""
        rec = current.get(issue_id)
        handed_off = bool(rec) and rec.get("pipeline") == "fix_engine" and rec.get("status") not in (
            "processing", "awaiting_review")
        if not rec or (rec.get("status") not in _REEVALUATE_FEATURE_STATUSES and not handed_off):
            return False, (rec or {}).get("status") or "none"
        current[issue_id] = {
            "status": "feature_classify_retry",
            "reason": "Re-evaluation requested from the AppBuilder UI.",
            "previous_status": rec.get("status"),
            "previous_reason": str(rec.get("reason") or "")[:1000],
            "attempts": 0, "timestamp": stamp,
        }
        return True, rec.get("status")

    try:
        queued, previous = await asyncio.to_thread(update_processed, requeue)
    except ProcessedStoreError as e:
        return _history_failure(e)
    if not queued:
        return JSONResponse(status_code=409, content={
            "status": "error",
            "message": f"{issue_id} is not a parked feature request (status: {previous})."})
    logger.info(f"Feature request {issue_id} re-queued for classification (was {previous})")
    return {"status": "success", "issue_id": issue_id,
            "message": "Re-queued — it will be re-classified on the next feature-drive cycle."}


@router.get("/dismiss_status")
async def dismiss_status(issue_id: str):
    """Polled by the WebUI after a Dismiss click to learn when the background
    GitHub close (with retry) has finished, so it can toast the real result.
    issue_id (e.g. "owner/repo:123") comes in as a query param, not a path
    segment, since it contains a "/" that path routing would mangle."""
    # Unknown if no job was started.
    job = state["dismiss_jobs"].get(issue_id)
    if job is None:
        return {"status": "unknown"}
    return job


@router.post("/delete_all_issues")
async def delete_all_issues(request: Request):
    """Clear every issue from local history and close them all on GitHub.
    Local history + counters are wiped immediately (the feed empties on
    reload); the GitHub closes run in a background thread so a large set
    can't time out the request. Mirrors the retry_all_failed background
    pattern. Each issue is closed best-effort — one failure doesn't abort
    the sweep."""
    return await asyncio.to_thread(_clear_issue_history, True)


@router.post("/resolve_issue")
async def resolve_issue(request: Request):
    """Mark an issue as resolved: close it on GitHub and set its local status to fixed."""
    # Changes the shared state.
    global state
    # Read and check the issue id.
    data = await request.json()
    issue_id = data.get("issue_id", "").strip()
    if not issue_id or ":" not in issue_id:
        return JSONResponse(status_code=400, content={"status": "error", "message": "Invalid issue_id"})
    return await asyncio.to_thread(_run_issue_action, issue_id, _resolve_issue_claimed, issue_id)


def _resolve_issue_claimed(issue_id):
    """Resolve remotely and locally while its worker owns the issue reservation."""
    # The number must be numeric.
    repo_name, issue_num_str = issue_id.rsplit(":", 1)
    try:
        issue_num = int(issue_num_str)
    except ValueError:
        return JSONResponse(status_code=400, content={"status": "error", "message": "Invalid issue number"})

    # Close the issue on GitHub first. We only update the local status to fixed
    # if this succeeds (including the already-closed case); on failure we leave
    # the local state untouched so the UI and history don't claim a fix that
    # never landed on GitHub.
    config = load_config()
    token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN", "")
    if not token:
        return JSONResponse(status_code=500, content={
            "status": "error",
            "message": "GitHub close failed: No GitHub token configured. Local status left unchanged.",
        })

    def _do_resolve():
        """Comment on and close the issue, tell the hub, label it, return a message."""
        # Find the issue.
        gh = Github(token)
        repo = gh.get_repo(repo_name)
        issue = repo.get_issue(issue_num)

        # Leave a comment.
        try:
            issue.create_comment(
                "🤖 **AppBuilder**: This issue has been marked as **resolved** and is now closed. "
                "It will not be automatically reopened or processed again."
            )
        except Exception:
            pass

        # Close it if still open.
        if issue.state != "closed":
            issue.edit(state="closed")
            msg = f"Issue #{issue_num} closed on GitHub."
        else:
            msg = f"Issue #{issue_num} was already closed on GitHub."
        # Human sign-off → tell the hub the bug report is fixed, ALWAYS — even when the
        # issue was already closed on GitHub. (This used to be inside the "if not
        # closed" branch, so an already-closed issue never flipped the LM report to
        # Fixed.)
        try:
            from fix_engine import _notify_bug_fixed
            _notify_bug_fixed(issue)  # LM "File a Bug" → hub → UI shows "Fixed"
        except Exception:
            pass
        # Apply the closed label (best-effort; existing labels kept).
        _apply_closed_label(repo, issue, issue_id)
        return msg

    try:
        github_msg = _do_resolve()
        logger.info(f"Resolved issue {issue_id}: status -> closed, {github_msg}")
    except Exception as e:
        logger.warning(f"Could not close {issue_id} on GitHub: {e}")
        return JSONResponse(status_code=502, content={
            "status": "error",
            "message": f"GitHub close failed: {e}. Local status left unchanged.",
        })

    # GitHub close succeeded — clicking Resolved is a HUMAN sign-off, so the issue
    # moves into the RESOLVED bucket (status "resolved"), NOT Closed. Counters are
    # re-derived from the store so it lands in exactly one bucket.
    local_msg = "No local history entry to update, but "
    stamp = datetime.now().isoformat()

    def resolve(current):
        """Human sign-off patches only a row that still exists."""
        entry = current.get(issue_id)
        if entry is None:
            return False
        entry["status"] = "resolved"
        entry["timestamp"] = stamp
        entry["decision_reason"] = "Human-confirmed resolved."
        return True

    try:
        resolved = update_processed(resolve)
    except ProcessedStoreError as e:
        return _history_failure(e, f"{github_msg} Local update failed. ")
    if resolved:
        local_msg = "Marked resolved (human-confirmed). "

    return {
        "status": "success",
        "message": f"{local_msg}{github_msg}",
    }


@router.post("/update_now")
async def update_now():
    """Check for an AppBuilder update now."""
    updated, msg = await asyncio.to_thread(check_for_updates, manual=True)
    logger.info(f"Manual update check: {msg}")
    # restarting: an update was applied and the restart is scheduled; the WebUI shows its splash.
    return {"status": "success", "message": msg, "restarting": bool(updated)}


@router.post("/api/clear-credit-cooldown/{n}")
async def clear_credit_cooldown(n: int):
    """Manually clear the 1-hour credit-exhaustion cooldown for provider n (1/2/3)."""
    # Only providers 1-4.
    if n not in (1, 2, 3, 4):
        return JSONResponse(status_code=400, content={"error": "n must be 1, 2, 3, or 4"})
    # Clear its cooldown under the lock and refresh the shown state.
    with _PROVIDER_CREDIT_CB_LOCK:
        _PROVIDER_CREDIT_CB[n]["cooldown_until"] = 0.0
        _PROVIDER_CREDIT_CB[n]["tripped_at"] = None
        _PROVIDER_CREDIT_CB[n]["reason"] = None
    state["provider_credit_cb"] = _provider_credit_cb_snapshot()
    logger.info(f"Credit cooldown for Provider {n} manually cleared.")
    return {"status": "cleared", "provider": n}


@router.post("/trigger_fix")
async def trigger_fix(request: Request):
    """Start a fix for one issue in the background."""
    # Read the repo, issue and preferred LLM.
    data = await request.json()
    repo_name = data.get("repo_name")
    issue_num = data.get("issue_num")
    llm_pref = data.get("llm_preference")

    # Need both repo and issue.
    if not repo_name or not issue_num:
        return JSONResponse(status_code=400, content={"message": "Missing repo_name or issue_num"})

    logger.info(f"Manual trigger: Fixing {repo_name}:{issue_num} with preference {llm_pref}")

    def run_fix():
        """Fix the issue and log the result."""
        success, msg = process_single_issue(repo_name, int(issue_num), llm_preference=llm_pref)
        if success:
            logger.info(f"Manual fix successful for {repo_name}:{issue_num}")
        else:
            logger.error(f"Manual fix failed for {repo_name}:{issue_num}: {msg}")

    # Run it in the background.
    threading.Thread(target=run_fix, daemon=True).start()
    return {"status": "triggered", "message": f"Fix process started for {repo_name}:{issue_num}"}


@router.post("/scan_now")
async def scan_now():
    """Start a scan cycle in the background."""
    # Run it in the background.
    threading.Thread(target=run_scan_cycle, daemon=True).start()
    return {"status": "triggered", "message": "Manual scan requested; an active cycle continues without duplication."}


@router.post("/sync_github_issues")
async def sync_github_issues():
    """Manually trigger reconciliation of GitHub closed issue states into AppBuilder."""
    config = load_config()
    token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")
    if not token:
        return JSONResponse(status_code=400, content={"status": "error", "message": "No GitHub token configured"})
    try:
        import workers
        gh = Github(token)
        changed = await asyncio.to_thread(workers.sync_github_issue_state, gh, 100)
        return {"status": "ok", "synced_count": len(changed), "updated_issues": changed}
    except Exception as e:
        logger.warning(f"Manual GitHub issue sync failed: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": str(e)})


@router.get("/ai_spend")
async def get_ai_spend():
    """Today's estimated paid AI spend and the daily gate (fleet rule 1.10)."""
    return await asyncio.to_thread(ai_spend.status)


@router.post("/ai_spend/continue")
async def continue_ai_spend():
    """A person reopens the daily AI spend gate for step_usd more, today only."""
    gate, spent = await asyncio.to_thread(ai_spend.reopen)
    return {"status": "ok", "gate_usd": round(gate, 2), "spent_usd": round(spent, 2),
            "message": "AI spend gate open until $%.0f today ($%.0f used)." % (gate, spent)}


@router.get("/fix_outcomes")
async def get_fix_outcomes(days: int = 30):
    """Per-model PR fix results over the last `days` days (fix_outcomes.summary)."""
    return await asyncio.to_thread(fix_outcomes.summary, max(1, min(int(days), 365)))


@router.post("/retry_issue")
async def retry_issue(request: Request):
    """Retry the fix for one issue in the background."""
    # Read the issue id.
    data = await request.json()
    issue_id = data.get("issue_id")

    # It must look like "repo:number".
    if not issue_id or ":" not in issue_id:
        return JSONResponse(status_code=400, content={"message": "Invalid issue_id format. Expected 'repo:num'"})
    if data.get("local_stopped_confirmed") is True:
        return await asyncio.to_thread(_retry_issue_when_idle, issue_id, True)
    return await asyncio.to_thread(_retry_issue_when_idle, issue_id)


def _retry_issue_when_idle(issue_id, local_stopped_confirmed=False):
    """Reject an active retry explicitly, then queue only after releasing admission."""
    def reconcile_retry():
        """An explicit stopped acknowledgement is required before discarding an unknown dispatch."""
        import local_requests
        # Status is read-only; only an explicit operator acknowledgement may discard unknown work.
        if not local_requests.pending(issue_id):
            return None
        outcome = local_requests.status(issue_id)
        if outcome in ("running", "unavailable"):
            return JSONResponse(status_code=409, content={"message": "Local inference is still running or "
                                "its status is unavailable; Retry has not started new work."})
        if outcome == "unknown":
            if not local_stopped_confirmed:
                return JSONResponse(status_code=409, content={
                    "requires_local_ack": True,
                    "message": "The previous local dispatch cannot be reconciled. Confirm independently "
                               "that it has stopped before retrying; otherwise work may run twice."})
            local_requests.acknowledge_stopped(issue_id)
            def acknowledge(current):
                """The operator, not a poller, has approved recovery from this interruption."""
                if issue_id in current:
                    current[issue_id].pop("_processing_unfinished", None)
            update_processed(acknowledge)
            logger.warning("Operator acknowledged previous local dispatch stopped for %s", issue_id)

    result = _run_issue_action(issue_id, reconcile_retry)
    if isinstance(result, JSONResponse):
        return result

    def clear_dispatch_budget(current):
        """An operator retry starts a fresh episode: the bounded duplicate-work
        budget restarts at zero instead of re-escalating on the next signal.
        Any still-running or unreconciled dispatch was already rejected above."""
        if issue_id in current:
            current[issue_id].pop("local_retry_attempts", None)
    update_processed(clear_dispatch_budget)

    # Split it.
    repo_name, issue_num = issue_id.split(":")

    logger.info(f"Manual retry: {issue_id}")

    def run_fix():
        """Fix the issue and log the result."""
        record = load_processed().get(issue_id, {})
        saved = record.get("feature_checkpoint") or {}
        if record.get("pipeline") == "feature_build" and saved.get("classify_result"):
            from feature_build import build_feature
            config = load_config()
            gh = Github(config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN"))
            repo = gh.get_repo(repo_name)
            success, msg = build_feature(gh, repo, repo.get_issue(int(issue_num)), saved["classify_result"], config)
        else:
            success, msg = process_single_issue(repo_name, int(issue_num))
        if success:
            logger.info(f"Manual retry successful for {issue_id}")
        else:
            logger.error(f"Manual retry failed for {issue_id}: {msg}")

    # Run it in the background.
    threading.Thread(target=run_fix, daemon=True).start()
    return {"status": "triggered", "message": f"Retry started for {issue_id}"}


def _issue_is_deleted(exc):
    """True when *exc* is GitHub's "this issue was deleted" response (410 Gone).

    Deletion is permanent -- unlike a 404, which can be a transient lookup or a
    permissions artefact, a 410 for an issue means the record is gone forever
    and no amount of retrying can succeed. The caller therefore drops its own
    record of the issue and reports the outcome at WARNING as an expected
    result, rather than at ERROR: an ERROR here is harvested by AppBuilder's own
    log scanner and filed as a bug report against AppBuilder (ab#197), which it
    then cannot fix, because there is nothing wrong with it.

    Duck-typed on purpose -- routes.py imports Github but not GithubException."""
    # Check the status code and the message.
    status = getattr(exc, "status", None)
    data = getattr(exc, "data", None)
    msg = str(data.get("message", "")) if isinstance(data, dict) else str(data)
    return status == 410 or "was deleted" in msg.lower()


@router.post("/reopen_issue")
async def reopen_issue(request: Request):
    """Reopen a AppBuilder-closed issue on GitHub and re-queue it — for when AppBuilder
    reported a fix that did NOT actually resolve the bug (e.g. it committed +
    verified in its sandbox but the push never landed). Reopens the issue, strips
    the ``ab-closed`` / ``ab-dismissed`` labels that suppress
    re-processing, clears its stored processed state, and kicks off a fresh fix."""
    # Read and check the issue id.
    data = await request.json()
    issue_id = data.get("issue_id")
    if not issue_id or ":" not in issue_id:
        return JSONResponse(status_code=400, content={"message": "Invalid issue_id format. Expected 'repo:num'"})
    return await asyncio.to_thread(_reopen_issue_and_queue, issue_id)


def _reopen_issue_and_queue(issue_id):
    """Finish the claimed reopen before letting its new fix acquire the same claim."""
    result = _run_issue_action(issue_id, _reopen_issue_claimed, issue_id)
    if isinstance(result, JSONResponse):
        return result
    repo_name, issue_num = result
    logger.info(f"Manual reopen: {issue_id}")

    def run_fix():
        """Fix the issue again after the operator workflow has released its claim."""
        success, msg = process_single_issue(repo_name, issue_num)
        logger.info(f"Reopen re-fix {'ok' if success else 'FAILED'} for {issue_id}: {msg}")

    try:
        threading.Thread(target=run_fix, daemon=True).start()
    except Exception as e:
        message = f"GitHub issue reopened and recorded, but the fix thread could not start: {e}"
        logger.error(f"{issue_id}: {message}")
        return JSONResponse(status_code=500, content={"status": "error", "message": message})
    return {"status": "triggered", "message": f"Reopened + re-queued {issue_id}"}


def _reopen_issue_claimed(issue_id):
    """Reopen GitHub and commit the operator's intent under one worker-owned claim."""
    # The number must be numeric.
    repo_name, issue_num_str = issue_id.rsplit(":", 1)
    try:
        issue_num = int(issue_num_str)
    except ValueError:
        return JSONResponse(status_code=400, content={"message": "Invalid issue number"})
    # Need a GitHub token.
    config = load_config()
    token = config.get("GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN", "")
    if not token:
        return JSONResponse(status_code=400, content={"message": "No GitHub token configured"})
    def _do_reopen():
        """Remove the closed labels, reopen the issue and leave a comment."""
        # Find the issue.
        gh = Github(token)
        repo = gh.get_repo(repo_name)
        issue = repo.get_issue(issue_num)
        # Remove the labels that stop reprocessing.
        for lbl in ("ab-closed", "ab-dismissed"):
            try:
                issue.remove_from_labels(lbl)
            except Exception:  # noqa: BLE001 — label may not be present
                pass
        # Reopen it.
        if issue.state != "open":
            issue.edit(state="open")
        # Explain why.
        try:
            issue.create_comment(
                "🔁 **AppBuilder**: Reopened by the operator — the previous fix did not "
                "actually resolve this. Re-queued for another attempt."
            )
        except Exception:  # noqa: BLE001
            pass

    try:
        _do_reopen()
    except Exception as e:  # noqa: BLE001
        if _issue_is_deleted(e):
            # Gone for good. Drop our record so the UI stops offering Reopen for
            # an issue that can never be reopened, and so the closed/resolved
            # counters stop counting a row that no longer exists.
            logger.warning(f"Reopen skipped for {issue_id}: the issue was deleted on GitHub — "
                           f"removing it from AppBuilder's records")
            try:
                update_processed(lambda current: current.pop(issue_id, None))
            except ProcessedStoreError as e2:
                return _history_failure(e2, f"{issue_id} was deleted on GitHub. Local removal failed. ")
            return JSONResponse(status_code=410, content={
                "deleted": True,
                "message": f"{issue_id} was deleted on GitHub and cannot be reopened. "
                           f"Removed it from AppBuilder's records."})
        # Any other error.
        logger.error(f"Reopen failed for {issue_id}: {e}")
        return JSONResponse(status_code=500, content={"message": f"Reopen failed: {e}"})
    # Mark the issue "reopened" (rather than deleting its record) so: (a) the base
    # closed/resolved counter drops NOW that it's no longer closed, and (b) the flag
    # carries into the eventual re-close so it's tallied in the ReOpened buckets — not
    # double-counted in the base "Issues Closed" total. Status "reopened" is not a
    # terminal status the scanner skips, and the direct re-queue below drives the fix.
    try:
        stamp = datetime.now().isoformat()

        def reopen(current):
            """Replace the record, retaining regression context from current authority."""
            prior = current.get(issue_id, {})
            current[issue_id] = {
                "status": "reopened", "reopened": True,
                "original_body": prior.get("original_body", ""),
                "prior_fix_commit": prior.get("commit"),
                "prior_fix_files": prior.get("files"),
                "timestamp": stamp,
            }

        update_processed(reopen)
    except ProcessedStoreError as e:
        return _history_failure(e, "GitHub issue reopened, but it was not re-queued. ")
    return repo_name, issue_num


@router.post("/retry_all_failed")
async def retry_all_failed(request: Request):
    """Retries all issues that currently have a 'failed' or 'non-actionable' status with a given LLM preference."""
    # Read the preferred LLM.
    data = await request.json()
    llm_pref = data.get("llm_preference")

    # Failed and non-actionable issues.
    processed = load_processed()
    to_retry = [issue_id for issue_id, info in processed.items()
                if info.get("status") in ["failed", "non-actionable"]]

    if not to_retry:
        return {"status": "no_issues", "message": "No failed or non-actionable issues found to retry."}

    logger.info(f"Bulk retry triggered for {len(to_retry)} issues with preference {llm_pref}: {to_retry}")

    def bulk_run():
        """Retry each issue in a thread pool, skipping new ones once paused."""
        # Pool size from the config.
        config = load_config()
        max_w = int(config.get("MAX_CONCURRENT_FIXES", 2))
        with ThreadPoolExecutor(max_workers=max_w) as ex:
            futs = [
                ex.submit(process_single_issue, *issue_id.split(":"), llm_preference=llm_pref)
                for issue_id in to_retry
                if not state.get("paused")
            ]
            # Wait for each and log any error.
            for f in futs:
                try:
                    f.result()
                except Exception as e:
                    logger.error(f"Bulk retry error: {e}")

    # Run it in the background.
    threading.Thread(target=bulk_run, daemon=True).start()
    return {"status": "triggered", "message": f"Bulk retry started for {len(to_retry)} issues using {llm_pref} LLM."}


@router.post("/restart")
async def restart_service():
    """Manual restart: flag the dedicated restart_worker instead of fire-and-forget
    sudo, so the restart goes through the same verified, detached, grace-windowed path
    as automatic self-updates."""
    # Flag the restart worker and log the event.
    logger.info("Manual restart requested — flagging restart_worker.")
    state["restart_pending"] = True
    _log_restart_event("manual_restart", "manual restart requested", ok=True)
    return {"status": "success", "message": "Restart scheduled (grace window applies).", "restarting": True}


@router.post("/trigger_hub_update")
async def trigger_hub_update():
    """Triggers an update on the Hub + all its spokes and agents.

    Uses the authenticated hub-agent WebSocket (TRIGGER_ALL_UPDATES) — the same
    path the post-fix auto-update uses. The old trigger_infrastructure_update()
    HTTP POST to UPDATE_API_URL is NOT used here: it hit a NetBox-sync endpoint
    (never a hub-update trigger) and the hub never honored those static-token
    HTTP calls, so the button silently no-op'd.
    """
    # Ask the hub to update and check the reply.
    result = _trigger_spoke_updates(load_config())
    msg = result if isinstance(result, str) else "Hub update triggered"
    ok = msg.lower().startswith("hub update triggered")
    return {"status": "success" if ok else "error", "message": msg}


@router.get("/chat")
async def chat_page(request: Request, chat_id: str = None):
    """Server-rendered Chat view; renders the sidebar + the active conversation."""
    # Switch chat if asked.
    store = load_chats()
    if chat_id and set_active_chat(chat_id):
        store = load_chats()
    # The active chat and the list of chats.
    active_id = store["active_id"]
    conv = get_conversation(store, active_id) or store["conversations"][0]
    chats_list = [{"id": c["id"], "title": c.get("title", "")} for c in store["conversations"]]
    # Render the chat page.
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "view": "chat",
            "state": state,
            "chats": chats_list,
            "active_chat_id": conv["id"],
            "active_chat_title": conv.get("title", "") or "New chat",
            "chat_history": conv.get("messages", []),
        },
    )


@router.post("/api/chat/new")
async def chat_new():
    """Creates a new empty conversation and makes it active."""
    # Create it and return its id.
    cid = create_conversation()
    return {"chat_id": cid}


@router.post("/api/chat")
async def chat_send(request: Request):
    """Accepts a user message for a conversation, persists it, kicks off a reply."""
    # Read and check the message.
    try:
        data = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"message": "Invalid JSON body"})
    message = (data.get("message") or "").strip() if isinstance(data, dict) else ""
    if not message:
        return JSONResponse(status_code=400, content={"message": "Message is required"})
    # Use the active chat if none was given.
    chat_id = (data.get("chat_id") or "").strip() if isinstance(data, dict) else ""
    if not chat_id:
        chat_id = load_chats()["active_id"]

    # Save the user's message.
    appended = append_chat_message(chat_id, {
        "role": "user",
        "content": message,
        "ts": datetime.now().isoformat(),
    })
    if appended is None:
        return JSONResponse(status_code=404, content={"message": "Conversation not found"})

    # Reset the stream and start the task.
    with _chat_lock:
        state["chat_streams"][chat_id] = {"stream": "", "done": False, "error": None}
    update_task_state(chat_id, "Chat", action="start")

    # Write the reply in the background.
    threading.Thread(target=run_chat_reply, args=(chat_id,), daemon=True).start()
    return {"chat_id": chat_id}


@router.get("/api/chat/stream")
async def chat_stream(chat_id: str):
    """Polls the live assistant stream and completion state for a conversation."""
    # Read the stream under the lock.
    with _chat_lock:
        entry = state["chat_streams"].get(chat_id)
        if entry is None:
            return {"done": True, "stream": "", "error": "Unknown chat_id"}
        stream_text = entry.get("stream", "")
        done = bool(entry.get("done"))
        error = entry.get("error")
    # Fold in any partial progress call_llm streamed into active_tasks.
    with _task_state_lock:
        task = state["active_tasks"].get(chat_id)
        if task and task.get("stream"):
            stream_text = task["stream"]
    return {"done": done, "stream": stream_text, "error": error}


@router.post("/api/chat/rename")
async def chat_rename(request: Request):
    """Renames a conversation."""
    # Read and check the chat id and title.
    try:
        data = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"message": "Invalid JSON body"})
    chat_id = (data.get("chat_id") or "").strip() if isinstance(data, dict) else ""
    title = (data.get("title") or "").strip() if isinstance(data, dict) else ""
    if not chat_id:
        return JSONResponse(status_code=400, content={"message": "chat_id is required"})
    # Rename it.
    ok = rename_conversation(chat_id, title)
    return {"ok": ok}


@router.post("/api/chat/delete")
async def chat_delete(request: Request):
    """Deletes a conversation and selects a new active one."""
    # Read and check the chat id.
    try:
        data = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"message": "Invalid JSON body"})
    chat_id = (data.get("chat_id") or "").strip() if isinstance(data, dict) else ""
    if not chat_id:
        return JSONResponse(status_code=400, content={"message": "chat_id is required"})
    # Delete it and drop its stream.
    new_active = delete_conversation(chat_id)
    with _chat_lock:
        state["chat_streams"].pop(chat_id, None)
    return {"active_chat_id": new_active}


@router.post("/api/chat/clear")
async def chat_clear():
    """Clears the active conversation's messages (keeps the conversation shell)."""
    # Empty the active chat and drop its stream.
    with _chat_lock:
        store = load_chats()
        conv = get_conversation(store, store["active_id"])
        if conv:
            conv["messages"] = []
            conv["title"] = ""
        save_chats(store)
        state["chat_streams"].pop(store["active_id"], None)
    return {"ok": True}


@router.post("/api/chat/confirm_fix")
async def chat_confirm_fix(request: Request):
    """Confirms a chat-proposed automated fix and launches it in the background.

    The chat agent's propose_fix tool does NOT mutate GitHub; it registers a
    single-use, TTL-bounded confirmation token in state["chat_fix_proposals"]
    and emits a :::confirm_fix block the UI renders as a Confirm button. Only
    when the user clicks Confirm does this endpoint run: it validates + consumes
    the token, then launches process_single_issue in a daemon thread (the fix
    run clones, runs tests, and can take minutes — it must NOT block the chat or
    the request). Returns the pipeline's own issue_id task_id so the UI can watch
    progress via /api/task-details. Never returns any API key.
    """
    # Read and check the token.
    try:
        data = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"message": "Invalid JSON body"})
    token = (data.get("token") or "").strip() if isinstance(data, dict) else ""
    if not token:
        return JSONResponse(status_code=400, content={"message": "Missing token"})

    # Use the proposal once; it must be unused and not expired.
    config = load_config()
    ttl = int(config.get("CHAT_FIX_PROPOSAL_TTL", 600) or 600)
    with _chat_lock:
        prop = state.get("chat_fix_proposals", {}).pop(token, None)
    if not prop:
        return JSONResponse(status_code=410, content={"message": "Proposal expired or already used"})
    if time.time() - float(prop.get("created", 0)) > ttl:
        return JSONResponse(status_code=410, content={"message": "Proposal expired"})

    # The proposal must name a repo and issue.
    repo_name = prop.get("repo")
    issue_num = prop.get("number")
    if not repo_name or issue_num is None:
        return JSONResponse(status_code=400, content={"message": "Invalid proposal"})
    # Checked again here: the repo may have left the managed list since the
    # proposal, or the proposal may predate the check in propose_fix.
    from chat import positive_issue_number
    from github_ops import repo_in_fix_scope
    scoped = repo_in_fix_scope(config, repo_name)
    if not scoped:
        return JSONResponse(status_code=403, content={
            "message": f"{repo_name} is not a monitored or trusted repo"})
    # Run under the configured spelling: a stored URL form passes the scope
    # check but would fail in Github.get_repo.
    repo_name = scoped
    issue_num = positive_issue_number(issue_num)
    if issue_num is None:
        return JSONResponse(status_code=400, content={"message": "Invalid proposal"})

    # Use the pipeline's own issue_id form so /api/task-details latches onto the
    # update_task_state entries process_single_issue creates internally.
    task_id = f"{repo_name}:{issue_num}"

    def _run():
        """Run the fix and log the result."""
        try:
            # Generic confirmation approves the fix, not routing metadata in a legacy proposal.
            ok, msg = process_single_issue(repo_name, issue_num)
            logger.info(f"Chat-triggered fix {repo_name}:{issue_num} -> ok={ok} msg={msg}")
        except Exception as e:
            logger.error(f"Chat-triggered fix {repo_name}:{issue_num} failed: {e}\n{traceback.format_exc()}")

    # Run it in the background.
    threading.Thread(target=_run, daemon=True).start()
    return {"status": "triggered", "task_id": task_id, "repo": repo_name, "number": issue_num}


# Names this module exports.
__all__ = [
    'hub_agent_status',
    'hub_agent_reregister',
    'health_check',
    'toggle_pause',
    'toggle_blackout',
    'dashboard',
    'get_task_details',
    'get_models',
    'fetch_models_live',
    'scheduler_status',
    'diagnostics',
    'claude_cli_status',
    'claude_cli_auth_start',
    'claude_cli_auth_poll',
    'claude_cli_auth_submit_code',
    'toggle_model',
    'get_logs',
    'get_hub_logs_page',
    'hub_logs_raw',
    'settings_page',
    'diagnostics_page',
    'save_settings',
    'save_llm_credential',
    'create_llm_entry',
    'update_llm_entry',
    'delete_llm_entry',

    'get_llm_config',
    'local_llm_setup',
    'local_llm_status',
    'clear_history',
    'delete_issue',
    'dismiss_status',
    'delete_all_issues',
    'resolve_issue',
    'update_now',
    'clear_credit_cooldown',
    'get_ai_spend',
    'get_fix_outcomes',
    'continue_ai_spend',
    'trigger_fix',
    'scan_now',
    'retry_issue',
    'retry_all_failed',
    'restart_service',
    'trigger_hub_update',
    'chat_page',
    'chat_new',
    'chat_send',
    'chat_stream',
    'chat_rename',
    'chat_delete',
    'chat_clear',
    'chat_confirm_fix',
    'log_analysis_run',
    'log_analysis_status',
    'log_health_worker',
    'DEFAULT_ENV',
    'router',
]
