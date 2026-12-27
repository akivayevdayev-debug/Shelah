'use strict';

// The head script that paints a deep link as the reader (data-cold-view) has a
// backstop timer for a page whose app script never runs. It must not fire while
// that script is still downloading: on a weak connection shell.js can arrive
// after 8 s, and dropping the flag first takes a server-rendered chapter's bar
// away and brings the home grid back over it.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const template = fs.readFileSync(path.join(__dirname, '..', 'templates', 'index.html'), 'utf8');
const source = /<script>(\(function\(\)\{try\{var d=document\.documentElement,p=location\.pathname.*?)<\/script>/.exec(template)[1];

test('the cold-view backstop starts when the page has loaded, not before', () => {
    const { window } = new JSDOM('<!doctype html><html></html>', { url: 'https://shelah.test/text/Genesis.1', runScripts: 'outside-only' });
    const timers = [];
    window.setTimeout = (fn, ms) => timers.push({ fn, ms });
    window.eval(source);
    const root = window.document.documentElement;
    assert.equal(root.getAttribute('data-cold-view'), 'text');
    assert.equal(timers.length, 0);

    window.dispatchEvent(new window.Event('load'));
    assert.equal(timers.length, 1);
    timers[0].fn();
    assert.equal(root.hasAttribute('data-cold-view'), false);
    window.close();
});
