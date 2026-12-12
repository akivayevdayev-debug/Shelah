/**
 * Three page-level promises of shell.js: Hebrew verse blocks carry lang="he",
 * Speed Insights loads only after consent (with Web Analytics), and marked +
 * DOMPurify load on demand through window.ShelahLibs, with answers escaped
 * (never unsanitized) when they cannot load.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { openShellPage } = require('./helpers/shell_page');

const hasHebrewLangAncestor = (el) => Boolean(el.closest('[lang="he"]'));

test('every Hebrew block the reader renders has a lang="he" ancestor-or-self', async () => {
    const page = await openShellPage();
    try {
        const data = { lines: [{ he: 'בראשית ברא אלהים', en: 'In the beginning', segment: '1' }, { he: 'והארץ היתה תהו', en: '', segment: '2' }] };
        for (const layout of ['side-by-side', 'hebrew', 'interleaved', 'english']) {
            const html = page.call('renderTextRowsForPayload', data, layout);
            const host = page.document.createElement('div');
            host.innerHTML = html;
            const blocks = host.querySelectorAll('.source-he, .reader-text-he');
            if (layout !== 'english') assert.ok(blocks.length > 0, `${layout} renders Hebrew blocks`);
            blocks.forEach((el) => assert.ok(hasHebrewLangAncestor(el), `${layout}: Hebrew block lacks lang="he"`));
        }
        // Prayer Hebrew columns too.
        const prayer = page.call('prayerHtmlSingleLanguageMarkup', 'he', 'שמע ישראל');
        const host = page.document.createElement('div');
        host.innerHTML = prayer;
        host.querySelectorAll('.prayer-clean-he').forEach((el) => assert.ok(hasHebrewLangAncestor(el)));
        assert.ok(host.querySelector('.prayer-clean-he'));
    } finally {
        page.close();
    }
});

test('the parasha link wraps the Hebrew name in lang="he" outside Hebrew mode', async () => {
    const page = await openShellPage();
    try {
        const el = page.document.createElement('a');
        page.call('setHebrewAwareText', el, 'Bereshit · בראשית', 'בראשית');
        assert.equal(el.textContent, 'Bereshit · בראשית');
        assert.equal(el.querySelector('[lang="he"]').textContent, 'בראשית');
        page.call('setHebrewAwareText', el, 'Plain', '');
        assert.equal(el.textContent, 'Plain');
        assert.equal(el.children.length, 0);
    } finally {
        page.close();
    }
});

test('Speed Insights waits for the same consent as Web Analytics', async () => {
    const page = await openShellPage();
    try {
        assert.equal(page.document.querySelector('script[src*="speed-insights"]'), null, 'not in the page head');
        page.call('loadVercelAnalytics');
        assert.ok(page.document.querySelector('script[src="/_vercel/insights/script.js"]'));
        assert.ok(page.document.querySelector('script[src="/_vercel/speed-insights/script.js"]'));
        assert.equal(typeof page.window.si, 'function');
        page.call('loadVercelAnalytics');
        assert.equal(page.document.querySelectorAll('script[src*="speed-insights"]').length, 1, 'once');
    } finally {
        page.close();
    }
});

test('custom analytics events are sent only after the visitor accepts analytics', async () => {
    const page = await openShellPage();
    try {
        const w = page.window;
        const key = "Sh'elahAnalyticsConsent";
        w.va = undefined;
        w.vaq = undefined;
        w.localStorage.removeItem(key);
        w.ShelahAnalytics.track('ask', { surface: 'bar' });
        w.localStorage.setItem(key, 'denied');
        w.ShelahAnalytics.track('ask', { surface: 'bar' });
        assert.equal(w.vaq, undefined, 'nothing queued without consent');

        w.localStorage.setItem(key, 'granted');
        w.ShelahAnalytics.track('calendar_add', { method: 'subscribe', preset: 'essentials' });
        assert.equal(w.vaq.length, 1);
        assert.equal(JSON.stringify([...w.vaq[0]]), JSON.stringify(['event', { name: 'calendar_add', data: { method: 'subscribe', preset: 'essentials' } }]));
    } finally {
        page.close();
    }
});

test('ensureAnswerLibs asks the lazy loader for marked and DOMPurify before an answer renders', async () => {
    const page = await openShellPage();
    try {
        const loads = [];
        page.window.marked = undefined;
        page.window.DOMPurify = undefined;
        page.window.ShelahLibs = {
            load: async (name) => {
                loads.push(name);
                if (name === 'marked') page.window.marked = { parse: (text) => `<p>${text}</p>` };
                if (name === 'dompurify') page.window.DOMPurify = { sanitize: (html) => `[clean]${html}` };
                return true;
            },
        };
        const html = await page.window.renderAnswerMarkdownWhenReady('Shalom');
        assert.deepEqual(loads.sort(), ['dompurify', 'marked']);
        assert.equal(html, '[clean]<p>Shalom</p>');
    } finally {
        page.close();
    }
});

test('when DOMPurify cannot load the answer is escaped text, never raw HTML', async () => {
    const page = await openShellPage();
    try {
        page.window.marked = undefined;
        page.window.DOMPurify = undefined;
        page.window.ShelahLibs = {
            load: async (name) => {
                if (name === 'marked') page.window.marked = { parse: (text) => `<p>${text}</p>` };
                return name === 'marked';
            },
        };
        assert.equal(await page.window.ensureAnswerLibs(), false);
        const html = await page.window.renderAnswerMarkdownWhenReady('<img src=x onerror=alert(1)>');
        assert.equal(html, '&lt;img src=x onerror=alert(1)&gt;');
        // And with no loader at all.
        page.window.marked = undefined;
        page.window.ShelahLibs = undefined;
        assert.equal(await page.window.ensureAnswerLibs(), false);
        assert.equal(page.call('renderAnswerMarkdown', '<b>x</b>'), '&lt;b&gt;x&lt;/b&gt;');
    } finally {
        page.close();
    }
});
