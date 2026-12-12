import { getMinhag, getState, onMinhagChange, setState, subscribe } from "./state.js";
import {
    installGlobalErrorBoundary,
    installSemanticBookmarking,
    loadSemanticBookmarks,
    saveSemanticBookmark,
} from "./reader-ui.js";
import {
    installDailyPrewarm,
    prewarmDailyStudy,
    installZmanim,
    fetchZmanimAPI,
    setZmanimLocationLabel,
    setCurrentZmanimLocationLabel,
    cacheZmanimLocation,
    getZmanimLocation,
    getSunset,
    refreshZmanimDisplay,
} from "./zmanim.js";
import { installRouter, readRoute } from "./router.js";
import * as commentaryPreload from "./commentary-preload.js";
import * as askHistory from "./ask-history.js";
import { installConversationGate, installKeyboardGate, installSiddurGate } from "./lazy-modules.js";
import { installMinhagSetting } from "./minhag-setting.js";
import { installTextVersionPicker } from "./text-versions.js";

// The reader's commentary sidebar: finds the verse in view and preloads its
// commentary (index.html's ensureCommentaryPreloader builds the preloader).
window.ShelahCommentaryPreload = commentaryPreload;
// The /history page and the shelf's stored-answer entries (index.html's
// displayAskHistoryPage / openShelfItem / promoteShelfAsk).
window.ShelahAskHistory = askHistory;

// The AI panel, its answer share/link controls and the source cards load on
// the first ask (lazy-modules.js). Fetching is separate from installing so a
// hover can warm the chunk without touching the page.
function fetchConversationModules() {
    return Promise.all([
        import("./conversation-ui.js"),
        import("./source-cards.js"),
        import("./answer-link.js"),
        import("./answer-share.js"),
    ]).then(([ui, sourceCards, link, share]) => ({ ui, sourceCards, link, share }));
}

// "Copy link" + public share state for one placement, backed by one share
// store. A public (/a/<token>) answer has no history id, so it stays hidden.
function installAnswerLinkPlacement(modules, root, share) {
    const link = modules.link.installAnswerLink(root, { getLinkUrl: share.linkFor });
    const state = modules.share.installShareState(root, share);
    return {
        show(data) {
            link.show(data);
            state.show(modules.link.answerIdOf(data));
        },
        hide() {
            link.hide();
            state.hide();
        },
    };
}

// Runs once, when the panel's chunk has arrived.
function installConversation(modules) {
    // Source-card markup for the conversation panel (and any classic-script caller).
    window.ShelahSourceCards = modules.sourceCards;
    // "Copy link" on a stored answer: conversation-ui.js moves the control
    // into the answer turn showing it and calls .show per answer. The copied
    // link is public (/a/<token>, static/js/answer-share.js).
    const answerShare = modules.share.createAnswerShare();
    window.ShelahAnswerLink = {
        panel: installAnswerLinkPlacement(modules, document.getElementById("convAnswerLink"), answerShare),
    };
    return modules.ui.installConversationUI();
}

// installZmanim()'s dependency contract: the module takes these eight inline
// classic-script globals as an explicit `deps` object instead of reaching
// for `window.*` itself.
// This is the one place that reach happens -- main.js is the documented
// wiring boundary between the classic script and the ES modules, same as
// buildAuthHeaders's window.authHeaders reach elsewhere, but centralized
// here instead of repeated inside the module's own function bodies.
function buildZmanimDeps() {
    return {
        t: window.t,
        isHebrewMode: window.isHebrewMode,
        translateHolidayName: window.translateHolidayName,
        formatOmerLabel: window.formatOmerLabel,
        formatWeeklyShabbatLabel: window.formatWeeklyShabbatLabel,
        translateShabbatWarning: window.translateShabbatWarning,
        escapeHtml: window.escapeHtml,
        setHebrewDate: window.setLocationHebrewDate,
    };
}

// The siddur's dependencies on the classic script (static/js/siddur.js),
// gathered here like buildZmanimDeps.
function buildSiddurDeps() {
    return {
        t: (key, values) => window.t(key, values),
        isHebrewMode: () => window.isHebrewMode(),
        // A siddur title or gloss in the language on screen (names catalog);
        // English and Hebrew use the siddur's own two languages.
        localName: (english) => {
            const i18n = window.ShelahI18n;
            const lang = i18n?.normalize(document.documentElement.getAttribute("lang"));
            return !i18n || lang === "en" || lang === "he" ? english : i18n.localName(lang, english);
        },
        escapeHtml: (text) => window.escapeHtml(text),
        applyHebrewDisplaySettings: (text) => window.applyHebrewDisplaySettings?.(text) ?? text,
        getPrefs: () => window.appState?.prefs || {},
        getMinhag,
        getSunset,
        getLocation: getZmanimLocation,
        reduceMotion: () => Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches),
        // Scrolling a service moves the URL to the section being read:
        // replaceState, so Back leaves the service rather than stepping
        // through its sections (audit U4).
        // Only while the URL is a siddur page: a late scroll event must never
        // pull another view's URL back to the siddur.
        replaceRoute: (value) => {
            const router = window.ShelahRouter;
            if (router?.readRoute().siddur) router.pushRoute({ siddur: value }, { replace: true });
        },
    };
}

function initModules() {
    installGlobalErrorBoundary();
    installSemanticBookmarking();
    installDailyPrewarm();
    void installZmanim(buildZmanimDeps());

    window.ShelahModules = {
        // ai-service.js arrives with the panel; only the panel's store calls this.
        askAi: (...args) => import("./ai-service.js").then((ai) => ai.askAi(...args)),
        loadSemanticBookmarks,
        saveSemanticBookmark,
        prewarmDailyStudy,
        fetchZmanimAPI,
        setZmanimLocationLabel,
        setCurrentZmanimLocationLabel,
        cacheZmanimLocation,
        getZmanimLocation,
        refreshZmanimDisplay,
        getState,
        setState,
        subscribe,
    };

    // installRouter's handler fires on popstate (back/forward); the initial
    // hydrate call handles the URL the page was actually loaded with, since
    // popstate never fires for that first load.
    // Before the initial hydrate, so a /chat/<id> link finds the UI ready.
    installConversationGate({ fetchModules: fetchConversationModules, install: installConversation, getRoute: readRoute });
    // The on-screen Hebrew/English keyboard under the search bar: loads on the first touch.
    installKeyboardGate({ importer: () => import("./hebrew-keyboard.js").then((m) => m.installHebrewKeyboard) });
    installMinhagSetting();
    // The reader settings' edition/translation picker. shell.js asks it for
    // each /api/text query and redraws it per text; a pick or a new community
    // reloads the open text when that changes what it would fetch.
    window.ShelahTextVersions = installTextVersionPicker({
        getMinhag,
        t: (key, values) => window.t(key, values),
        onPick: () => window.ShelahReaderText?.reloadIfChanged?.(),
    });
    window.ShelahReaderText?.reloadIfChanged?.();
    onMinhagChange(() => window.ShelahReaderText?.reloadIfChanged?.());
    // The siddur view (index.html displaySiddur) and its menus.
    installSiddurGate({
        importer: () => import("./siddur.js").then((m) => m.createSiddur({ deps: buildSiddurDeps() })),
        getRoute: readRoute,
    });
    // A new community setting redraws the siddur page on screen (its nusach notice).
    onMinhagChange(() => window.ShelahSiddur?.rerender?.());
    window.renderSiddurMenus?.();

    // `saved`: where the reader was on the entry Back/Forward returns to
    // (index.html flushViewScroll, audit U-7).
    installRouter((route, /** @type {{ direction?: string, saved?: any, left?: any }} */ { direction, saved, left } = {}) => window.hydrateRoute?.(route, { direction, saved, left }));
    window.hydrateRoute?.(readRoute(), { isInitial: true });
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initModules, { once: true });
} else {
    initModules();
}
