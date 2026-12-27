/**
 * The semantic-bookmark double-bind tripwire.
 *
 * static/js/reader-ui.js's installSemanticBookmarking() must skip binding
 * its own click listener whenever templates/index.html's inline copy has
 * already bound one — checked via an explicit `window.__shelahLegacyBookmarkBound`
 * flag the inline block sets, NOT via `typeof window.saveSemanticBookmark ===
 * "function"` (the old guard), which only worked because the inline copy
 * happened to be a bare top-level classic-script function declaration.
 * Wrapping that block in an IIFE or converting it to a module — exactly what
 * every later extraction does — silently breaks the old guard and
 * double-binds the button: two POSTs, two billed AI summaries, two alerts.
 *
 * Run with: node --test tests_js/*.test.js
 * (wired into `npm test` in package.json; see tests_js/helpers/esm_harness.js
 * for how this real ES module is loaded in Node.)
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { loadEsmModule } = require('./helpers/esm_harness');

const READER_UI_PATH = 'static/js/reader-ui.js';

function makeFakeButton() {
    const listeners = [];
    return {
        addEventListener(type, handler) {
            if (type === 'click') listeners.push(handler);
        },
        async dispatchClick() {
            await Promise.all(listeners.map((handler) => handler()));
        },
        get clickListenerCount() {
            return listeners.length;
        },
        dataset: {},
        classList: { add() {}, remove() {} },
        textContent: '',
        disabled: false,
    };
}

function makeFetchMock(jsonBody) {
    const calls = [];
    const fetchFn = async (url, opts) => {
        calls.push({ url, opts });
        return { status: 200, ok: true, json: async () => jsonBody };
    };
    fetchFn.calls = calls;
    return fetchFn;
}

async function withReaderUi(globalsOverrides, run) {
    const button = makeFakeButton();
    const readerSources = { innerText: '' };
    const window = {
        __shelahLegacyBookmarkBound: undefined,
        getSelection: () => ({ toString: () => '' }),
        setTimeout: (fn) => fn(),
        location: { href: 'https://shelah.org/reader' },
        ...globalsOverrides.window,
    };
    const document = {
        getElementById: (id) => {
            if (id === 'semanticBookmarkBtn') return button;
            if (id === 'readerSources') return readerSources;
            return null;
        },
    };
    const fetch = globalsOverrides.fetch || makeFetchMock({ ok: true, item: {} });
    const mod = await loadEsmModule(READER_UI_PATH, { window, document, fetch });
    return run({ mod, button, window, document, fetch });
}

test('installSemanticBookmarking skips binding when the inline block has already bound (flag set) — scope model: global function present', async () => {
    await withReaderUi(
        { window: { saveSemanticBookmark: function inlineStub() {}, __shelahLegacyBookmarkBound: true } },
        async ({ mod, button }) => {
            // Simulate the inline block's own binding, present in every scope model.
            button.addEventListener('click', () => {});
            mod.namespace.installSemanticBookmarking();
            assert.equal(button.clickListenerCount, 1, 'only the inline listener should remain bound');
        },
    );
});

test('installSemanticBookmarking skips binding when the inline block has already bound (flag set) — scope model: global function absent (post-IIFE-wrap)', async () => {
    await withReaderUi(
        { window: { __shelahLegacyBookmarkBound: true } }, // no window.saveSemanticBookmark at all
        async ({ mod, button }) => {
            button.addEventListener('click', () => {});
            mod.namespace.installSemanticBookmarking();
            assert.equal(
                button.clickListenerCount,
                1,
                'the flag alone must be enough to skip module binding, independent of window.saveSemanticBookmark existing — ' +
                'this is the exact case the old typeof-based guard got wrong once the inline block stops being an implicit global',
            );
        },
    );
});

test('installSemanticBookmarking binds its own listener when the legacy flag is absent', async () => {
    await withReaderUi({ window: {} }, async ({ mod, button }) => {
        mod.namespace.installSemanticBookmarking();
        assert.equal(button.clickListenerCount, 1, 'module must still bind itself when nothing else has');
    });
});

test('a single click on the bound button issues exactly one POST /api/bookmarks/semantic', async () => {
    const fetchMock = makeFetchMock({ ok: true, item: { ai_summary: '' } });
    await withReaderUi(
        {
            window: {
                authHeaders: async (base) => ({ ...base, Authorization: 'Bearer test-token' }),
                getSelection: () => ({ toString: () => 'a selected passage to save as a note' }),
            },
            fetch: fetchMock,
        },
        async ({ mod, button }) => {
            mod.namespace.installSemanticBookmarking();
            await button.dispatchClick();

            const postCalls = fetchMock.calls.filter((c) => c.opts?.method === 'POST');
            assert.equal(postCalls.length, 1, 'exactly one POST per click');
            assert.equal(postCalls[0].url, '/api/bookmarks/semantic');
        },
    );
});

const signedIn = async (base) => ({ ...base, Authorization: 'Bearer test-token' });
const reply = (status, body) => ({ status, ok: status < 300, json: async () => body });

test('signed out, or with a broken auth helper, saved notes are neither requested nor sent', async () => {
    for (const authHeaders of [undefined, async () => { throw new Error('clerk not ready'); }, async () => null]) {
        const fetchMock = makeFetchMock({ ok: true });
        await withReaderUi({ window: { authHeaders, getSelection: () => ({ toString: () => 'passage' }) }, fetch: fetchMock }, async ({ mod }) => {
            assert.deepEqual(await mod.namespace.loadSemanticBookmarks(), []);
            await assert.rejects(mod.namespace.saveSemanticBookmark('note'), { userMessageKey: 'please_sign_in_to_save_study' });
            assert.equal(fetchMock.calls.length, 0);
        });
    }
});

test('saving with nothing open or selected asks the reader to open a text first', async () => {
    const fetchMock = makeFetchMock({ ok: true });
    await withReaderUi({ window: { authHeaders: signedIn }, fetch: fetchMock }, async ({ mod }) => {
        await assert.rejects(mod.namespace.saveSemanticBookmark(), { userMessageKey: 'open_a_text_and_optionally_highlight' });
        assert.equal(fetchMock.calls.length, 0);
    });
});

test('a server refusal is surfaced: expired session, the server message, or a generic one', async () => {
    const cases = [
        [reply(401, {}), { userMessageKey: 'please_sign_in_to_save_study' }],
        [reply(200, { ok: false, error: 'Too many notes' }), /Too many notes/],
        [{ status: 500, ok: false, json: async () => { throw new SyntaxError('html'); } }, /Failed to save semantic bookmark/],
    ];
    for (const [response, expected] of cases) {
        await withReaderUi({
            window: { authHeaders: signedIn, getSelection: () => ({ toString: () => 'passage' }) },
            fetch: async () => response,
        }, async ({ mod }) => {
            await assert.rejects(mod.namespace.saveSemanticBookmark('n'), expected);
        });
    }
});

test('a list request that fails or returns nothing useful shows no saved notes', async () => {
    const replies = [
        async () => reply(500, {}),
        async () => { throw new TypeError('offline'); },
        async () => ({ ok: true, json: async () => { throw new SyntaxError('bad'); } }),
    ];
    for (const fetch of replies) {
        await withReaderUi({ window: { authHeaders: signedIn }, fetch }, async ({ mod }) => {
            assert.deepEqual(await mod.namespace.loadSemanticBookmarks(), []);
        });
    }
});

test('the button says Saved or Retry, returns to its label, and a failure is logged', async () => {
    for (const [status, label, color] of [[200, 'saved', 'bg-emerald-700'], [500, 'retry', 'bg-rose-700']]) {
        const sent = [];
        const timers = [];
        await withReaderUi({
            window: {
                authHeaders: signedIn,
                getSelection: () => ({ toString: () => 'passage' }),
                setTimeout: (fn) => timers.push(fn),
            },
            fetch: async (url, opts) => { sent.push([url, opts]); return reply(status, { ok: status === 200 }); },
        }, async ({ mod, button }) => {
            const classes = new Set();
            button.classList = { add: (c) => classes.add(c), remove: (c) => classes.delete(c) };
            button.textContent = 'Save note';
            mod.namespace.installSemanticBookmarking();
            await button.dispatchClick();
            assert.equal(button.textContent, label);
            assert.ok(classes.has(color));
            timers.forEach((fn) => fn());
            assert.equal(button.textContent, 'Save note');
            assert.equal(classes.size, 0);
            const logged = sent.filter(([url]) => url === '/api/client-errors');
            assert.equal(logged.length, status === 200 ? 0 : 1);
        });
    }
});
