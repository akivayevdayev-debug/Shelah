// Lazy loading for the three heavy feature modules main.js used to import up
// front: the AI panel + conversation UI, the siddur and the on-screen Hebrew
// keyboard (about 130 KB of the entry before this).
//
// Each feature gets a *gate*: until its chunk arrives, the window global the
// classic scripts already call (window.ShelahConversationUI, window.ShelahSiddur)
// is a proxy with the same methods. A proxy method either answers what an
// unloaded feature would answer (nothing is open: close() does nothing,
// isShowing() is false), or waits for the chunk and then forwards the call, in
// the order the calls came in. Once the chunk is installed the proxy forwards
// synchronously, so a caller that kept the proxy keeps working.
//
// The first tap is never lost: a click on an Ask button loads the chunk, then
// replays the click onto the real handlers (the real handlers did not exist
// when the click was dispatched). If the chunk takes longer than CUE_DELAY_MS
// the search bar's existing loading indicator (body.search-loading) shows.
//
// Every dynamic import is same-origin; the build (scripts/build_assets.mjs)
// turns each into a content-hashed chunk-XXXXXXXX.js beside main.js.

export const CUE_DELAY_MS = 150;
// The chunk of an idle visitor (a siddur menu on screen, a first-visit tip
// waiting) loads this long after the page's own work is done.
const IDLE_TIMEOUT_MS = 2500;

/** Runs `work` when the browser is idle (or after a timeout where it has no idle callback). */
export function afterIdle(work, win = window) {
    if (typeof win.requestIdleCallback === "function") win.requestIdleCallback(work, { timeout: IDLE_TIMEOUT_MS });
    else win.setTimeout(work, 200);
}

/**
 * One import, started once. `load()` shares the promise (a failure clears it,
 * so the next call retries); `value` is the result once there is one.
 * @template T
 * @param {() => Promise<T>} importer
 */
export function memoizedImport(importer) {
    /** @type {Promise<T> | null} */
    let promise = null;
    /** @type {T | null} */
    let value = null;
    return {
        load() {
            if (!promise) {
                promise = importer().then(
                    (result) => {
                        value = result;
                        return result;
                    },
                    (error) => {
                        promise = null;
                        throw error;
                    },
                );
            }
            return promise;
        },
        /** Starts the fetch without anyone waiting on it (a hover, a focus). */
        warm() {
            this.load().catch(() => {});
        },
        get value() {
            return value;
        },
    };
}

/**
 * The search bar's loading state, shown only when the wait outlasts `delay`.
 * Counted, so overlapping waits keep it on until the last one ends.
 */
export function createLoadingCue({ doc = document, win = window, delay = CUE_DELAY_MS } = {}) {
    let waiting = 0;
    let timer = 0;
    let shown = false;
    return {
        start() {
            waiting += 1;
            if (waiting > 1 || shown || timer) return;
            timer = win.setTimeout(() => {
                timer = 0;
                if (waiting > 0 && doc.body) {
                    shown = true;
                    doc.body.classList.add("search-loading");
                }
            }, delay);
        },
        stop() {
            waiting = Math.max(0, waiting - 1);
            if (waiting > 0) return;
            if (timer) win.clearTimeout(timer);
            timer = 0;
            if (shown && doc.body) doc.body.classList.remove("search-loading");
            shown = false;
        },
    };
}

/** Awaits `promise` with the cue shown if it takes long; the cue is off before the result is used. */
function withCue(cue, promise) {
    cue.start();
    return promise.then(
        (result) => {
            cue.stop();
            return result;
        },
        (error) => {
            cue.stop();
            throw error;
        },
    );
}

// ── The conversation panel and AI answers ──────────────────────────────

const ASK_BUTTON_IDS = ["topbarAskBtn", "mobileTopbarAskBtn", "mobileTrayAskBtn", "mobileTrayHistoryBtn"];
const AI_USED_KEY = "shelah.ai.used";
const TIP_DISMISSED_KEY = "shelah.ai.tipDismissed";

function flagSet(win, key) {
    try {
        return win.localStorage.getItem(key) === "1";
    } catch {
        return false;
    }
}

/**
 * window.ShelahConversationUI until conversation-ui.js is loaded and installed.
 *
 * @param {{ fetchModules: () => Promise<any>, install: (modules: any) => any, getRoute: () => any, win?: any, doc?: Document, cueDelay?: number }} options
 *   fetchModules: the dynamic imports (nothing installed); install: wires the
 *   modules in and returns the panel's API (or null); getRoute: router.readRoute.
 */
export function installConversationGate({ fetchModules, install, getRoute, win = window, doc = document, cueDelay = CUE_DELAY_MS }) {
    const cue = createLoadingCue({ doc, win, delay: cueDelay });
    const modules = memoizedImport(fetchModules);
    let authDetail = null;
    doc.addEventListener("shelah:auth-changed", (event) => {
        authDetail = /** @type {CustomEvent} */ (event).detail ?? {};
    });

    const installed = memoizedImport(async () => {
        const api = install(await modules.load());
        if (api) {
            // The panel reads the page's auth state when it installs, but the
            // event that says the answer is settled may have come already.
            if (authDetail) doc.dispatchEvent(new win.CustomEvent("shelah:auth-changed", { detail: authDetail }));
            // Route-held settings (the AI mode and community in the URL) the
            // panel would have picked up from every earlier hydrate.
            try {
                api.hydrate(getRoute(), { isInitial: false });
            } catch {
                // The panel's own hydrate failing must not fail the load.
            }
        }
        return api;
    });

    /** Loads and installs; `quiet` skips the loading cue (a background load). */
    const load = ({ quiet = false } = {}) => (quiet ? installed.load() : withCue(cue, installed.load()));
    const current = () => installed.value;

    const later = (name) => (...args) => {
        const api = current();
        if (api) return api[name](...args);
        return load().then((real) => real?.[name]?.(...args));
    };
    const forward = (name, unloaded) => (...args) => {
        const api = current();
        return api ? api[name](...args) : unloaded(...args);
    };

    const proxy = {
        hydrate: (route, options) => {
            const api = current();
            if (api) return api.hydrate(route, options);
            if (route && (route.conversation || route.chat || route.a)) return load().then((real) => real?.hydrate(route, options));
            return undefined;
        },
        open: later("open"),
        close: forward("close", () => {}),
        setSize: later("setSize"),
        openHistory: later("openHistory"),
        openSettings: later("openSettings"),
        getStore: forward("getStore", () => null),
        markAiUsed: forward("markAiUsed", () => {}),
        askFromSearch: (...args) => {
            const api = current();
            if (api) return api.askFromSearch(...args);
            return load().then((real) => {
                if (!real) throw new Error("AI module unavailable");
                return real.askFromSearch(...args);
            });
        },
        // Where a question's loading cues go. Nothing is open before the
        // panel exists, so this is askSurface() for a shut panel.
        askSurface: forward("askSurface", ({ origin = "bar", followUp = false } = {}) => (
            origin === "bar" && !followUp && Boolean(doc.getElementById("searchLiveStatus")) ? "bar" : "panel"
        )),
        showPendingAnswer: forward("showPendingAnswer", () => {}),
        showAnswer: later("showAnswer"),
        showPublicConversation: later("showPublicConversation"),
        showPublicLoading: later("showPublicLoading"),
        showPublicUnavailable: later("showPublicUnavailable"),
        showSavedLoading: later("showSavedLoading"),
        showSavedUnavailable: later("showSavedUnavailable"),
        isShowingAnswer: forward("isShowingAnswer", () => false),
        aiRoute: forward("aiRoute", () => ({})),
        reopenAnswer: forward("reopenAnswer", () => false),
    };
    win.ShelahConversationUI = proxy;

    // Asking opens the panel: a click on an Ask button loads it, then goes on
    // as if the real handler had been there.
    const pending = new Set();
    for (const id of ASK_BUTTON_IDS) {
        const button = doc.getElementById(id);
        if (!button) continue;
        button.addEventListener("click", () => {
            if (current() || pending.has(button)) return;
            pending.add(button);
            load()
                .then(() => button.click())
                .catch(() => {})
                .finally(() => pending.delete(button));
        });
        for (const type of ["pointerenter", "focus"]) button.addEventListener(type, () => modules.warm(), { passive: true });
    }
    // A question typed in the bar is the other way in.
    doc.getElementById("searchForm")?.addEventListener("focusin", () => modules.warm(), { passive: true });

    // The phone's search tray (Ask + history) belongs to the panel.
    const watchTray = () => {
        if (doc.body?.classList.contains("mobile-search-open")) void load({ quiet: true }).catch(() => {});
    };
    if (typeof win.MutationObserver === "function" && doc.body) {
        new win.MutationObserver(watchTray).observe(doc.body, { attributes: true, attributeFilter: ["class"] });
    }
    watchTray();

    // A deep link that opens a conversation or an answer.
    const route = getRoute();
    if (route.conversation || route.chat || route.a) void load({ quiet: true }).catch(() => {});

    // A first-time visitor gets the "ask me" tip, which is the panel's: once
    // they do something (so not for a crawler or a speed test) the panel loads
    // in the background and the tip follows its own timer.
    if (!flagSet(win, AI_USED_KEY) && !flagSet(win, TIP_DISMISSED_KEY)) {
        const start = () => {
            for (const type of ["pointerdown", "keydown", "scroll", "wheel", "touchstart"]) doc.removeEventListener(type, start, true);
            if (!win.ShelahSlowNet?.()) afterIdle(() => void load({ quiet: true }).catch(() => {}), win);
        };
        for (const type of ["pointerdown", "keydown", "scroll", "wheel", "touchstart"]) {
            doc.addEventListener(type, start, { capture: true, passive: true });
        }
    }

    return { proxy, load, current, warm: () => modules.warm() };
}

// ── The siddur ─────────────────────────────────────────────────────────

/**
 * window.ShelahSiddur until siddur.js is loaded.
 *
 * Its table of contents (the Texts menu, the sidebar) is on every page, so a
 * menu waits until it is on screen and the browser is idle before it asks for
 * the chunk; a siddur page, or a search that may be a liturgy one, loads it
 * at once.
 *
 * @param {{ importer: () => Promise<any>, getRoute: () => any, win?: any, doc?: Document }} options
 *   importer resolves to the created siddur API.
 */
export function installSiddurGate({ importer, win = window, doc = document, getRoute }) {
    const cue = createLoadingCue({ doc, win });
    const siddur = memoizedImport(importer);
    const load = ({ quiet = false } = {}) => (quiet ? siddur.load() : withCue(cue, siddur.load()));
    const current = () => siddur.value;

    const later = (name) => (...args) => {
        const api = current();
        return api ? api[name](...args) : load({ quiet: true }).then((real) => real[name](...args));
    };
    const forward = (name, unloaded) => (...args) => {
        const api = current();
        return api ? api[name](...args) : unloaded(...args);
    };

    // mount -> [{ opts, settle }] for each table-of-contents mount point
    const waiting = new Map();
    const draw = (mount) => {
        const entry = waiting.get(mount);
        if (!entry) return;
        waiting.delete(mount);
        load({ quiet: true }).then((api) => api.renderToc(mount, entry.opts)).then(entry.resolve, entry.reject);
    };
    const renderToc = (mount, opts) => {
        const api = current();
        if (api) return api.renderToc(mount, opts);
        if (!mount) return Promise.resolve();
        const existing = waiting.get(mount);
        if (existing) {
            existing.opts = opts;
            return existing.promise;
        }
        /** @type {{ opts: any, promise: any, resolve: (value?: any) => void, reject: (error?: any) => void }} */
        const entry = { opts, promise: null, resolve: () => {}, reject: () => {} };
        entry.promise = new Promise((resolve, reject) => {
            entry.resolve = resolve;
            entry.reject = reject;
        });
        waiting.set(mount, entry);
        const start = () => afterIdle(() => draw(mount), win);
        if (typeof win.IntersectionObserver === "function") {
            const observer = new win.IntersectionObserver((records) => {
                if (!records.some((record) => record.isIntersecting)) return;
                observer.disconnect();
                start();
            });
            observer.observe(mount);
        } else {
            start();
        }
        return entry.promise;
    };

    const proxy = {
        prepare: later("prepare"),
        open: later("open"),
        find: later("find"),
        loadToc: later("loadToc"),
        // prepare() has finished (so the chunk is in) before a caller mounts.
        mount: (...args) => {
            const api = current();
            if (!api) throw new Error("The siddur module has not loaded");
            return api.mount(...args);
        },
        rerender: forward("rerender", () => null),
        scrollTo: forward("scrollTo", () => false),
        isShowing: forward("isShowing", () => false),
        close: forward("close", () => {}),
        renderToc,
        get wake() {
            return current()?.wake;
        },
    };
    win.ShelahSiddur = proxy;

    const route = getRoute();
    if (route.siddur) void load({ quiet: true }).catch(() => {});
    doc.getElementById("searchForm")?.addEventListener("focusin", () => siddur.warm(), { passive: true, once: true });

    return { proxy, load, current };
}

// ── The Hebrew keyboard ────────────────────────────────────────────────

/**
 * The keyboard's button shows only on a touch screen, after a touch: so the
 * module loads on the first touch or pen press in the search form (or on the
 * field once a touch was seen), installs, and is told about that press.
 *
 * @param {{ importer: () => Promise<(options?: object) => any>, win?: any, doc?: Document }} options
 *   importer resolves to installHebrewKeyboard.
 */
export function installKeyboardGate({ importer, win = window, doc = document }) {
    const keyboard = memoizedImport(async () => (await importer())());
    const form = doc.getElementById("searchForm");
    if (!form || !doc.getElementById("hebrewKeyboardBtn")) return { load: () => keyboard.load() };
    let touchType = "";
    let started = false;

    const replay = () => {
        try {
            doc.dispatchEvent(new win.PointerEvent("pointerdown", { pointerType: touchType, bubbles: true }));
        } catch {
            // No PointerEvent here: the next press tells the keyboard instead.
        }
    };
    const start = () => {
        if (started) return;
        started = true;
        doc.removeEventListener("pointerdown", onPress, true);
        form.removeEventListener("focusin", onFocus);
        keyboard.load().then(replay, () => {
            started = false;
            listen();
        });
    };
    const listen = () => {
        doc.addEventListener("pointerdown", onPress, { capture: true, passive: true });
        form.addEventListener("focusin", onFocus);
    };
    function onPress(event) {
        if (event.pointerType !== "touch" && event.pointerType !== "pen") return;
        touchType = event.pointerType;
        if (form.contains(/** @type {Node} */ (event.target))) start();
    }
    function onFocus() {
        if (touchType) start();
    }
    listen();
    return { load: () => keyboard.load() };
}
