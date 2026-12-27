/**
 * shell.js behaviour on one booted home page: what is left unfetched on a slow
 * network, how calendar names read in French, one stored answer of the reader's,
 * the sign-in dialog's name, "Ask" on a verse, and the language in the address.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { openShellPage } = require('./helpers/shell_page');
const { fakeClerk, withClerk, SIGNED_IN_USER } = require('./helpers/shell_fakes');

let history = { status: 200, body: { id: 'h1', question: 'Why?' } };
let page;
test.before(async () => {
    page = await openShellPage({
        fetch: {
            '/api/user/history/': () => history,
            '/api/text/': { ref: 'Genesis 1', he: [], text: [] },
            '/api/i18n/names': { names: require('../locales/fr/names.json') },
        },
        before: (window) => withClerk(window, fakeClerk({ user: SIGNED_IN_USER })),
    });
});
test.after(() => page.close());

const textCalls = () => page.takeCalls().filter((call) => call.url.startsWith('/api/text/'));

test('a text is not fetched ahead on Data Saver or 2G', async () => {
    page.takeCalls();
    page.window.ShelahSlowNet = () => true;
    page.eval(`prefetchText('Genesis 3')`);
    await page.settle();
    assert.deepEqual(textCalls(), []);
    page.window.ShelahSlowNet = () => false;
    page.eval(`prefetchText('Genesis 3')`);
    await page.settle();
    assert.ok(textCalls().length >= 1);
});

test('the calendar library is warmed once its button is on screen, except on a slow network', async () => {
    const watched = (p) => p.observers.some((o) => [...o.targets].some((el) => el.classList.contains('home-calendar-btn')));
    assert.equal(watched(page), true);
    const slow = await openShellPage({ before: (window) => { window.ShelahSlowNet = () => true; } });
    try {
        assert.ok(slow.$('.home-calendar-btn'));
        assert.equal(watched(slow), false);
    } finally {
        slow.close();
    }
});

test('one stored answer is asked for as the reader; gone is told apart from unreachable', async () => {
    page.takeCalls();
    assert.equal((await page.eval(`fetchAskHistoryEntry('a/b')`)).question, 'Why?');
    const [call] = page.takeCalls();
    assert.equal(call.url, '/api/user/history/a%2Fb');
    assert.match(call.init.headers.Authorization, /^Bearer /);

    history = { status: 404, body: {} };
    assert.equal(await page.eval(`fetchAskHistoryEntry('h1')`), null);
    history = { status: 503, body: {} };
    await assert.rejects(page.eval(`fetchAskHistoryEntry('h1')`), /history entry 503/);
});

test('the sign-in dialog always has a name: by what was opened, then by its own title', () => {
    page.document.body.insertAdjacentHTML('beforeend', '<div class="cl-modalContent" role="dialog"></div>');
    const dialog = page.$('.cl-modalContent');
    try {
        page.eval(`nameAuthDialog('signup')`);
        assert.equal(dialog.getAttribute('aria-label'), page.eval(`t('shell.auth_dialog_sign_up')`));
        page.eval(`nameAuthDialog('nonsense')`);
        assert.equal(dialog.getAttribute('aria-label'), page.eval(`t('shell.auth_dialog_sign_in')`));
        dialog.innerHTML = '<h1 class="cl-headerTitle">Welcome back</h1>';
        page.eval(`nameAuthDialog('signin')`);
        assert.equal(dialog.getAttribute('aria-label'), null);
        assert.equal(page.document.getElementById(dialog.getAttribute('aria-labelledby')).textContent, 'Welcome back');
    } finally {
        dialog.remove();
    }
});

test('"Ask" on selected words quotes them, trimmed, with the reader\'s own quote marks removed', async () => {
    const asked = [];
    page.window.ShelahConversationUI = { open: async (options) => { asked.push(options); } };
    const select = (text) => {
        page.window.__text = text;
        page.eval(`Object.assign(selectionCommentaryState, { pasukRef: 'Genesis 1:1', mode: 'selection', selectedText: window.__text })`);
    };
    select('  ❝In the   beginning❞ ');
    page.eval(`askShelahAboutReading('delete-everything')`);
    assert.equal(asked.length, 0, 'only the offered actions ask');
    page.eval(`askShelahAboutReading('explain')`);
    assert.equal(asked[0].fresh, true);
    assert.match(asked[0].question, /^❝In the beginning❞ .*Genesis/);

    select('word '.repeat(200));
    page.eval(`askShelahAboutReading('words')`);
    const quoted = asked[1].question.split('❞')[0];
    assert.ok(quoted.endsWith('word …'), 'cut at a word boundary');
    assert.ok(quoted.length < 450);
    assert.equal(page.eval('currentReadingRef()'), 'Genesis 1:1', 'the question is about that verse');
    assert.equal(page.eval('currentReadingRef()'), '', 'once; home has no verse on screen');
    page.eval(`Object.assign(selectionCommentaryState, { pasukRef: '', readingRef: '', selectedText: '' })`);
    page.eval(`askShelahAboutReading('explain')`);
    assert.equal(asked.length, 2, 'nothing on screen, nothing asked');
});

test('Escape leaves Shul mode and remembers that', () => {
    page.eval(`appState.prefs.shulMode = true; applyShulMode();`);
    page.key(page.document.body, 'a');
    assert.equal(page.eval('appState.prefs.shulMode'), true);
    page.key(page.document.body, 'Escape');
    assert.equal(page.eval('appState.prefs.shulMode'), false);
    assert.doesNotMatch(page.window.localStorage.getItem(page.eval('APP_PREFS_KEY')) || '', /"shulMode":true/);
});

test('the address carries the language on screen and drops it for English, without adding history', () => {
    let route = {};
    const pushes = [];
    page.window.ShelahRouter = {
        readRoute: () => route,
        pushRoute: (patch, options) => { pushes.push([{ ...patch }, { ...options }]); route = { ...route, ...patch }; },
    };
    page.eval(`writeLanguageRoute('en')`);
    assert.equal(pushes.length, 0);
    page.eval(`writeLanguageRoute('fr')`);
    page.eval(`writeLanguageRoute('fr')`);
    page.eval(`writeLanguageRoute('en')`);
    assert.deepEqual(pushes, [[{ lang: 'fr' }, { replace: true }], [{ lang: null }, { replace: true }]]);
    delete page.window.ShelahRouter;
});

test('in French, calendar labels are French and the emoji and numbers are kept', async () => {
    await page.window.ShelahI18n.loadNames('fr');
    page.eval(`toggleLanguage('fr', { auto: true })`);
    try {
        const name = (title) => { page.window.__t = title; return page.eval('translateHolidayName(window.__t)'); };
        const chanukah = name('🕎 Chanukah: 3 Candles');
        assert.ok(chanukah.startsWith('🕎 ') && chanukah.includes('3') && !chanukah.includes('Candles'), chanukah);
        assert.doesNotMatch(name('Rosh Chodesh Sh’vat'), /Rosh Chodesh|Sh'vat/);
        assert.doesNotMatch(name('Parashat Lech-Lecha'), /Parashat/);
        assert.equal(name('123'), '123');
        const omer = page.eval('formatOmerLabel({ omer_day: 12 })');
        assert.ok(omer.includes('12') && !/Day|of 49/.test(omer), omer);
        assert.equal(page.eval('formatOmerLabel({})'), '--');
        const week = page.eval(`formatWeeklyShabbatLabel({ weekly_shabbat_parasha: 'Vayakhel–Pekudei' })`);
        assert.ok(week.includes('-') && !week.startsWith('Shabbat V'), week);
        const warning = page.eval(`translateShabbatWarning('Shabbat is approaching soon')`);
        assert.notEqual(warning, 'Shabbat is approaching soon');
        assert.equal(page.eval(`translateShabbatWarning('Other notice')`), 'Other notice');
    } finally {
        page.eval(`toggleLanguage('en', { auto: true })`);
    }
});

test('going Back past a ?lang= link gives the visitor their own language again', () => {
    const router = require('./helpers/shell_fakes').fakeRouter();
    page.window.ShelahRouter = router;
    try {
        page.eval(`applyRouteDisplayPrefs({ lang: 'he' })`);
        assert.equal(page.document.documentElement.lang, 'he');
        page.eval(`applyRouteDisplayPrefs({})`);
        assert.equal(page.document.documentElement.lang, 'en');
    } finally {
        delete page.window.ShelahRouter;
    }
});

test('the title of a text that failed to load is re-worded when the language changes, first page or not', async () => {
    for (const first of ['Genesis 1', null]) {
        const failed = await openShellPage({ fetch: {
            '/api/text/Genesis%201': require('./helpers/shell_data').GENESIS_1,
            '/api/text/': { status: 404, body: { error: 'no', error_type: 'not_found' } },
        } });
        try {
            if (first) await failed.eval(`readText('${first}', { skipNavigationGrid: true })`);
            await failed.settle(20);
            await failed.eval(`readText('Genesis 3', { skipNavigationGrid: true })`);
            await failed.settle(40);
            assert.match(failed.$('#readerTitle').textContent, /Genesis 3/);
            failed.eval(`toggleLanguage('he')`);
            await failed.settle();
            assert.match(failed.$('#readerTitle').textContent, /בראשית/);
        } finally {
            failed.close();
        }
    }
});

test('omer, Shabbat, saved-shelf and section labels read in Hebrew', async () => {
    const he = await openShellPage({ storage: { preferredLanguage: 'he' } });
    try {
        assert.equal(he.eval(`formatOmerLabel({ omer_day: 12 })`), 'יום 12 לעומר');
        assert.equal(he.eval(`formatWeeklyShabbatLabel({ weekly_shabbat_parasha: 'Noach' })`), 'שבת נח');
        assert.equal(he.eval(`getShelfDisplayLabel({ type: 'siddur', labelEn: 'Siddur · Ashkenaz' })`).includes('Siddur'), false);
        assert.equal(he.eval(`getChunkDisplayTitle({ ref: 'Unknown Work 4b', title: 'Unknown Work 4b', heTitle: 'ספר' })`), 'ספר ד׳ ע״ב');
        assert.equal(he.eval(`getChunkDisplayTitle({ ref: 'Unknown Work', title: 'Unknown Work', heTitle: 'ספר' })`), 'ספר');
        assert.doesNotMatch(he.eval(`getChunkDisplayTitle({ ref: 'Rashi on Genesis 1' })`), /[A-Za-z]/);
    } finally {
        he.close();
    }
});

test('the settings, reader settings and profile menus close when their button is pressed again', async () => {
    for (const [toggle, panel] of [['toggleSettingsMenu', '#settingsPanel'], ['toggleReaderSettingsPanel', '#readerSettingsPanel'], ['toggleUserProfileMenu', '#userProfileMenu']]) {
        page.call(toggle);
        await page.settle();
        assert.equal(page.$(panel).classList.contains('hidden'), false, `${toggle} opens`);
        page.call(toggle);
        await page.settle(20);
        assert.equal(page.$(panel).classList.contains('hidden'), true, `${toggle} closes`);
    }
});

test('a text that does not exist offers to search for it, without asking the AI', async () => {
    const missing = await openShellPage({ fetch: { '/api/text/': { status: 404, body: { error: 'no', error_type: 'not_found' } } } });
    try {
        await missing.eval(`readText('Genesis 99', { skipNavigationGrid: true })`);
        await missing.settle(40);
        missing.takeCalls();
        missing.click('#readerContent .region-error__action');
        await missing.settle();
        assert.equal(missing.document.activeElement.value, 'Genesis 99');
        assert.deepEqual(missing.takeCalls().filter((call) => call.url.startsWith('/ask')), []);
    } finally {
        missing.close();
    }
});

test('a saved community setting that is not a known custom is dropped', async () => {
    const stale = await openShellPage({
        storage: { [page.eval('APP_PREFS_KEY')]: JSON.stringify({ minhag: 'nonsense', readerLayout: 'sideways' }) },
        before: (window) => { window.ShelahState = { normalizeMinhag: (value) => (value === 'ashkenaz' ? value : '') }; },
    });
    try {
        assert.equal(stale.eval(`'minhag' in appState.prefs`), false);
        assert.equal(stale.eval('appState.prefs.readerLayout'), 'bilingual');
    } finally {
        stale.close();
    }
});
