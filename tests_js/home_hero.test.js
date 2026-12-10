/** static/js/home-hero.js: the hero's Read button mirrors the parasha link; Ask presses the top bar's Ask. */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const { translator } = require('./helpers/i18n');

const SOURCE = fs.readFileSync(path.join(__dirname, '..', 'static', 'js', 'home-hero.js'), 'utf8');

function boot({ lang = 'en', phoneAskVisible = true } = {}) {
    const dom = new JSDOM(`<!doctype html><html lang="${lang}"><body>
        <button id="homeParashaQuickLink" data-onclick-arg="Genesis 1" data-fallback-name="Parashat HaShavua">Parashat HaShavua</button>
        <button id="homeHeroReadBtn" data-onclick-arg="Genesis 1" data-en="Read this week's portion">Read this week's portion</button>
        <button id="homeHeroAskBtn">Ask a question</button>
        <button id="mobileTopbarAskBtn"></button><button id="topbarAskBtn"></button>
    </body></html>`, { runScripts: 'outside-only' });
    const { window } = dom;
    window.ShelahI18n = translator;
    const clicks = [];
    for (const id of ['mobileTopbarAskBtn', 'topbarAskBtn']) {
        const btn = window.document.getElementById(id);
        btn.addEventListener('click', () => clicks.push(id));
        const visible = id === 'mobileTopbarAskBtn' ? phoneAskVisible : !phoneAskVisible;
        btn.getClientRects = () => (visible ? [{}] : []);
    }
    window.eval(SOURCE);
    return { window, doc: window.document, clicks };
}

const tick = () => new Promise((resolve) => setImmediate(resolve));

test('the Read button names the parasha and opens the same ref as the name', async () => {
    const { doc } = boot();
    const link = doc.getElementById('homeParashaQuickLink');
    const read = doc.getElementById('homeHeroReadBtn');
    assert.equal(read.textContent, "Read this week's portion");
    delete link.dataset.fallbackName;
    link.dataset.onclickArg = 'Genesis 41:1-44:17';
    link.textContent = 'Miketz · מקץ';
    await tick();
    assert.equal(read.textContent, 'Read Miketz');
    assert.equal(read.dataset.onclickArg, 'Genesis 41:1-44:17');
    assert.equal(read.dataset.en, undefined);
});

test('the Read button follows a language switch of the parasha link', async () => {
    const { doc } = boot({ lang: 'fr' });
    const link = doc.getElementById('homeParashaQuickLink');
    delete link.dataset.fallbackName;
    link.textContent = 'Miketz · מקץ';
    await tick();
    assert.equal(doc.getElementById('homeHeroReadBtn').textContent, 'Lire Miketz');
});

test('Ask a question presses whichever top bar Ask button is showing', () => {
    const phone = boot({ phoneAskVisible: true });
    phone.doc.getElementById('homeHeroAskBtn').click();
    assert.deepEqual(phone.clicks, ['mobileTopbarAskBtn']);
    const desktop = boot({ phoneAskVisible: false });
    desktop.doc.getElementById('homeHeroAskBtn').click();
    assert.deepEqual(desktop.clicks, ['topbarAskBtn']);
});
