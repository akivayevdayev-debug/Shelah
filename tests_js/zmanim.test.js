/**
 * The zman-clock rendering that used to live entirely
 * inline in templates/index.html (initZmanim/fetchZmanimAPI/startCountdown
 * and friends) now lives in static/js/zmanim.js, taking the seven
 * classic-script i18n/formatting globals (t, isHebrewMode,
 * translateHolidayName, formatOmerLabel, formatWeeklyShabbatLabel,
 * translateShabbatWarning, escapeHtml) as an explicit `deps` object instead
 * of reading them off `window`.
 *
 * Unlike tests_js/ai_service.test.js's DOM-free module, these functions
 * read and write `document` directly, so this file also exercises
 * tests_js/helpers/fake_dom.js — a hand-built, narrowly-scoped DOM fake
 * (getElementById auto-vivifies elements; querySelectorAll supports only
 * the one attribute-presence selector zmanim.js actually uses).
 *
 * IMPORTANT CAVEAT: these are fake-DOM unit tests of
 * the extracted logic (row visibility, label text, countdown math, badge
 * markup). They are NOT a substitute for a real-browser check that the
 * next-zman highlight and countdown badge actually render correctly against
 * the live templates/index.html markup — that still needs manual or
 * browser-automation verification.
 *
 * Run with: node --test tests_js/*.test.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { loadEsmModule } = require('./helpers/esm_harness');
const { translator } = require('./helpers/i18n');
const { tFor } = require('./helpers/i18n');
const {
    addFakeChild,
    createFakeDocument,
    createFakeLocalStorage,
    createRecordingTimer,
} = require('./helpers/fake_dom');

const ZMANIM_PATH = 'static/js/zmanim.js';

function makeJsonResponse(body) {
    return { ok: true, json: async () => body };
}

function makeSequenceFetch(sequence) {
    const calls = [];
    let i = 0;
    const fetchFn = async (url) => {
        calls.push(url);
        const entry = sequence[Math.min(i, sequence.length - 1)];
        i += 1;
        return entry;
    };
    fetchFn.calls = calls;
    return fetchFn;
}

function makeDeps(overrides = {}) {
    const deps = {
        isHebrewMode: () => false,
        translateHolidayName: (name) => name,
        formatOmerLabel: () => 'Omer Day 1',
        formatWeeklyShabbatLabel: () => 'Parashat Test',
        translateShabbatWarning: (warning) => warning,
        escapeHtml: (value) => value,
        ...overrides,
    };
    deps.t = overrides.t || ((key, values) => tFor(deps.isHebrewMode() ? 'he' : 'en')(key, values));
    return deps;
}

async function loadZmanim(overrides = {}) {
    const document = overrides.document || createFakeDocument();
    const localStorage = overrides.localStorage || createFakeLocalStorage();
    const window = overrides.window || {};
    // The page always has the interface-text lookup (static/js/i18n.js).
    window.ShelahI18n ??= translator;
    const timer = overrides.timer || createRecordingTimer();
    const mod = await loadEsmModule(ZMANIM_PATH, {
        window,
        document,
        localStorage,
        fetch: overrides.fetch,
        ...(overrides.Date ? { Date: overrides.Date } : {}),
        setTimeout: timer.setTimeout,
        clearTimeout: timer.clearTimeout,
        URLSearchParams,
    });
    return { mod, document, localStorage, window, timer };
}

function makeRoutingFetch(routes) {
    const calls = [];
    const fetchFn = async (url) => {
        calls.push(url);
        for (const [matches, response] of routes) {
            if (matches(url)) {
                return typeof response === 'function' ? response(url) : response;
            }
        }
        throw new Error(`makeRoutingFetch: no route matched ${url}`);
    };
    fetchFn.calls = calls;
    return fetchFn;
}

test('prewarmDailyStudy collects refs from arbitrary payload fields via collectRefsFromPayload\'s generic fallback, not just the four named keys', async () => {
    // Top-level strings (hebrew_date) and .title labels are not refs.
    // /api/daily-study's payload shape isn't fixed to {daf_yomi, rambam,
    // parasha, parasha_ref} -- collectRefsFromPayload() also walks every
    // OTHER field generically (addRefsFromValue/addRefsFromArrayItem) so a
    // payload can carry extra study refs under any key. Only the four named
    // keys were previously exercised by any test.
    const dailyStudyPayload = {
        daf_yomi: { ref: 'Berakhot 2a' },
        hebrew_date: '14 Tishrei 5787',
        extra_string_field: 'Extra Ref 1:1',
        extra_object_field: { ref: 'Extra Ref 2:1', title: 'ignored: object branch only reads .ref' },
        extra_array_field: [
            'Extra Ref 3:1',
            { ref: 'Extra Ref 4:1' },
            { title: 'Extra Ref 5:1' },
            42,
        ],
        extra_null_field: null,
    };
    const fetchFn = makeRoutingFetch([
        [(url) => url === '/api/daily-study', makeJsonResponse(dailyStudyPayload)],
        [() => true, makeJsonResponse({})],
    ]);

    const { mod } = await loadZmanim({ fetch: fetchFn });
    const refs = await mod.namespace.prewarmDailyStudy();

    assert.deepEqual(refs, [
        'Berakhot 2a',
        'Extra Ref 2:1',
        'Extra Ref 3:1',
        'Extra Ref 4:1',
    ]);
    const textFetches = fetchFn.calls.filter((url) => String(url).startsWith('/api/text/'));
    assert.ok(!textFetches.some((url) => url.includes('Tishrei')), 'the Hebrew date is never fetched as a text');
});

test('prewarmDailyStudy offline: the failed fetch resolves to no refs, not a rejection', async () => {
    const fetchFn = async () => { throw new TypeError('Failed to fetch'); };
    const { mod } = await loadZmanim({ fetch: fetchFn });
    assert.deepEqual(await mod.namespace.prewarmDailyStudy(), []);
});

test('hasRealZman rejects empty/N/A/placeholder values and accepts real times', async () => {
    const { mod } = await loadZmanim();
    assert.equal(mod.namespace.hasRealZman(''), false);
    assert.equal(mod.namespace.hasRealZman('N/A'), false);
    assert.equal(mod.namespace.hasRealZman('--:--'), false);
    assert.equal(mod.namespace.hasRealZman('7:12 PM'), true);
});

test('setZmanRowVisibility toggles the hidden class based on the visible flag', async () => {
    const { mod, document } = await loadZmanim();
    mod.namespace.setZmanRowVisibility('zRowMusaf', false);
    assert.equal(document.getElementById('zRowMusaf').classList.contains('hidden'), true);
    mod.namespace.setZmanRowVisibility('zRowMusaf', true);
    assert.equal(document.getElementById('zRowMusaf').classList.contains('hidden'), false);
});

test('applyOptionalZmanRows hides Musaf/Candles/Havdalah when absent and shows them when present', async () => {
    const { mod, document } = await loadZmanim();
    mod.namespace.applyOptionalZmanRows({
        'Latest Musaf': 'N/A',
        'Candle Lighting': '7:12 PM',
        'Havdalah': '--:--',
    });
    assert.equal(document.getElementById('zRowMusaf').classList.contains('hidden'), true);
    assert.equal(document.getElementById('zRowCandles').classList.contains('hidden'), false);
    assert.equal(document.getElementById('zRowHavdalah').classList.contains('hidden'), true);
});

test('formatCountdownDuration renders English "Xh Ym"/"Ym Zs" and Hebrew equivalents', async () => {
    const { mod } = await loadZmanim();
    const englishDeps = makeDeps({ isHebrewMode: () => false });
    const hebrewDeps = makeDeps({ isHebrewMode: () => true });

    assert.equal(mod.namespace.formatCountdownDuration(3661 * 1000, englishDeps), '1h 1m');
    assert.equal(mod.namespace.formatCountdownDuration(65 * 1000, englishDeps), '1m 5s');
    assert.equal(mod.namespace.formatCountdownDuration(3661 * 1000, hebrewDeps), '1 ש׳ 1 ד׳');
    assert.equal(mod.namespace.formatCountdownDuration(65 * 1000, hebrewDeps), '1 ד׳ 5 ש׳');
});

test('formatZmanClockDisplay only localizes the AM/PM meridiem in Hebrew mode', async () => {
    const { mod } = await loadZmanim();
    const englishDeps = makeDeps({ isHebrewMode: () => false });
    const hebrewDeps = makeDeps({ isHebrewMode: () => true });

    assert.equal(mod.namespace.formatZmanClockDisplay('7:05 PM', englishDeps), '7:05 PM');
    assert.equal(mod.namespace.formatZmanClockDisplay('7:05 PM', hebrewDeps), '19:05');
    assert.equal(mod.namespace.formatZmanClockDisplay('5:38 AM', hebrewDeps), '05:38');
    assert.equal(mod.namespace.formatZmanClockDisplay('N/A', hebrewDeps), 'N/A');
    assert.equal(mod.namespace.formatZmanClockDisplay('', hebrewDeps), 'N/A');
});

test('initZmanim with a valid cached location fetches zmanim for that lat/lon', async () => {
    const localStorage = createFakeLocalStorage();
    localStorage.setItem("Sh'elahLastLocation", JSON.stringify({ lat: 40.1, lon: -73.9 }));
    const fetchFn = makeSequenceFetch([makeJsonResponse({ zmanim: {}, metadata: {} })]);
    const { mod } = await loadZmanim({ localStorage, fetch: fetchFn });

    await mod.namespace.initZmanim(makeDeps());

    assert.equal(fetchFn.calls.length, 1);
    const url = new URL(fetchFn.calls[0], 'http://example.test');
    assert.equal(url.pathname, '/api/zmanim');
    assert.equal(url.searchParams.get('lat'), '40.1');
    assert.equal(url.searchParams.get('lon'), '-73.9');
});

test('initZmanim with malformed cached location JSON falls back to no location', async () => {
    const localStorage = createFakeLocalStorage();
    localStorage.setItem("Sh'elahLastLocation", 'not-json{');
    const fetchFn = makeSequenceFetch([makeJsonResponse({ zmanim: {}, metadata: {} })]);
    const { mod } = await loadZmanim({ localStorage, fetch: fetchFn });

    await mod.namespace.initZmanim(makeDeps());

    assert.equal(fetchFn.calls.length, 1);
    assert.equal(fetchFn.calls[0], '/api/zmanim');
});

test('initZmanim uses a saved location label as a fallback when the API reply has none', async () => {
    const localStorage = createFakeLocalStorage();
    localStorage.setItem('ShelahZmanimLocationLabel', 'Brooklyn, NY');
    const fetchFn = makeSequenceFetch([makeJsonResponse({ zmanim: {}, metadata: {} })]);
    const { mod, document } = await loadZmanim({ localStorage, fetch: fetchFn });

    await mod.namespace.initZmanim(makeDeps());

    assert.equal(document.getElementById('zmanLoc').innerText, 'Brooklyn, NY');
});

test('fetchZmanimAPI success renders zman fields, the location label, and starts the countdown', async () => {
    const nowMs = Date.now();
    const data = {
        zmanim: {
            'Sunrise': '6:00 AM',
            'Sunset': '7:45 PM',
        },
        metadata: {
            location_label: 'Test City',
            timezone: 'America/New_York',
            zmanim_iso: {
                Sunrise: new Date(nowMs - 3600 * 1000).toISOString(),
                Sunset: new Date(nowMs + 3600 * 1000).toISOString(),
            },
        },
    };
    const fetchFn = makeSequenceFetch([makeJsonResponse(data)]);
    const { mod, document, timer } = await loadZmanim({ fetch: fetchFn });

    await mod.namespace.fetchZmanimAPI(null, makeDeps());

    assert.equal(document.getElementById('zmanLoc').innerText, 'Test City');
    assert.equal(document.getElementById('zSunrise').innerText, '6:00 AM');
    assert.equal(document.getElementById('zSunset').innerText, '7:45 PM');
    assert.equal(timer.setTimeout.calls.length, 1, 'startCountdown schedules its next tick');
    assert.equal(timer.setTimeout.calls[0].delay, 1000);
});

test('fetchZmanimAPI does not render when the API reports an error', async () => {
    const fetchFn = makeSequenceFetch([makeJsonResponse({ error: 'no data' })]);
    const { mod, document, timer } = await loadZmanim({ fetch: fetchFn });

    await mod.namespace.fetchZmanimAPI(null, makeDeps());

    assert.equal(document.getElementById('zmanLoc').innerText, '', 'label is untouched when the fetch reports an error');
    assert.equal(document.getElementById('zmanimWarning').dataset.zmanimLoadError, '1', 'the error banner is shown instead of a silent no-op');
    assert.equal(timer.setTimeout.calls.length, 1, 'a retry is scheduled after an errored response, not a countdown tick');
    assert.equal(timer.setTimeout.calls[0].delay, 3000, 'the first retry uses the shortest configured backoff');
});

test('fetchZmanimAPI retries when the request takes too long instead of loading forever', async () => {
    const timeout = Object.assign(new Error('The request took too long.'), { name: 'TimeoutError' });
    const window = { ShelahLoadRegion: { fetchWithin: () => Promise.reject(timeout) } };
    const { mod, timer } = await loadZmanim({ window, fetch: () => new Promise(() => {}) });

    await mod.namespace.fetchZmanimAPI(null, makeDeps());

    assert.equal(timer.setTimeout.calls[0]?.delay, 3000);
});

test('fetchZmanimAPI marks the times list busy while /api/zmanim is out, and not after', async () => {
    let release;
    const busyDuring = [];
    const { mod, document } = await loadZmanim({
        fetch: async () => {
            busyDuring.push(document.getElementById('todayZmanimList').getAttribute('aria-busy'));
            await new Promise((resolve) => { release = resolve; });
            return makeJsonResponse({ error: 'no data' });
        },
    });
    const pending = mod.namespace.fetchZmanimAPI(null, makeDeps());
    await new Promise((resolve) => setImmediate(resolve));
    release();
    await pending;
    assert.deepEqual(busyDuring, ['true']);
    assert.equal(document.getElementById('todayZmanimList').getAttribute('aria-busy'), 'false', 'not busy once the error shows');
});

test('startCountdown highlights the soonest upcoming zman row and fills the badge text', async () => {
    const nowMs = Date.now();
    const data = {
        zmanim: {
            'Sunrise': '6:00 AM',
            'Sunset': '7:45 PM',
        },
        metadata: {
            zmanim_iso: {
                Sunrise: new Date(nowMs - 3600 * 1000).toISOString(),
                Sunset: new Date(nowMs + 3600 * 1000).toISOString(),
            },
        },
    };
    const fetchFn = makeSequenceFetch([makeJsonResponse(data)]);
    const { mod, document } = await loadZmanim({ fetch: fetchFn });
    addFakeChild(document.getElementById('zRowSunset'), 'span', { textContent: 'Sunset' });

    await mod.namespace.fetchZmanimAPI(null, makeDeps());

    assert.equal(document.getElementById('zRowSunset').classList.contains('zman-next-highlight'), true);
    assert.equal(document.getElementById('zRowSunrise').classList.contains('zman-next-highlight'), false);
    const badge = document.getElementById('nextZmanBadge');
    assert.equal(badge.classList.contains('hidden'), false);
    assert.match(badge.innerHTML, /Sunset/);
});

// A Date whose zero-argument constructor is pinned to `instant`, so the
// legacy "h:mm AM/PM" fallback (payloads without metadata.zmanim_iso, which
// builds today's date from the clock string) is testable at any wall-clock time.
function pinnedDate(instant) {
    return class PinnedDate extends Date {
        constructor(...args) {
            if (args.length === 0) super(instant.getTime());
            else super(...args);
        }

        static now() {
            return instant.getTime();
        }
    };
}

test('startCountdown converts legacy 12-hour clock strings correctly (no ISO timestamps)', async () => {
    const pinned = pinnedDate(new Date(2026, 2, 4, 10, 0, 0));
    const cases = [
        // [clock string, expected badge countdown, or null when nothing is upcoming]
        ['3:30 PM', 'in 5h 30m'],
        ['11:15 AM', 'in 1h 15m'],
        ['12:00 PM', 'in 2h 0m'],
        ['07:45 PM', 'in 9h 45m'],
        ['12:30 AM', null],
        ['9:59 AM', null],
        ['soon', null],
    ];

    for (const [clock, expected] of cases) {
        const fetchFn = makeSequenceFetch([
            makeJsonResponse({ zmanim: { Sunset: clock }, metadata: {} }),
        ]);
        const { mod, document } = await loadZmanim({ fetch: fetchFn, Date: pinned });
        addFakeChild(document.getElementById('zRowSunset'), 'span', { textContent: 'Sunset' });

        await mod.namespace.fetchZmanimAPI(null, makeDeps());

        const badge = document.getElementById('nextZmanBadge');
        if (expected === null) {
            assert.equal(badge.classList.contains('hidden'), true, `${clock} is not upcoming`);
        } else {
            assert.equal(badge.classList.contains('hidden'), false, `${clock} is upcoming`);
            assert.match(badge.innerHTML, new RegExp(`Sunset <span[^>]*>${expected}</span>`), clock);
        }
    }
});

test('startCountdown hides the next-zman badge when nothing is upcoming', async () => {
    const nowMs = Date.now();
    const data = {
        zmanim: { 'Sunrise': '6:00 AM' },
        metadata: {
            zmanim_iso: { Sunrise: new Date(nowMs - 3600 * 1000).toISOString() },
        },
    };
    const fetchFn = makeSequenceFetch([makeJsonResponse(data)]);
    const { mod, document, timer } = await loadZmanim({ fetch: fetchFn });
    document.getElementById('nextZmanBadge').classList.remove('hidden');
    document.getElementById('nextZmanBadge').textContent = 'stale';

    await mod.namespace.fetchZmanimAPI(null, makeDeps());

    const badge = document.getElementById('nextZmanBadge');
    assert.equal(badge.classList.contains('hidden'), true);
    assert.equal(badge.textContent, '');
    assert.equal(timer.setTimeout.calls.length, 1, 'still reschedules to check again later');
});

test('refreshZmanimDisplay combines the GRA/BHT Shema rows when times match, splits them when they differ', async () => {
    const dataSame = {
        zmanim: {
            'Latest Shema (GRA)': '9:00 AM',
            'Latest Shema (Baal HaTanya)': '9:00 AM',
        },
        metadata: {},
    };
    const fetchFnSame = makeSequenceFetch([makeJsonResponse(dataSame)]);
    const { mod: modSame, document: docSame } = await loadZmanim({ fetch: fetchFnSame });
    await modSame.namespace.fetchZmanimAPI(null, makeDeps());
    assert.equal(docSame.getElementById('shemaBhtRow').classList.contains('hidden'), true);
    assert.equal(docSame.getElementById('shemaGraLabel').innerText, 'Latest Shema (GRA / Baal HaTanya)');

    const dataDiff = {
        zmanim: {
            'Latest Shema (GRA)': '9:00 AM',
            'Latest Shema (Baal HaTanya)': '9:20 AM',
        },
        metadata: {},
    };
    const fetchFnDiff = makeSequenceFetch([makeJsonResponse(dataDiff)]);
    const { mod: modDiff, document: docDiff } = await loadZmanim({ fetch: fetchFnDiff });
    await modDiff.namespace.fetchZmanimAPI(null, makeDeps());
    assert.equal(docDiff.getElementById('shemaBhtRow').classList.contains('hidden'), false);
    assert.equal(docDiff.getElementById('shemaGraLabel').innerText, 'Latest Shema (GRA)');
});

// ---------------------------------------------------------------------------
// refreshZmanimDisplay's per-section renderers (holiday/Shabbat names, omer,
// warning, GRA/BHT rows). Each test drives the public entry point
// (fetchZmanimAPI -> refreshZmanimDisplay) and inspects the fake DOM.
// ---------------------------------------------------------------------------

async function renderSequence(payloads, depsOverrides = {}) {
    const fetchFn = makeSequenceFetch(payloads.map(makeJsonResponse));
    const { mod, document } = await loadZmanim({ fetch: fetchFn });
    const deps = makeDeps(depsOverrides);
    const renderNext = () => mod.namespace.fetchZmanimAPI(null, deps);
    return { document, renderNext };
}

test('refreshZmanimDisplay combines the GRA/BHT Shacharit rows only when both times match', async () => {
    const { document, renderNext } = await renderSequence([
        { zmanim: { 'Latest Shacharit (GRA)': '10:00 AM', 'Latest Shacharit (Baal HaTanya)': '10:00 AM' }, metadata: {} },
        { zmanim: { 'Latest Shacharit (GRA)': '10:00 AM', 'Latest Shacharit (Baal HaTanya)': '10:30 AM' }, metadata: {} },
        { zmanim: { 'Latest Shacharit (GRA)': 'N/A', 'Latest Shacharit (Baal HaTanya)': 'N/A' }, metadata: {} },
    ]);

    await renderNext();
    assert.equal(document.getElementById('shacharitBhtRow').classList.contains('hidden'), true);
    assert.equal(document.getElementById('shacharitGraLabel').innerText, 'Latest Shacharit (GRA / Baal HaTanya)');

    await renderNext();
    assert.equal(document.getElementById('shacharitBhtRow').classList.contains('hidden'), false);
    assert.equal(document.getElementById('shacharitGraLabel').innerText, 'Latest Shacharit (GRA)');

    // Two "N/A" values are equal but not a real time: never combine them.
    await renderNext();
    assert.equal(document.getElementById('shacharitBhtRow').classList.contains('hidden'), false);
    assert.equal(document.getElementById('shacharitGraLabel').innerText, 'Latest Shacharit (GRA)');
});

test('refreshZmanimDisplay uses the Hebrew GRA/BHT labels in Hebrew mode', async () => {
    const { document, renderNext } = await renderSequence([
        {
            zmanim: {
                'Latest Shema (GRA)': '9:00 AM', 'Latest Shema (Baal HaTanya)': '9:00 AM',
                'Latest Shacharit (GRA)': '10:00 AM', 'Latest Shacharit (Baal HaTanya)': '10:20 AM',
            },
            metadata: {},
        },
    ], { isHebrewMode: () => true });

    await renderNext();

    assert.equal(document.getElementById('shemaGraLabel').innerText, 'סוף זמן שמע (גר״א / בעל התניא)');
    assert.equal(document.getElementById('shacharitGraLabel').innerText, 'סוף זמן תפילת שחרית (גר״א)');
});

test('refreshZmanimDisplay styles the holiday name as RTL Hebrew only in Hebrew mode for a real holiday', async () => {
    const holiday = { zmanim: {}, metadata: { holiday: 'Rosh Hashana' } };
    const regular = { zmanim: {}, metadata: {} };

    const english = await renderSequence([holiday]);
    await english.renderNext();
    const englishEl = english.document.getElementById('holidayName');
    assert.equal(englishEl.innerText, 'Rosh Hashana');
    assert.equal(englishEl.classList.contains('font-hebrew'), false);
    assert.equal(englishEl.hasAttribute('dir'), false);

    const hebrew = await renderSequence([holiday, regular], { isHebrewMode: () => true });
    await hebrew.renderNext();
    const hebrewEl = hebrew.document.getElementById('holidayName');
    assert.equal(hebrewEl.classList.contains('font-hebrew'), true);
    assert.equal(hebrewEl.getAttribute('dir'), 'rtl');

    // A later render for an ordinary day must clear the styling again.
    await hebrew.renderNext();
    assert.equal(hebrewEl.innerText, 'Regular Day');
    assert.equal(hebrewEl.classList.contains('font-hebrew'), false);
    assert.equal(hebrewEl.hasAttribute('dir'), false);
});

test('refreshZmanimDisplay styles the Shabbat week label as RTL only when it contains שבת in Hebrew mode', async () => {
    const payload = { zmanim: {}, metadata: {} };

    const withShabbat = await renderSequence([payload], {
        isHebrewMode: () => true,
        formatWeeklyShabbatLabel: () => 'פרשת שבת נחמו',
    });
    await withShabbat.renderNext();
    const shabbatEl = withShabbat.document.getElementById('shabbatWeekName');
    assert.equal(shabbatEl.innerText, 'פרשת שבת נחמו');
    assert.equal(shabbatEl.classList.contains('font-hebrew'), true);
    assert.equal(shabbatEl.getAttribute('dir'), 'rtl');

    const withoutShabbat = await renderSequence([payload], {
        isHebrewMode: () => true,
        formatWeeklyShabbatLabel: () => 'פרשת נחמו',
    });
    await withoutShabbat.renderNext();
    assert.equal(withoutShabbat.document.getElementById('shabbatWeekName').classList.contains('font-hebrew'), false);

    const english = await renderSequence([payload], { formatWeeklyShabbatLabel: () => 'Shabbat Nachamu' });
    await english.renderNext();
    assert.equal(english.document.getElementById('shabbatWeekName').hasAttribute('dir'), false);
});

test('refreshZmanimDisplay shows the omer row on an omer day and the hint otherwise', async () => {
    const { document, renderNext } = await renderSequence([
        { zmanim: {}, metadata: { omer_day: 12 } },
        { zmanim: {}, metadata: {} },
        { zmanim: {}, metadata: { omer_day: 13 } },
    ], { formatOmerLabel: (meta) => `Omer ${meta.omer_day}` });

    await renderNext();
    assert.equal(document.getElementById('omerCount').innerText, 'Omer 12');
    assert.equal(document.getElementById('omerRow').classList.contains('hidden'), false);
    assert.equal(document.getElementById('omerHint').classList.contains('hidden'), true);

    await renderNext();
    assert.equal(document.getElementById('omerRow').classList.contains('hidden'), true);
    assert.equal(document.getElementById('omerHint').classList.contains('hidden'), false);

    await renderNext();
    assert.equal(document.getElementById('omerRow').classList.contains('hidden'), false);
    assert.equal(document.getElementById('omerHint').classList.contains('hidden'), true);
});

test('refreshZmanimDisplay shows the translated Shabbat warning only while the API reports one', async () => {
    const { document, renderNext } = await renderSequence([
        { zmanim: {}, metadata: {} },
        { zmanim: {}, metadata: { shabbat_warning: 'Shabbat begins soon' } },
        { zmanim: {}, metadata: {} },
    ], { translateShabbatWarning: (text) => `T:${text}` });
    const warning = () => document.getElementById('zmanimWarning');

    await renderNext();
    assert.equal(warning().classList.contains('hidden'), true);

    await renderNext();
    assert.equal(warning().innerText, 'T:Shabbat begins soon');
    assert.equal(warning().classList.contains('hidden'), false);

    await renderNext();
    assert.equal(warning().classList.contains('hidden'), true);
});

test('timezoneLabel names a zone in the reader\'s language instead of its IANA ID', async () => {
    const { mod } = await loadZmanim();
    const { timezoneLabel } = mod.namespace;
    assert.equal(timezoneLabel('Asia/Jerusalem', 'en'), 'Israel Time');
    assert.equal(timezoneLabel('Asia/Jerusalem', 'he'), 'שעון ישראל');
    assert.equal(timezoneLabel('Not/A_Real_Zone', 'en'), 'A Real Zone');
    assert.equal(timezoneLabel('', 'en'), '');
});

test('refreshZmanimDisplay hands the location\'s Hebrew date to the header, and skips an empty one', async () => {
    const seen = [];
    const { renderNext } = await renderSequence([
        { zmanim: {}, metadata: { hebrew_date: '15 Tishrei 5787', timezone: 'Asia/Jerusalem' } },
        { zmanim: {}, metadata: { timezone: 'Asia/Jerusalem' } },
    ], { setHebrewDate: (value) => seen.push(value) });
    await renderNext();
    await renderNext();
    assert.deepEqual(seen, ['15 Tishrei 5787']);
});

test('after the timed retries run out, zmanim re-fetch once the network is back', async () => {
    const error = makeJsonResponse({ error: 'no data' });
    const ok = makeJsonResponse({ zmanim: {}, metadata: { location_label: 'Back Again' } });
    const fetchFn = makeSequenceFetch([error, error, error, ok]);
    const listeners = new Map();
    const on = (type, fn) => listeners.set(type, fn);
    const off = (type, fn) => { if (listeners.get(type) === fn) listeners.delete(type); };
    const window = { addEventListener: on, removeEventListener: off };
    const document = createFakeDocument();
    document.addEventListener = on;
    document.removeEventListener = off;
    const { mod, timer } = await loadZmanim({ fetch: fetchFn, window, document });
    const flush = () => new Promise((resolve) => setImmediate(resolve));

    await mod.namespace.fetchZmanimAPI(null, makeDeps());
    for (let i = 0; i < 2; i += 1) {
        timer.setTimeout.calls.shift().fn();
        await flush();
    }
    assert.equal(fetchFn.calls.length, 3, 'the initial fetch plus two timed retries');
    assert.equal(timer.setTimeout.calls.length, 0, 'no third timed retry');
    assert.equal(typeof listeners.get('online'), 'function');
    assert.equal(typeof listeners.get('visibilitychange'), 'function');

    listeners.get('online')();
    await flush();
    assert.equal(fetchFn.calls.length, 4);
    assert.equal(document.getElementById('zmanLoc').innerText, 'Back Again');
    assert.equal(document.getElementById('zmanimWarning').dataset.zmanimLoadError, undefined);
    assert.equal(listeners.has('online'), false, 'the listeners are one-shot');
    assert.equal(listeners.has('visibilitychange'), false);
});

// getZmanimLocation(): what the calendar's holiday card uses for clock times.
// Before the panel's first fetch it falls back to the saved city search.
test('getZmanimLocation falls back to the saved city search before the first fetch', async () => {
    const localStorage = createFakeLocalStorage();
    localStorage.setItem("Sh'elahLastLocation", JSON.stringify({ lat: 31.78, lon: 35.22 }));
    const { mod } = await loadZmanim({ localStorage });

    assert.deepEqual(mod.namespace.getZmanimLocation(), { lat: 31.78, lon: 35.22, label: '', timezone: '' });
});

test('getZmanimLocation treats a corrupt saved location as no location', async () => {
    const localStorage = createFakeLocalStorage();
    localStorage.setItem("Sh'elahLastLocation", '{not json');
    const { mod } = await loadZmanim({ localStorage });

    assert.equal(mod.namespace.getZmanimLocation(), null);
});

test('getZmanimLocation is null with nothing fetched or saved', async () => {
    const { mod } = await loadZmanim();

    assert.equal(mod.namespace.getZmanimLocation(), null);
});

test('getSunset: the location\'s sunset once zmanim load, null before and for a bad value', async () => {
    const sunsetIso = '2026-10-20T18:05:00.000Z';
    const data = { zmanim: { Sunset: '6:05 PM' }, metadata: { timezone: 'UTC', zmanim_iso: { Sunset: sunsetIso } } };
    const { mod } = await loadZmanim({ fetch: makeSequenceFetch([makeJsonResponse(data)]) });
    assert.equal(mod.namespace.getSunset(), null);
    await mod.namespace.fetchZmanimAPI(null, makeDeps());
    assert.equal(mod.namespace.getSunset().toISOString(), sunsetIso);

    const bad = { zmanim: {}, metadata: { zmanim_iso: { Sunset: 'not a time' } } };
    const other = await loadZmanim({ fetch: makeSequenceFetch([makeJsonResponse(bad)]) });
    await other.mod.namespace.fetchZmanimAPI(null, makeDeps());
    assert.equal(other.mod.namespace.getSunset(), null);
});

test('the countdown redraws only when its text changes, and ticks slowly while the tab is hidden', async () => {
    const nowMs = Date.now();
    // Thirty seconds past the hour, so the "3h 0m" label holds for the whole test instead of
    // flipping to "2h 59m" if a millisecond passes between the first draw and the second.
    const data = {
        zmanim: { Sunset: '7:45 PM' },
        metadata: { zmanim_iso: { Sunset: new Date(nowMs + 3 * 3600 * 1000 + 30 * 1000).toISOString() } },
    };
    const fetchFn = makeSequenceFetch([makeJsonResponse(data)]);
    const { mod, document, timer } = await loadZmanim({ fetch: fetchFn });
    await mod.namespace.fetchZmanimAPI(null, makeDeps());

    // More than an hour out the label reads "Xh Ym": a second later it is the same.
    const badge = document.getElementById('nextZmanBadge');
    let writes = 0;
    let html = badge.innerHTML;
    Object.defineProperty(badge, 'innerHTML', {
        get: () => html,
        set: (value) => { writes += 1; html = value; },
    });
    mod.namespace.startCountdown(makeDeps());
    mod.namespace.startCountdown(makeDeps());
    assert.equal(writes, 0, 'an unchanged label is not written again');

    document.hidden = true;
    mod.namespace.startCountdown(makeDeps());
    assert.equal(timer.setTimeout.calls.at(-1).delay, 30000);
    document.hidden = false;
    mod.namespace.startCountdown(makeDeps());
    assert.equal(timer.setTimeout.calls.at(-1).delay, 1000);
});

test('formatZmanClockDisplay follows the page language: Arabic marks, 24-hour for ru/fr/de/es', async () => {
    const document = createFakeDocument();
    document.documentElement = { lang: 'ar' };
    const { mod } = await loadZmanim({ document });
    const deps = makeDeps({ isHebrewMode: () => false });
    const fmt = (v) => mod.namespace.formatZmanClockDisplay(v, deps);

    assert.equal(fmt('11:03 PM'), '11:03 م');
    assert.equal(fmt('5:37 AM'), '5:37 ص');
    for (const lang of ['ru', 'fr', 'de', 'es']) {
        document.documentElement.lang = lang;
        assert.equal(fmt('11:03 PM'), '23:03', lang);
        assert.equal(fmt('12:05 AM'), '00:05', lang);
        assert.equal(fmt('12:30 PM'), '12:30', lang);
        assert.equal(fmt('5:37 AM'), '05:37', lang);
    }
    document.documentElement.lang = 'en';
    assert.equal(fmt('11:03 PM'), '11:03 PM');
    assert.equal(fmt('N/A'), 'N/A');
});

test('formatCountdownDuration uses the language\'s own units, not English h/m/s', async () => {
    const document = createFakeDocument();
    document.documentElement = { lang: 'ru' };
    const { mod } = await loadZmanim({ document });
    const deps = makeDeps({ isHebrewMode: () => false });
    for (const lang of ['ru', 'ar', 'fr', 'de', 'es']) {
        document.documentElement.lang = lang;
        const text = mod.namespace.formatCountdownDuration(9540 * 1000, deps);
        assert.match(text, /2.*39/, lang);
        // French, German and Spanish also write "h"; Russian and Arabic must not.
        if (['ru', 'ar'].includes(lang)) assert.doesNotMatch(text, /\d\s*[hms]\b/, lang);
    }
});

test('localizedHolidayName maps pyluach spellings to the catalog keys', async () => {
    const { mod } = await loadZmanim();
    const deps = makeDeps({ translateHolidayName: (name) => `T(${name})` });
    assert.equal(mod.namespace.localizedHolidayName('Chanuka', deps), 'T(Chanukah)');
    assert.equal(mod.namespace.localizedHolidayName('Succos', deps), 'T(Sukkot)');
    assert.equal(mod.namespace.localizedHolidayName('Purim', deps), 'T(Purim)');
    assert.equal(mod.namespace.localizedHolidayName('', deps), 'T(Regular Day)');
});

// installDailyPrewarm(): today's texts are fetched ahead for a visitor who stays.
async function prewarmPage({ slow = false, readyState = 'complete', controller = true } = {}) {
    const listeners = new Map();
    const timers = [];
    const posted = [];
    const window = {
        ShelahSlowNet: () => slow,
        addEventListener: (type, fn) => listeners.set(type, fn),
        removeEventListener: (type, fn) => { if (listeners.get(type) === fn) listeners.delete(type); },
        setTimeout: (fn, delay) => { timers.push({ fn, delay }); },
    };
    const worker = { postMessage: (message) => posted.push(message) };
    const navigator = {
        serviceWorker: { controller: controller ? worker : null, ready: Promise.resolve({ active: worker }) },
    };
    const fetchFn = makeRoutingFetch([
        [(url) => url === '/api/daily-study', makeJsonResponse({ daf_yomi: { ref: 'Berakhot 2a' } })],
        [() => true, makeJsonResponse({})],
    ]);
    const document = createFakeDocument();
    document.readyState = readyState;
    const { namespace } = await loadEsmModule(ZMANIM_PATH, {
        window, document, navigator, fetch: fetchFn, localStorage: createFakeLocalStorage(),
    });
    namespace.installDailyPrewarm();
    const fire = async (delay) => {
        for (const timer of timers.splice(0).filter((t) => t.delay === delay)) timer.fn();
        for (let i = 0; i < 6; i += 1) await new Promise((resolve) => setImmediate(resolve));
    };
    return { listeners, timers, posted, fetchFn, fire };
}

test('the day\'s texts are fetched ahead only after a first touch, and handed to the service worker', async () => {
    const page = await prewarmPage();
    assert.equal(page.fetchFn.calls.length, 0, 'nothing competes with the page load');
    page.listeners.get('pointerdown')();
    assert.equal(page.listeners.has('scroll'), false, 'the other wake listeners are gone');
    await page.fire(1000);
    assert.deepEqual(page.fetchFn.calls, ['/api/daily-study', '/api/text/Berakhot%202a?autotranslate=0']);
    assert.deepEqual(page.posted, [{ type: 'PREWARM_DAILY', refs: ['Berakhot 2a'] }]);
});

test('with no touch the fetch starts on its own later, once, after the page has loaded', async () => {
    const page = await prewarmPage({ readyState: 'loading', controller: false });
    assert.equal(page.timers.length, 0, 'waits for load');
    page.listeners.get('load')();
    await page.fire(12000);
    page.listeners.get('pointerdown')?.();
    await page.fire(1000);
    assert.equal(page.fetchFn.calls.filter((url) => url === '/api/daily-study').length, 1);
    assert.equal(page.posted.length, 1, 'a worker not yet in control gets the refs once it is ready');
});

test('on Data Saver or 2G nothing is fetched ahead', async () => {
    const page = await prewarmPage({ slow: true });
    assert.equal(page.listeners.size, 0);
    assert.equal(page.timers.length, 0);
    assert.equal(page.fetchFn.calls.length, 0);
});

test('the Retry button asks again at once and clears the error when it works', async () => {
    const fetchFn = makeSequenceFetch([
        makeJsonResponse({ error: 'no data' }),
        makeJsonResponse({ zmanim: {}, metadata: { location_label: 'Haifa' } }),
    ]);
    // The fake elements drop listeners: keep the button's click to press it.
    const document = createFakeDocument();
    const createElement = document.createElement;
    let press;
    document.createElement = (tag) => {
        const el = createElement(tag);
        el.addEventListener = (type, fn) => { if (type === 'click') press = fn; };
        return el;
    };
    const { mod, timer } = await loadZmanim({ fetch: fetchFn, document });
    const label = document.getElementById('zmanLoc');
    label.classList.add('sk-line');

    await mod.namespace.fetchZmanimAPI({ lat: 32.8, lon: 35 }, makeDeps());
    assert.equal(label.classList.contains('sk-line'), false, 'no endless shimmer on a failed first load');
    assert.equal(label.innerText, tFor('en')('zmanim.unavailable'));

    press();
    await new Promise((resolve) => setImmediate(resolve));
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(fetchFn.calls.length, 2);
    assert.equal(fetchFn.calls[1], fetchFn.calls[0], 'the same place is asked for');
    assert.equal(label.innerText, 'Haifa');
    assert.equal(document.getElementById('zmanimWarning').dataset.zmanimLoadError, undefined);
    assert.equal(timer.setTimeout.calls.some((call) => call.delay === 3000), false, 'the timed retry is cancelled');
});

test('a city the reader picks is kept and shown, with its zone named in the tooltip', async () => {
    const { mod, document, localStorage } = await loadZmanim();
    mod.namespace.setCurrentZmanimLocationLabel('Safed');
    mod.namespace.cacheZmanimLocation({ lat: 32.96, lon: 35.5 });
    assert.equal(document.getElementById('zmanLoc').innerText, 'Safed');
    assert.deepEqual(mod.namespace.getZmanimLocation(), { lat: 32.96, lon: 35.5, label: 'Safed', timezone: '' });
    assert.equal(localStorage.getItem("Sh'elahLastLocation"), JSON.stringify({ lat: 32.96, lon: 35.5 }));
});

test('installZmanim redraws the countdown as soon as a hidden tab is shown again', async () => {
    const soon = new Date(Date.now() + 3600 * 1000).toISOString();
    const fetchFn = makeSequenceFetch([makeJsonResponse({
        zmanim: { Sunset: '7:45 PM' }, metadata: { zmanim_iso: { Sunset: soon } },
    })]);
    const document = createFakeDocument();
    let visibility;
    document.addEventListener = (type, fn) => { if (type === 'visibilitychange') visibility = fn; };
    const { mod, timer } = await loadZmanim({ fetch: fetchFn, document });
    await mod.namespace.installZmanim(makeDeps());
    timer.setTimeout.calls.length = 0;

    document.hidden = true;
    visibility();
    assert.equal(timer.setTimeout.calls.length, 0, 'still hidden: nothing to redraw');
    document.hidden = false;
    visibility();
    assert.equal(timer.setTimeout.calls.length, 1);
});
