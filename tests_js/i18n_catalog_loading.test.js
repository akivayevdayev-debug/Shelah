/**
 * static/js/i18n.js loadCatalog -- the page inlines English and its own
 * language; any other language's strings are fetched when it is shown.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { JSDOM } = require('jsdom');
const { createTranslator } = require('../static/js/i18n.js');

const LOCALES = [
    { code: 'en', name: 'English', dir: 'ltr', fallback: null },
    { code: 'he', name: 'עברית', dir: 'rtl', fallback: 'en' },
    { code: 'fr', name: 'Français', dir: 'ltr', fallback: 'en' },
];

function pageCatalog() {
    return {
        default: 'en',
        strict: true,
        locales: LOCALES,
        catalog_versions: { en: 'aaa', he: 'bbb', fr: 'ccc' },
        strings: { en: { 'x.hi': 'Hello' }, he: { 'x.hi': 'שלום' }, fr: {} },
    };
}

function withFetch(handler, run) {
    const dom = new JSDOM('<!doctype html><html lang="en"></html>');
    const calls = [];
    const savedFetch = globalThis.fetch;
    const savedDoc = Object.getOwnPropertyDescriptor(globalThis, 'document');
    const savedEvent = Object.getOwnPropertyDescriptor(globalThis, 'CustomEvent');
    globalThis.fetch = async (url) => { calls.push(url); return handler(url); };
    Object.defineProperty(globalThis, 'document', { value: dom.window.document, configurable: true, writable: true });
    Object.defineProperty(globalThis, 'CustomEvent', { value: dom.window.CustomEvent, configurable: true, writable: true });
    const restore = () => {
        globalThis.fetch = savedFetch;
        for (const [key, desc] of [['document', savedDoc], ['CustomEvent', savedEvent]]) {
            if (desc) Object.defineProperty(globalThis, key, desc); else delete globalThis[key];
        }
    };
    return Promise.resolve(run({ calls, doc: dom.window.document })).finally(restore);
}

const ok = (body) => ({ ok: true, json: async () => body });

test('an inlined language needs no request', async () => {
    await withFetch(() => ok({}), async ({ calls }) => {
        const i18n = createTranslator(pageCatalog());
        assert.equal(i18n.hasCatalog('he'), true);
        assert.equal(await i18n.loadCatalog('he'), true);
        assert.equal(await i18n.loadCatalog('en'), true);
        assert.deepEqual(calls, []);
    });
});

test('a language that is not inlined is fetched under its hash, once, and then translates', async () => {
    await withFetch(() => ok({ lang: 'fr', strings: { 'x.hi': 'Bonjour' } }), async ({ calls, doc }) => {
        const i18n = createTranslator(pageCatalog());
        const events = [];
        doc.addEventListener('shelah:names', (e) => events.push(e.detail));
        assert.equal(i18n.hasCatalog('fr'), false);
        assert.equal(i18n.translate('fr', 'x.hi'), 'Hello', 'English fills the gap until the strings land');
        const [a, b] = await Promise.all([i18n.loadCatalog('fr'), i18n.loadCatalog('fr')]);
        assert.deepEqual([a, b], [true, true]);
        assert.deepEqual(calls, ['/api/i18n/catalog/fr?v=ccc']);
        assert.equal(i18n.hasCatalog('fr'), true);
        assert.equal(i18n.translate('fr', 'x.hi'), 'Bonjour');
        assert.deepEqual(events, [{ lang: 'fr', catalog: true }]);
    });
});

test('loadNames starts the catalog too, so a menu prefetch covers both', async () => {
    await withFetch((url) => ok(url.includes('catalog') ? { strings: { 'x.hi': 'Bonjour' } } : { names: {} }), async ({ calls }) => {
        const i18n = createTranslator(pageCatalog());
        await i18n.loadNames('fr');
        await i18n.loadCatalog('fr');
        assert.equal(calls.filter((u) => u.startsWith('/api/i18n/catalog/fr')).length, 1);
        assert.equal(i18n.translate('fr', 'x.hi'), 'Bonjour');
    });
});

test('a failed fetch resolves false, logs once, and a later call asks again', async () => {
    let fail = true;
    await withFetch(() => (fail ? { ok: false, json: async () => null } : ok({ strings: { 'x.hi': 'Bonjour' } })), async ({ calls }) => {
        const logged = [];
        const savedError = console.error;
        console.error = (...args) => logged.push(args);
        try {
            const i18n = createTranslator(pageCatalog());
            assert.equal(await i18n.loadCatalog('fr'), false);
            assert.equal(await i18n.loadCatalog('fr'), false);
            assert.equal(logged.length, 1);
            assert.equal(i18n.translate('fr', 'x.hi'), 'Hello');
            fail = false;
            assert.equal(await i18n.loadCatalog('fr'), true);
            assert.equal(calls.length, 3);
            assert.equal(i18n.translate('fr', 'x.hi'), 'Bonjour');
        } finally {
            console.error = savedError;
        }
    });
});

test('a catalog without versions (tests, tools) never fetches', async () => {
    await withFetch(() => ok({}), async ({ calls }) => {
        const i18n = createTranslator({ ...pageCatalog(), catalog_versions: undefined });
        assert.equal(await i18n.loadCatalog('fr'), true);
        assert.deepEqual(calls, []);
    });
});

test("a fetched catalog's page texts fill keyed elements; written ones stay", async () => {
    const page = { 'nav.home': 'Accueil', 'nav.help': 'Aide', 'nav.search_ph': 'Chercher' };
    await withFetch(() => ok({ strings: { 'x.hi': 'Bonjour' }, page }), async ({ doc }) => {
        doc.body.innerHTML = `
            <a id="home" data-en="Home" data-he="בית" data-k="nav.home">Home</a>
            <button id="help" data-aria-en="Help" data-k-aria="nav.help"></button>
            <input id="q" data-en-placeholder="Search" data-k-ph="nav.search_ph">
            <span id="own" data-en="Mine" data-fr="Le mien" data-k="nav.home"></span>
            <span id="missing" data-en="Gap" data-k="nav.unknown"></span>`;
        const i18n = createTranslator(pageCatalog());
        assert.equal(i18n.hasPage('fr'), false);
        assert.equal(await i18n.loadCatalog('fr'), true);
        assert.equal(i18n.hasPage('fr'), true);
        const $ = (id) => doc.getElementById(id);
        assert.equal($('home').dataset.fr, 'Accueil');
        assert.equal($('help').dataset.ariaFr, 'Aide');
        assert.equal($('q').dataset.frPlaceholder, 'Chercher');
        assert.equal($('own').dataset.fr, 'Le mien');
        assert.equal($('missing').dataset.fr, undefined);
    });
});

test('fillPage reaches markup added after the catalog arrived', async () => {
    await withFetch(() => ok({ strings: {}, page: { 'p.title': 'Titre' } }), async ({ doc }) => {
        const i18n = createTranslator(pageCatalog());
        await i18n.loadCatalog('fr');
        const box = doc.createElement('div');
        box.innerHTML = '<h2 data-en="Title" data-k="p.title">Title</h2>';
        i18n.fillPage(box, 'fr');
        assert.equal(box.firstElementChild.dataset.fr, 'Titre');
    });
});

test('a keyed element naming a client-namespace key is filled too', async () => {
    await withFetch(() => ok({ strings: { 'shell.library': 'Bibliothèque' }, page: {} }), async ({ doc }) => {
        doc.body.innerHTML = '<button id="lib" data-aria-en="Library" data-k-aria="shell.library"></button>';
        const i18n = createTranslator(pageCatalog());
        await i18n.loadCatalog('fr');
        assert.equal(doc.getElementById('lib').dataset.ariaFr, 'Bibliothèque');
    });
});
