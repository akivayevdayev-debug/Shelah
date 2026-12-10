/**
 * Keyboard-focus and target-size rules in static/style.css (WCAG 2.4.7, 2.5.8).
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const CSS = fs.readFileSync(path.join(__dirname, '..', 'static', 'style.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
const body = (selector) => {
    const re = new RegExp(`(?:^|\\})\\s*${selector.replace(/[.*+?^${}()|[\]\\#]/g, '\\$&')}\\s*\\{([^{}]*)\\}`, 'm');
    return CSS.match(re)?.[1];
};

test('.reader-switch shows a visible focus ring', () => {
    const rule = body('.reader-switch:focus-visible');
    assert.match(rule, /outline:\s*2px solid var\(--control-accent\)/);
    assert.doesNotMatch(rule, /outline:\s*none/);
});

test('search suggestion rows get a focus-visible ring', () => {
    assert.match(body('#searchSuggestions .suggestion-item:focus-visible'), /outline:\s*2px solid var\(--control-accent\)/);
    assert.doesNotMatch(body('#searchSuggestions .suggestion-item:focus'), /outline:\s*none/);
});

test('small desktop icon buttons are at least 24x24', () => {
    const rule = CSS.match(/#settingsMenuBtn,\s*#langMenuBtn,\s*#hideLeftSidebarBtn,\s*#hideRightSidebarBtn\s*\{([^{}]*)\}/)?.[1];
    assert.match(rule, /min-width:\s*1\.5rem/);
    assert.match(rule, /min-height:\s*1\.5rem/);
});
