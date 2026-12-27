/**
 * Globals the pages provide, for `npm run typecheck:js` (jsconfig.json).
 *
 * Types only: nothing here ships. Each shape is copied from the file that
 * defines the global (named in its comment). Several scripts are classic
 * (non-module) scripts whose top-level names are shared; the ones written as
 * an IIFE that assigns to `window` are declared here.
 */

// ---- Third-party libraries loaded by the page head (ShelahLibs) ----------

interface ShelahClerkSession {
    getToken(options?: { template?: string; skipCache?: boolean }): Promise<string | null>;
}
interface ShelahClerk {
    loaded?: boolean;
    user?: { id: string; fullName?: string | null; primaryEmailAddress?: { emailAddress: string } | null; emailAddresses?: Array<{ emailAddress: string }>; firstName?: string | null; username?: string | null; imageUrl?: string } | null;
    session?: ShelahClerkSession | null;
    load(options?: Record<string, unknown>): Promise<void>;
    signOut(options?: Record<string, unknown>): Promise<void>;
    openSignIn(options?: Record<string, unknown>): void;
    openUserProfile(options?: Record<string, unknown>): void;
    mountSignIn?(el: HTMLElement, options?: Record<string, unknown>): void;
    mountSignUp?(el: HTMLElement, options?: Record<string, unknown>): void;
    mountUserProfile?(el: HTMLElement, options?: Record<string, unknown>): void;
    unmountSignIn?(el: HTMLElement): void;
    unmountSignUp?(el: HTMLElement): void;
    unmountUserProfile?(el: HTMLElement): void;
    addListener(listener: (resources: Record<string, unknown>) => void): () => void;
    [key: string]: any;
}

interface ShelahFullCalendarApi {
    render(): void;
    destroy(): void;
    [key: string]: any;
}
declare const FullCalendar: {
    Calendar: new (el: HTMLElement, options: Record<string, unknown>) => ShelahFullCalendarApi;
    [key: string]: any;
};

declare const marked: {
    parse(src: string, options?: Record<string, unknown>): string;
    setOptions(options: Record<string, unknown>): void;
    [key: string]: any;
};
declare const DOMPurify: {
    sanitize(html: string, config?: Record<string, unknown>): string;
    [key: string]: any;
};
interface ShelahTurnstile {
    reset(widget?: string | HTMLElement): void;
    render(el: string | HTMLElement, options: Record<string, unknown>): string;
    remove?(widgetId?: string): void;
    [key: string]: any;
}

// ---- Shapes of the IIFE-style scripts ------------------------------------

/** static/js/i18n.js createTranslator() result. */
interface ShelahI18nApi {
    translate(lang: string, key: string, values?: Record<string, unknown>): string;
    name(lang: string, english: string): string | null;
    localName(lang: string, english: string): string;
    loadNames(lang: string): Promise<boolean>;
    loadCatalog(lang: string): Promise<boolean>;
    hasCatalog(lang: string): boolean;
    hasNames(lang: string): boolean;
    direction(lang: string): "ltr" | "rtl";
    normalize(value: unknown): string;
    chain(lang: string): string[];
    languages: ReadonlyArray<{ readonly code: string; readonly name: string; readonly dir: string }>;
}

/** static/js/load-region.js api. */
interface ShelahLoadRegionApi {
    RETRY_DELAYS_MS: readonly number[];
    FETCH_TIMEOUT_MS: number;
    loadRegion(el: HTMLElement, options: Record<string, any>): { ready: Promise<void>; reload(): Promise<void>; abort(): void };
    setRegionBusy(el: HTMLElement, busy: boolean, options?: { quiet?: boolean }): void;
    renderRegionError(el: HTMLElement, options: Record<string, any>): void;
    retryLater(el: HTMLElement, run: (attempt: number) => void, options?: Record<string, any>): void;
    fetchWithin(url: string, options?: Record<string, any>): Promise<Response>;
    beginRegionLoad(el: HTMLElement): AbortSignal;
    abortRegion(el: HTMLElement): void;
    [key: string]: any;
}

/** static/js/community-labels.js api. */
interface ShelahCommunityLabelsApi {
    he(community: string): string;
    label(community: string, lang?: string): string;
    sourceList(community: string, lang?: string): any;
    confidence(community: string, lang?: string): any;
    [key: string]: any;
}

/** static/js/hebrew-ref.js api. */
interface ShelahHebrewRefApi {
    hebrewNumeral(n: number): string;
    hebrewDate(...args: any[]): any;
    HEBREW_MONTHS: any;
    parseTorahRef(ref: string): any;
    parashaAt(...args: any[]): any;
    parashotInChapter(...args: any[]): any;
    parashotForRef(...args: any[]): any;
    parashaLabel(...args: any[]): any;
    parashaStartLabel(...args: any[]): any;
    parashotByBook: any;
    PARASHOT: any;
    [key: string]: any;
}

/** shell.js window.ShelahPrefs. */
interface ShelahPrefsApi {
    set(key: string, value: unknown): void;
    save(): void;
}

/** shell.js window.ShelahReaderText. */
interface ShelahReaderTextApi {
    reloadIfChanged(): boolean;
    [key: string]: any;
}

/** index.html head: the lazy library loader. */
interface ShelahLibsApi {
    load(name: "clerk" | "fullcalendar" | string): Promise<boolean>;
    [key: string]: any;
}
/** index.html head: the deferred stylesheet state. */
interface ShelahStylesApi {
    done?: boolean;
    [key: string]: any;
}

// ---- window --------------------------------------------------------------

interface Window {
    Clerk?: ShelahClerk;
    APP_CLERK?: ShelahClerk;
    __internal_ClerkUICtor?: any;
    FullCalendar?: typeof FullCalendar;
    marked?: typeof marked;
    DOMPurify?: typeof DOMPurify;
    Motion?: any;
    si?: (...args: unknown[]) => void;
    siq?: unknown[];
    turnstile?: ShelahTurnstile;
    __turnstileToken?: string;
    __shelahLegacyBookmarkBound?: boolean;
    __shelahEarlyErrors?: unknown[];

    ShelahI18n: ShelahI18nApi;
    /** Icon name to SVG path; the built shell.js sets it, source files do not. */
    ShelahIconPaths?: Record<string, string>;
    ShelahConvIconPaths?: Record<string, string>;
    /** True on Data Saver or 2G, where the browser reports it. */
    ShelahSlowNet?: () => boolean;
    ShelahLoadRegion?: ShelahLoadRegionApi;
    ShelahCommunityLabels?: ShelahCommunityLabelsApi;
    ShelahHebrewRef?: ShelahHebrewRefApi;
    ShelahPrefs?: ShelahPrefsApi;
    ShelahReaderText?: ShelahReaderTextApi;
    ShelahLibs?: ShelahLibsApi;
    ShelahStyles?: ShelahStylesApi;

    // Set by the ES modules (main.js, router.js, state.js, motion.js, ...).
    // router.js exports everything but markNotFound from its `export {}` list; the window object has it.
    ShelahRouter?: typeof import("./router.js") & { markNotFound(): void };
    ShelahState?: Record<string, any>;
    appState: any;
    ShelahMotion?: Record<string, any>;
    ShelahModules?: Record<string, any>;
    // A lazy-modules.js proxy until the panel chunk is installed, then installConversationUI()'s API.
    ShelahConversationUI?: Record<string, any>;
    ShelahConversationEntry?: typeof import("./conversation-entry.js");
    ShelahSourceCards?: typeof import("./source-cards.js");
    ShelahCommentaryPreload?: typeof import("./commentary-preload.js");
    ShelahAskHistory?: typeof import("./ask-history.js");
    /** What the reader has open, for an AI question (shell.js currentReadingRef). */
    ShelahReading?: { currentRef: () => string };
    ShelahTextVersions?: ReturnType<typeof import("./text-versions.js").installTextVersionPicker>;
    // A lazy-modules.js proxy until the siddur chunk loads, then createSiddur()'s API.
    ShelahSiddur?: Record<string, any>;
    ShelahAnswerLink?: { panel: any };
    ShelahCalendarDetail?: Record<string, any>;
    /** Consent-gated custom analytics events (shell.js trackEvent). */
    ShelahAnalytics?: { track: (name: string, data?: Record<string, string | number | boolean>) => void };
    ShelahClerkAppearance?: (...args: any[]) => any;
    ShelahClerkLocalization?: Record<string, any>;

    // Reader state shell.js keeps on window.
    currentTextPayload?: any;
    currentTextPayloadChain?: any[];
    currentTextAnchorTitle?: string;
    currentPrayerContent?: any;
    currentPrayerName?: string;
    currentPrayerIsHtml?: boolean;
    currentPrayerParagraphPairs?: any[];
    currentCommunityData?: any;
    readerErrorTitleRef?: string;
    readerTouchListenerEl?: HTMLElement | null;
    readerTouchHandlers?: Array<(event: TouchEvent) => void> | null;
    readerScrollUpHandler?: (() => void) | null;
    readerScrollUpListenerEl?: HTMLElement | null;

    // Functions shell.js assigns for inline handlers and other scripts.
    openCalendarModal?: (options?: { fromRoute?: boolean }) => void;
    closeCalendarModal?: () => Promise<void> | void;
    searchByCity?: () => Promise<void>;
    openCitySearch?: () => void;
}

// ---- Classic-script globals from static/js/topbar_shared.js ---------------

declare function siteLanguage(value: unknown): string;
declare function applyHtmlLanguage(lang: string): void;
declare function applyLanguagePreference(lang: string, options?: Record<string, any>, languageManualKey?: string): string;
declare function withThemeReveal(change: () => void): void;
declare function computeFloatingMenuPosition(menuEl: HTMLElement, triggerEl: HTMLElement, options?: Record<string, any>): any;
declare function closeCalendarModal(): Promise<void> | void;
declare function searchByCity(): Promise<void>;

// ---- DOM lookups ---------------------------------------------------------
// Every selector in this code base names markup the pages render (HTML
// elements), but lib.dom types a plain selector string as Element. Narrowing
// the string overloads to HTMLElement keeps `.dataset`, `.style`, `.offsetTop`
// and friends checkable. Anything that needs a tag-specific type (input value,
// dialog open) still casts at the call site.
interface ParentNode {
    querySelector<K extends keyof HTMLElementTagNameMap>(selectors: K): HTMLElementTagNameMap[K] | null;
    querySelector(selectors: string): HTMLElement | null;
    querySelectorAll<K extends keyof HTMLElementTagNameMap>(selectors: K): NodeListOf<HTMLElementTagNameMap[K]>;
    querySelectorAll(selectors: string): NodeListOf<HTMLElement>;
}
interface Element {
    closest(selectors: string): HTMLElement | null;
}

// Browser APIs that are not in lib.dom yet.
interface Navigator {
    /** Network Information API (Chromium). */
    connection?: { saveData?: boolean; effectiveType?: string };
    /** iOS Safari only: true when launched from the home screen. */
    standalone?: boolean;
    userAgentData?: { mobile?: boolean };
}
