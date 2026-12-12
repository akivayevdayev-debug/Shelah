/**
 * static/js/lazy-modules.js: the AI panel, siddur and keyboard load on demand,
 * and the click that triggers the load is not lost.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { JSDOM } = require('jsdom');
const { loadEsmModule } = require('./helpers/esm_harness');

const HTML = `<body>
  <form id="searchForm"><input id="searchInput"><button id="hebrewKeyboardBtn" hidden></button></form>
  <button id="topbarAskBtn" type="button">Ask</button>
  <div id="siddurTocMenu"></div>
</body>`;

async function setup() {
    const dom = new JSDOM(HTML, { url: 'https://shelah.test/' });
    const { window } = dom;
    const { namespace } = await loadEsmModule('static/js/lazy-modules.js', { window, document: window.document });
    return { window, document: window.document, lazy: namespace };
}

/** A promise a test settles by hand. */
function deferred() {
    let resolve;
    const promise = new Promise((r) => { resolve = r; });
    return { promise, resolve };
}

test('the first Ask click loads the panel, then opens it once the chunk arrives', async () => {
    const { window, document, lazy } = await setup();
    const chunk = deferred();
    const opened = [];
    const api = { hydrate() {}, close() {} };
    const button = document.getElementById('topbarAskBtn');
    let timers = [];
    window.setTimeout = (fn) => { timers.push(fn); return timers.length; };
    window.clearTimeout = () => {};

    lazy.installConversationGate({
        win: window,
        doc: document,
        getRoute: () => ({}),
        fetchModules: () => chunk.promise,
        install: () => {
            // What conversation-ui's install does: the real handler appears now.
            button.addEventListener('click', () => opened.push('panel opened'));
            window.ShelahConversationUI = api;
            return api;
        },
    });

    button.click();
    assert.deepEqual(opened, [], 'the real handler is not there yet');
    button.click(); // an impatient second tap must not toggle the panel shut again
    timers.forEach((fn) => fn());
    assert.equal(document.body.classList.contains('search-loading'), true, 'the loading indicator shows after the delay');

    chunk.resolve({});
    await new Promise((resolve) => setTimeout(resolve, 0));
    assert.deepEqual(opened, ['panel opened'], 'the first click opens the panel exactly once');
    assert.equal(document.body.classList.contains('search-loading'), false);
    assert.equal(window.ShelahConversationUI, api);
});

test('the proxy answers for an unloaded panel and queues calls that need it', async () => {
    const { window, document, lazy } = await setup();
    const chunk = deferred();
    const shown = [];
    const api = { hydrate() {}, showSavedLoading: () => shown.push('loading'), showAnswer: (item) => shown.push(item.id) };
    const gate = lazy.installConversationGate({
        win: window, doc: document, getRoute: () => ({}), fetchModules: () => chunk.promise, install: () => api,
    });
    const ui = window.ShelahConversationUI;

    assert.equal(ui.askSurface({ origin: 'bar' }), 'panel', 'no bar status element on this page');
    assert.equal(ui.reopenAnswer('x'), false);
    assert.equal(ui.isShowingAnswer(), false);
    assert.equal(ui.hydrate({ text: 'Genesis.1' }), undefined, 'a route without a conversation loads nothing');
    assert.equal(gate.current(), null);

    ui.showSavedLoading();
    ui.showAnswer({ id: 'a1' });
    chunk.resolve({});
    await gate.load();
    assert.deepEqual(shown, ['loading', 'a1'], 'queued calls run in order');
    ui.showAnswer({ id: 'a2' });
    assert.deepEqual(shown, ['loading', 'a1', 'a2'], 'a kept proxy forwards synchronously once loaded');
});

test('a siddur table of contents waits for its chunk; a siddur page loads it', async () => {
    const { window, document, lazy } = await setup();
    const drawn = [];
    let imports = 0;
    const siddur = { renderToc: async (mount, opts) => drawn.push([mount.id, opts.current]), prepare: async () => 'prepared' };
    const gate = lazy.installSiddurGate({
        win: window, doc: document, getRoute: () => ({}), importer: async () => { imports += 1; return siddur; },
    });
    assert.equal(imports, 0, 'nothing loads on a page that is not the siddur');
    assert.equal(window.ShelahSiddur.isShowing('shacharit'), false);
    assert.equal(window.ShelahSiddur.rerender(), null);
    assert.equal(await window.ShelahSiddur.prepare('x'), 'prepared');
    assert.equal(imports, 1);
    await window.ShelahSiddur.renderToc(document.getElementById('siddurTocMenu'), { current: 'shacharit' });
    assert.deepEqual(drawn, [['siddurTocMenu', 'shacharit']]);
    assert.equal(gate.current(), siddur);
});
