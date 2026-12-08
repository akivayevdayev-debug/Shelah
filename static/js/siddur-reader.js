// Siddur markup and reader behavior (Prayers redesign, audit §2.5).
//
// One table of contents feeds every entry point (the Texts menu, the
// sidebar, the rite's landing page) -- audit N6's "one navigation model".
// A service reads as one continuous page in the siddur's own order, its
// sections addressable by path (/siddur/<rite>/<service>/<section>) and
// listed in a sticky section picker; scrolling moves the URL with
// replaceState, never a new history entry (audit U2/U4).
//
// Lines arrive typed (backend/siddur_lines.py). Each type has its own
// non-color cue (WCAG 1.4.1): instructions are smaller and set off by a
// dotted inline-start rule; conditional text by a solid rule and its label;
// a rubric that applies today gets a visible "Today" badge, not a tint.
// Line HTML is the server's sanitized subset (b/i/small/br); it is
// re-checked here before insertion.

import { icon } from "./icons.js";

const SAFE_TAG_RE = /<(?!\/?(?:b|i|small)>|br>)/g;

export function safeLineHtml(html) {
    return String(html || "").replace(SAFE_TAG_RE, "&lt;");
}

export function sitePath(rite, service = null, section = null) {
    return `/${["siddur", rite, service, section].filter(Boolean).join("/")}`;
}

export function routeValue(rite, service = null, section = null) {
    return [rite, service, section].filter(Boolean).join("/");
}

// "edot-hamizrach/shacharit/amida" -> parts, or null when malformed.
const VALUE_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*(?:\/[a-z0-9]+(?:-[a-z0-9]+)*){0,2}$/;

export function parseValue(value) {
    const text = String(value || "");
    if (!VALUE_RE.test(text)) return null;
    const [rite, service = null, section = null] = text.split("/");
    return { rite, service, section };
}

// Where a route value points in the toc: { occasion, service, section,
// index } (section null for a multi-section service opened without one),
// or null when the toc has no such page.
export function locate(toc, { service, section }) {
    if (!service) return { occasion: null, service: null, section: null, index: -1 };
    const services = [];
    for (const occasion of toc.occasions) {
        for (const entry of occasion.services) services.push({ occasion, entry });
    }
    const index = services.findIndex(({ entry }) => entry.slug === service);
    if (index === -1) return null;
    const { occasion, entry } = services[index];
    if (section) {
        if (entry.sections.length === 1) return null;
        const found = entry.sections.find((s) => s.slug === section);
        if (!found) return null;
        return { occasion, service: entry, section: found, index, services };
    }
    return { occasion, service: entry, section: entry.sections.length === 1 ? entry.sections[0] : null, index, services };
}

// The siddur data names everything in Hebrew and English. Other languages
// take their own spelling of an English title or gloss from the app's names
// catalog (static/js/i18n.js); the app installs the lookup (siddur.js) and it
// is the identity everywhere else (tests, English).
let ownName = (english) => english;

export function setNameLookup(lookup) {
    ownName = typeof lookup === "function" ? lookup : (english) => english;
}

export function localName(english) {
    return english ? ownName(english) || english : english;
}

// Hebrew's own wording of an English title or gloss ("On waking" ->
// "בהשכמה"), or "" when the catalog has none. A Hebrew page shows this
// instead of the English line it used to carry under each Hebrew name.
/** @type {(english: string) => string} */
let ownHebrewName = () => "";

export function setHebrewNameLookup(lookup) {
    ownHebrewName = typeof lookup === "function" ? lookup : () => "";
}

export function hebrewName(english) {
    return english ? ownHebrewName(english) || "" : "";
}

function titleFor(entry, isHebrew) {
    return isHebrew ? entry.title.he : localName(entry.title.en);
}

function searchKey(text) {
    return String(text || "")
        .normalize("NFKD")
        .replace(/[\u0591-\u05c7\u0300-\u036f]/g, "")
        .toLowerCase()
        .replace(/[^\p{L}\p{N}]+/gu, " ")
        .trim();
}

// The siddur page a search names ("shacharit", "Kabbalat Shabbat", "חנוכה"):
// an exact service or section title wins; a longer query may also be the
// start of a service title. Nothing matches from the middle of a title
// ("shabbat" stays the tractate) and sections only match exactly ("psalms"
// stays the book). Returns a route value or null.
export function findPage(toc, query) {
    const key = searchKey(query);
    if (!key) return null;
    const services = (toc?.occasions || []).flatMap((occasion) => occasion.services);
    const namesOf = (item) => [item.title.en, item.title.he].map(searchKey);
    const exact = services.find((service) => namesOf(service).includes(key));
    if (exact) return routeValue(toc.rite.slug, exact.slug);
    for (const service of services) {
        if (service.sections.length < 2) continue;
        const section = service.sections.find((candidate) => namesOf(candidate).includes(key));
        if (section) return routeValue(toc.rite.slug, service.slug, section.slug);
    }
    const partial = key.length >= 5 ? services.find((service) => namesOf(service).some((name) => name.startsWith(key))) : null;
    return partial ? routeValue(toc.rite.slug, partial.slug) : null;
}

// The label a view gets (tab title, Recent, bookmarks).
export function viewLabel(toc, where, { t, isHebrew = false }) {
    const rite = isHebrew ? toc.rite.title.he : localName(toc.rite.title.en);
    if (!where?.service) return t('siddur_reader.siddur_with_rite', { rite });
    const service = titleFor(where.service, isHebrew);
    if (where.section && where.service.sections.length > 1) return `${titleFor(where.section, isHebrew)} · ${service}`;
    return service;
}

// ─── Table of contents (menus) ──────────────────────────────────────────────

export function tocMarkup(toc, { t, escapeHtml, isHebrew = false, current = null, compact = false }) {
    const groups = toc.occasions.map((occasion, index) => {
        const links = occasion.services.map((service) => {
            const primary = titleFor(service, isHebrew);
            // The Hebrew name beside the language's own; a Hebrew page has no
            // second line (an English transliteration under every name).
            const alt = isHebrew ? "" : `
                <span class="siddur-toc-alt" lang="he" dir="rtl">${escapeHtml(service.title.he)}</span>`;
            const isCurrent = current === service.slug;
            return `<li><a class="siddur-toc-link" href="${sitePath(toc.rite.slug, service.slug)}" data-siddur-path="${routeValue(toc.rite.slug, service.slug)}"${isCurrent ? ' aria-current="page"' : ""}>
                <span class="siddur-toc-name">${escapeHtml(primary)}</span>${alt}
            </a></li>`;
        }).join("");
        const heading = escapeHtml(isHebrew ? occasion.title.he : localName(occasion.title.en));
        if (compact) {
            const open = index === 0 || occasion.services.some((s) => s.slug === current);
            return `<details class="siddur-toc-group"${open ? " open" : ""}><summary class="siddur-toc-occasion">${heading}</summary><ul class="siddur-toc-list">${links}</ul></details>`;
        }
        return `<section class="siddur-toc-group"><h4 class="siddur-toc-occasion">${heading}</h4><ul class="siddur-toc-list">${links}</ul></section>`;
    }).join("");
    const rite = escapeHtml(isHebrew ? toc.rite.title.he : localName(toc.rite.title.en));
    return `<nav class="siddur-toc${compact ? " siddur-toc-compact" : ""}" aria-label="${escapeHtml(t('siddur_reader.siddur'))}">
        <a class="siddur-toc-rite" href="${sitePath(toc.rite.slug)}" data-siddur-path="${toc.rite.slug}">${rite}</a>
        ${groups}
    </nav>`;
}

// ─── Rite landing page ──────────────────────────────────────────────────────

function attributionMarkup(toc, { t, escapeHtml }) {
    const { he, en } = toc.source;
    return `<footer class="siddur-attribution">${escapeHtml(t("siddur_reader.attribution", {
        index: localName(toc.source.index),
        heTitle: localName(he.title),
        heLicense: he.license,
        enTitle: localName(en.title),
        enLicense: en.license,
    }))}</footer>`;
}

// A transliterated name stays marked as English only while it is the English
// spelling; another language's own spelling takes the page's language.
function cardNameAttrs(english) {
    return localName(english) === english ? ' lang="en" dir="ltr"' : "";
}

export function landingMarkup(toc, { t, escapeHtml, isHebrew = false }) {
    const occasions = toc.occasions.map((occasion) => `
        <section class="siddur-landing-group" aria-labelledby="siddur-occ-${occasion.slug}">
            <h2 class="siddur-landing-occasion" id="siddur-occ-${occasion.slug}">${escapeHtml(isHebrew ? occasion.title.he : localName(occasion.title.en))}</h2>
            <ul class="siddur-landing-grid">${occasion.services.map((service) => `
                <li><a class="siddur-card" href="${sitePath(toc.rite.slug, service.slug)}" data-siddur-path="${routeValue(toc.rite.slug, service.slug)}">
                    <span class="siddur-card-he" lang="he" dir="rtl">${escapeHtml(service.title.he)}</span>
                    ${isHebrew ? "" : `<span class="siddur-card-en"${cardNameAttrs(service.title.en)}>${escapeHtml(localName(service.title.en))}</span>`}
                    <span class="siddur-card-gloss">${escapeHtml(isHebrew ? hebrewName(service.gloss) : localName(service.gloss || ""))}</span>
                </a></li>`).join("")}
            </ul>
        </section>`).join("");
    return `<article class="siddur-page siddur-landing">
        <div class="siddur-today-slot" data-siddur-today></div>
        ${occasions}
        ${attributionMarkup(toc, { t, escapeHtml })}
    </article>`;
}

// ─── Nusach for the reader's community ─────────────────────────────────────

// The rite each community (state.js minhag) prays from. Sephardi readers get
// Edot HaMizrach too: it is the Sephardi siddur (Nusach Sefard is the
// Hasidic Ashkenazi rite, not a Sephardi one). The checked-in data has no
// Nusach Ashkenaz, so an Ashkenazi reader is told so rather than shown
// another rite silently.
export const MINHAG_RITES = Object.freeze({
    sephardi: "edot-hamizrach",
    mizrahi: "edot-hamizrach",
    ashkenazi: "ashkenaz",
});

export function nusachNoticeMarkup(toc, minhag, { t, escapeHtml, isHebrew = false }) {
    const wanted = MINHAG_RITES[minhag];
    if (!wanted || wanted === toc.rite.slug) return "";
    const rite = toc.rite.title;
    return `<p class="siddur-nusach-notice" role="note" data-siddur-nusach-notice>${escapeHtml(t(
        "siddur_reader.ashkenaz_not_here_yet",
        { rite: isHebrew ? rite.he : localName(rite.en) },
    ))}</p>`;
}

// ─── Service page ───────────────────────────────────────────────────────────

const LAYOUTS_WITH_ENGLISH = new Set(["bilingual", "bilingual-reverse", "interleaved", "english"]);

// The Hebrew and English spans a line shows in `layout`.
// A heading's English is a title (in names.json), so it reads in the page's own
// language; prayer text stays the English translation.
function lineBody(line, layout, applyHebrew, ownTitle = "") {
    const he = line.he ? safeLineHtml(applyHebrew(line.he)) : "";
    let en = "";
    if (ownTitle) en = escapeTitle(ownTitle);
    else if (line.en) en = safeLineHtml(line.en);
    const enLang = ownTitle ? (globalThis.document?.documentElement?.lang || "en") : "en";
    const heSpan = `<span class="siddur-he" lang="he" dir="rtl">${he}</span>`;
    const enSpan = `<span class="siddur-en" lang="${enLang}" dir="${ownTitle ? "auto" : "ltr"}">${en}</span>`;
    if (layout === "english") return en ? enSpan : heSpan;
    let body = he ? heSpan : "";
    if (en && LAYOUTS_WITH_ENGLISH.has(layout)) body += enSpan;
    return body || enSpan;
}

function escapeTitle(text) {
    return String(text).replace(/[&<>"']/g, (c) => `&#${c.codePointAt(0)};`);
}

function lineMarkup(line, sectionSlug, { layout, applyHebrew, today, t, escapeHtml }) {
    const own = line.t === "heading" && line.en ? localName(line.en) : "";
    const body = lineBody(line, layout, applyHebrew, own && own !== line.en ? own : "");
    const when = Array.isArray(line.when) ? line.when : [];
    const isToday = when.some((tag) => today.has(tag));
    const whenAttr = when.length ? ` data-when="${when.join(" ")}"` : "";
    // A passage split out of a segment shares its `n`; `part` keeps the id unique.
    const lineId = line.part ? `${line.n}-${line.part}` : `${line.n}`;
    const attrs = `id="siddur-${sectionSlug}-${lineId}" data-n="${line.n}"${whenAttr}${isToday ? " data-today" : ""}`;
    const badge = isToday ? `<span class="siddur-today-badge">${escapeHtml(t('siddur_reader.today'))}</span>` : "";
    const label = line.label ? `<span class="siddur-label" lang="he" dir="rtl">${escapeHtml(line.label)}</span>` : "";
    switch (line.t) {
        case "heading":
            return `<h3 class="siddur-line siddur-heading" ${attrs}>${body}</h3>`;
        case "instruction":
            return `<p class="siddur-line siddur-instruction" ${attrs}>${badge}${body}</p>`;
        case "conditional":
            return `<div class="siddur-line siddur-conditional" ${attrs}>${badge}${label}<p>${body}</p></div>`;
        default:
            return `<p class="siddur-line siddur-prayer" ${attrs}>${body}</p>`;
    }
}

export function serviceMarkup(toc, where, payload, {
    layout = "hebrew", applyHebrew = (s) => s, today = new Set(), t, escapeHtml, isHebrew = false,
}) {
    const { service, occasion, index, services } = where;
    const rite = toc.rite.slug;
    const multi = service.sections.length > 1;
    const sectionsBySlug = new Map(payload.sections.map((s) => [s.slug, s]));
    const showEnglish = layout !== "hebrew";

    const picker = multi ? `
        <nav class="siddur-sections" aria-label="${escapeHtml(t('siddur_reader.sections'))}">
            <ol class="siddur-sections-list">${service.sections.map((sec, i) => `
                <li><a class="siddur-section-chip" href="${sitePath(rite, service.slug, sec.slug)}" data-siddur-section="${sec.slug}"${i === 0 ? ' aria-current="location"' : ""}>${escapeHtml(titleFor(sec, isHebrew))}</a></li>`).join("")}
            </ol>
            <p class="siddur-progress" aria-live="off"><span data-siddur-progress>1</span> / ${service.sections.length}</p>
        </nav>` : "";

    const sections = service.sections.map((sec) => {
        const data = sectionsBySlug.get(sec.slug) || { lines: [] };
        const noEnglish = showEnglish && !sec.english
            ? `<p class="siddur-note">${escapeHtml(t('siddur_reader.no_english_translation_for_this_section'))}</p>`
            : "";
        const lines = data.lines.map((line) => lineMarkup(line, sec.slug, { layout, applyHebrew, today, t, escapeHtml })).join("");
        const title = multi ? `<h2 class="siddur-section-title" id="siddur-sec-${sec.slug}-title">
                <span lang="he" dir="rtl">${escapeHtml(sec.title.he)}</span>
                ${isHebrew ? "" : `<span class="siddur-section-alt"${cardNameAttrs(sec.title.en)}>${escapeHtml(localName(sec.title.en))}</span>`}
            </h2>` : "";
        const labelledBy = multi ? ` aria-labelledby="siddur-sec-${sec.slug}-title"` : "";
        return `<section class="siddur-section" id="siddur-sec-${sec.slug}" data-siddur-section-body="${sec.slug}"${labelledBy}>
            ${title}${noEnglish}<div class="siddur-lines">${lines}</div>
        </section>`;
    }).join("");

    const neighbor = (offset, rel, label) => {
        const other = services[index + offset];
        if (!other) return "";
        return `<a class="siddur-next-link" rel="${rel}" href="${sitePath(rite, other.entry.slug)}" data-siddur-path="${routeValue(rite, other.entry.slug)}">
            <span class="siddur-next-dir">${escapeHtml(label)}</span>
            <span class="siddur-next-name">${escapeHtml(titleFor(other.entry, isHebrew))}</span>
        </a>`;
    };

    return `<article class="siddur-page siddur-service" data-siddur-service="${service.slug}">
        <header class="siddur-service-head">
            <nav class="siddur-breadcrumb" aria-label="${escapeHtml(t('siddur_reader.breadcrumb'))}">
                <a href="${sitePath(rite)}" data-siddur-path="${rite}">${escapeHtml(t('siddur_reader.siddur'))}</a>
                ${icon("caret-right", { size: 12, className: "siddur-breadcrumb-sep" })}
                <span>${escapeHtml(isHebrew ? occasion.title.he : localName(occasion.title.en))}</span>
            </nav>
            <p class="siddur-service-gloss">${escapeHtml(isHebrew ? hebrewName(service.gloss) : `${service.title.he} · ${localName(service.gloss || "")}`)}</p>
            <div class="siddur-service-actions">
                <button type="button" class="siddur-chip" data-siddur-action="wake" aria-pressed="false" hidden>${escapeHtml(t('siddur_reader.keep_screen_on'))}</button>
                <a class="siddur-chip siddur-continue" data-siddur-continue hidden href="#"></a>
            </div>
        </header>
        <div class="siddur-today-slot" data-siddur-today></div>
        ${picker}
        ${sections}
        <nav class="siddur-next" aria-label="${escapeHtml(t('siddur_reader.other_services'))}">
            ${neighbor(-1, "prev", t('siddur_reader.previous'))}${neighbor(1, "next", t('siddur_reader.next'))}
        </nav>
        ${attributionMarkup(toc, { t, escapeHtml })}
    </article>`;
}

// ─── Behavior ───────────────────────────────────────────────────────────────

// Moves the picker's own strip, and nothing else, so `chip` is in view. Not
// chip.scrollIntoView(): that scrolls every scrollable ancestor too, and a
// scroll the script starts cancels the smooth scroll already under way on the
// page -- picking a section far down the page died at the first section
// boundary it crossed, with the URL stopped on that section.
function revealChip(chip) {
    const strip = chip.closest?.(".siddur-sections-list");
    if (!strip) return;
    const chipBox = chip.getBoundingClientRect();
    const stripBox = strip.getBoundingClientRect();
    if (chipBox.left < stripBox.left) strip.scrollLeft += chipBox.left - stripBox.left;
    else if (chipBox.right > stripBox.right) strip.scrollLeft += chipBox.right - stripBox.right;
}

// Keeps the section picker (aria-current + progress) on the section being
// read and calls onSection(slug) when it changes. The section counted as
// being read is the last one whose top has passed a line a third of the
// way down the viewport. Returns a stop() function.
/** @param {HTMLElement} root
 *  @param {{ onSection?: (slug: string) => void, win?: any }} [options] */
export function trackSections(root, { onSection = () => {}, win = globalThis.window } = {}) {
    const bodies = Array.from(root.querySelectorAll("[data-siddur-section-body]"));
    const chips = new Map(Array.from(root.querySelectorAll("[data-siddur-section]")).map((chip) => [chip.dataset.siddurSection, chip]));
    const progress = root.querySelector("[data-siddur-progress]");
    if (bodies.length < 2 || !win) return () => {};
    let current = null;
    let frame = 0;

    const setCurrent = (slug, { quiet = false } = {}) => {
        if (slug === current) return;
        current = slug;
        chips.forEach((chip, key) => {
            if (key === slug) {
                chip.setAttribute("aria-current", "location");
                revealChip(chip);
            } else {
                chip.removeAttribute("aria-current");
            }
        });
        if (progress) progress.textContent = String(bodies.findIndex((b) => b.dataset.siddurSectionBody === slug) + 1);
        if (!quiet) onSection(slug);
    };

    // The first measure only syncs the picker: opening a page is not the
    // reader moving to a section.
    const measure = (quiet = false) => {
        frame = 0;
        const line = (win.innerHeight || 0) / 3;
        let slug = bodies[0].dataset.siddurSectionBody;
        for (const body of bodies) {
            if (body.getBoundingClientRect().top <= line) slug = body.dataset.siddurSectionBody;
            else break;
        }
        setCurrent(slug, { quiet });
    };
    const onScroll = () => {
        if (!frame) frame = win.requestAnimationFrame(() => measure(false));
    };
    win.addEventListener("scroll", onScroll, { passive: true, capture: true });
    measure(true);
    return () => {
        win.removeEventListener("scroll", onScroll, { capture: true });
        if (frame) win.cancelAnimationFrame(frame);
    };
}

export function scrollToSection(root, slug, { reduceMotion = false } = {}) {
    if (!/^[a-z0-9-]+$/.test(String(slug || ""))) return false;
    const target = root.querySelector(`[data-siddur-section-body="${slug}"]`);
    if (!target) return false;
    target.scrollIntoView({ block: "start", behavior: reduceMotion ? "auto" : "smooth" });
    return true;
}

// Where each service was left: { "<rite>/<service>": "<section>" }.
const POSITION_KEY = "shelah.siddur.position";

export function readPosition(key, storage = globalThis.localStorage) {
    try {
        const all = JSON.parse(storage?.getItem(POSITION_KEY) || "{}");
        return typeof all?.[key] === "string" ? all[key] : null;
    } catch {
        return null;
    }
}

export function writePosition(key, section, storage = globalThis.localStorage) {
    try {
        const all = JSON.parse(storage?.getItem(POSITION_KEY) || "{}") || {};
        all[key] = section;
        storage?.setItem(POSITION_KEY, JSON.stringify(all));
    } catch {
        // Storage off: nothing to resume next time.
    }
}

// Screen Wake Lock for praying from the screen (research brief §5). The
// browser drops the lock whenever the page is hidden, so it is re-taken on
// return while the user still wants it. A refused request (battery saver)
// just leaves the switch off.
// Asks the service worker to keep the whole siddur (table of contents and
// every service) for offline use -- a reader who opened it will want it with
// no signal. Sent to the active worker via `ready`, not to the page's
// controller: on a first visit that lands on the siddur, the worker is only
// registered during this very load, so nothing controls the page yet. In the
// installed app, also asks for storage the browser won't evict: Chrome and
// Safari grant that there without a prompt, where Firefox's tab would stop
// the reader with a permission question.
export function keepOffline(toc, { nav = globalThis.navigator, win = globalThis.window } = {}) {
    // Checked by presence (`!== undefined`), not the Promise's own
    // truthiness -- `if (nav.serviceWorker.ready)` is always true regardless
    // of whether a worker is active, which is what SonarCloud javascript:S6544
    // flagged at this line.
    const ready = nav?.serviceWorker?.ready;
    if (ready !== undefined && toc?.rite?.slug && toc?.version) {
        const message = {
            type: "PRECACHE_SIDDUR",
            rite: toc.rite.slug,
            version: toc.version,
            services: (toc.occasions || []).flatMap((occasion) => occasion.services.map((service) => service.slug)),
        };
        ready.then((registration) => registration?.active?.postMessage(message)).catch(() => {});
    }
    const installed = win?.matchMedia?.("(display-mode: standalone)")?.matches || nav?.standalone === true;
    if (installed && nav?.storage?.persist) {
        Promise.resolve().then(() => nav.storage.persist()).catch(() => {});
    }
}

export function createWakeLock({ nav = globalThis.navigator, doc = globalThis.document } = {}) {
    const supported = Boolean(nav?.wakeLock?.request);
    let wanted = false;
    let sentinel = null;

    async function acquire() {
        if (!supported || !wanted || doc?.visibilityState === "hidden") return false;
        try {
            sentinel = await nav.wakeLock.request("screen");
            sentinel.addEventListener?.("release", () => { sentinel = null; });
            return true;
        } catch {
            wanted = false;
            sentinel = null;
            return false;
        }
    }
    const onVisible = () => {
        if (doc.visibilityState === "visible" && wanted && !sentinel) void acquire();
    };
    doc?.addEventListener?.("visibilitychange", onVisible);

    return {
        supported,
        get active() { return wanted; },
        async enable() {
            wanted = true;
            return acquire();
        },
        async disable() {
            wanted = false;
            const held = sentinel;
            sentinel = null;
            try { await held?.release(); } catch { /* already released */ }
        },
        destroy() {
            doc?.removeEventListener?.("visibilitychange", onVisible);
        },
    };
}
