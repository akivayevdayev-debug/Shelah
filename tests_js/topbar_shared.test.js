/**
 * Tests for static/js/topbar_shared.js -- the two helpers extracted from
 * templates/index.html's and templates/components/legal_scripts.html's
 * toggleLanguage()/positionFloatingMenu() to eliminate their Sonar-flagged
 * (web:S4144) verbatim duplication. Each page's own function still owns
 * everything page-specific (RTL attributes, lang-btn styling, dozens of
 * index.html-only DOM updates, and index.html's CSS-class vs.
 * legal_scripts.html's inline-style way of cancelling the floating menu's
 * centring transform); only the shared prefix/geometry moved here.
 *
 * Run with: node --test tests_js/*.test.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { applyLanguagePreference, swapPendingLanguage, computeFloatingMenuPosition, withThemeFade, withThemeReveal, chooseLanguage, watchScrollLag } = require('../static/js/topbar_shared.js');

function createFakeLocalStorage() {
    const store = new Map();
    return {
        getItem: (key) => (store.has(key) ? store.get(key) : null),
        setItem: (key, value) => store.set(key, String(value)),
    };
}

function createFakeElement({ id, dataset = {}, rect = {}, isTopbar = false } = {}) {
    return {
        id,
        dataset: { ...dataset },
        textContent: '',
        _isTopbar: isTopbar,
        getBoundingClientRect: () => ({
            left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0, ...rect,
        }),
    };
}

// Supports exactly the two selector shapes the module's functions use: a
// comma-separated list of `[data-x]` selectors for querySelectorAll, and
// the single `header[role="banner"]` tag+attribute selector for
// querySelector -- not a general selector engine.
function createFakeDocument(elements) {
    return {
        querySelectorAll(selector) {
            const attrs = selector.split(',').map((part) => {
                const m = /^\[data-([\w-]+)\]$/.exec(part.trim());
                return m ? m[1] : null;
            });
            return elements.filter((el) => attrs.some(
                (attr) => attr && Object.prototype.hasOwnProperty.call(el.dataset, attr),
            ));
        },
        querySelector(selector) {
            if (selector !== 'header[role="banner"]') return null;
            return elements.find((el) => el._isTopbar) || null;
        },
    };
}

function withGlobals(t, { elements = [], innerWidth = 1280, innerHeight = 800 } = {}) {
    const saved = {
        document: globalThis.document,
        localStorage: globalThis.localStorage,
        window: globalThis.window,
    };
    const localStorage = createFakeLocalStorage();
    globalThis.document = createFakeDocument(elements);
    globalThis.localStorage = localStorage;
    globalThis.window = { innerWidth, innerHeight };
    t.after(() => {
        globalThis.document = saved.document;
        globalThis.localStorage = saved.localStorage;
        globalThis.window = saved.window;
    });
    return { localStorage };
}

// ── applyLanguagePreference ─────────────────────────────────────────────

test('applyLanguagePreference persists the language and swaps [data-en]/[data-he] element text', (t) => {
    const el = createFakeElement({ dataset: { en: 'Hello', he: 'שלום' } });
    const { localStorage } = withGlobals(t, { elements: [el] });

    const result = applyLanguagePreference('he', {}, 'preferredLanguageManual');

    assert.equal(result, 'he');
    assert.equal(el.textContent, 'שלום');
    assert.equal(localStorage.getItem('preferredLanguage'), 'he');
    assert.equal(localStorage.getItem('preferredLanguageManual'), '1');
});

test('applyLanguagePreference normalizes any non-"he" value to "en"', (t) => {
    const { localStorage } = withGlobals(t, {});

    assert.equal(applyLanguagePreference('fr', {}, 'preferredLanguageManual'), 'en');
    assert.equal(applyLanguagePreference(undefined, {}, 'preferredLanguageManual'), 'en');
    assert.equal(localStorage.getItem('preferredLanguage'), 'en');
});

test('applyLanguagePreference does not mark the change manual when options.auto is set', (t) => {
    const { localStorage } = withGlobals(t, {});

    applyLanguagePreference('he', { auto: true }, 'preferredLanguageManual');

    assert.equal(localStorage.getItem('preferredLanguageManual'), null);
});

test('applyLanguagePreference marks the change manual when options.auto is absent', (t) => {
    const { localStorage } = withGlobals(t, {});

    applyLanguagePreference('he', {}, 'preferredLanguageManual');

    assert.equal(localStorage.getItem('preferredLanguageManual'), '1');
});

test('applyLanguagePreference with persist: false shows the language without saving it (a link\'s ?lang=)', (t) => {
    const el = createFakeElement({ dataset: { en: 'Hello', he: 'שלום' } });
    const { localStorage } = withGlobals(t, { elements: [el] });
    localStorage.setItem('preferredLanguage', 'en');

    const result = applyLanguagePreference('he', { auto: true, fromRoute: true, persist: false }, 'preferredLanguageManual');

    assert.equal(result, 'he');
    assert.equal(el.textContent, 'שלום');
    assert.equal(localStorage.getItem('preferredLanguage'), 'en');
    assert.equal(localStorage.getItem('preferredLanguageManual'), null);
});

test('applyLanguagePreference shows English where an element has no text for the target language', (t) => {
    const el = createFakeElement({ dataset: { en: 'Hello' } }); // no `he`
    el.textContent = 'placeholder';
    withGlobals(t, { elements: [el] });

    applyLanguagePreference('he', {}, 'preferredLanguageManual');

    assert.equal(el.textContent, 'Hello');
});

test('applyLanguagePreference leaves an element untouched when its text for the target language is empty', (t) => {
    const el = createFakeElement({ dataset: { en: 'Hello', he: '' } });
    el.textContent = 'placeholder';
    withGlobals(t, { elements: [el] });

    applyLanguagePreference('he', {}, 'preferredLanguageManual');

    assert.equal(el.textContent, 'placeholder');
});

// ── swapPendingLanguage ─────────────────────────────────────────────────

function createFakeScope(elements) {
    const attrs = {};
    return {
        querySelectorAll: () => elements,
        setAttribute: (name, value) => { attrs[name] = value; },
        attrs,
    };
}

function withHtml(t, attrs) {
    const { localStorage } = withGlobals(t, {});
    globalThis.document.documentElement = {
        hasAttribute: (name) => Object.prototype.hasOwnProperty.call(attrs, name),
        getAttribute: (name) => (name in attrs ? attrs[name] : null),
    };
    return { localStorage };
}

test('swapPendingLanguage lays a pending Hebrew load\'s text out early and marks the region ready', (t) => {
    const el = createFakeElement({ dataset: { en: 'Sign In', he: 'התחברות' } });
    el.textContent = 'Sign In';
    const scope = createFakeScope([el]);
    const { localStorage } = withHtml(t, { lang: 'he', 'data-lang-pending': '' });

    swapPendingLanguage(scope);

    assert.equal(el.textContent, 'התחברות');
    assert.equal(scope.attrs['data-lang-ready'], '');
    assert.equal(localStorage.getItem('preferredLanguage'), null, 'nothing is saved');
});

test('swapPendingLanguage does nothing once the language is settled (no pending flag)', (t) => {
    const el = createFakeElement({ dataset: { en: 'Sign In', he: 'התחברות' } });
    el.textContent = 'Sign In';
    const scope = createFakeScope([el]);
    withHtml(t, { lang: 'he' });

    swapPendingLanguage(scope);
    swapPendingLanguage(null);

    assert.equal(el.textContent, 'Sign In');
    assert.equal(scope.attrs['data-lang-ready'], undefined);
});

// ── computeFloatingMenuPosition ─────────────────────────────────────────

test('computeFloatingMenuPosition returns null when the menu or trigger is missing', (t) => {
    withGlobals(t, {});
    assert.equal(computeFloatingMenuPosition(null, createFakeElement()), null);
    assert.equal(computeFloatingMenuPosition(createFakeElement(), null), null);
});

test('computeFloatingMenuPosition centers the panel under the trigger and anchors to the topbar bottom', (t) => {
    const topbar = createFakeElement({ isTopbar: true, rect: { bottom: 64 } });
    const trigger = createFakeElement({ rect: { left: 500, width: 40, bottom: 60 } });
    const menu = createFakeElement();
    withGlobals(t, { elements: [topbar], innerWidth: 1280, innerHeight: 800 });

    const pos = computeFloatingMenuPosition(menu, trigger, { minWidth: 160, maxWidth: 352 });

    assert.equal(pos.width, 352);
    assert.equal(pos.left, Math.round(500 + 20 - 176));
    assert.equal(pos.top, 64, 'anchored to the topbar bottom, not the trigger bottom');
    assert.equal(pos.maxWidth, 1280 - 16);
});

test("computeFloatingMenuPosition falls back to the trigger's own bottom when there is no topbar", (t) => {
    const trigger = createFakeElement({ rect: { left: 100, width: 40, bottom: 90 } });
    const menu = createFakeElement();
    withGlobals(t, { elements: [] });

    const pos = computeFloatingMenuPosition(menu, trigger, {});

    assert.equal(pos.top, 90);
});

test('computeFloatingMenuPosition clamps the panel to the left padding instead of overflowing the viewport edge', (t) => {
    const topbar = createFakeElement({ isTopbar: true, rect: { bottom: 64 } });
    const triggerNearLeftEdge = createFakeElement({ rect: { left: 0, width: 20, bottom: 60 } });
    const menu = createFakeElement();
    withGlobals(t, { elements: [topbar], innerWidth: 400, innerHeight: 800 });

    const pos = computeFloatingMenuPosition(menu, triggerNearLeftEdge, { padding: 8, minWidth: 160, maxWidth: 352 });

    assert.equal(pos.left, 8);
});

test('computeFloatingMenuPosition respects a custom offset from the topbar bottom', (t) => {
    const topbar = createFakeElement({ isTopbar: true, rect: { bottom: 64 } });
    const trigger = createFakeElement({ rect: { left: 100, width: 40, bottom: 60 } });
    const menu = createFakeElement();
    withGlobals(t, { elements: [topbar], innerWidth: 1280, innerHeight: 800 });

    const pos = computeFloatingMenuPosition(menu, trigger, { offset: 10 });

    assert.equal(pos.top, 74);
});

test("computeFloatingMenuPosition align 'edge' lines the menu up with the trigger's edge on its own side", (t) => {
    const topbar = createFakeElement({ isTopbar: true, rect: { bottom: 64 } });
    const menu = createFakeElement();
    withGlobals(t, { elements: [topbar], innerWidth: 1280, innerHeight: 800 });

    // Right half of the bar: right edges flush.
    const right = createFakeElement({ rect: { left: 1100, width: 40, bottom: 60 } });
    const onRight = computeFloatingMenuPosition(menu, right, { minWidth: 160, maxWidth: 300, align: 'edge' });
    assert.equal(onRight.left + onRight.width, 1140);
    // Left half: left edges flush.
    const left = createFakeElement({ rect: { left: 200, width: 40, bottom: 60 } });
    assert.equal(computeFloatingMenuPosition(menu, left, { minWidth: 160, maxWidth: 300, align: 'edge' }).left, 200);
    // Still kept inside the window.
    const corner = createFakeElement({ rect: { left: 1270, width: 10, bottom: 60 } });
    assert.equal(computeFloatingMenuPosition(menu, corner, { minWidth: 160, maxWidth: 300, align: 'edge' }).left, 1280 - 300 - 8);
});

test('the fake document/localStorage/window are removed again once a test has finished', () => {
    assert.equal(typeof globalThis.document === 'undefined' || globalThis.document.querySelector === undefined, true);
});

// ── withThemeFade ───────────────────────────────────────────────────────

function fakeThemeDocument({ api = true, hidden = false, routeTransition = false, throws = false } = {}) {
    const attrs = new Map(routeTransition ? [['data-vt-active', '']] : []);
    const doc = {
        hidden,
        started: [],
        documentElement: {
            hasAttribute: (name) => attrs.has(name),
            getAttribute: (name) => (attrs.has(name) ? attrs.get(name) : null),
            setAttribute: (name, value) => attrs.set(name, String(value)),
            removeAttribute: (name) => attrs.delete(name),
        },
        attrs,
    };
    if (api) {
        doc.startViewTransition = (update) => {
            if (throws) throw new Error('InvalidStateError');
            let finish;
            const transition = { update, finished: new Promise((resolve) => { finish = resolve; }), finish };
            doc.started.push(transition);
            return transition;
        };
    }
    return doc;
}

function withThemeDocument(t, doc) {
    const saved = globalThis.document;
    globalThis.document = doc;
    t.after(() => { globalThis.document = saved; });
}

test('withThemeFade applies the change at once when the browser has no View Transitions', (t) => {
    withThemeDocument(t, fakeThemeDocument({ api: false }));
    let calls = 0;
    withThemeFade(() => { calls += 1; });
    assert.equal(calls, 1);
});

test('withThemeFade applies the change at once in a hidden tab or during a route transition', (t) => {
    for (const options of [{ hidden: true }, { routeTransition: true }]) {
        const doc = fakeThemeDocument(options);
        withThemeDocument(t, doc);
        let calls = 0;
        withThemeFade(() => { calls += 1; });
        assert.equal(calls, 1, JSON.stringify(options));
        assert.equal(doc.started.length, 0, 'no transition is started');
        assert.equal(doc.attrs.has('data-vt-theme'), false);
    }
});

test('withThemeFade hands the change to a view transition and scopes it with data-vt-theme until it ends', async (t) => {
    const doc = fakeThemeDocument();
    withThemeDocument(t, doc);
    let calls = 0;
    const change = () => { calls += 1; };
    withThemeFade(change);
    assert.equal(calls, 0, 'the browser calls it after it has pictured the old page');
    assert.equal(doc.started.length, 1);
    assert.equal(doc.started[0].update, change);
    assert.equal(doc.attrs.has('data-vt-theme'), true);

    doc.started[0].finish();
    await doc.started[0].finished;
    await Promise.resolve();
    assert.equal(doc.attrs.has('data-vt-theme'), false, 'the scope is gone once the fade has finished');
});

// ── withThemeReveal ─────────────────────────────────────────────────────

function revealDocument(t, { reduce = false, lite = false } = {}) {
    const doc = fakeThemeDocument();
    const animations = [];
    doc.documentElement.classList = { contains: (name) => lite && name === 'lite-device' };
    doc.documentElement.animate = (keyframes, options) => { animations.push({ keyframes, options }); };
    doc.activeElement = null;
    doc.body = {};
    for (const transitionFactory of [doc.startViewTransition]) {
        doc.startViewTransition = (update) => {
            const transition = transitionFactory(update);
            transition.ready = Promise.resolve();
            return transition;
        };
    }
    withThemeDocument(t, doc);
    const savedWindow = globalThis.window;
    globalThis.window = { innerWidth: 400, innerHeight: 300, matchMedia: () => ({ matches: reduce }) };
    t.after(() => { globalThis.window = savedWindow; });
    return { doc, animations };
}

test('withThemeReveal runs on lite-device phones too', async (t) => {
    const { doc, animations } = revealDocument(t, { lite: true });
    withThemeReveal(() => {});
    assert.equal(doc.attrs.get('data-vt-theme'), 'reveal');
    await doc.started[0].ready;
    await Promise.resolve();
    assert.equal(animations.length, 1);
});

test('withThemeReveal grows the new theme as a circle from the top inline-end corner when nothing was pressed', async (t) => {
    const { doc, animations } = revealDocument(t);
    const change = () => {};
    withThemeReveal(change);
    assert.equal(doc.started.length, 1);
    assert.equal(doc.started[0].update, change);
    assert.equal(doc.attrs.get('data-vt-theme'), 'reveal');
    await doc.started[0].ready;
    await Promise.resolve();
    assert.equal(animations.length, 1);
    const { keyframes, options } = animations[0];
    assert.equal(options.pseudoElement, '::view-transition-new(root)');
    assert.equal(keyframes.clipPath[0], 'circle(0px at 400px 0px)');
    assert.equal(keyframes.clipPath[1], 'circle(500px at 400px 0px)', 'reaches the farthest corner (400×300 → 500)');

    doc.started[0].finish();
    await doc.started[0].finished;
    await Promise.resolve();
    assert.equal(doc.attrs.has('data-vt-theme'), false);
});

test('withThemeReveal falls back to the plain fade for reduced motion', (t) => {
    for (const options of [{ reduce: true }]) {
        const { doc, animations } = revealDocument(t, options);
        withThemeReveal(() => {});
        assert.equal(doc.started.length, 1, JSON.stringify(options));
        assert.equal(doc.attrs.get('data-vt-theme'), '', 'the fade scope, not the reveal');
        assert.equal(animations.length, 0);
    }
});

test('withThemeFade still applies the change, once, when starting the transition throws', (t) => {
    const doc = fakeThemeDocument({ throws: true });
    withThemeDocument(t, doc);
    let calls = 0;
    withThemeFade(() => { calls += 1; });
    assert.equal(calls, 1);
    assert.equal(doc.attrs.has('data-vt-theme'), false);
});

// ── chooseLanguage ──────────────────────────────────────────────────────

function withToggle(t, fn) {
    const saved = globalThis.toggleLanguage;
    globalThis.toggleLanguage = fn;
    t.after(() => { globalThis.toggleLanguage = saved; });
}

test('chooseLanguage switches the language inside a crossfade', (t) => {
    const doc = fakeThemeDocument();
    doc.attrs.set('lang', 'en');
    withThemeDocument(t, doc);
    const seen = [];
    withToggle(t, (lang) => seen.push(lang));
    chooseLanguage('he');
    doc.started[0].update();
    assert.deepEqual(seen, ['he']);
});

test('chooseLanguage starts no crossfade for the language already shown', (t) => {
    const doc = fakeThemeDocument();
    doc.attrs.set('lang', 'he');
    withThemeDocument(t, doc);
    withToggle(t, () => {});
    chooseLanguage('he');
    assert.equal(doc.started.length, 0);
});

function withI18n(t, i18n) {
    const saved = globalThis.ShelahI18n;
    globalThis.ShelahI18n = i18n;
    t.after(() => { globalThis.ShelahI18n = saved; });
}

function chooseWithNames(t, loadNames) {
    const doc = fakeThemeDocument();
    doc.attrs.set('lang', 'en');
    withThemeDocument(t, doc);
    const seen = [];
    withToggle(t, (lang) => seen.push(lang));
    withI18n(t, { loadNames });
    return { doc, seen };
}

test('chooseLanguage waits for the names before the crossfade starts', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    let resolve;
    const asked = [];
    const { doc, seen } = chooseWithNames(t, (lang) => {
        asked.push(lang);
        return new Promise((r) => { resolve = r; });
    });
    chooseLanguage('es');
    assert.deepEqual(asked, ['es']);
    assert.equal(doc.started.length, 0, 'no crossfade while names are loading');
    resolve(true);
    await Promise.resolve();
    await Promise.resolve();
    assert.equal(doc.started.length, 1);
    doc.started[0].update();
    assert.deepEqual(seen, ['es']);
});

test('chooseLanguage stops waiting for slow names after 600 ms', (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const { doc, seen } = chooseWithNames(t, () => new Promise(() => {}));
    chooseLanguage('es');
    t.mock.timers.tick(599);
    assert.equal(doc.started.length, 0);
    t.mock.timers.tick(1);
    assert.equal(doc.started.length, 1);
    doc.started[0].update();
    assert.deepEqual(seen, ['es']);
});

test('chooseLanguage switches once when the names arrive after the timeout', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    let resolve;
    const { doc } = chooseWithNames(t, () => new Promise((r) => { resolve = r; }));
    chooseLanguage('es');
    t.mock.timers.tick(600);
    resolve(true);
    await Promise.resolve();
    await Promise.resolve();
    assert.equal(doc.started.length, 1);
});

test('chooseLanguage switches once when the names arrive before the timeout', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const { doc } = chooseWithNames(t, () => Promise.resolve(true));
    chooseLanguage('es');
    await Promise.resolve();
    await Promise.resolve();
    t.mock.timers.tick(600);
    assert.equal(doc.started.length, 1);
});

test('chooseLanguage switches when the names request fails', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const { doc } = chooseWithNames(t, () => Promise.reject(new Error('offline')));
    chooseLanguage('es');
    await Promise.resolve();
    await Promise.resolve();
    assert.equal(doc.started.length, 1);
});

test('chooseLanguage does not wait when loadNames returns no promise', (t) => {
    const { doc, seen } = chooseWithNames(t, () => undefined);
    chooseLanguage('es');
    assert.equal(doc.started.length, 1);
    doc.started[0].update();
    assert.deepEqual(seen, ['es']);
});

test('chooseLanguage does not ask for names when the language is already shown', (t) => {
    const asked = [];
    const { doc } = chooseWithNames(t, (lang) => { asked.push(lang); });
    doc.attrs.set('lang', 'es');
    chooseLanguage('es');
    assert.deepEqual(asked, []);
    assert.equal(doc.started.length, 0);
});

// ── swapLanguageText on real markup (links, <strong>, icons kept) ─────────

const { JSDOM } = require('jsdom');
const { swapLanguageText } = require('../static/js/topbar_shared.js');

function withDom(t, bodyHtml) {
    const dom = new JSDOM(`<!doctype html><body>${bodyHtml}</body>`);
    const saved = globalThis.document;
    globalThis.document = dom.window.document;
    t.after(() => { globalThis.document = saved; });
    return dom.window.document;
}

const LEAD_IN = '<p id="p" data-en="See the " data-he="ראו את ">See the '
    + '<a href="/ai-disclosure" data-en="AI Disclosure" data-he="גילוי נאות">AI Disclosure</a>.</p>';

const FULL_LINE = '<p id="p" data-en="Part of our Terms of Service here." data-he="חלק מתנאי השירות כאן.">'
    + 'Part of our <a href="/terms" data-en="Terms of Service" data-he="תנאי השירות">Terms of Service</a> here.</p>';

const BOLD_LINE = '<span id="p" data-en="Privacy: we sell nothing." data-he="פרטיות: איננו מוכרים דבר.">'
    + '<strong>Privacy:</strong> we sell nothing.</span>';

test('swapLanguageText keeps the link after a lead-in line when switching to Hebrew', (t) => {
    const doc = withDom(t, LEAD_IN);
    swapLanguageText('he', doc);
    assert.equal(doc.getElementById('p').innerHTML, 'ראו את <a href="/ai-disclosure" data-en="AI Disclosure" data-he="גילוי נאות">גילוי נאות</a>.');
});

test('swapLanguageText restores the lead-in line and its link when switching back to English', (t) => {
    const doc = withDom(t, LEAD_IN);
    const before = doc.getElementById('p').innerHTML;
    swapLanguageText('he', doc);
    swapLanguageText('en', doc);
    assert.equal(doc.getElementById('p').innerHTML, before);
});

test('swapLanguageText puts a link back where its Hebrew text appears in a full translated line', (t) => {
    const doc = withDom(t, FULL_LINE);
    swapLanguageText('he', doc);
    assert.equal(doc.querySelector('#p a').previousSibling.textContent, 'חלק מ');
});

test('swapLanguageText keeps an English <strong> in the English line', (t) => {
    const doc = withDom(t, BOLD_LINE);
    swapLanguageText('en', doc);
    assert.equal(doc.getElementById('p').innerHTML, '<strong>Privacy:</strong> we sell nothing.');
});

test('swapLanguageText drops an English-only <strong> from the Hebrew line and brings it back in English', (t) => {
    const doc = withDom(t, BOLD_LINE);
    swapLanguageText('he', doc);
    const hebrew = doc.getElementById('p').innerHTML;
    swapLanguageText('en', doc);
    assert.deepEqual([hebrew, doc.querySelector('#p strong').textContent], ['פרטיות: איננו מוכרים דבר.', 'Privacy:']);
});

test('swapLanguageText keeps a text-free icon child at the start of the line', (t) => {
    const doc = withDom(t, '<button id="p" data-en="Save" data-he="שמור"><svg class="i"></svg>Save</button>');
    swapLanguageText('he', doc);
    assert.equal(doc.getElementById('p').innerHTML, '<svg class="i"></svg>שמור');
});

function lagHarness() {
    const classes = new Set();
    const stored = {};
    let clockNow = 0;
    const win = {
        requestAnimationFrame: () => 1,
        addEventListener() {},
        removeEventListener() {},
        performance: { now: () => clockNow },
    };
    const doc = { documentElement: { classList: { contains: (c) => classes.has(c), add: (c) => classes.add(c) } } };
    const storage = { setItem: (k, v) => { stored[k] = v; } };
    const watcher = watchScrollLag(win, doc, storage);
    // Scroll keeps the sampler running; each frame is `gap` ms after the last.
    const scrollFrames = (count, gap, start = 5000) => {
        let time = start;
        for (let i = 0; i <= count; i += 1) {
            clockNow = time;
            watcher.onScroll();
            watcher.frame(time);
            time += gap;
        }
    };
    return { classes, stored, watcher, scrollFrames };
}

test('watchScrollLag drops the glass on a phone that scrolls under 25 fps', () => {
    const { classes, stored, scrollFrames } = lagHarness();
    scrollFrames(130, 50);
    assert.ok(classes.has('lite-device'));
    assert.ok(Number(stored['shelah.liteDevice']) > Date.now());
});

test('watchScrollLag keeps the glass on a phone that scrolls smoothly', () => {
    const { classes, stored, watcher, scrollFrames } = lagHarness();
    scrollFrames(130, 16);
    assert.equal(classes.has('lite-device'), false);
    assert.equal(stored['shelah.liteDevice'], undefined);
    assert.equal(watcher.stats().done, true);
});

test('watchScrollLag ignores frames in the first seconds after load', () => {
    const { classes, watcher, scrollFrames } = lagHarness();
    scrollFrames(60, 60, 0);
    assert.equal(classes.has('lite-device'), false);
    assert.equal(watcher.stats().done, false);
});

test('chooseLanguage fetches the strings first, and stays put when they cannot be had', async (t) => {
    const doc = fakeThemeDocument();
    doc.attrs.set('lang', 'en');
    withThemeDocument(t, doc);
    const seen = [];
    withToggle(t, (lang) => seen.push(lang));
    const saved = globalThis.ShelahI18n;
    t.after(() => { globalThis.ShelahI18n = saved; });
    const have = new Set();
    let reachable = false;
    globalThis.ShelahI18n = {
        hasCatalog: (lang) => have.has(lang),
        loadCatalog: async (lang) => { if (reachable) have.add(lang); return reachable; },
    };
    chooseLanguage('fr');
    await new Promise((resolve) => setImmediate(resolve));
    assert.deepEqual(seen, []);
    reachable = true;
    chooseLanguage('fr');
    await new Promise((resolve) => setImmediate(resolve));
    for (const transition of doc.started) transition.update();
    assert.deepEqual(seen, ['fr']);
});
