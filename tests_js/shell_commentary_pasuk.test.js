/**
 * The commentary of one verse: pressing a verse selects it and opens its
 * commentary, the header steps through the verses, only the commentators with
 * something to read are listed, the last one read opens first, a chip jumps to
 * its card, and nothing is fetched until a verse is asked for. Boots the real
 * home page in jsdom (tests_js/helpers/shell_page.js).
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { openShellPage } = require('./helpers/shell_page');
const { GENESIS_1, textPayload } = require('./helpers/shell_data');

const links = (verse) => ({
    links: {
        Commentary: [
            { ref: `Rashi on Genesis 1:${verse}`, collectiveTitle: { en: 'Rashi', he: 'רש״י' } },
            { ref: `Ramban on Genesis 1:${verse}`, collectiveTitle: { en: 'Ramban', he: 'רמב״ן' } },
        ],
        Targum: [{ ref: `Onkelos Genesis 1:${verse}`, collectiveTitle: { en: 'Onkelos Genesis' } }],
    },
});
const commentary = (ref, he, en) => textPayload(ref, [['1', he, en]], { categories: ['Tanakh', 'Commentary'] });
const text = (name, verse, en = `${name} says ${verse}`) => [`/api/text/${encodeURIComponent(`${name} on Genesis 1:${verse}`)}`,
    commentary(`${name} on Genesis 1:${verse}`, 'עברית', en)];

function routesFor(verses = [1, 2, 3], extra = {}) {
    const routes = { '/api/text/Genesis%201': GENESIS_1 };
    for (const verse of verses) {
        routes[`/api/sidebar/Genesis%201%3A${verse}?stage=links`] = links(verse);
        routes[`/api/sidebar/Genesis%201%3A${verse}?stage=texts`] = { texts: {} };
        for (const name of ['Rashi', 'Ramban', 'Onkelos Genesis']) {
            const ref = name === 'Onkelos Genesis' ? `${name} 1:${verse}` : `${name} on Genesis 1:${verse}`;
            routes[`/api/text/${encodeURIComponent(ref)}`] = commentary(ref, 'עברית', `${name} says ${verse}`);
        }
    }
    return { ...routes, ...extra };
}

async function readGenesis(routes, pageOptions = {}) {
    const page = await openShellPage({ fetch: routes, ...pageOptions });
    await page.eval(`readText('Genesis 1', { skipNavigationGrid: true })`);
    await page.settle();
    page.takeCalls();
    return page;
}

const verseRow = (page, verse) => page.$(`#readerSources .segment-row[data-segment="${verse}"]`);
const tap = async (page, verse) => {
    page.click(`#readerSources .segment-row[data-segment="${verse}"] .source-en p`);
    await page.settle(12);
};
const title = (page) => page.$('#selectionInsightsBody .cm-title')?.textContent;
const asked = (page, part) => page.calls.map((call) => call.url).filter((url) => url.includes(part));

test('pressing a verse selects it and opens its commentary, with the verse named in the header', async () => {
    const page = await readGenesis(routesFor());
    try {
        await tap(page, 2);
        assert.equal(page.$('#selectionInsights').classList.contains('hidden'), false);
        assert.equal(title(page), 'Genesis 1:2');
        assert.ok(verseRow(page, 2).classList.contains('commentary-selected'));
        assert.equal(page.$$('.segment-row.commentary-selected').length, 1);
        assert.equal(page.eval('selectionCommentaryState.pinned'), true);
        assert.match(page.$('#selectionInsightsBody .cm-count').textContent, /3 commentaries on this verse/);
        assert.doesNotMatch(page.$('#selectionInsightsBody').textContent, /Linked Commentaries|Selected Passage|in the sidebar/);
        assert.deepEqual(asked(page, 'stage=links').filter((url) => url.includes('1%3A1')), [], 'only the verse that was pressed');
    } finally {
        page.close();
    }
});

test('on a phone the same press raises the bottom sheet', async () => {
    const page = await readGenesis(routesFor());
    try {
        page.media.set('(max-width: 1023px)', true);
        await tap(page, 1);
        await new Promise((resolve) => setTimeout(resolve, 150));
        await page.settle(12);
        assert.equal(page.$('#rightSidebar').classList.contains('mobile-open'), true);
        assert.equal(title(page), 'Genesis 1:1');
    } finally {
        page.close();
    }
});

test('a press on a link or button, or with text selected, opens nothing', async () => {
    const page = await readGenesis(routesFor());
    try {
        const row = verseRow(page, 1);
        const button = page.document.createElement('button');
        row.appendChild(button);
        page.click(button);
        await page.settle(12);
        assert.equal(page.$('#selectionInsights').classList.contains('hidden'), true);
        assert.deepEqual(asked(page, 'stage='), []);
    } finally {
        page.close();
    }
});

test('nothing is fetched while reading; the first press asks for that verse only', async () => {
    const page = await readGenesis(routesFor());
    try {
        await page.settle(30);
        assert.deepEqual(asked(page, '/api/sidebar/'), [], 'opening a chapter fetches no commentary');
        await tap(page, 2);
        const sidebar = asked(page, '/api/sidebar/');
        assert.ok(sidebar.some((url) => url.endsWith('1%3A2?stage=links')));
        assert.ok(sidebar.some((url) => url.endsWith('1%3A2?stage=texts')), 'texts once the sheet is open');
        assert.equal(sidebar.some((url) => url.includes('1%3A1')), false);
    } finally {
        page.close();
    }
});

test('next and previous step through the verses without closing the panel', async () => {
    const page = await readGenesis(routesFor());
    try {
        await tap(page, 1);
        assert.equal(page.$('[data-cm-action="prev"]').disabled, true, 'nothing before the first verse');
        page.$('[data-cm-action="next"]').focus();
        page.click('[data-cm-action="next"]');
        await page.settle(12);
        assert.equal(title(page), 'Genesis 1:2');
        assert.ok(verseRow(page, 2).classList.contains('commentary-selected'));
        assert.equal(verseRow(page, 1).classList.contains('commentary-selected'), false);
        assert.equal(page.document.activeElement?.getAttribute('data-cm-action'), 'next', 'focus stays on the button');
        assert.equal(page.$('#selectionInsights').classList.contains('hidden'), false);

        page.click('[data-cm-action="next"]');
        await page.settle(12);
        assert.equal(title(page), 'Genesis 1:3');
        assert.equal(page.$('[data-cm-action="next"]').disabled, true, 'nothing after the last one');
        page.click('[data-cm-action="prev"]');
        await page.settle(12);
        assert.equal(title(page), 'Genesis 1:2');
        assert.ok(page.$('[data-cm-action="prev"]').getAttribute('aria-label'));
        assert.ok(page.$('[data-cm-action="next"]').getAttribute('aria-label'));
    } finally {
        page.close();
    }
});

test('only commentators with something to read on this verse are listed', async () => {
    const empty = commentary('Ramban on Genesis 1:1', '', '');
    const page = await readGenesis(routesFor([1], { '/api/text/Ramban%20on%20Genesis%201%3A1': empty }));
    try {
        await tap(page, 1);
        await page.settle(20);
        assert.deepEqual(page.$$('#selectionInsightsBody .cm-chip').map((chip) => chip.textContent), ['Rashi', 'Onkelos']);
        assert.equal(page.$$('#selectionInsightsBody .cm-card').length, 2);
        assert.match(page.$('#selectionInsightsBody .cm-count').textContent, /2 commentaries on this verse/);
    } finally {
        page.close();
    }
});

test('chips list the classic commentators, then the Targum', async () => {
    const page = await readGenesis(routesFor([1]));
    try {
        await tap(page, 1);
        assert.deepEqual(page.$$('#selectionInsightsBody .cm-chip').map((chip) => chip.textContent), ['Rashi', 'Ramban', 'Onkelos']);
        assert.ok(page.$('#selectionInsightsBody .cm-chips').getAttribute('aria-label'));
    } finally {
        page.close();
    }
});

test('Rashi opens in full the first time; the others are previews with Read more', async () => {
    const page = await readGenesis(routesFor([1]));
    try {
        await tap(page, 1);
        await page.settle(20);
        const cards = page.$$('#selectionInsightsBody .cm-card');
        assert.equal(cards[0].dataset.cmKey, 'rashi');
        assert.equal(cards[0].dataset.cmState, 'expanded');
        assert.match(cards[0].textContent, /Rashi says 1/);
        assert.equal(cards[1].dataset.cmState, 'preview');
        assert.equal(page.$('.cm-chip[data-cm-key="rashi"]').getAttribute('aria-pressed'), 'true');
        assert.equal(page.$('.cm-chip[data-cm-key="ramban"]').getAttribute('aria-pressed'), 'false');
    } finally {
        page.close();
    }
});

test('the commentator read last opens first next time, and a chip remembers its choice', async () => {
    const page = await readGenesis(routesFor([1, 2]), { storage: { shelahLastCommentator: 'ramban' } });
    try {
        await tap(page, 1);
        await page.settle(20);
        assert.equal(page.$$('#selectionInsightsBody .cm-card')[0].dataset.cmKey, 'ramban');
        assert.equal(page.$('.cm-chip[data-cm-key="ramban"]').getAttribute('aria-pressed'), 'true');

        page.click('.cm-chip[data-cm-key="rashi"]');
        await page.settle(12);
        assert.equal(page.window.localStorage.getItem('shelahCommentaryHintSeen'), '1');
        assert.equal(page.window.localStorage.getItem('shelahLastCommentator'), 'rashi');

        page.click('[data-cm-action="next"]');
        await page.settle(20);
        assert.equal(page.$$('#selectionInsightsBody .cm-card')[0].dataset.cmKey, 'rashi', 'the next verse opens on Rashi');
    } finally {
        page.close();
    }
});

test('a chip expands its card, folds the old one and scrolls the feed to it', async () => {
    const page = await readGenesis(routesFor([1]));
    try {
        await tap(page, 1);
        await page.settle(20);
        const scrolls = [];
        const card = page.$('.cm-card[data-cm-key="onkelos"]');
        card.scrollIntoView = (options) => scrolls.push(options);
        page.click('.cm-chip[data-cm-key="onkelos"]');
        await page.settle(20);
        assert.equal(card.dataset.cmState, 'expanded');
        assert.equal(page.$('.cm-card[data-cm-key="rashi"]').dataset.cmState, 'preview');
        assert.equal(page.$('.cm-chip[data-cm-key="onkelos"]').getAttribute('aria-pressed'), 'true');
        assert.equal(scrolls.length, 1);
        assert.equal(scrolls[0].block, 'start');
        assert.match(card.textContent, /Onkelos Genesis says 1/);
    } finally {
        page.close();
    }
});

test('arrow keys move between the chips, Home and End go to the ends', async () => {
    const page = await readGenesis(routesFor([1]));
    try {
        await tap(page, 1);
        const chips = page.$$('#selectionInsightsBody .cm-chip');
        chips[0].focus();
        page.key(chips[0], 'ArrowRight');
        assert.equal(page.document.activeElement, chips[1]);
        assert.equal(chips[1].tabIndex, 0);
        assert.equal(chips[0].tabIndex, -1);
        page.key(chips[1], 'End');
        assert.equal(page.document.activeElement, chips[2]);
        page.key(chips[2], 'ArrowLeft');
        assert.equal(page.document.activeElement, chips[1]);
        page.key(chips[1], 'Home');
        assert.equal(page.document.activeElement, chips[0]);
    } finally {
        page.close();
    }
});

test('Read more opens a preview in place and Show less folds it back', async () => {
    const page = await readGenesis(routesFor([1]));
    try {
        await tap(page, 1);
        await page.settle(20);
        const card = page.$('.cm-card[data-cm-key="ramban"]');
        const more = card.querySelector('[data-cm-action="more"]');
        assert.equal(more.hidden, false);
        assert.equal(more.getAttribute('aria-expanded'), 'false');
        page.click(more);
        await page.settle(12);
        assert.equal(card.dataset.cmState, 'expanded');
        assert.equal(page.$('.cm-card[data-cm-key="rashi"]').dataset.cmState, 'preview');
    } finally {
        page.close();
    }
});

test('a verse with nothing linked still has its header, so the reader can step on', async () => {
    const routes = routesFor([1, 2]);
    routes['/api/sidebar/Genesis%201%3A1?stage=links'] = { links: {} };
    const page = await readGenesis(routes);
    try {
        await tap(page, 1);
        await page.settle(12);
        assert.equal(title(page), 'Genesis 1:1');
        assert.ok(page.$('[data-cm-action="next"]'));
        page.click('[data-cm-action="next"]');
        await page.settle(20);
        assert.equal(title(page), 'Genesis 1:2');
        assert.equal(page.$$('#selectionInsightsBody .cm-card').length, 3);
    } finally {
        page.close();
    }
});

test('closing the panel puts focus back on the verse and clears its mark', async () => {
    const page = await readGenesis(routesFor());
    try {
        await tap(page, 2);
        page.click('#hideRightSidebarBtn');
        assert.equal(page.document.activeElement, verseRow(page, 2));
        assert.equal(page.$$('.segment-row.commentary-selected').length, 0);
    } finally {
        page.close();
    }
});

test('the old list of every commentator waits under More commentaries', async () => {
    const routes = routesFor([1]);
    routes['/api/sidebar/Genesis%201%3A1?stage=links'] = {
        links: { Commentary: [...links(1).links.Commentary, { ref: 'Obscure Work on Genesis 1:1', collectiveTitle: { en: 'Obscure Work' } }] },
    };
    const page = await readGenesis(routes);
    try {
        await tap(page, 1);
        const more = page.$('#selectionInsightsBody .cm-more');
        assert.ok(more);
        assert.match(more.textContent, /More commentaries/);
        assert.equal(more.querySelector('[data-commentary-ref]').dataset.commentaryRef, 'Obscure Work on Genesis 1:1');
        assert.equal(page.$$('#selectionInsightsBody .cm-chip').length, 2, 'no chip for it');
    } finally {
        page.close();
    }
});

// ── Long lists and slow or failing translations ────────────────────────────

const MANY = ['Rashi', 'Ramban', 'Ibn Ezra', 'Sforno', 'Rashbam', 'Kli Yakar', 'Radak'];
const manyUrl = (name) => `/api/text/${encodeURIComponent(`${name} on Genesis 1:1`)}`;
const manyRoutes = (extra = {}) => ({
    '/api/text/Genesis%201': GENESIS_1,
    '/api/sidebar/Genesis%201%3A1?stage=links': {
        links: { Commentary: MANY.map((name) => ({ ref: `${name} on Genesis 1:1`, collectiveTitle: { en: name } })) },
    },
    '/api/sidebar/Genesis%201%3A1?stage=texts': { texts: {} },
    ...Object.fromEntries(MANY.map((name) => [manyUrl(name), commentary(`${name} on Genesis 1:1`, 'עברית', `${name} says`)])),
    ...extra,
});
const cardOf = (page, name) => page.$$('#selectionInsightsBody .cm-card').find((card) => card.dataset.cmRef === `${name} on Genesis 1:1`);
const bodyOf = (card) => card.querySelector('[data-cm-body]').textContent;

test('in a long list the far commentaries are fetched only when scrolled near', async () => {
    const page = await readGenesis(manyRoutes());
    try {
        await tap(page, 1);
        await page.settle(30);
        const waiting = page.$$('#selectionInsightsBody .cm-card').filter((card) => !card.dataset.cmLoaded);
        assert.ok(waiting.length > 0, 'some cards are still unloaded');
        const last = waiting.at(-1);
        const name = last.dataset.cmRef.replace(' on Genesis 1:1', '');
        assert.deepEqual(asked(page, manyUrl(name)), [], 'and were not requested');

        const observer = page.observers.find((entry) => entry.targets.has(last));
        observer.callback([{ isIntersecting: false, target: last }]);
        await page.settle(12);
        assert.deepEqual(asked(page, manyUrl(name)), []);

        observer.callback([{ isIntersecting: true, target: last }]);
        await page.settle(12);
        assert.ok(asked(page, manyUrl(name)).length >= 1);
        assert.match(bodyOf(last), new RegExp(`${name} says`));
        assert.equal(observer.targets.has(last), false, 'watched no longer');
    } finally {
        page.close();
    }
});

test('a commentary with nothing to read leaves the list and the next one opens', async () => {
    const empty = textPayload('Rashi on Genesis 1:1', [], { categories: ['Tanakh', 'Commentary'] });
    const page = await readGenesis(manyRoutes({ [manyUrl('Rashi')]: empty }));
    try {
        await tap(page, 1);
        await page.settle(30);
        assert.equal(cardOf(page, 'Rashi'), undefined);
        assert.equal(page.$$('#selectionInsightsBody .cm-card[data-cm-state="expanded"]').length, 1);
    } finally {
        page.close();
    }
});

test('when the translation cannot be fetched, the Hebrew stays on screen', async () => {
    const hebrewOnly = commentary('Rashi on Genesis 1:1', 'בראשית ברא', '');
    const page = await readGenesis(manyRoutes({
        [manyUrl('Rashi')]: (url) => {
            if (url.includes('autotranslate=1')) throw new TypeError('offline');
            return hebrewOnly;
        },
    }));
    try {
        await tap(page, 1);
        await page.settle(30);
        const card = cardOf(page, 'Rashi');
        assert.equal(card.dataset.cmState, 'expanded');
        assert.ok(asked(page, manyUrl('Rashi')).some((url) => url.includes('autotranslate=1')), 'a translation was asked for');
        assert.match(bodyOf(card), /בראשית ברא/);
        assert.doesNotMatch(bodyOf(card), /Unable to load/);
    } finally {
        page.close();
    }
});
