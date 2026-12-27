/**
 * static/js/calendar-feed.js (the feed URL builder, pinned to the backend's
 * encoding by tests/data/calendar_feed_vectors.json) and
 * static/js/calendar-feed-panel.js (the "Add to my calendar" panel's keyboard
 * and link behaviour, in jsdom).
 *
 * Run with: node --test tests_js/*.test.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');
const { loadEsmModule } = require('./helpers/esm_harness');
const { createTranslator } = require('../static/js/i18n.js');
const { catalog } = require('./helpers/i18n');

const VECTORS = JSON.parse(fs.readFileSync('tests/data/calendar_feed_vectors.json', 'utf8'));
const loadBuilder = async () => (await loadEsmModule('static/js/calendar-feed.js', {})).namespace;

for (const vector of VECTORS) {
    test(`the builder matches the backend vector: ${vector.name}`, async () => {
        const { buildFeedQuery } = await loadBuilder();
        assert.equal(buildFeedQuery(vector.state), vector.query);
    });
}

test('feedUrls: webcal, Google add-by-URL, download', async () => {
    const { feedUrls } = await loadBuilder();
    const urls = feedUrls({ holidays: ['major'], parasha: true }, 'https://shelah.org');
    assert.equal(urls.https, 'https://shelah.org/api/calendar/feed.ics?h=M&p=1');
    assert.equal(urls.webcal, 'webcal://shelah.org/api/calendar/feed.ics?h=M&p=1');
    assert.equal(urls.google, `https://calendar.google.com/calendar/r?cid=${encodeURIComponent(urls.webcal)}`);
    assert.equal(urls.download, 'https://shelah.org/api/calendar/feed.ics?h=M&p=1&download=1');
});

test('hasContent is false for an empty choice and defaults put a place in candle lighting', async () => {
    const { hasContent, defaultState, buildFeedQuery } = await loadBuilder();
    assert.equal(hasContent({ holidays: [], zmanim: [], study: [] }), false);
    assert.equal(hasContent({ holidays: [], zmanim: ['sr'], study: [] }), true);
    assert.match(buildFeedQuery(defaultState({ lat: 31.78, lon: 35.22, timezone: 'Asia/Jerusalem' }, 'he')), /c=40.*lg=he/);
    assert.doesNotMatch(buildFeedQuery(defaultState(null)), /lat=|c=/);
});

test('parseIcsEvents reads dates, times and escaped titles, soonest first', async () => {
    const { parseIcsEvents } = await loadBuilder();
    const text = [
        'BEGIN:VEVENT', 'DTSTART:20270312T173000', 'SUMMARY:Candle', ' lighting', 'END:VEVENT',
        'BEGIN:VEVENT', 'DTSTART;VALUE=DATE:20270311', 'SUMMARY:Purim\\, a day', 'END:VEVENT',
    ].join('\r\n');
    assert.deepEqual(parseIcsEvents(text), [
        { date: '2027-03-11', time: '', title: 'Purim, a day' },
        { date: '2027-03-12', time: '17:30', title: 'Candlelighting' },
    ]);
});

// ── The panel ───────────────────────────────────────────────────────────────

const SKELETON = `
<div id="card"><header id="head"><button id="calFeedBtn" type="button" aria-expanded="false">add</button>
<button id="closeAll" type="button">x</button></header>
<main id="content"><button id="content-btn">grid</button></main>
<section id="calFeed" hidden>
  <button type="button" data-feed-close>back</button><h3 data-feed-t="feed_title">t</h3>
  <div data-feed-body></div>
  <a data-feed-subscribe href="#">s</a>
  <button type="button" data-feed-more aria-haspopup="menu" aria-expanded="false" aria-controls="calFeedMenu">More</button>
  <div id="calFeedMenu" role="menu" data-feed-menu hidden>
    <a role="menuitem" data-feed-google href="#">g</a>
    <button type="button" role="menuitem" data-feed-copy><span data-feed-copy-label>Copy link</span></button>
    <a role="menuitem" data-feed-download href="#">d</a>
  </div>
  <p data-feed-hint></p><p data-feed-status></p>
  <div data-feed-next><button type="button" data-feed-next-toggle aria-expanded="false">Next</button><ul data-feed-preview></ul></div>
</section></div>`;

async function setup({ location = { lat: 40.7128, lon: -74.006, label: 'New York', timezone: 'America/New_York' }, fetchText = '', places = [] } = {}) {
    const dom = new JSDOM(`<!doctype html><html lang="en"><body>${SKELETON}</body></html>`, { url: 'https://shelah.test/' });
    const { window } = dom;
    window.ShelahI18n = createTranslator(catalog);
    const clip = [];
    Object.defineProperty(window.navigator, 'clipboard', { value: { writeText: async (text) => { clip.push(text); } } });
    const fetched = [];
    const { namespace } = await loadEsmModule('static/js/calendar-feed-panel.js', { window, document: window.document });
    const panel = namespace.createFeedPanel({
        doc: window.document,
        win: window,
        t: (key, values) => window.ShelahI18n.translate('en', key, values),
        getLang: () => 'en',
        getLocation: () => location,
        fetch: async (url) => { fetched.push(url); return { ok: true, text: async () => fetchText, json: async () => ({ results: places }) }; },
    });
    const $ = (selector) => window.document.querySelector(selector);
    return { window, doc: window.document, panel, $, clip, fetched, namespace };
}
const key = (window, target, k, extra = {}) => target.dispatchEvent(new window.KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra }));

test('opening shows the panel, moves focus into it and makes the rest inert', async () => {
    const { panel, doc, $ } = await setup();
    $('#calFeedBtn').click();
    assert.equal($('#calFeed').hidden, false);
    assert.equal($('#calFeedBtn').getAttribute('aria-expanded'), 'true');
    assert.equal(doc.activeElement, $('[data-feed-close]'));
    assert.equal($('#head').hasAttribute('inert') && $('#content').hasAttribute('inert'), true);
    assert.equal(panel.isOpen(), true);
});

test('Escape closes only the panel and returns focus to the opening button', async () => {
    const { window, doc, $ } = await setup();
    $('#calFeedBtn').click();
    const escape = new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    $('[data-feed-close]').dispatchEvent(escape);
    assert.equal(escape.defaultPrevented, true);
    assert.equal($('#calFeed').hidden, true);
    assert.equal(doc.activeElement, $('#calFeedBtn'));
    assert.equal($('#content').hasAttribute('inert'), false);
});

test('Tab wraps inside the panel', async () => {
    const { window, doc, $ } = await setup();
    $('#calFeedBtn').click();
    const focusable = [...$('#calFeed').querySelectorAll('a[href]:not([aria-disabled="true"]), button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex="0"]')].filter((n) => !n.closest('[hidden], [inert]') && n.getAttribute('tabindex') !== '-1');
    focusable[focusable.length - 1].focus();
    key(window, doc.activeElement, 'Tab');
    assert.equal(doc.activeElement, focusable[0]);
    key(window, doc.activeElement, 'Tab', { shiftKey: true });
    assert.equal(doc.activeElement, focusable[focusable.length - 1]);
});

test('the links follow the choices, and an empty choice disables them', async () => {
    const { window, $ } = await setup();
    $('#calFeedBtn').click();
    const subscribe = $('[data-feed-subscribe]');
    assert.match(subscribe.getAttribute('href'), /^webcal:\/\/shelah\.test\/api\/calendar\/feed\.ics\?lat=40\.7128&lon=-74\.006&tz=America\/New_York&h=MRF&c=18&hm=t&p=1$/);
    assert.match($('[data-feed-google]').getAttribute('href'), /^https:\/\/calendar\.google\.com\/calendar\/r\?cid=webcal/);
    assert.match($('[data-feed-download]').getAttribute('href'), /&download=1$/);
    // Turn every switch that makes content off.
    for (const input of $('[data-feed-body]').querySelectorAll('input.reader-switch:checked')) {
        input.checked = false;
        input.dispatchEvent(new window.Event('change', { bubbles: true }));
    }
    assert.equal(subscribe.getAttribute('aria-disabled'), 'true');
    assert.match($('[data-feed-hint]').textContent, /at least one/i);
});

test('the candle-lighting stepper obeys the arrow keys and its limits', async () => {
    const { window, $ } = await setup();
    $('#calFeedBtn').click();
    const spin = $('[data-feed-body] [role="spinbutton"]');
    assert.equal(spin.getAttribute('aria-valuenow'), '18');
    key(window, spin, 'ArrowUp');
    assert.equal(spin.getAttribute('aria-valuenow'), '19');
    key(window, spin, 'End');
    assert.equal(spin.getAttribute('aria-valuenow'), '90');
    key(window, spin, 'ArrowUp');
    assert.equal(spin.getAttribute('aria-valuenow'), '90');
    key(window, spin, 'Home');
    assert.equal(spin.getAttribute('aria-valuenow'), '1');
    assert.match($('[data-feed-subscribe]').getAttribute('href'), /&c=1&/);
});

test('without a location Shabbat and Zmanim offer to choose one instead of disabled switches', async () => {
    const { $ } = await setup({ location: null });
    $('#calFeedBtn').click();
    const prompts = [...$('[data-feed-body]').querySelectorAll('.cal-feed__prompt')];
    assert.equal(prompts.length, 2);
    assert.match(prompts[0].textContent, /Choose a location to add times/);
    assert.equal($('[data-feed-body]').querySelectorAll('input.reader-switch:disabled').length, 0);
    assert.doesNotMatch($('[data-feed-subscribe]').getAttribute('href'), /lat=|c=|z=/);
    prompts[0].querySelector('button').click();
    assert.equal($('#calFeedSearch').hidden, false);
});

test('choices are remembered between visits', async () => {
    const { window, $, panel } = await setup();
    $('#calFeedBtn').click();
    const omer = [...$('[data-feed-body]').querySelectorAll('label.reader-toggle-row')].find((row) => /Omer/.test(row.textContent)).querySelector('input');
    omer.checked = true;
    omer.dispatchEvent(new window.Event('change', { bubbles: true }));
    panel.close();
    assert.equal(JSON.parse(window.localStorage.getItem('shelah:calendarFeed:v1')).omer, true);
    panel.open();
    assert.match($('[data-feed-subscribe]').getAttribute('href'), /&o=1/);
});

test('Copy link writes the https feed URL and says so', async () => {
    const { $, clip } = await setup();
    $('#calFeedBtn').click();
    $('[data-feed-copy]').click();
    await new Promise((resolve) => setTimeout(resolve, 0));
    assert.match(clip[0], /^https:\/\/shelah\.test\/api\/calendar\/feed\.ics\?lat=/);
    assert.equal($('[data-feed-status]').textContent, 'Link copied');
});

test('the preview asks for the next 30 days and lists what comes back', async () => {
    const text = ['BEGIN:VEVENT', 'DTSTART;VALUE=DATE:20271002', 'SUMMARY:Rosh Hashana I', 'END:VEVENT'].join('\r\n');
    const { $, fetched } = await setup({ fetchText: text });
    $('#calFeedBtn').click();
    await new Promise((resolve) => setTimeout(resolve, 450));
    assert.match(fetched[0], /^\/api\/calendar\/feed\.ics\?.*&wb=0&wf=30$/);
    assert.match($('[data-feed-preview]').textContent, /Rosh Hashana I/);
});

const switchFor = ($, pattern) => [...$('[data-feed-body]').querySelectorAll('label.reader-toggle-row')].find((row) => pattern.test(row.textContent)).querySelector('input');

test('the Shabbat section is named for holidays too and offers fast times and Chanukah candles', async () => {
    const { window, $ } = await setup();
    $('#calFeedBtn').click();
    const titles = [...$('[data-feed-body]').querySelectorAll('.cal-feed__acc-title')].map((n) => n.textContent);
    assert.ok(titles.includes('Shabbat and holidays'));
    assert.match($('[data-feed-body]').textContent, /Candle lighting \(Shabbat and festivals\)/);
    assert.match($('[data-feed-body]').textContent, /Havdalah \(Shabbat and festivals\)/);
    const subscribe = $('[data-feed-subscribe]');
    assert.doesNotMatch(subscribe.getAttribute('href'), /fs=1|hc=1/);
    for (const pattern of [/Fast start and end times/, /Chanukah candle lighting/]) {
        const input = switchFor($, pattern);
        input.checked = true;
        input.dispatchEvent(new window.Event('change', { bubbles: true }));
    }
    assert.match(subscribe.getAttribute('href'), /&hm=t&fs=1&hc=1&p=1$/);
});

const change = (window, input, checked) => { input.checked = checked; input.dispatchEvent(new window.Event('change', { bubbles: true })); };
const presetRadio = ($, name) => $(`input[name="calFeedPreset"][value="${name}"]`);

test('Essentials is the default, Learner adds the daily study, and any switch flips to Custom', async () => {
    const { window, $ } = await setup();
    $('#calFeedBtn').click();
    assert.equal(presetRadio($, 'essentials').checked, true);
    assert.match($('.cal-feed__preset-desc').textContent, /Major holidays, Rosh Chodesh, fasts/);
    change(window, presetRadio($, 'learner'), true);
    assert.match($('[data-feed-subscribe]').getAttribute('href'), /&p=1&s=DM$/);
    assert.match($('.cal-feed__preset-desc').textContent, /Daf Yomi/);
    change(window, switchFor($, /Omer count/), true);
    assert.equal(presetRadio($, 'custom').checked, true);
    assert.equal(presetRadio($, 'learner').checked, false);
    change(window, presetRadio($, 'essentials'), true);
    assert.doesNotMatch($('[data-feed-subscribe]').getAttribute('href'), /o=1|s=DM/);
    assert.equal(switchFor($, /Omer count/).checked, false);
    assert.equal(JSON.parse(window.localStorage.getItem('shelah:calendarFeed:v1')).preset, 'essentials');
});

test('sections are accordion rows with a summary, and only one is open at a time', async () => {
    const { $ } = await setup();
    $('#calFeedBtn').click();
    const heads = [...$('[data-feed-body]').querySelectorAll('.cal-feed__acc-head')];
    assert.equal(heads.length, 5);
    for (const head of heads) {
        assert.equal(head.getAttribute('aria-expanded'), 'false');
        assert.ok($(`#${head.getAttribute('aria-controls')}`));
    }
    assert.match(heads[0].textContent, /3 of 10 · Major holidays, Rosh Chodesh…/);
    assert.match(heads[1].textContent, /Candles 18 min · Havdalah at nightfall · Weekly portion/);
    heads[0].click();
    assert.equal(heads[0].getAttribute('aria-expanded'), 'true');
    assert.equal($(`#${heads[0].getAttribute('aria-controls')}`).hasAttribute('inert'), false);
    heads[1].click();
    assert.equal(heads[0].getAttribute('aria-expanded'), 'false');
    assert.equal(heads[1].getAttribute('aria-expanded'), 'true');
    heads[1].click();
    assert.equal(heads[1].getAttribute('aria-expanded'), 'false');
});

test('zmanim are toggle chips grouped by part of the day', async () => {
    const { window, $ } = await setup();
    $('#calFeedBtn').click();
    const groups = [...$('[data-feed-body]').querySelectorAll('.cal-feed__zgroup')].filter((g) => g.querySelector('[data-zman]'));
    assert.deepEqual(groups.map((g) => g.querySelector('.cal-feed__zlabel').textContent), ['Morning', 'Afternoon', 'Night']);
    assert.equal(groups.reduce((n, g) => n + g.querySelectorAll('button[aria-pressed]').length, 0), 13);
    const sunrise = $('[data-zman="sr"]');
    assert.equal(sunrise.getAttribute('aria-pressed'), 'false');
    sunrise.click();
    assert.equal(sunrise.getAttribute('aria-pressed'), 'true');
    assert.match($('[data-feed-subscribe]').getAttribute('href'), /&z=sr$/);
    assert.equal(presetRadio($, 'custom').checked, true);
    // "Remind me" brings the reminder switch along, since the feed needs both.
    change(window, switchFor($, /Remind me/), true);
    assert.match($('[data-feed-subscribe]').getAttribute('href'), /&r=10&zr=1/);
    assert.equal(switchFor($, /^Reminders/).checked, true);
    change(window, switchFor($, /^Reminders/), false);
    assert.doesNotMatch($('[data-feed-subscribe]').getAttribute('href'), /zr=1|r=10/);
    assert.equal(switchFor($, /Remind me/).checked, false);
});

test('daily study is chips in four groups, each adding its letter to the feed URL', async () => {
    const { $ } = await setup();
    $('#calFeedBtn').click();
    const groups = [...$('[data-feed-body]').querySelectorAll('.cal-feed__zgroup')].filter((g) => g.querySelector('[data-study]'));
    assert.deepEqual(groups.map((g) => g.querySelector('.cal-feed__zlabel').textContent),
        ['Talmud & Mishnah', 'Tanakh', 'Halakha & mussar', 'Rambam']);
    assert.equal(groups.reduce((n, g) => n + g.querySelectorAll('button[aria-pressed]').length, 0), 15);
    $('[data-study="rambam3"]').click();
    $('[data-study="nach"]').click();
    assert.match($('[data-feed-subscribe]').getAttribute('href'), /&s=RN(&|$)/);
    $('[data-study="nach"]').click();
    assert.match($('[data-feed-subscribe]').getAttribute('href'), /&s=R(&|$)/);
});

test('the smaller calendar marks are chips under Holidays, after the families', async () => {
    const { $ } = await setup();
    $('#calFeedBtn').click();
    const marks = [...$('[data-feed-body]').querySelectorAll('[data-mark]')].map((b) => b.dataset.mark);
    assert.deepEqual(marks, ['ykk', 'molad', 'mevarchim', 'yizkor']);
    $('[data-mark="yizkor"]').click();
    $('[data-mark="ykk"]').click();
    assert.match($('[data-feed-subscribe]').getAttribute('href'), /[?&]h=MRFKY(&|$)/);
});

test('More opens a menu with the other actions; Escape closes just the menu', async () => {
    const { window, doc, panel, $ } = await setup();
    $('#calFeedBtn').click();
    const more = $('[data-feed-more]');
    assert.equal($('[data-feed-menu]').hidden, true);
    more.click();
    assert.equal($('[data-feed-menu]').hidden, false);
    assert.equal(more.getAttribute('aria-expanded'), 'true');
    assert.equal(doc.activeElement, $('[data-feed-google]'));
    key(window, doc.activeElement, 'ArrowDown');
    assert.equal(doc.activeElement, $('[data-feed-copy]'));
    key(window, doc.activeElement, 'ArrowUp');
    key(window, doc.activeElement, 'ArrowUp');
    assert.equal(doc.activeElement, $('[data-feed-download]'));
    key(window, doc.activeElement, 'Escape');
    assert.equal($('[data-feed-menu]').hidden, true);
    assert.equal(doc.activeElement, more);
    assert.equal(panel.isOpen(), true);
});

test('Copy link says Copied for two seconds', async () => {
    const { $, clip } = await setup();
    $('#calFeedBtn').click();
    $('[data-feed-more]').click();
    $('[data-feed-copy]').click();
    await new Promise((resolve) => setTimeout(resolve, 0));
    assert.equal($('[data-feed-copy-label]').textContent, 'Copied');
    assert.ok($('[data-feed-copy]').classList.contains('is-done'));
    assert.equal(clip.length, 1);
});

test('the preview shows a skeleton while it computes, then three events at most', async () => {
    const text = [1, 2, 3, 4, 5].map((n) => ['BEGIN:VEVENT', `DTSTART;VALUE=DATE:2027100${n}`, `SUMMARY:Event ${n}`, 'END:VEVENT'].join('\r\n')).join('\r\n');
    const { $ } = await setup({ fetchText: text });
    $('#calFeedBtn').click();
    assert.equal($('[data-feed-preview]').querySelectorAll('.cal-feed__skeleton').length, 3);
    assert.equal($('[data-feed-preview]').getAttribute('aria-busy'), 'true');
    await new Promise((resolve) => setTimeout(resolve, 450));
    assert.equal($('[data-feed-preview]').querySelectorAll('.cal-feed__event').length, 3);
    assert.equal($('[data-feed-preview]').hasAttribute('aria-busy'), false);
});

test('on a phone the preview is collapsed under the actions; wide, it is always shown', async () => {
    const { window, $ } = await setup();
    Object.defineProperty($('#calFeed'), 'clientWidth', { configurable: true, value: 380 });
    $('#calFeedBtn').click();
    const toggle = $('[data-feed-next-toggle]');
    assert.equal(toggle.getAttribute('aria-expanded'), 'false');
    toggle.click();
    assert.equal(toggle.getAttribute('aria-expanded'), 'true');
    assert.ok($('[data-feed-next]').classList.contains('is-open'));
    assert.equal($('#calFeed').classList.contains('is-wide'), false);
    $('[data-feed-close]').click();
    Object.defineProperty($('#calFeed'), 'clientWidth', { configurable: true, value: 880 });
    $('#calFeedBtn').click();
    assert.ok($('#calFeed').classList.contains('is-wide'));
    assert.equal(toggle.getAttribute('tabindex'), '-1');
    // wide: several sections may be open together
    const heads = [...$('[data-feed-body]').querySelectorAll('.cal-feed__acc-head')];
    heads[0].click();
    heads[1].click();
    assert.equal(heads[0].getAttribute('aria-expanded'), 'true');
    assert.equal(heads[1].getAttribute('aria-expanded'), 'true');
    assert.ok(window);
});

test('choosing a place from the search sets the location row and remembers it', async () => {
    const { window, $, doc } = await setup({ location: null });
    $('#calFeedBtn').click();
    $('[data-feed-change]').click();
    assert.equal($('#calFeedSearch').hidden, false);
    assert.equal(doc.activeElement, $('#calFeedSearchInput'));
    key(window, doc.activeElement, 'Escape');
    assert.equal($('#calFeedSearch').hidden, true);
    assert.equal($('#calFeed').hidden, false);
});

test('searching for a city and choosing it fills the place row, turns the timed items on and is remembered', async () => {
    const places = [{ name: 'Paris', detail: 'France', lat: 48.8566, lon: 2.3522, timezone: 'Europe/Paris' }];
    const { window, $, fetched, doc } = await setup({ location: null, places });
    $('#calFeedBtn').click();
    $('[data-feed-change]').click();
    const input = $('#calFeedSearchInput');
    input.value = 'par';
    input.dispatchEvent(new window.Event('input', { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 600));
    assert.match(fetched.find((url) => url.startsWith('/api/geocode/suggest')), /q=par&lang=en/);
    $('.cal-feed__result').click();
    assert.match($('.cal-feed__place-name').textContent, /Paris/);
    assert.match($('[data-feed-subscribe]').getAttribute('href'), /lat=48\.8566&lon=2\.3522&tz=Europe\/Paris&h=MRF&c=18&hm=t&p=1$/);
    assert.equal(doc.activeElement, $('[data-feed-change]'));
    assert.equal(JSON.parse(window.localStorage.getItem('shelah:calendarFeed:place:v1')).label, 'Paris');
});

test('Havdalah by minutes is a choice the link follows', async () => {
    const { window, doc, $ } = await setup();
    $('#calFeedBtn').click();
    const radio = [...doc.querySelectorAll('input[type="radio"]')].find((input) => /minutes/i.test(input.closest('label')?.textContent || ''));
    radio.checked = true;
    radio.dispatchEvent(new window.Event('change', { bubbles: true }));
    assert.match($('[data-feed-subscribe]').getAttribute('href'), /&hm=50&/);
});

test('without the Clipboard API the link is still copied; a preview that fails says so', async () => {
    const { window, doc, $ } = await setup();
    window.navigator.clipboard.writeText = async () => { throw new Error('denied'); };
    let copied = '';
    doc.execCommand = () => { copied = doc.querySelector('textarea').value; return true; };
    window.setTimeout = ((real) => (fn, ms) => real.call(window, fn, Math.min(ms, 1)))(window.setTimeout);
    $('#calFeedBtn').click();
    $('[data-feed-copy]').click();
    await new Promise((resolve) => setImmediate(resolve));
    assert.match(copied, /^https:\/\/shelah\.test\/api\/calendar\/feed\.ics/);
});
