/**
 * Behavior tests for static/service-worker.js's stale-while-revalidate fetch
 * handler. The worker is a classic script (no exports) that talks to the
 * `self`/`caches`/`fetch` globals, so those three globals are replaced with
 * recording fakes for the duration of each test, the worker file is
 * `require()`d fresh from its real path, and it is driven through the "fetch"
 * event it registers -- the same entry point the browser uses.
 *
 * Covers both cacheability predicates staleWhileRevalidate() accepts: the
 * default synchronous isCacheableResponse() (static/runtime assets) and the
 * asynchronous isCacheableApiResponse() (JSON API reads), which is why the
 * worker awaits the predicate's result either way.
 *
 * Run with: node --test tests_js/*.test.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const WORKER_PATH = path.join(__dirname, '..', 'static', 'service-worker.js');
const ORIGIN = 'https://shelah.test';

function createFakeCaches() {
    const stores = new Map();
    const store = (name) => {
        if (!stores.has(name)) stores.set(name, new Map());
        return stores.get(name);
    };
    return {
        stores,
        open: async (name) => ({
            match: async (request, options = {}) => {
            const url = typeof request === 'string' ? request : request.url;
            if (store(name).has(url) || !options.ignoreSearch) return store(name).get(url);
            const bare = url.split('?')[0];
            return [...store(name)].find(([key]) => key.split('?')[0] === bare)?.[1];
        },
            put: async (request, response) => {
                const url = typeof request === 'string' ? request : request.url;
                store(name).delete(url);
                store(name).set(url, response);
            },
            keys: async () => [...store(name).keys()],
            delete: async (url) => store(name).delete(url),
        }),
        match: async () => undefined,
        keys: async () => [...stores.keys()],
        delete: async (name) => stores.delete(name),
    };
}

// The worker reads these three names as bare globals, and does so when an
// event fires (not just at load), so they must stay installed until the test
// ends; t.after() restores whatever was there before.
const WORKER_GLOBALS = ['self', 'caches', 'fetch'];
const ORIGINAL_GLOBALS = Object.fromEntries(WORKER_GLOBALS.map((name) => [name, globalThis[name]]));

function installGlobals(t, fakes) {
    const saved = WORKER_GLOBALS.map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]);
    t.after(() => {
        for (const [name, descriptor] of saved) {
            if (descriptor) Object.defineProperty(globalThis, name, descriptor);
            else delete globalThis[name];
        }
    });
    for (const name of WORKER_GLOBALS) {
        Object.defineProperty(globalThis, name, {
            value: fakes[name], writable: true, configurable: true, enumerable: true,
        });
    }
}

// Loads the worker and returns dispatch(url) -> { responded, waited } for the
// fetch event it registered.
function loadWorker(t, { fetchImpl }) {
    const listeners = {};
    const caches = createFakeCaches();
    installGlobals(t, {
        self: {
            addEventListener: (type, handler) => {
                listeners[type] = handler;
            },
            location: { origin: ORIGIN },
            skipWaiting: () => {},
            clients: { claim: () => {} },
        },
        caches,
        fetch: fetchImpl,
    });
    // A classic script with no exports: drop any cached copy so this load
    // re-runs the file and registers its listeners on this test's fake `self`.
    delete require.cache[require.resolve(WORKER_PATH)];
    require(WORKER_PATH);

    // `navigate` sends a page load (a Request can't be constructed with
    // mode "navigate", so it's a plain stand-in with the fields the worker reads).
    async function dispatch(pathname, { navigate = false } = {}) {
        const url = `${ORIGIN}${pathname}`;
        const request = navigate ? { url, method: 'GET', mode: 'navigate' } : new Request(url);
        const event = {
            request,
            responded: null,
            waited: [],
            respondWith(promise) {
                this.responded = promise;
            },
            waitUntil(promise) {
                this.waited.push(promise);
            },
        };
        listeners.fetch(event);
        const response = event.responded ? await event.responded : undefined;
        await Promise.all(event.waited);
        return { request, response, waited: event.waited.length };
    }

    async function dispatchMessage(data, { origin = ORIGIN } = {}) {
        const event = { data, origin, waited: [], waitUntil(promise) { this.waited.push(promise); } };
        listeners.message(event);
        await Promise.all(event.waited);
        return { waited: event.waited.length };
    }

    return { caches, dispatch, dispatchMessage, listeners };
}

const jsonResponse = (body, init = {}) =>
    new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'content-type': 'application/json' },
        ...init,
    });

test('a static asset fetched from the network is returned and cached in the shell cache', async (t) => {
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => new Response('body{}', { status: 200 }),
    });

    const { request, response } = await dispatch('/static/style.css');

    assert.equal(await response.text(), 'body{}');
    const shell = [...caches.stores.keys()].find((name) => name.startsWith('shelah-shell-'));
    assert.ok(shell, 'static assets belong in the shell cache');
    assert.equal(caches.stores.get(shell).has(request.url), true);
});

test('a non-ok static response is returned but never cached', async (t) => {
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => new Response('missing', { status: 404 }),
    });

    const { response } = await dispatch('/static/missing.css');

    assert.equal(response.status, 404);
    for (const store of caches.stores.values()) assert.equal(store.size, 0);
});

test('a cached asset is served immediately while the refresh is handed to waitUntil', async (t) => {
    let network = 0;
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => {
            network += 1;
            return new Response(`v${network}`, { status: 200 });
        },
    });

    const first = await dispatch('/static/app.css');
    assert.equal(await first.response.text(), 'v1');

    const second = await dispatch('/static/app.css');
    assert.equal(await second.response.text(), 'v1', 'stale copy is served first');
    assert.equal(second.waited, 1, 'the background refresh is kept alive via waitUntil');
    assert.equal(network, 2);
    const shell = [...caches.stores.keys()].find((name) => name.startsWith('shelah-shell-'));
    assert.equal(await caches.stores.get(shell).get(second.request.url).text(), 'v2', 'refresh replaced the entry');
});

test('a JSON API reply is cached, but one that reports an error in its body is not', async (t) => {
    const replies = {
        '/api/text/good': jsonResponse({ he: 'טקסט' }),
        '/api/text/bad': jsonResponse({ error: 'not found' }),
    };
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async (request) => replies[new URL(request.url).pathname].clone(),
    });

    const good = await dispatch('/api/text/good');
    const bad = await dispatch('/api/text/bad');

    // Both are handed to the page; only the healthy one is remembered.
    assert.deepEqual(await good.response.json(), { he: 'טקסט' });
    assert.deepEqual(await bad.response.json(), { error: 'not found' });
    const api = [...caches.stores.keys()].find((name) => name.startsWith('shelah-api-'));
    assert.equal(caches.stores.get(api).has(good.request.url), true);
    assert.equal(caches.stores.get(api).has(bad.request.url), false);
});

test('offline with nothing cached: API reads get a JSON 503, assets a plain 503', async (t) => {
    const { dispatch } = loadWorker(t, {
        fetchImpl: async () => {
            throw new TypeError('offline');
        },
    });

    const api = await dispatch('/api/text/anything');
    assert.equal(api.response.status, 503);
    assert.deepEqual(await api.response.json(), { error: 'Offline' });

    const asset = await dispatch('/static/never-cached.js');
    assert.equal(asset.response.status, 503);
    assert.equal(await asset.response.text(), '');
});

test('private API prefixes bypass the cache entirely', async (t) => {
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => jsonResponse({ prefs: {} }),
    });

    const { response } = await dispatch('/api/user/preferences');

    assert.deepEqual(await response.json(), { prefs: {} });
    for (const store of caches.stores.values()) assert.equal(store.size, 0);
});

// ── isCacheableApiResponse's three branches ─────────────────────────────
// (the JSON-body-with-an-error-field branch is already covered above by
// "a JSON API reply is cached, but one that reports an error in its body
// is not")

test('a non-ok API response is not cached (isCacheableResponse\'s early return)', async (t) => {
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => new Response('server error', { status: 500 }),
    });

    const { response } = await dispatch('/api/text/broken');

    assert.equal(response.status, 500);
    const api = [...caches.stores.keys()].find((name) => name.startsWith('shelah-api-'));
    assert.equal(caches.stores.get(api).size, 0);
});

test('a non-JSON-content-type API response is cached without ever inspecting its body for an error field', async (t) => {
    // The body below is valid JSON AND shaped like the "reports an error"
    // case, on purpose: it proves the content-type gate itself (not just an
    // unparsable body) is what skips the error-field check, not incidental
    // JSON-parse failure -- if the content-type check were ever removed,
    // this body would parse fine and get flagged as an error, so this test
    // would then correctly fail.
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => new Response(JSON.stringify({ error: 'looks like an error, but content-type says no' }), {
            status: 200,
            headers: { 'content-type': 'text/plain' },
        }),
    });

    const { request } = await dispatch('/api/text/mislabeled');

    const api = [...caches.stores.keys()].find((name) => name.startsWith('shelah-api-'));
    assert.equal(caches.stores.get(api).has(request.url), true);
});

test('a JSON-content-type API response with an unparsable body is still cached (fails open)', async (t) => {
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => new Response('not valid json{{', {
            status: 200,
            headers: { 'content-type': 'application/json' },
        }),
    });

    const { request } = await dispatch('/api/text/malformed');

    const api = [...caches.stores.keys()].find((name) => name.startsWith('shelah-api-'));
    assert.equal(caches.stores.get(api).has(request.url), true);
});

// ── prewarmDailyRefs (the PREWARM_DAILY message handler) ────────────────

test('PREWARM_DAILY dedupes refs, drops blanks, and prefetches both translation variants for each into the prewarm cache', async (t) => {
    const fetchedUrls = [];
    const { caches, dispatchMessage } = loadWorker(t, {
        fetchImpl: async (request) => {
            // prewarmDailyRefs() calls fetch(url, {...}) with a plain string
            // URL, unlike the fetch handler above which passes a Request.
            fetchedUrls.push(typeof request === 'string' ? request : request.url);
            return jsonResponse({ he: 'טקסט' });
        },
    });

    await dispatchMessage({
        type: 'PREWARM_DAILY',
        refs: ['Berakhot 2a', 'Berakhot 2a', '   ', 'Genesis 1:1'],
    });

    assert.deepEqual([...fetchedUrls].sort(), [
        '/api/text/Berakhot%202a?autotranslate=0',
        '/api/text/Berakhot%202a?autotranslate=1',
        '/api/text/Genesis%201%3A1?autotranslate=0',
        '/api/text/Genesis%201%3A1?autotranslate=1',
    ].sort(), 'the duplicate ref and the blank ref must not be re-fetched');

    const prewarm = [...caches.stores.keys()].find((name) => name.startsWith('shelah-prewarm-'));
    assert.equal(caches.stores.get(prewarm).size, 4);
});

test('a message with no refs (or the wrong type) is a no-op', async (t) => {
    let fetchCalled = false;
    const { dispatchMessage } = loadWorker(t, {
        fetchImpl: async () => { fetchCalled = true; return jsonResponse({}); },
    });

    await dispatchMessage({ type: 'PREWARM_DAILY', refs: [] });
    await dispatchMessage({ type: 'SOME_OTHER_MESSAGE', refs: ['Berakhot 2a'] });

    assert.equal(fetchCalled, false);
});

test('a message from a different origin is ignored outright', async (t) => {
    let fetchCalled = false;
    const { dispatchMessage } = loadWorker(t, {
        fetchImpl: async () => { fetchCalled = true; return jsonResponse({}); },
    });

    await dispatchMessage({ type: 'PREWARM_DAILY', refs: ['Berakhot 2a'] }, { origin: 'https://evil.test' });
    await dispatchMessage(precacheMessage(), { origin: 'https://evil.test' });

    assert.equal(fetchCalled, false);
});

test('page loads are network-first and cached per URL', async (t) => {
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => new Response('<html>shell</html>', { status: 200 }),
    });
    const { response } = await dispatch('/text/Genesis.1', { navigate: true });
    assert.equal(await response.text(), '<html>shell</html>');
    const runtime = [...caches.stores.entries()].find(([name]) => name.startsWith('shelah-runtime-'))[1];
    assert.ok(runtime.has(`${ORIGIN}/text/Genesis.1`));
});

test('offline, a never-visited app path falls back to the precached shell; other pages to offline.html', async (t) => {
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => {
            throw new TypeError('offline');
        },
    });
    caches.match = async (request) => ({ '/': 'SHELL', '/static/offline.html': 'OFFLINE' })[request];

    for (const pathname of ['/text/Genesis.1', '/prayer/shacharit', '/answer/0b6a3f58-2f5e-4c1d-9a7e-3d2b1c0a9f88',
        '/a/Zx9_-abcDEF0123456789q', '/calendar/2026-09-25', '/history', '/history/', '/community/Ashkenaz',
        '/chat/new/all/balanced', '/text/Genesis.1/chat/c1/full', '/history/chat/c1', '/signin', '/profile', '/settings',
        '/siddur', '/siddur/', '/siddur/edot-hamizrach', '/siddur/edot-hamizrach/shacharit/amida']) {
        assert.equal((await dispatch(pathname, { navigate: true })).response, 'SHELL', pathname);
    }
    for (const pathname of ['/about', '/text/', '/history/extra', '/chat/', '/signin/extra', '/siddurs']) {
        assert.equal((await dispatch(pathname, { navigate: true })).response, 'OFFLINE', pathname);
    }

    caches.match = async (request) => (request === '/static/offline.html' ? 'OFFLINE' : undefined);
    assert.equal((await dispatch('/text/Genesis.1', { navigate: true })).response, 'OFFLINE', 'no precached shell yet');
});

test('offline, a visited page is served from the runtime cache first', async (t) => {
    let online = true;
    const { dispatch } = loadWorker(t, {
        fetchImpl: async () => {
            if (!online) throw new TypeError('offline');
            return new Response('<html>genesis</html>', { status: 200 });
        },
    });
    await dispatch('/text/Genesis.1', { navigate: true });
    online = false;
    const { response } = await dispatch('/text/Genesis.1', { navigate: true });
    assert.equal(await response.text(), '<html>genesis</html>');
});

test('the fake worker globals are removed again once a test has finished', () => {
    // Runs after the tests above (top-level tests in a file run in order), each
    // of which installed fakes for self/caches/fetch.
    for (const name of WORKER_GLOBALS) {
        assert.equal(globalThis[name], ORIGINAL_GLOBALS[name], `globalThis.${name} leaked out of a test`);
    }
});

test('zmanim and daily-study are network-first: fresh when online, the cached copy only offline', async (t) => {
    let online = true;
    let day = 0;
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => {
            if (!online) throw new TypeError('offline');
            day += 1;
            return jsonResponse({ metadata: { hebrew_date: `day ${day}` } });
        },
    });

    for (const path of ['/api/zmanim?lat=1&lon=2', '/api/daily-study']) {
        const first = await dispatch(path);
        const second = await dispatch(path);
        assert.equal(second.waited, 0, 'no background refresh: the answer itself is fresh');
        assert.notDeepEqual(await second.response.json(), await first.response.json(), `${path}: never yesterday's copy`);

        online = false;
        const offline = await dispatch(path);
        assert.deepEqual(await offline.response.json(), { metadata: { hebrew_date: `day ${day}` } }, `${path}: last good copy offline`);
        online = true;
    }

    online = false;
    const never = await dispatch('/api/zmanim?lat=9&lon=9');
    assert.equal(never.response.status, 503);
    assert.deepEqual(await never.response.json(), { error: 'Offline' });
    const api = [...caches.stores.keys()].find((name) => name.startsWith('shelah-api-'));
    assert.ok(api);
});

test('parasha and holidays are network-first: never last week\'s parasha after Shabbat (L-11)', async (t) => {
    let week = 0;
    let online = true;
    const { dispatch } = loadWorker(t, {
        fetchImpl: async () => {
            if (!online) throw new TypeError('offline');
            week += 1;
            return jsonResponse({ parasha: `week ${week}` });
        },
    });
    for (const path of ['/api/parasha', '/api/holidays?year=2026']) {
        await dispatch(path);
        const second = await dispatch(path);
        assert.equal(second.waited, 0, `${path}: no stale copy first`);
        assert.deepEqual(await second.response.json(), { parasha: `week ${week}` });
        online = false;
        assert.deepEqual(await (await dispatch(path)).response.json(), { parasha: `week ${week}` }, `${path}: cached copy offline`);
        online = true;
    }
});

test('scripts are network-first: a new deploy\'s module runs on the first load after it (L-10)', async (t) => {
    let deploy = 1;
    let online = true;
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => {
            if (!online) throw new TypeError('offline');
            return new Response(`export const v = ${deploy};`, { status: 200 });
        },
    });

    await dispatch('/static/js/router.js');
    deploy = 2;
    const next = await dispatch('/static/js/router.js');
    assert.equal(await next.response.text(), 'export const v = 2;', 'the fresh copy, not the cached one');
    assert.equal(next.waited, 0, 'no background refresh needed');
    const shell = [...caches.stores.entries()].find(([name]) => name.startsWith('shelah-shell-'))[1];
    assert.equal(await shell.get(next.request.url).clone().text(), 'export const v = 2;', 'the cache holds the latest copy');

    online = false;
    assert.equal(await (await dispatch('/static/js/router.js')).response.clone().text(), 'export const v = 2;', 'offline: the cached copy');
    assert.equal(await (await dispatch('/static/js/router.js?v=abc123')).response.clone().text(), 'export const v = 2;',
        'offline, a version never fetched falls back to the last copy of that file');
    const never = await dispatch('/static/js/never-seen.js?v=1');
    assert.equal(never.response.status, 503);
});


test('the minified build (static/min/js) is network-first like the originals', async (t) => {
    let deploy = 1;
    let online = true;
    const { dispatch } = loadWorker(t, {
        fetchImpl: async () => {
            if (!online) throw new TypeError('offline');
            return new Response(`export const v = ${deploy};`, { status: 200 });
        },
    });
    for (const path of ['/static/min/js/main.js?v=abc123', '/static/min/js/chunks/chunk-abc.js']) {
        deploy = 1;
        online = true;
        await dispatch(path);
        deploy = 2;
        const next = await dispatch(path);
        assert.equal(await next.response.text(), 'export const v = 2;', `${path}: the fresh copy, not the cached one`);
        assert.equal(next.waited, 0, `${path}: no background refresh`);
        online = false;
        assert.equal(await (await dispatch(path)).response.clone().text(), 'export const v = 2;', `${path}: offline, the cached copy`);
    }
});


// ── The siddur, kept for offline use (R6) ─────────────────────────────────

const SIDDUR_VERSION = '79f598a0845c';
const siddurCache = (caches, name) => caches.stores.get(name);
const precacheMessage = (overrides = {}) => ({
    type: 'PRECACHE_SIDDUR', rite: 'edot-hamizrach', version: SIDDUR_VERSION,
    services: ['shacharit', 'mincha', 'shacharit'], ...overrides,
});

test('PRECACHE_SIDDUR keeps the contents and every service of that version', async (t) => {
    const fetched = [];
    const { caches, dispatchMessage } = loadWorker(t, {
        fetchImpl: async (url) => { fetched.push(url); return jsonResponse({ url }); },
    });

    await dispatchMessage(precacheMessage());

    const name = `shelah-siddur-edot-hamizrach@${SIDDUR_VERSION}`;
    assert.deepEqual([...siddurCache(caches, name).keys()], [
        `${ORIGIN}/api/siddur/v2/toc/edot-hamizrach`,
        `${ORIGIN}/api/siddur/v2/service/edot-hamizrach/shacharit?v=${SIDDUR_VERSION}`,
        `${ORIGIN}/api/siddur/v2/service/edot-hamizrach/mincha?v=${SIDDUR_VERSION}`,
    ]);
    assert.equal(fetched.length, 3, 'a repeated slug is fetched once');

    await dispatchMessage(precacheMessage());
    assert.equal(fetched.length, 3, 'what is already kept is not fetched again');
});

test('PRECACHE_SIDDUR ignores a message that could name a path of its own', async (t) => {
    const fetched = [];
    const { caches, dispatchMessage } = loadWorker(t, {
        fetchImpl: async (url) => { fetched.push(url); return jsonResponse({}); },
    });
    await dispatchMessage(precacheMessage({ rite: '../api/user' }));
    await dispatchMessage(precacheMessage({ version: 'v=1&x' }));
    await dispatchMessage(precacheMessage({ services: 'shacharit' }));
    assert.deepEqual(fetched, []);

    await dispatchMessage(precacheMessage({ services: ['../../user', 'Shacharit', 7, 'mincha'] }));
    assert.deepEqual(fetched.map((url) => url.slice(ORIGIN.length)), [
        '/api/siddur/v2/toc/edot-hamizrach',
        `/api/siddur/v2/service/edot-hamizrach/mincha?v=${SIDDUR_VERSION}`,
    ]);
    assert.ok([...caches.stores.keys()].every((name) => !name.includes('..')));
});

test('a new version replaces the old only once it is whole, and never touches another rite', async (t) => {
    let failMincha = true;
    const { caches, dispatchMessage } = loadWorker(t, {
        fetchImpl: async (url) => {
            if (url.includes('/mincha') && failMincha) throw new TypeError('offline');
            if (url.includes('/shacharit') && failMincha) return jsonResponse({ error: 'nope' });
            return jsonResponse({ url });
        },
    });
    for (const name of ['shelah-siddur-edot-hamizrach@0000aaaa', 'shelah-siddur-edot@0000aaaa']) {
        (await caches.open(name)).put(`${ORIGIN}/api/siddur/v2/toc/x`, jsonResponse({}));
    }

    await dispatchMessage(precacheMessage());
    assert.ok(caches.stores.has('shelah-siddur-edot-hamizrach@0000aaaa'), 'kept while the new one is partial');

    failMincha = false;
    await dispatchMessage(precacheMessage());
    assert.ok(!caches.stores.has('shelah-siddur-edot-hamizrach@0000aaaa'), 'replaced once whole');
    assert.ok(caches.stores.has('shelah-siddur-edot@0000aaaa'), 'a rite whose name is a prefix is left alone');
});

test('a kept service answers with no network; the contents falls back to the kept copy offline', async (t) => {
    let online = true;
    const { dispatch, dispatchMessage } = loadWorker(t, {
        fetchImpl: async (request) => {
            if (!online) throw new TypeError('offline');
            const url = typeof request === 'string' ? request : request.url;
            return jsonResponse({ from: 'network', url: url.slice(ORIGIN.length) });
        },
    });
    await dispatchMessage(precacheMessage({ services: ['shacharit'] }));
    online = false;

    const service = await dispatch(`/api/siddur/v2/service/edot-hamizrach/shacharit?v=${SIDDUR_VERSION}`);
    assert.deepEqual(await service.response.json(),
        { from: 'network', url: `/api/siddur/v2/service/edot-hamizrach/shacharit?v=${SIDDUR_VERSION}` });
    assert.equal(service.waited, 0, 'a versioned service never changes: no refresh');

    const toc = await dispatch('/api/siddur/v2/toc/edot-hamizrach');
    assert.deepEqual(await toc.response.json(), { from: 'network', url: '/api/siddur/v2/toc/edot-hamizrach' });

    const missing = await dispatch(`/api/siddur/v2/service/edot-hamizrach/mincha?v=${SIDDUR_VERSION}`);
    assert.equal(missing.response.status, 503);
    assert.deepEqual(await missing.response.json(), { error: 'Offline' });
});

test('online, the contents is read as usual (not pinned to the kept copy)', async (t) => {
    let edition = 1;
    const { dispatch, dispatchMessage } = loadWorker(t, {
        fetchImpl: async () => jsonResponse({ edition }),
    });
    await dispatchMessage(precacheMessage({ services: [] }));
    edition = 2;
    const first = await dispatch('/api/siddur/v2/toc/edot-hamizrach');
    assert.deepEqual(await first.response.json(), { edition: 2 });
    const unversioned = await dispatch('/api/siddur/v2/service/edot-hamizrach/shacharit');
    assert.deepEqual(await unversioned.response.json(), { edition: 2 }, 'no ?v=: not answered from the kept copy');
});

test('activating a new deploy keeps the siddur and drops the old deploy\'s caches', async (t) => {
    const { caches, listeners } = loadWorker(t, { fetchImpl: async () => jsonResponse({}) });
    for (const name of ['shelah-shell-v1-old', 'shelah-api-v1-old', `shelah-siddur-edot-hamizrach@${SIDDUR_VERSION}`]) {
        await caches.open(name);
        caches.stores.set(name, new Map([['k', 'v']]));
    }
    const waited = [];
    listeners.activate({ waitUntil: (promise) => waited.push(promise) });
    await Promise.all(waited);
    assert.deepEqual([...caches.stores.keys()], [`shelah-siddur-edot-hamizrach@${SIDDUR_VERSION}`]);
});


test('content-hashed scripts are cache-first: one fetch, no rewrite, served offline', async (t) => {
    let fetches = 0;
    let online = true;
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => {
            fetches += 1;
            if (!online) throw new TypeError('offline');
            return new Response(`export const n = ${fetches};`, { status: 200 });
        },
    });
    for (const path of ['/static/min/js/main.js?v=0123456789ab', '/static/min/js/chunks/chunk-GI7XZAIM.js']) {
        fetches = 0;
        online = true;
        const first = await dispatch(path);
        assert.equal(await first.response.text(), 'export const n = 1;');
        const shell = [...caches.stores.entries()].find(([name]) => name.startsWith('shelah-shell-'))[1];
        const stored = shell.get(first.request.url);
        const second = await dispatch(path);
        assert.equal(await second.response.clone().text(), 'export const n = 1;', `${path}: from the cache`);
        assert.equal(fetches, 1, `${path}: no second network request`);
        assert.equal(shell.get(second.request.url), stored, `${path}: the cache entry is not rewritten`);
        online = false;
        assert.equal(await (await dispatch(path)).response.clone().text(), 'export const n = 1;');
    }
});

test('an unhashed or hand-versioned script stays network-first', async (t) => {
    let deploy = 1;
    const { dispatch } = loadWorker(t, { fetchImpl: async () => new Response(`v${deploy}`, { status: 200 }) });
    for (const path of ['/static/js/router.js', '/static/js/router.js?v=3', '/static/js/router.js?v=0123456789abcd']) {
        deploy = 1;
        await dispatch(path);
        deploy = 2;
        assert.equal(await (await dispatch(path)).response.text(), 'v2', path);
    }
});

// ── Weak connections ────────────────────────────────────────────────────

const runtimeStore = (caches) => [...caches.stores.entries()].find(([name]) => name.startsWith('shelah-runtime-'))[1];

test('a visited page opens from the cache when the network is slower than the timeout, and refreshes behind', async (t) => {
    let release;
    let slow = false;
    const { caches, listeners } = loadWorker(t, {
        fetchImpl: () => (slow
            ? new Promise((resolve) => { release = () => resolve(new Response('new', { status: 200 })); })
            : Promise.resolve(new Response('old', { status: 200 }))),
    });
    const navigate = () => {
        const event = {
            request: { url: `${ORIGIN}/text/Genesis.1`, method: 'GET', mode: 'navigate' },
            waited: [],
            respondWith(promise) { this.responded = promise; },
            waitUntil(promise) { this.waited.push(promise); },
        };
        listeners.fetch(event);
        return event;
    };
    const first = navigate();
    await first.responded;
    await Promise.all(first.waited);

    slow = true;
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const second = navigate();
    let answered = null;
    void second.responded.then(async (response) => { answered = await response.text(); });
    const flush = async () => { for (let i = 0; i < 20; i += 1) await new Promise((r) => setImmediate(r)); };
    await flush();
    assert.equal(answered, null, 'the network gets its chance first');
    t.mock.timers.tick(3000);
    await flush();
    assert.equal(answered, 'old');
    release();
    await Promise.all(second.waited);
    assert.equal(await runtimeStore(caches).get(`${ORIGIN}/text/Genesis.1`).text(), 'new');
});

test('a private or no-store page is never kept', async (t) => {
    const { caches, dispatch } = loadWorker(t, {
        fetchImpl: async () => new Response('mine', { status: 200, headers: { 'cache-control': 'private, no-store' } }),
    });
    await dispatch('/admin/feedback', { navigate: true });
    await dispatch('/api/zmanim?remembered=1');
    for (const store of caches.stores.values()) assert.equal(store.size, 0);
});

test('the page cache keeps only the most recent visits', async (t) => {
    const { caches, dispatch } = loadWorker(t, { fetchImpl: async () => new Response('page', { status: 200 }) });
    for (let i = 0; i < 45; i += 1) await dispatch(`/text/Psalms.${i + 1}`, { navigate: true });
    const kept = [...runtimeStore(caches).keys()];
    assert.equal(kept.length, 40);
    assert.ok(kept.includes(`${ORIGIN}/text/Psalms.45`) && !kept.includes(`${ORIGIN}/text/Psalms.1`));
});

test('CACHE_ASSETS keeps the static files the first visit already loaded, and nothing else', async (t) => {
    const fetched = [];
    const { caches, dispatchMessage } = loadWorker(t, {
        fetchImpl: async (url) => { fetched.push(url); return new Response('x', { status: 200 }); },
    });
    await dispatchMessage({ type: 'CACHE_ASSETS', urls: [
        `${ORIGIN}/static/min/js/shell.js?v=0123456789ab`, `${ORIGIN}/api/user/preferences`,
        'https://cdn.jsdelivr.net/x.js', 'not a url', 7,
    ] });
    assert.deepEqual(fetched, [`${ORIGIN}/static/min/js/shell.js?v=0123456789ab`]);
    const shell = [...caches.stores.entries()].find(([name]) => name.startsWith('shelah-shell-'))[1];
    assert.equal(shell.size, 1);
});

test('offline: a private API answers a JSON 503, and a hashed script never seen answers 503', async (t) => {
    const { caches, dispatch } = loadWorker(t, { fetchImpl: async () => { throw new TypeError('offline'); } });
    const notes = await dispatch('/api/bookmarks/semantic');
    assert.equal(notes.response.status, 503);
    assert.deepEqual(await notes.response.json(), { error: 'Offline' });
    const script = await dispatch('/static/min/js/chunks/chunk-ABCDEFGH.js');
    assert.equal(script.response.status, 503);
    for (const store of caches.stores.values()) assert.equal(store.size, 0);
});

test('losing the network midway through prewarm, asset caching or the siddur keeps what did arrive', async (t) => {
    const { caches, dispatchMessage } = loadWorker(t, {
        fetchImpl: async (url) => {
            if (/Shabbat|gone\.js|shacharit/.test(String(url))) throw new TypeError('offline');
            return jsonResponse({ ok: true });
        },
    });
    const stored = (prefix) => [...[...caches.stores].find(([name]) => name.startsWith(prefix))[1].keys()];

    await dispatchMessage({ type: 'PREWARM_DAILY', refs: ['Shabbat 2a', 'Berakhot 2a'] });
    assert.ok(stored('shelah-prewarm-').every((url) => url.includes('Berakhot')));
    assert.equal(stored('shelah-prewarm-').length, 2);

    await dispatchMessage({ type: 'CACHE_ASSETS', urls: [`${ORIGIN}/static/gone.js`, `${ORIGIN}/static/here.js`] });
    assert.deepEqual(stored('shelah-shell-'), [`${ORIGIN}/static/here.js`]);

    await dispatchMessage({ type: 'PRECACHE_SIDDUR', rite: 'ashkenaz', version: 'abcdef', services: ['shacharit', 'mincha'] });
    const kept = stored('shelah-siddur-');
    assert.equal(kept.length, 2, 'the contents and the service that arrived');
    assert.ok(!kept.some((url) => url.includes('shacharit')));
});

test('writes and other sites are left to the browser: the worker never answers them', (t) => {
    const { listeners } = loadWorker(t, { fetchImpl: async () => new Response('x') });
    for (const request of [
        new Request(`${ORIGIN}/api/user/preferences`, { method: 'POST' }),
        new Request('https://www.sefaria.org/api/texts/Genesis.1'),
    ]) {
        let answered = false;
        listeners.fetch({ request, respondWith() { answered = true; }, waitUntil() {} });
        assert.equal(answered, false, `${request.method} ${request.url}`);
    }
});
