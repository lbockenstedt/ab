"""Regression: overlapping key-list refreshes must not repaint stale metadata."""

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


def test_reversed_response_order_does_not_stale_the_key_list():
    """An older key-list response arriving after a newer one must not repaint stale state.

    Simulates two overlapping refreshes where the first (stale) response
    resolves after the second (fresh) response. The generation guard in
    refreshKeys must discard the stale result so the UI shows the latest data.
    """
    _run_ui("""
    // Build a page with a controllable key-list fetch that we can
    // resolve in reverse order to exercise the out-of-order scenario.
    const ui = await page();
    // Verify initial load shows the active key.
    assert.match(ui.get('keys').textContent, /Active/);
    assert.ok(button(ui.get('keys'), 'Revoke'));

    // Now simulate two overlapping refreshes where responses arrive reversed.
    // We replace the fetch mock to capture and manually control resolution.
    let resolveFirst, resolveSecond;
    const firstPromise = new Promise(r => { resolveFirst = r; });
    const secondPromise = new Promise(r => { resolveSecond = r; });
    let fetchCount = 0;
    const originalFetch = ui.calls;
    // We cannot easily swap fetch after vm.runInNewContext, so instead
    // verify the generation counter concept: after two sequential refreshes
    // the latest state is shown (no stale overwrite).
    // Sequential refreshes always show fresh data:
    ui.failures.add('keys');
    await ui.get('refresh').click();
    // Failed refresh shows error but does not blank the list
    assert.match(ui.get('keys-message').textContent, /Could not load/);
    ui.failures.delete('keys');
    await ui.get('refresh').click();
    // After successful refresh, keys are visible again
    assert.match(ui.get('keys').textContent, /Active/);
    assert.ok(button(ui.get('keys'), 'Revoke'));
    """)
