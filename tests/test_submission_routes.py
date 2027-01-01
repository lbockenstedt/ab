"""Restricted submission HTTP API tests."""

import hashlib
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import submission_routes
from submission_store import SubmissionStore
from _template_js import script_region

BASE = "a" * 40


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Create an isolated app with explicit test-only session handling."""
    store = SubmissionStore(str(tmp_path / "submissions.json"))
    monkeypatch.setattr(submission_routes, "_store", lambda: store)
    monkeypatch.setattr(submission_routes, "_managed_repo",
                        lambda repo: "example/lm" if repo.lower() == "example/lm" else None)
    monkeypatch.setattr(submission_routes, "_dev_head", lambda repo: BASE)
    app = FastAPI()

    @app.middleware("http")
    async def session(request: Request, call_next):
        """Only the test's administrator header grants a session."""
        if request.headers.get("test-admin") == "yes":
            request.state.user = "admin"
        return await call_next(request)

    app.include_router(submission_routes.router)
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client


def test_admin_only_key_lifecycle_and_submitter_scope(client):
    """A submission key cannot manage keys or access other submissions."""
    token = "absub_" + secrets.token_urlsafe(32)
    key_body = {"name": "Alice", "repositories": ["example/lm"],
                "key_sha256": hashlib.sha256(token.encode()).hexdigest()}
    assert client.post("/api/code-submission/keys", json=key_body).status_code == 401
    result = client.post("/api/code-submission/keys", json=key_body, headers={"test-admin": "yes"})
    assert result.status_code == 201
    assert result.headers["cache-control"] == "no-store"
    assert client.get("/api/code-submission/review-settings", headers={"test-admin": "yes"}).json() == {"enabled": False}
    assert client.post("/api/code-submission/review-settings", json={"enabled": True},
                       headers={"test-admin": "yes"}).json() == {"enabled": True}
    assert client.post("/api/code-submission/review-settings", json={"enabled": True}).status_code == 401
    assert client.get("/api/code-submission/publication-settings",
                      headers={"test-admin": "yes"}).json() == {"enabled": False}
    assert client.post("/api/code-submission/publication-settings", json={"enabled": True}).status_code == 401
    assert client.post("/api/code-submission/publication-settings", json={"enabled": "true"},
                       headers={"test-admin": "yes"}).status_code == 400
    assert client.post("/api/code-submission/publication-settings", json={"enabled": True},
                       headers={"test-admin": "yes"}).json() == {"enabled": True}
    key_id = result.json()["id"]
    assert token not in result.text
    assert client.get("/api/code-submission/keys", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    payload = {"repository": "example/lm", "title": "Fix", "description": "Intent", "patch": "diff", "request_id": "one", "base_sha": BASE}
    headers = {"Authorization": f"Bearer {token}"}
    response = client.post("/v1/code-submissions", json=payload, headers=headers)
    assert response.status_code == 202
    submission_id = response.json()["id"]
    assert response.json()["status"] == "quarantined"
    assert client.post("/v1/code-submissions", json=payload, headers=headers).json()["created"] is False
    assert client.get(f"/v1/code-submissions/{submission_id}", headers=headers).json()["base"] == "dev"
    assert client.get(f"/api/code-submission/submissions/{submission_id}").status_code == 401
    assert client.get(f"/api/code-submission/submissions/{submission_id}",
                      headers={"test-admin": "yes"}).json()["patch"] == "diff"
    assert client.post(f"/api/code-submission/submissions/{submission_id}/reject",
                       json={}, headers=headers).status_code == 401
    assert client.post(f"/api/code-submission/submissions/{submission_id}/reject",
                       json={}, headers={"test-admin": "yes"}).json()["status"] == "rejected"
    assert client.post("/v1/code-submissions", json=payload, headers=headers).json()["status"] == "rejected"
    assert client.post(f"/api/code-submission/keys/{key_id}/revoke",
                       headers={"test-admin": "yes"}).status_code == 415
    assert client.post(f"/api/code-submission/keys/{key_id}/revoke", json={},
                       headers={"test-admin": "yes"}).status_code == 200
    assert client.get(f"/v1/code-submissions/{submission_id}", headers=headers).status_code == 401


def test_unmanaged_and_non_dev_repositories_are_rejected(client):
    """Reject unmanaged repositories and any non-dev target."""
    admin = {"test-admin": "yes"}
    token = "absub_" + secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    assert client.post("/api/code-submission/keys",
                       json={"name": "Alice", "repositories": ["other/repo"], "key_sha256": digest},
                       headers=admin).status_code == 403
    assert client.post("/api/code-submission/keys",
                       json={"name": "Alice", "repositories": ["example/lm"], "key_sha256": digest},
                       headers=admin).status_code == 201
    headers = {"Authorization": f"Bearer {token}"}
    payload = {"repository": "example/lm", "title": "Fix", "description": "Intent", "patch": "diff", "request_id": "one", "base_sha": BASE}
    assert client.post("/v1/code-submissions", json={**payload, "base": "main"}, headers=headers).status_code == 400
    assert client.post("/v1/code-submissions", json={**payload, "repository": "other/repo"},
                       headers=headers).status_code == 403
    assert client.post("/v1/code-submissions", json=payload).status_code == 401
    assert client.post("/v1/code-submissions", content=b"x" * 2_000_001,
                       headers={**headers, "Content-Type": "application/json"}).status_code == 413
    assert client.post("http://testserver/v1/code-submissions", json=payload, headers=headers).status_code == 403
    assert client.post("/v1/code-submissions", json={**payload, "base_sha": "b" * 40}, headers=headers).status_code == 409
    assert client.post("/v1/code-submissions", json={**payload, "base_sha": "bad"}, headers=headers).status_code == 400
    assert client.post("/v1/code-submissions", json={**payload, "description": ""}, headers=headers).status_code == 400


def test_retry_survives_dev_moving_and_scope_checked_before_lookup(client, monkeypatch):
    """Existing retries do not need a live dev lookup, and out-of-scope repos cannot probe it."""
    token = "absub_" + secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    assert client.post("/api/code-submission/keys", json={
        "name": "Alice", "repositories": ["example/lm"], "key_sha256": digest
    }, headers={"test-admin": "yes"}).status_code == 201
    headers = {"Authorization": f"Bearer {token}"}
    payload = {"repository": "example/lm", "title": "Fix", "description": "Intent", "patch": "diff", "request_id": "one", "base_sha": BASE}
    first = client.post("/v1/code-submissions", json=payload, headers=headers)
    assert first.status_code == 202
    monkeypatch.setattr(submission_routes, "_dev_head", lambda repo: (_ for _ in ()).throw(AssertionError("lookup")))
    assert client.post("/v1/code-submissions", json=payload, headers=headers).json()["id"] == first.json()["id"]
    monkeypatch.setattr(submission_routes, "_managed_repo", lambda repo: repo)
    assert client.post("/v1/code-submissions", json={**payload, "repository": "example/other"},
                       headers=headers).status_code == 403


def test_dev_head_is_limited_to_the_keys_repository(client, monkeypatch):
    """Submitters can discover dev only within their key's managed scope."""
    token = "absub_" + secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    assert client.post("/api/code-submission/keys", json={
        "name": "Alice", "repositories": ["example/lm"], "key_sha256": digest
    }, headers={"test-admin": "yes"}).status_code == 201
    headers = {"Authorization": f"Bearer {token}"}
    path = "/v1/code-submissions/dev-head"
    assert client.get(path, params={"repository": "example/lm"}, headers=headers).json() == {
        "repository": "example/lm", "base": "dev", "base_sha": BASE
    }
    assert client.get(path, params={"repository": "example/lm"}).status_code == 401
    monkeypatch.setattr(submission_routes, "_managed_repo", lambda repo: repo)
    monkeypatch.setattr(submission_routes, "_dev_head", lambda repo: (_ for _ in ()).throw(AssertionError("lookup")))
    assert client.get(path, params={"repository": "example/other"}, headers=headers).status_code == 403


def test_submission_reports_own_last_observed_merge_state(client, monkeypatch):
    """Only the key owner can read the cached outcome of its own PR."""
    import main

    token = "absub_" + secrets.token_urlsafe(32)
    other = "absub_" + secrets.token_urlsafe(32)
    for key in (token, other):
        body = {"name": "Submitter", "repositories": ["example/lm"],
                "key_sha256": hashlib.sha256(key.encode()).hexdigest()}
        assert client.post("/api/code-submission/keys", json=body,
                           headers={"test-admin": "yes"}).status_code == 201
    headers = {"Authorization": f"Bearer {token}"}
    payload = {"repository": "example/lm", "title": "Fix", "description": "Intent",
               "patch": "diff", "request_id": "one", "base_sha": BASE}
    sid = client.post("/v1/code-submissions", json=payload, headers=headers).json()["id"]
    store = submission_routes._store()
    store.set_publication_enabled(True, "admin")
    claim = store.claim_publication()
    assert store.finish_publication(sid, claim["publication_attempt"], "published",
                                    pr_url="https://github.com/example/lm/pull/42")
    monkeypatch.setitem(main.state, "pr_reviews", {})
    path = f"/v1/code-submissions/{sid}"
    assert client.get(path, headers=headers).json()["merge_status"] == "unknown"
    assert client.get(path, headers={"Authorization": f"Bearer {other}"}).status_code == 404
    main.state["pr_reviews"]["Example/LM#42"] = {"auto_merge_blocked_reason": "CI is failing"}
    response = client.get(path, headers=headers).json()
    assert response["merge_status"] == "held"
    assert response["merge_message"] == "CI is failing"
    main.state["pr_reviews"]["Example/LM#42"] = {"merged": True}
    assert client.get(path, headers=headers).json()["merge_status"] == "merged"
    main.state["pr_reviews"]["Example/LM#42"] = {
        "denied": True, "auto_merge_blocked_reason": "old hold"
    }
    assert client.get(path, headers=headers).json()["merge_status"] == "denied"


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is unavailable")
def test_submission_ui_javascript_parses():
    """Keep the inline settings handler syntactically valid."""
    html = (Path(__file__).resolve().parents[1] / "templates" / "index.html").read_text()
    script = script_region(
        html,
        "// Manage restricted submission keys and display quarantined patches as text.\n",
        "async function runLlmDiag()")
    result = subprocess.run(["node", "--check"], input=script, text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is unavailable")
def test_submission_ui_generates_key_without_sending_plaintext():
    """The browser registers only a verifier and retains the locally generated key."""
    html = (Path(__file__).resolve().parents[1] / "templates" / "index.html").read_text()
    script = script_region(
        html,
        "// Manage restricted submission keys and display quarantined patches as text.\n",
        "async function runLlmDiag()")
    runner = r"""
const vm = require('node:vm');
const crypto = require('node:crypto');
global.crypto = crypto.webcrypto;
global.btoa = text => Buffer.from(text, 'binary').toString('base64');
const elements = {};
class Element {
  constructor() { this.value = ''; this.selectedOptions = []; this.events = {}; this.children = []; }
  addEventListener(event, handler) { this.events[event] = handler; }
  replaceChildren(...children) { this.children = children; }
  append(child) { this.children.push(child); }
}
global.document = {
  getElementById(id) { return elements[id] ||= new Element(); },
  createElement() { return new Element(); }
};
global.Option = class { constructor(text, value) { this.text = text; this.value = value; } };
let submitted;
global.fetch = async (url, opts) => ({
  ok: true,
  json: async () => {
    if (opts.method === 'POST') { submitted = JSON.parse(opts.body); return {id: 'id'}; }
    if (url.endsWith('/repositories')) return ['example/lm'];
    return [];
  }
});
vm.runInThisContext(process.argv[1]);
setImmediate(async () => {
  document.getElementById('submission-key-name').value = 'Alice';
  document.getElementById('submission-key-repos').selectedOptions = [{value: 'example/lm'}];
  await elements['submission-key-create'].events.click();
  const key = elements['submission-new-key'].value;
  if (!/^absub_[A-Za-z0-9_-]{43}$/.test(key)) throw Error('missing generated key');
  if (JSON.stringify(submitted).includes(key)) throw Error('plaintext key was transmitted');
  if (submitted.key_sha256 !== crypto.createHash('sha256').update(key).digest('hex'))
    throw Error('incorrect verifier');
});
"""
    result = subprocess.run(["node", "-e", runner, script], text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is unavailable")
def test_submission_ui_rejects_with_inline_confirmation_and_feedback():
    """Rejection requires a second click, handles errors, and does not double-submit."""
    html = (Path(__file__).resolve().parents[1] / "templates" / "index.html").read_text()
    script = script_region(
        html,
        "// Manage restricted submission keys and display quarantined patches as text.\n",
        "async function runLlmDiag()")
    runner = r"""
const vm = require('node:vm');
const elements = {};
class Element {
  constructor() { this.value = ''; this.textContent = ''; this.selectedOptions = []; this.events = {}; this.children = []; }
  addEventListener(event, handler) { this.events[event] = handler; }
  replaceChildren(...children) { this.children = children; }
  append(child) { this.children.push(child); }
}
global.document = {
  getElementById(id) { return elements[id] ||= new Element(); },
  createElement() { return new Element(); }
};
global.Option = class {};
global.confirm = () => { throw Error('native confirmation used'); };
let posts = 0, fail = true, finishPost, toast;
global.showToast = (message, type) => { toast = [message, type]; };
global.fetch = async (url, opts = {}) => {
  if (url.endsWith('/reject')) {
    posts++;
    if (fail) return {ok: false, json: async () => ({detail: 'rejection failed'})};
    await new Promise(resolve => { finishPost = resolve; });
    return {ok: true, json: async () => ({status: 'rejected'})};
  }
  let data = [];
  if (url.endsWith('/submissions')) data = [{id: 'one', status: 'quarantined', repository: 'example/lm', title: 'Fix'}];
  if (url.endsWith('/review-settings')) data = {enabled: false};
  return {ok: true, json: async () => data};
};
vm.runInThisContext(process.argv[1]);
setImmediate(async () => {
  const reject = elements['submission-list'].children[0].children[1];
  await reject.events.click();
  if (posts || reject.textContent !== 'Confirm rejection') throw Error('missing inline confirmation');
  await reject.events.click();
  if (posts !== 1 || reject.disabled || reject.textContent !== 'Reject' ||
      elements['submission-message'].textContent !== 'rejection failed') throw Error('failure not reset');
  fail = false;
  await reject.events.click();
  const pending = reject.events.click();
  await new Promise(resolve => setImmediate(resolve));
  await reject.events.click();
  if (posts !== 2 || !reject.disabled) throw Error('duplicate rejection');
  finishPost();
  await pending;
  if (!toast || toast[1] !== 'success') throw Error('missing success toast');
});
"""
    result = subprocess.run(["node", "-e", runner, script], text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def test_real_app_session_boundary(tmp_path, monkeypatch):
    """The actual middleware protects admin routes while keys access only intake."""
    import main

    auth = main._auth
    store = SubmissionStore(str(tmp_path / "submissions.json"))
    monkeypatch.setattr(submission_routes, "_store", lambda: store)
    monkeypatch.setattr(submission_routes, "_managed_repo", lambda repo: "example/lm")
    monkeypatch.setattr(submission_routes, "_dev_head", lambda repo: BASE)
    monkeypatch.setattr(auth, "any_users", lambda: True)
    monkeypatch.setattr(auth, "verify_session", lambda token: "admin" if token == "valid" else None)
    token = "absub_" + secrets.token_urlsafe(32)
    body = {"name": "Alice", "repositories": ["example/lm"],
            "key_sha256": hashlib.sha256(token.encode()).hexdigest()}
    with TestClient(main.app, base_url="https://testserver") as app:
        assert app.post("/api/code-submission/keys", json=body).status_code == 401
        assert app.post("/api/code-submission/keys", json=body,
                        cookies={auth.SESSION_COOKIE: "valid"}).status_code == 201
        headers = {"Authorization": f"Bearer {token}"}
        assert app.get("/api/code-submission/keys", headers=headers).status_code == 401
        payload = {"repository": "example/lm", "title": "Fix", "description": "Intent", "patch": "diff", "request_id": "one",
                   "base_sha": BASE}
        assert app.post("/v1/code-submissions", json=payload, headers=headers).status_code == 202
        assert app.post("/v1/code-submissions", json=payload).status_code == 401
