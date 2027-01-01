"""Executable regressions for persistent submission-key management."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from _template_js import script_region

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is unavailable")


def _run_ui(scenario):
    """Run the actual settings handler against a small deterministic DOM."""
    html = (Path(__file__).resolve().parents[1] / "templates" / "index.html").read_text()
    script = script_region(
        html,
        "// Manage restricted submission keys and display quarantined patches as text.\n",
        "async function runLlmDiag()")
    harness = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const script = SCRIPT;
class Element {
    constructor(tag = 'div') {
        this.tagName = tag;
        this.children = [];
        this.listeners = {};
        this.value = '';
        this.disabled = false;
        this.selected = false;
        this.hidden = false;
        this._text = '';
    }
    set textContent(value) { this._text = value; this.children = []; }
    get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
    get selectedOptions() { return this.children.filter(child => child.selected); }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this._text = ''; this.children = children; }
    addEventListener(event, callback) { this.listeners[event] = callback; }
    async click() { if (!this.disabled) await this.listeners.click?.(); }
}
async function page(failures = new Set()) {
    const nodes = new Map();
    const ids = ['refresh', 'message', 'review-enabled', 'publication-enabled', 'key-repos',
                 'keys', 'keys-message', 'list', 'patch', 'review', 'key-create',
                 'new-key', 'new-key-panel', 'key-name'];
    ids.forEach(id => nodes.set('submission-' + id, new Element()));
    const key = {id: 'key-1', name: 'TEST', repositories: ['owner/repo'], revoked: false};
    const calls = [];
    const responses = {
        repositories: ['owner/repo'], keys: [key], submissions: [],
        'review-settings': {enabled: true}, 'publication-settings': {enabled: true}
    };
    const document = {
        getElementById: id => nodes.get(id),
        createElement: tag => new Element(tag)
    };
    class Option extends Element {
        constructor(text, value) { super('option'); this.textContent = text; this.value = value; }
    }
    const fetch = async (url, options) => {
        const path = url.replace('/api/code-submission/', '');
        calls.push({path, ...options});
        if (failures.has(path)) return {ok: false, json: async () => ({detail: path + ' unavailable'})};
        if (path === 'keys/key-1/revoke') {
            assert.equal(options.method, 'POST');
            assert.equal(options.body, '{}');
            key.revoked = true;
            return {ok: true, json: async () => ({revoked: true})};
        }
        assert.ok(Object.hasOwn(responses, path), path);
        return {ok: true, json: async () => JSON.parse(JSON.stringify(responses[path]))};
    };
    vm.runInNewContext(script, {document, Option, fetch, showToast: () => {}});
    await new Promise(setImmediate);
    return {get: id => nodes.get('submission-' + id), calls, key, failures};
}
function button(root, label) {
    if (root.tagName === 'button' && root.textContent === label) return root;
    for (const child of root.children) {
        const found = button(child, label);
        if (found) return found;
    }
}
(async () => {
SCENARIO
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        ["node"], input=harness.replace("SCRIPT", json.dumps(script), 1).replace("SCENARIO", scenario, 1),
        text=True, capture_output=True, check=False, timeout=15,
    )
    assert result.returncode == 0, result.stderr


def test_existing_keys_and_revoke_remain_after_page_reload():
    """Reload metadata without re-exposing the shown-once bearer credential."""
    _run_ui("""
    for (let reload = 0; reload < 2; reload++) {
        const ui = await page();
        assert.match(ui.get('keys').textContent, /TEST/);
        assert.ok(button(ui.get('keys'), 'Revoke'));
        assert.equal(ui.get('new-key').value, '');
    }
    """)


@pytest.mark.parametrize("failed_path", [
    "repositories", "submissions", "review-settings", "publication-settings",
])
def test_unrelated_failure_does_not_hide_keys_or_block_revocation(failed_path):
    """An unavailable secondary panel must not remove credential controls."""
    _run_ui("""
    const ui = await page(new Set([FAILED_PATH]));
    assert.match(ui.get('keys').textContent, /TEST/);
    const revoke = button(ui.get('keys'), 'Revoke');
    assert.ok(revoke);
    await revoke.click();
    assert.equal(ui.key.revoked, false);
    assert.equal(revoke.textContent, 'Confirm revoke');
    await revoke.click();
    assert.equal(ui.key.revoked, true);
    assert.match(ui.get('keys').textContent, /Revoked/);
    assert.equal(button(ui.get('keys'), 'Revoke'), undefined);
    assert.match(ui.get('message').textContent, /revoked/i);
    """.replace("FAILED_PATH", json.dumps(failed_path)))


def test_key_load_failure_is_visible_and_preserves_known_rows():
    """A failed refresh must not masquerade as an empty or deleted registry."""
    _run_ui("""
    const ui = await page();
    ui.failures.add('keys');
    await ui.get('refresh').click();
    assert.match(ui.get('keys').textContent, /TEST/);
    assert.ok(button(ui.get('keys'), 'Revoke'));
    assert.match(ui.get('keys-message').textContent, /Could not load existing keys/);
    """)


def test_failed_revocation_keeps_key_active_and_retryable():
    """Only a successful revoke response may mark an existing key revoked."""
    _run_ui("""
    const ui = await page(new Set(['keys/key-1/revoke']));
    const revoke = button(ui.get('keys'), 'Revoke');
    await revoke.click();
    await revoke.click();
    assert.equal(ui.key.revoked, false);
    assert.equal(revoke.disabled, false);
    assert.equal(revoke.textContent, 'Revoke');
    assert.match(ui.get('message').textContent, /Could not revoke key/);
    ui.failures.delete('keys/key-1/revoke');
    await revoke.click();
    await revoke.click();
    assert.equal(ui.key.revoked, true);
    """)
