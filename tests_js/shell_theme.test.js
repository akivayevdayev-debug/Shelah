/**
 * The Appearance control in Settings (Light / Dark / System radiogroup) and
 * the phone home search launcher. Boots the real home page in jsdom.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { openShellPage } = require('./helpers/shell_page');

const DARK_QUERY = '(prefers-color-scheme: dark)';
const PHONE_QUERY = '(max-width: 1023px)';

const options = (page) => page.$$('#themeSegmented [role="radio"]');
const checked = (page) => options(page).filter((o) => o.getAttribute('aria-checked') === 'true').map((o) => o.dataset.themeOption);
const stored = (page) => JSON.parse(page.window.localStorage.getItem(page.eval('APP_PREFS_KEY')) || '{}');

test('the theme control is a radiogroup of three radios with one tab stop', async () => {
    const page = await openShellPage();
    try {
        const group = page.$('#themeSegmented');
        assert.equal(group.getAttribute('role'), 'radiogroup');
        assert.ok(group.getAttribute('aria-label'));
        assert.deepEqual(options(page).map((o) => o.dataset.themeOption), ['light', 'dark', 'system']);
        assert.deepEqual(checked(page), ['system']);
        assert.deepEqual(options(page).map((o) => o.tabIndex), [-1, -1, 0]);
        assert.equal(page.$('#themeToggleBtn'), null);
    } finally {
        page.close();
    }
});

test('arrow keys move and select, wrapping; Home and End jump', async () => {
    const page = await openShellPage();
    try {
        const [light, dark, system] = options(page);
        system.focus();
        page.key(system, 'ArrowRight');
        assert.equal(page.eval('appState.prefs.theme'), 'light');
        assert.equal(page.document.activeElement, light);
        assert.deepEqual(options(page).map((o) => o.tabIndex), [0, -1, -1]);
        page.key(light, 'ArrowDown');
        assert.equal(page.eval('appState.prefs.theme'), 'dark');
        assert.equal(page.document.activeElement, dark);
        page.key(dark, 'ArrowLeft');
        assert.equal(page.eval('appState.prefs.theme'), 'light');
        page.key(light, 'End');
        assert.equal(page.eval('appState.prefs.theme'), 'system');
        page.key(system, 'Home');
        assert.equal(page.eval('appState.prefs.theme'), 'light');
        assert.deepEqual(checked(page), ['light']);
        assert.equal(stored(page).theme, 'light');
        assert.deepEqual(page.errors, []);
    } finally {
        page.close();
    }
});

test('System follows prefers-color-scheme live and is saved as its own value', async () => {
    const page = await openShellPage();
    try {
        page.click(page.$('[data-theme-option="dark"]'));
        page.click(page.$('[data-theme-option="system"]'));
        assert.equal(stored(page).theme, 'system');
        page.media.set(DARK_QUERY, false);
        assert.equal(page.document.documentElement.dataset.theme, 'light');
        page.media.set(DARK_QUERY, true);
        assert.equal(page.document.documentElement.dataset.theme, 'dark');
        assert.equal(page.document.body.classList.contains('theme-dark'), true);
        // A chosen theme ignores the device.
        page.click(page.$('[data-theme-option="light"]'));
        page.media.set(DARK_QUERY, false);
        page.media.set(DARK_QUERY, true);
        assert.equal(page.document.documentElement.dataset.theme, 'light');
    } finally {
        page.close();
    }
});

test('saved light and dark still load, and an old spelling migrates silently to System', async () => {
    const key = "Sh'elahPrefs";
    for (const theme of ['light', 'dark']) {
        const page = await openShellPage({ storage: { [key]: JSON.stringify({ theme }) } });
        try {
            assert.deepEqual(checked(page), [theme]);
            assert.equal(page.document.documentElement.dataset.theme, theme);
        } finally {
            page.close();
        }
    }
    const page = await openShellPage({ storage: { [key]: JSON.stringify({ theme: 'auto', fontSize: 20 }) } });
    try {
        assert.deepEqual(checked(page), ['system']);
        const saved = JSON.parse(page.window.localStorage.getItem(key));
        assert.equal(saved.theme, 'system');
        assert.equal(saved.fontSize, 20);
    } finally {
        page.close();
    }
});

test('the labels follow the interface language', async () => {
    const page = await openShellPage({ storage: { preferredLanguage: 'es' } });
    try {
        assert.deepEqual(options(page).map((o) => o.textContent), ['Claro', 'Oscuro', 'Sistema']);
        assert.equal(page.$('#themeSegmented').getAttribute('aria-label'), 'Apariencia');
    } finally {
        page.close();
    }
});

test('phone home: the search launcher sits between the hero and the Library list and opens search', async () => {
    const page = await openShellPage();
    try {
        const launcher = page.$('#homeSearchLauncher');
        const hero = page.$('.home-topic-hero');
        const layout = page.$('.home-main-layout');
        assert.ok(launcher && hero && layout);
        assert.ok(hero.compareDocumentPosition(launcher) & page.window.Node.DOCUMENT_POSITION_FOLLOWING);
        assert.ok(launcher.compareDocumentPosition(layout) & page.window.Node.DOCUMENT_POSITION_FOLLOWING);
        // The existing search field is not duplicated or moved.
        assert.equal(page.$$('#searchInput').length, 1);
        assert.equal(page.$$('#searchForm').length, 1);
        page.media.set(PHONE_QUERY, true);
        page.click(launcher);
        assert.equal(page.document.body.classList.contains('mobile-search-open'), true);
        assert.deepEqual(page.errors, []);
    } finally {
        page.close();
    }
});
