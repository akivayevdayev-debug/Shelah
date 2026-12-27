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

const flush = () => new Promise((resolve) => setImmediate(resolve));

/** An IntersectionObserver the test scrolls by hand. */
function fakeObserver(window) {
    const observers = [];
    window.IntersectionObserver = class {
        constructor(callback) { this.callback = callback; observers.push(this); }
        observe(target) { this.target = target; }
        disconnect() { this.target = null; }
    };
    return observers;
}

test('a failed chunk (offline) turns the loading indicator off and the next ask tries again', async () => {
    const { window, document, lazy } = await setup();
    window.setTimeout = (fn) => { fn(); return 1; };
    let attempts = 0;
    const gate = lazy.installConversationGate({
        win: window, doc: document, getRoute: () => ({}), install: () => null,
        fetchModules: async () => { attempts += 1; throw new TypeError('offline'); },
    });
    const ui = window.ShelahConversationUI;

    await assert.rejects(ui.open(), /offline/);
    assert.equal(document.body.classList.contains('search-loading'), false);
    await assert.rejects(ui.askFromSearch('why?'), /offline/);
    assert.equal(attempts, 2, 'the failure is not remembered');
    assert.equal(gate.current(), null);
});

test('when the panel cannot be installed, a question from the search bar is refused, not dropped', async () => {
    const { window, document, lazy } = await setup();
    lazy.installConversationGate({
        win: window, doc: document, getRoute: () => ({}), install: () => null, fetchModules: async () => ({}),
    });
    await assert.rejects(window.ShelahConversationUI.askFromSearch('why?'), /AI module unavailable/);
});

test('the loaded panel is told the sign-in answer it missed and the route, even if its own hydrate throws', async () => {
    const { window, document, lazy } = await setup();
    const heard = [];
    const asked = [];
    const gate = lazy.installConversationGate({
        win: window,
        doc: document,
        getRoute: () => ({ mode: 'deep' }),
        fetchModules: async () => ({}),
        install: () => {
            document.addEventListener('shelah:auth-changed', (event) => heard.push(event.detail));
            return {
                hydrate: () => { throw new Error('bad route'); },
                askFromSearch: (question) => { asked.push(question); return 'answered'; },
            };
        },
    });
    document.dispatchEvent(new window.CustomEvent('shelah:auth-changed', { detail: { signedIn: true } }));

    assert.equal(await window.ShelahConversationUI.askFromSearch('why?'), 'answered');
    assert.deepEqual(heard, [{ signedIn: true }]);
    assert.ok(gate.current());
    assert.equal(window.ShelahConversationUI.askFromSearch('again'), 'answered', 'forwards synchronously now');
    assert.deepEqual(asked, ['why?', 'again']);
});

test('a first visitor gets the panel in the background after doing something, but not on a slow network', async () => {
    for (const [slow, expected] of [[false, 1], [true, 0]]) {
        const { window, document, lazy } = await setup();
        let loads = 0;
        // No idle callback here (Safari): a short timer stands in for it.
        window.requestIdleCallback = undefined;
        const timers = [];
        window.setTimeout = (fn, delay) => { timers.push({ fn, delay }); return timers.length; };
        window.ShelahSlowNet = () => slow;
        lazy.installConversationGate({
            win: window, doc: document, getRoute: () => ({}), install: () => null,
            fetchModules: async () => { loads += 1; return {}; },
        });
        assert.equal(timers.length, 0, 'nothing before the first interaction');
        document.dispatchEvent(new window.Event('keydown'));
        document.dispatchEvent(new window.Event('scroll'));
        assert.equal(timers.length, expected, 'scheduled once');
        timers.forEach((timer) => timer.fn());
        await flush();
        assert.equal(loads, expected, `slow network: ${slow}`);
    }
});

test('a visitor who already used or dismissed the tip, or blocks storage, is handled without error', async () => {
    for (const storage of ['used', 'blocked']) {
        const { window, document, lazy } = await setup();
        const scheduled = [];
        window.requestIdleCallback = (fn) => scheduled.push(fn);
        if (storage === 'used') window.localStorage.setItem('shelah.ai.used', '1');
        else Object.defineProperty(window, 'localStorage', { get() { throw new Error('blocked'); } });
        lazy.installConversationGate({
            win: window, doc: document, getRoute: () => ({}), install: () => null, fetchModules: async () => ({}),
        });
        document.dispatchEvent(new window.Event('keydown'));
        assert.equal(scheduled.length, storage === 'used' ? 0 : 1);
    }
});

test('a siddur menu waits to be on screen and idle, then draws with the newest choice', async () => {
    const { window, document, lazy } = await setup();
    const observers = fakeObserver(window);
    window.requestIdleCallback = (fn) => fn();
    const drawn = [];
    let imports = 0;
    const siddur = {
        renderToc: async (mount, opts) => { drawn.push(opts.current); return 'drawn'; },
        mount: () => 'mounted', wake: 'lock', isShowing: () => true,
    };
    lazy.installSiddurGate({
        win: window, doc: document, getRoute: () => ({}), importer: async () => { imports += 1; return siddur; },
    });
    const ui = window.ShelahSiddur;
    const menu = document.getElementById('siddurTocMenu');

    assert.equal(ui.wake, undefined);
    assert.throws(() => ui.mount(menu), /has not loaded/);
    assert.equal(ui.scrollTo('x'), false);
    ui.close();
    await ui.renderToc(null, {});
    const first = ui.renderToc(menu, { current: 'shacharit' });
    const second = ui.renderToc(menu, { current: 'mincha' });
    assert.equal(first, second, 'one wait per menu');
    observers[0].callback([{ isIntersecting: false }]);
    assert.equal(imports, 0, 'off screen: no download');
    observers[0].callback([{ isIntersecting: true }]);
    assert.equal(await first, 'drawn');
    assert.deepEqual(drawn, ['mincha']);
    assert.equal(ui.mount(menu), 'mounted');
    assert.equal(ui.wake, 'lock');
    assert.equal(ui.isShowing(), true);
});

test('without an IntersectionObserver the menu draws when idle, and a siddur address loads at once', async () => {
    const { window, document, lazy } = await setup();
    window.IntersectionObserver = undefined;
    window.requestIdleCallback = (fn) => fn();
    let imports = 0;
    const siddur = { renderToc: async () => 'drawn' };
    lazy.installSiddurGate({
        win: window, doc: document, getRoute: () => ({ siddur: 'ashkenaz' }),
        importer: async () => { imports += 1; return siddur; },
    });
    assert.equal(imports, 1);
    const other = lazy.installSiddurGate({
        win: window, doc: document, getRoute: () => ({}), importer: async () => siddur,
    });
    assert.equal(await other.proxy.renderToc(document.getElementById('siddurTocMenu'), {}), 'drawn');
});

test('the Hebrew keyboard loads on a touch in the search form and is told about that touch', async () => {
    const { window, document, lazy } = await setup();
    const presses = [];
    let imports = 0;
    window.PointerEvent = class extends window.MouseEvent {
        constructor(type, init) { super(type, init); this.pointerType = init.pointerType; }
    };
    const press = (target, pointerType) => target.dispatchEvent(new window.PointerEvent('pointerdown', { pointerType, bubbles: true }));
    lazy.installKeyboardGate({
        win: window, doc: document,
        importer: async () => {
            imports += 1;
            return () => document.addEventListener('pointerdown', (event) => presses.push(event.pointerType));
        },
    });
    const input = document.getElementById('searchInput');

    press(input, 'mouse');
    input.dispatchEvent(new window.FocusEvent('focusin', { bubbles: true }));
    assert.equal(imports, 0, 'a mouse user never downloads it');
    press(document.body, 'touch');
    assert.equal(imports, 0, 'a touch elsewhere does not either');
    input.dispatchEvent(new window.FocusEvent('focusin', { bubbles: true }));
    await flush();
    assert.equal(imports, 1, 'the field focused after a touch');
    assert.deepEqual(presses, ['touch'], 'the keyboard hears the touch it missed');
    press(input, 'pen');
    assert.equal(imports, 1);
});

test('a page with no keyboard button installs no listeners but can still load it', async () => {
    const { window, document, lazy } = await setup();
    document.getElementById('hebrewKeyboardBtn').remove();
    let installed = 0;
    const gate = lazy.installKeyboardGate({ win: window, doc: document, importer: async () => () => { installed += 1; } });
    await gate.load();
    assert.equal(installed, 1);
});

test('a keyboard that could not load (offline) is tried again on the next touch', async () => {
    const { window, document, lazy } = await setup();
    window.PointerEvent = class extends window.MouseEvent {
        constructor(type, init) { super(type, init); this.pointerType = init.pointerType; }
    };
    const input = document.getElementById('searchInput');
    const press = () => input.dispatchEvent(new window.PointerEvent('pointerdown', { pointerType: 'touch', bubbles: true }));
    let imports = 0;
    let installed = 0;
    lazy.installKeyboardGate({
        win: window, doc: document,
        importer: async () => {
            imports += 1;
            if (imports === 1) throw new TypeError('offline');
            return () => { installed += 1; };
        },
    });
    press();
    await flush();
    assert.deepEqual([imports, installed], [1, 0]);
    press();
    await flush();
    assert.deepEqual([imports, installed], [2, 1]);
    press();
    await flush();
    assert.equal(imports, 2, 'loaded once');
});
