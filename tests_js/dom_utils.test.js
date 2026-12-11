/**
 * static/js/dom-utils.js -- the shared escapers, and a parity guard against the
 * copy shell.js keeps (a classic script, so it cannot import the module).
 *
 * Run with: node --test tests_js/*.test.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { loadEsmModule } = require('./helpers/esm_harness');

const SAMPLE = `a&b<c>d"e'f\`g`;

async function load() {
    return (await loadEsmModule('static/js/dom-utils.js', {})).namespace;
}

test('escapeHtml escapes & < > " and \' and leaves backtick alone', async () => {
    const { escapeHtml } = await load();
    assert.equal(escapeHtml(SAMPLE), 'a&amp;b&lt;c&gt;d&quot;e&#39;f`g');
    assert.equal(escapeHtml('&lt;'), '&amp;lt;');
});

test('escapeHtml turns null and undefined into an empty string and stringifies the rest', async () => {
    const { escapeHtml } = await load();
    assert.equal(escapeHtml(null), '');
    assert.equal(escapeHtml(undefined), '');
    assert.equal(escapeHtml(0), '0');
    assert.equal(escapeHtml(7), '7');
});

test('escapeAttr is the same function as escapeHtml', async () => {
    const { escapeHtml, escapeAttr } = await load();
    assert.equal(escapeAttr, escapeHtml);
    assert.equal(escapeAttr(SAMPLE), escapeHtml(SAMPLE));
});

test("shell.js's classic-script copy escapes exactly like the shared one", async () => {
    const { escapeHtml } = await load();
    const src = fs.readFileSync(path.join(__dirname, '..', 'static/js/shell.js'), 'utf8');
    const match = /function escapeHtml\(text\) \{[\s\S]*?\n\s{8}\}\n/.exec(src);
    assert.ok(match, 'shell.js still defines escapeHtml');
    const shellCopy = new Function(`${match[0]}; return escapeHtml;`)();
    for (const input of [SAMPLE, '', '<script>"x"</script>', "it's", '&amp;']) {
        assert.equal(shellCopy(input), escapeHtml(input));
    }
    assert.equal(shellCopy(null), '');
});
