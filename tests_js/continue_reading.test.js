/**
 * "Continue reading" in the Library drawer (shell.js renderContinueReading),
 * the reading-position tracker behind it, and the language in the address
 * bar (writeLanguageRoute). The drawer section comes from templates/index.html;
 * the page fixture is rebuilt by `npm run finish`, so the test adds the same
 * markup before the scripts run.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { openShellPage } = require('./helpers/shell_page');

const SHELF_KEY = "Sh'elahShelf";
const DAY = 86400000;

const SECTION = '<section id="continueReading" aria-labelledby="continueReadingHeading" hidden>'
    + '<h3 id="continueReadingHeading">Continue reading</h3><ul id="continueReadingList"></ul></section>';

// The page's inlined catalog is part of the fixture (rebuilt by `npm run
// finish`); this adds the new string from the real locale files so the test
// does not depend on that rebuild having run.
function addNewCatalogStrings(document) {
    const block = document.getElementById('i18n-catalog');
    const catalog = JSON.parse(block.textContent);
    for (const code of Object.keys(catalog.strings)) {
        const file = path.join(__dirname, '..', 'locales', code, 'shell.json');
        catalog.strings[code]['shell.continue_verse'] = JSON.parse(fs.readFileSync(file, 'utf8')).continue_verse;
    }
    block.textContent = JSON.stringify(catalog);
}

function shelf(positions) {
    return JSON.stringify({ recent: [], bookmarks: [], notes: {}, tracks: { 'Daily Study': [] }, positions });
}

function stubRouter(window, route = {}) {
    const router = {
        route: { ...route },
        pushes: [],
        readRoute: () => ({ ...router.route }),
        pushRoute(patch, options) {
            router.pushes.push(JSON.parse(JSON.stringify([patch, options])));
            Object.entries(patch).forEach(([key, value]) => {
                if (value === null) delete router.route[key];
                else router.route[key] = value;
            });
            return router.route;
        },
    };
    window.ShelahRouter = router;
    return router;
}

async function openPage({ positions = null, route = null, storage = {}, ...rest } = {}) {
    let router = null;
    const page = await openShellPage({
        ...rest,
        storage: { ...storage, ...(positions ? { [SHELF_KEY]: shelf(positions) } : {}) },
        before: (window) => {
            window.document.getElementById('leftSidebar').insertAdjacentHTML('afterbegin', SECTION);
            addNewCatalogStrings(window.document);
            if (route) router = stubRouter(window, route);
        },
    });
    page.router = router;
    return page;
}

test('with no history the section stays hidden and empty', async () => {
    const page = await openPage();
    try {
        assert.equal(page.$('#continueReading').hidden, true);
        assert.equal(page.$$('#continueReadingList li').length, 0);
    } finally {
        page.close();
    }
});

test('the two latest places show, newest first, with verse and relative time', async () => {
    const now = Date.now();
    const page = await openPage({
        positions: {
            'Genesis 1': { ref: 'Genesis 1', verse: '5', at: now - 2 * DAY },
            'Exodus 20': { ref: 'Exodus 20', verse: '8', at: now - 30 * 1000 },
            'Psalms 23': { ref: 'Psalms 23', verse: '', at: now - 3 * DAY },
        },
    });
    try {
        assert.equal(page.$('#continueReading').hidden, false);
        const rows = page.$$('.continue-row');
        assert.equal(rows.length, 2);
        assert.equal(rows[0].querySelector('.continue-row__title').textContent, 'Exodus 20');
        assert.equal(rows[0].querySelector('.continue-row__meta').textContent, 'Verse 8 · now');
        assert.equal(rows[1].querySelector('.continue-row__title').textContent, 'Genesis 1');
        assert.equal(rows[1].querySelector('.continue-row__meta').textContent, 'Verse 5 · 2 days ago');
    } finally {
        page.close();
    }
});

test('relativeTimeLabel: minutes, hours, yesterday, months; localized in the site language', async () => {
    const page = await openPage();
    try {
        const now = new Date(2026, 5, 15, 14, 0, 0).getTime();
        const label = (ms) => page.call('relativeTimeLabel', now - ms, now);
        assert.equal(label(5 * 60 * 1000), '5 minutes ago');
        assert.equal(label(2 * 3600 * 1000), '2 hours ago');
        assert.equal(label(DAY), 'yesterday');
        assert.equal(label(45 * DAY), 'last month');
        page.call('toggleLanguage', 'es', { auto: true });
        assert.equal(label(DAY), 'ayer');
    } finally {
        page.close();
    }
});

test('a tap opens the text at that verse (verse 1 and no verse open the chapter)', async () => {
    const now = Date.now();
    const page = await openPage({
        positions: {
            'Genesis 1': { ref: 'Genesis 1', verse: '5', at: now - 1000 },
            'Exodus 20': { ref: 'Exodus 20', verse: '1', at: now - 2000 },
        },
    });
    try {
        const opened = [];
        page.window.readText = async (ref) => { opened.push(ref); };
        const [first, second] = page.$$('.continue-row');
        page.click(first);
        page.click(second);
        assert.deepEqual(opened, ['Genesis 1:5', 'Exodus 20']);
    } finally {
        page.close();
    }
});

test('the list is drawn in the language on screen', async () => {
    const page = await openPage({ positions: { 'Genesis 1': { ref: 'Genesis 1', verse: '5', at: Date.now() - 2 * DAY } } });
    try {
        page.call('toggleLanguage', 'fr', { auto: true });
        assert.equal(page.$('.continue-row__meta').textContent, 'Verset 5 · avant-hier');
    } finally {
        page.close();
    }
});

test('the topmost verse on screen is saved once the throttle fires, and kept in the shelf', async () => {
    const page = await openPage();
    try {
        page.window.eval(`
            appState.currentView = { type: 'text', value: 'Genesis 1', label: 'Genesis 1' };
            window.currentTextPayloadChain = [{ ref: 'Genesis 1' }];
            document.getElementById('readerSources').innerHTML = '<div class="reader-source-clean" data-text-chunk-index="0" data-text-chunk-ref="genesis 1">'
                + '<div class="segment-row" data-segment="1"></div><div class="segment-row" data-segment="2"></div><div class="segment-row" data-segment="3"></div></div>';
            startReadingTracker();
        `);
        await new Promise((resolve) => setTimeout(resolve, 260));
        const observer = page.observers.find((o) => o.targets.size === 3);
        assert.ok(observer, 'every verse row is observed');
        const rows = [...observer.targets];
        // Verses 2 and 3 are on screen (the callback order is not the page order).
        observer.callback([{ isIntersecting: true, target: rows[2] }, { isIntersecting: true, target: rows[1] }]);
        page.eval('readingTracker.flush()');
        const saved = JSON.parse(page.window.localStorage.getItem(SHELF_KEY)).positions;
        assert.equal(saved['Genesis 1'].verse, '2');
        assert.equal(page.$$('.continue-row').length, 1);
        assert.equal(page.$('.continue-row__meta').textContent, 'Verse 2 · now');
    } finally {
        page.close();
    }
});

// ── language in the address ──────────────────────────────────────────────

test('a manual language switch writes ?lang= in place; English removes it', async () => {
    const page = await openPage({ route: {} });
    try {
        page.router.pushes.length = 0;
        page.call('toggleLanguage', 'he');
        assert.deepEqual(page.router.pushes.at(-1), [{ lang: 'he' }, { replace: true }]);
        page.call('toggleLanguage', 'en');
        assert.deepEqual(page.router.pushes.at(-1), [{ lang: null }, { replace: true }]);
        assert.equal(page.router.route.lang, undefined);
    } finally {
        page.close();
    }
});

test('a saved-language visitor arriving without ?lang= gets it added once, without a reload', async () => {
    const page = await openPage({ route: { text: 'Genesis.1' }, storage: { preferredLanguage: 'he' } });
    try {
        page.router.pushes.length = 0;
        page.call('hydrateRoute', { text: 'Genesis.1' }, { isInitial: true });
        // Once it is in the address, later routes leave it alone.
        page.call('applyRouteDisplayPrefs', { text: 'Genesis.1', lang: 'he' });
        const writes = page.router.pushes.filter(([patch]) => 'lang' in patch);
        assert.deepEqual(writes, [[{ lang: 'he' }, { replace: true }]]);
    } finally {
        page.close();
    }
});

test('English visitors get no ?lang=', async () => {
    const page = await openPage({ route: {} });
    try {
        page.router.pushes.length = 0;
        page.call('hydrateRoute', {}, { isInitial: true });
        assert.deepEqual(page.router.pushes.filter(([patch]) => 'lang' in patch), []);
    } finally {
        page.close();
    }
});
