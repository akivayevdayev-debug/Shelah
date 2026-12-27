/**
 * static/js/clerk-appearance.js -- window.ShelahClerkLocalization: Clerk's own
 * words (sign-in, sign-up, profile) in the site language, from the same-origin
 * files scripts/build_clerk_localization.mjs writes.
 *
 * Run with: node --test tests_js/*.test.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const SOURCE = path.join(__dirname, '..', 'static', 'js', 'clerk-appearance.js');
const DATA = path.join(__dirname, '..', 'static', 'data', 'clerk-l10n');

function install({ lang = 'en', fail = false } = {}) {
    const fetched = [];
    const saved = { window: globalThis.window, document: globalThis.document, fetch: globalThis.fetch };
    globalThis.window = {};
    globalThis.document = { documentElement: { lang } };
    globalThis.fetch = async (url) => {
        fetched.push(url);
        if (fail) return { ok: false };
        const file = path.join(DATA, path.basename(url));
        return { ok: true, json: async () => JSON.parse(fs.readFileSync(file, 'utf8')) };
    };
    delete require.cache[require.resolve(SOURCE)];
    require(SOURCE);
    const api = globalThis.window.ShelahClerkLocalization;
    const restore = () => {
        for (const [k, v] of Object.entries(saved)) { if (v === undefined) delete globalThis[k]; else globalThis[k] = v; }
    };
    return { api, fetched, win: globalThis.window, restore };
}

test('every non-English site language has a Clerk text file with its locale', () => {
    const expected = { he: 'he-IL', es: 'es-ES', ru: 'ru-RU', fr: 'fr-FR', de: 'de-DE', ar: 'ar-SA' };
    for (const [lang, locale] of Object.entries(expected)) {
        const bundle = JSON.parse(fs.readFileSync(path.join(DATA, `${lang}.json`), 'utf8'));
        assert.equal(bundle.locale, locale);
        assert.ok(bundle.signIn?.start?.title, `${lang} sign-in title`);
        assert.ok(bundle.signUp?.start?.title, `${lang} sign-up title`);
        assert.ok(bundle.userProfile?.navbar?.title, `${lang} profile title`);
    }
});

test('load() fetches the language once and leaves English to Clerk', async (t) => {
    const { api, fetched, restore } = install({ lang: 'ar' });
    t.after(restore);
    const first = await api.load();
    assert.equal(first.locale, 'ar-SA');
    await api.load('ar');
    assert.deepEqual(fetched, ['/static/data/clerk-l10n/ar.json']);
    assert.equal(await api.load('en'), undefined);
    assert.equal(await api.load('pt'), undefined);
    assert.equal(fetched.length, 1);
});

test('a failed fetch gives undefined and is tried again next time', async (t) => {
    const { api, fetched, restore } = install({ lang: 'fr', fail: true });
    t.after(restore);
    assert.equal(await api.load(), undefined);
    assert.equal(await api.load(), undefined);
    assert.equal(fetched.length, 2);
});

test('apply() hands the current language to a loaded Clerk, and clears it for English', async (t) => {
    const { api, win, restore } = install({ lang: 'de' });
    t.after(restore);
    const calls = [];
    const clerk = { __internal_updateProps: async (props) => { calls.push(props); } };
    await api.apply(clerk);
    assert.equal(calls[0].options.localization.locale, 'de-DE');
    win.getCurrentLanguage = () => 'en';
    await api.apply(clerk);
    assert.deepEqual(calls[1], { options: { localization: {} } });
    await api.apply({});
    await api.apply({ __internal_updateProps: async () => { throw new Error('boom'); } });
});

test('the sign-in window\'s English-only labels are put into the page\'s language', (t) => {
    const { api, restore } = install({ lang: 'he' });
    t.after(restore);
    const { JSDOM } = require('jsdom');
    const { document } = new JSDOM('<div class="cl-rootBox"><button aria-label="Close modal"></button><span>Google icon</span></div><p>Google icon</p>').window;
    api.translateChrome(document.body, 'he');
    assert.equal(document.querySelector('button').getAttribute('aria-label'), 'סגירת החלון');
    assert.equal(document.querySelector('.cl-rootBox span').textContent, 'סמל Google');
    assert.equal(document.querySelector('body > p').textContent, 'Google icon', 'the site\'s own text is left alone');
});
