// Live status for an AI answer while it is being prepared. Owns no DOM.
//
// The server (backend/ask_progress.py) reports each pipeline step as it starts
// and ends -- one NDJSON line per event, then a terminal `result` or `error`
// line -- when the client asks for `application/x-ndjson`. This module turns
// those lines into a small state object and a view (which step is running,
// which are finished), and reads the stream for the two ask clients
// (ai-service.js and conversation-api.js).
//
// Wire events:
//   { type: "stage", stage, state: "start" | "done" | "none" }
//        "none": the step ran but found nothing the answer uses; it is dropped.
//   { type: "site", stage, site: { title, url } }
//        a web page the answer reads, shown as a link (https only, at most
//        MAX_SITES, one per address).
//   { type: "detail", stage, detail: { kind, ...params } | null }
//        what a running step is doing right now; null when that work ends.
//        Kinds are a closed set (refs, community, times, tool, step); this module
//        owns the English and Hebrew wording, the server only names the work.
//   { type: "draft", text }
//        the answer's opening so far, as the model writes it ("" clears it:
//        a second model or a second look starts over). Plain text.
//   { type: "ping" }                                   (keep-alive, ignored)
//   { type: "result", payload | body, status? }        (terminal)
//   { type: "error",  status, detail | body }          (terminal)

export const NDJSON_TYPE = "application/x-ndjson";

// Asking for the stream never costs a fallback: a server (or proxy) that
// ignores it answers with plain JSON, which both clients still handle.
export const ACCEPT_PROGRESS = `${NDJSON_TYPE}, application/json;q=0.5`;

// Catalog keys (locales/<code>/ask_progress.json) per step. `active` reads as
// what is happening now; `done` is the short noun shown once that step has
// finished. "thinking" has no `done`: it ends with the answer itself.
const STAGES = Object.freeze({
    sources: { active: "ask_progress.stage_sources_active", done: "ask_progress.stage_sources_done" },
    commentary: { active: "ask_progress.stage_commentary_active", done: "ask_progress.stage_commentary_done" },
    customs: { active: "ask_progress.stage_customs_active", done: "ask_progress.stage_customs_done" },
    times: { active: "ask_progress.stage_times_active", done: "ask_progress.stage_times_done" },
    thinking: { active: "ask_progress.stage_thinking_active", done: null },
});

// Before the first event arrives (the request is still being accepted).
export const WAITING_LABEL = "ask_progress.waiting";

// Which running step names the status line when several run at once: the
// ones that usually take longest first, so the line changes only when that
// work genuinely finishes.
const ACTIVE_PRIORITY = Object.freeze(["thinking", "sources", "commentary", "customs", "times"]);

export const STAGE_IDS = Object.freeze(Object.keys(STAGES));

// `trail` is every step the line has named, in order (each {key, active,
// detail}), for the expandable step list; `draft` the answer's opening so far.
export function createProgress() {
    return { order: [], status: {}, details: {}, sites: [], trail: [], draft: "", startedAt: Date.now() };
}

export const MAX_DRAFT_CHARS = 4000;
export const MAX_TRAIL = 24;

const STEP_STATE = new Map([["start", "active"], ["done", "done"]]);

export const MAX_SITES = 6;

// The page as {title, url, host}, or null unless it is a plain https link.
function cleanSite(site) {
    if (!site || typeof site !== "object" || typeof site.url !== "string") return null;
    let parsed;
    try { parsed = new URL(site.url); } catch { return null; }
    if (parsed.protocol !== "https:" || parsed.username || parsed.password) return null;
    const host = parsed.hostname.replace(/^www\./, "");
    const title = typeof site.title === "string" ? site.title.trim().slice(0, 120) : "";
    return { title, url: parsed.href, host };
}

function applySite(state, event) {
    const site = cleanSite(event.site);
    const sites = state.sites || [];
    if (!site || sites.length >= MAX_SITES || sites.some((s) => s.url === site.url)) return state;
    return { ...state, sites: [...sites, site] };
}

// A step that ran and found nothing: gone, as if it never started.
function dropStage(state, stage) {
    if (!Object.hasOwn(state.status, stage)) return state;
    const status = { ...state.status };
    delete status[stage];
    return {
        ...state,
        order: state.order.filter((id) => id !== stage),
        status,
        details: withoutDetail(state.details, stage),
    };
}

const DETAIL_KINDS = Object.freeze(["refs", "community", "times", "tool", "step"]);

function withoutDetail(details, stage) {
    if (!Object.hasOwn(details, stage)) return details;
    const rest = { ...details };
    delete rest[stage];
    return rest;
}

function applyDetail(state, event) {
    if (!Object.hasOwn(STAGES, event.stage)) return state;
    const detail = event.detail;
    if (detail == null) {
        const details = withoutDetail(state.details, event.stage);
        return details === state.details ? state : { ...state, details };
    }
    if (typeof detail !== "object" || !DETAIL_KINDS.includes(detail.kind)) return state;
    if (JSON.stringify(state.details[event.stage]) === JSON.stringify(detail)) return state;
    return { ...state, details: { ...state.details, [event.stage]: detail } };
}

function applyDraft(state, event) {
    if (typeof event.text !== "string") return state;
    const draft = event.text.slice(0, MAX_DRAFT_CHARS);
    return draft === (state.draft || "") ? state : { ...state, draft };
}

// Adds what the line now names to the trail, once: a step named again later
// (back to "Thinking it through") keeps its first place.
function withTrail(state) {
    const view = progressView(state);
    if (!view.active) return state;
    const key = viewKey(view);
    const trail = state.trail || [];
    if (trail.some((step) => step.key === key) || trail.length >= MAX_TRAIL) return state;
    return { ...state, trail: [...trail, { key, active: view.active, detail: view.detail }] };
}

// Pure: returns a new state, or the same object when the event changes nothing.
export function applyProgressEvent(state, event) {
    const next = applyEvent(state, event);
    return next === state ? state : withTrail(next);
}

// The steps for the list under the line: the ones already passed (`done`)
// and the one running now (`current`, null once the answer is in).
export function trailView(state, { finished = false } = {}) {
    const trail = state?.trail || [];
    const nowKey = finished ? null : viewKey(progressView(state));
    return {
        done: trail.filter((step) => step.key !== nowKey),
        current: finished ? null : trail.find((step) => step.key === nowKey) || null,
    };
}

function applyEvent(state, event) {
    if (event?.type === "draft") return applyDraft(state, event);
    if (event?.type === "detail") return applyDetail(state, event);
    if (event?.type === "site") return applySite(state, event);
    if (event?.type !== "stage" || !Object.hasOwn(STAGES, event.stage)) return state;
    if (event.state === "none") return dropStage(state, event.stage);
    const next = STEP_STATE.get(event.state);
    if (!next || state.status[event.stage] === next) return state;
    return {
        ...state,
        order: state.order.includes(event.stage) ? state.order : [...state.order, event.stage],
        status: { ...state.status, [event.stage]: next },
        // A step that has finished is no longer doing the thing it described.
        details: next === "done" ? withoutDetail(state.details, event.stage) : state.details,
    };
}

// What the status line should show: `active` is the step to name (null before
// anything has started), `detail` what that step is doing right now (or null),
// `done` the finished steps in the order they began, `sites` the web pages
// read so far ({title, url, host}).
export function progressView(state) {
    const done = state.order.filter((id) => state.status[id] === "done" && STAGES[id].done);
    const sites = state.sites || [];
    const running = ACTIVE_PRIORITY.filter((id) => state.status[id] === "active");
    // The model call outranks everything. Among the lookups, one that can say
    // exactly what it is doing beats one that can only say its name.
    const shown = running[0] === "thinking"
        ? "thinking"
        : (running.find((id) => state.details[id]) || running[0] || null);
    if (shown) return { active: shown, detail: state.details[shown] || null, done, sites };
    // Everything reported has finished but no answer yet (between the last
    // lookup and the model call): the model is the only thing left to wait on.
    return { active: state.order.length ? "thinking" : null, detail: state.details.thinking || null, done, sites };
}

// Identity of what the line says, so a caller redraws only when it changes.
export function viewKey(view) {
    return `${view.active || ""}|${view.detail ? JSON.stringify(view.detail) : ""}`;
}

// The text for a catalog key in `lang`; "" when the page has no translator.
function tr(lang, key, values) {
    const i18n = typeof window === "undefined" ? null : window.ShelahI18n;
    return i18n ? i18n.translate(i18n.normalize ? i18n.normalize(lang) : lang, key, values) : "";
}

// The language on screen, for the errors that carry no `lang` argument.
function pageLang() {
    return typeof document === "undefined" ? "en" : document.documentElement.lang || "en";
}

// What each kind of time question is looking up. Shabbat names the two moments
// the lookup really returns (sunset and nightfall), not a halachic start/end.
const TIMES_TOPICS = Object.freeze({
    shabbat: "ask_progress.topic_shabbat",
    zmanim: "ask_progress.topic_zmanim",
    omer: "ask_progress.topic_omer",
    parasha: "ask_progress.topic_parasha",
    holiday: "ask_progress.topic_holiday",
});

// Catalog key per AI tool; get_text_by_ref names the reference it opens.
const TOOL_LABELS = Object.freeze({
    search_judaic_texts: "ask_progress.tool_search_judaic_texts",
    search_responsa_external: "ask_progress.tool_search_responsa_external",
    get_zmanim: TIMES_TOPICS.zmanim,
    get_daily_zmanim_summary: TIMES_TOPICS.zmanim,
    get_hebrew_date: "ask_progress.tool_get_hebrew_date",
    calculate_hebrew_date_math: "ask_progress.tool_calculate_hebrew_date_math",
    get_parasha: TIMES_TOPICS.parasha,
    get_omer: TIMES_TOPICS.omer,
    get_holidays: "ask_progress.tool_get_holidays",
    get_daily_study: "ask_progress.tool_get_daily_study",
    web_search: "ask_progress.tool_web_search",
    lookup_word_meaning: "ask_progress.tool_lookup_word_meaning",
    translate_text: "ask_progress.tool_translate_text",
    get_commentaries: "ask_progress.tool_get_commentaries",
    search_community_customs: "ask_progress.stage_customs_active",
    get_community_profile: "ask_progress.tool_get_community_profile",
    browse_library: "ask_progress.tool_browse_library",
    search_library: "ask_progress.tool_browse_library",
    get_prayer_text: "ask_progress.tool_get_prayer_text",
    convert_measurements: "ask_progress.tool_convert_measurements",
    format_source_citation: "ask_progress.tool_format_source_citation",
});

// What the model call itself is doing when it is not just thinking: why an
// answer takes longer than the usual few seconds.
const STEP_LABELS = Object.freeze({
    long: "ask_progress.step_long",
    retry: "ask_progress.step_retry",
    second_model: "ask_progress.step_second_model",
    second_look: "ask_progress.step_second_look",
    details: "ask_progress.step_details",
});

function refsLabel(detail, lang, names) {
    const shown = (Array.isArray(detail.refs) ? detail.refs : []).filter((r) => typeof r === "string" && r.trim());
    if (!shown.length) return "";
    const refs = shown.map((r) => (names.ref ? names.ref(r) : r));
    const more = Math.max(0, (Number(detail.count) || shown.length) - shown.length);
    if (more) return tr(lang, "ask_progress.reading_refs_more", { refs: refs.join(", "), count: more });
    return tr(lang, "ask_progress.reading_refs", { refs: joinList(refs, lang) });
}

// "A, B and C" in the language on screen.
function joinList(items, lang) {
    if (items.length < 2) return items.join("");
    try {
        return new Intl.ListFormat(lang, { style: "long", type: "conjunction" }).format(items);
    } catch {
        return items.join(", ");
    }
}

function toolLabel(detail, lang, names) {
    const ref = typeof detail.ref === "string" ? detail.ref.trim() : "";
    if (detail.tool === "get_text_by_ref") {
        if (!ref) return tr(lang, "ask_progress.reading_source");
        const shown = names.ref ? names.ref(ref) : ref;
        return tr(lang, "ask_progress.reading_refs", { refs: shown });
    }
    return Object.hasOwn(TOOL_LABELS, detail.tool) ? tr(lang, TOOL_LABELS[detail.tool]) : "";
}

function communityLabel(detail, lang, names) {
    const raw = typeof detail.community === "string" ? detail.community.trim() : "";
    if (!raw) return "";
    const name = names.community ? names.community(raw) : raw;
    return tr(lang, "ask_progress.community_checking", { name });
}

// The line for a detail, or "" when this module has no words for it (the
// caller then falls back to the step's own label). `names` lets the UI render
// references and communities the way the rest of the page does.
export function detailLabel(detail, lang, names = {}) {
    if (!detail || typeof detail !== "object") return "";
    switch (detail.kind) {
        case "times": return Object.hasOwn(TIMES_TOPICS, detail.topic) ? tr(lang, TIMES_TOPICS[detail.topic]) : "";
        case "refs": return refsLabel(detail, lang, names);
        case "community": return communityLabel(detail, lang, names);
        case "tool": return toolLabel(detail, lang, names);
        case "step": return Object.hasOwn(STEP_LABELS, detail.step) ? tr(lang, STEP_LABELS[detail.step]) : "";
        default: return "";
    }
}

export function activeLabel(stageId, lang, detail = null, names = {}) {
    return detailLabel(detail, lang, names)
        || tr(lang, stageId && STAGES[stageId] ? STAGES[stageId].active : WAITING_LABEL);
}

export function doneLabel(stageId, lang) {
    const pair = STAGES[stageId]?.done;
    return pair ? tr(lang, pair) : "";
}

// Reads an NDJSON ask response to its terminal event, reporting every
// non-terminal event to `onEvent`. Resolves with the terminal event
// ({type: "result"} or {type: "error"}); rejects when the stream ends
// without one (connection cut, or the deadline passed) so the caller can treat
// it like any other interrupted request.
export async function readProgressStream(response, onEvent, { timeoutMs = 60000 } = {}) {
    const reader = response.body?.getReader?.();
    let terminal = null;
    let timedOut = false;

    const handleLine = (line) => {
        const text = line.trim();
        if (!text || terminal) return;
        let event;
        try { event = JSON.parse(text); } catch { return; }
        if (!event || typeof event !== "object") return;
        if (event.type === "result" || event.type === "error") {
            terminal = event;
            return;
        }
        if (typeof onEvent === "function") {
            try { onEvent(event); } catch { /* progress UI never aborts the answer */ }
        }
    };

    if (reader) {
        const decoder = new TextDecoder();
        const timer = setTimeout(() => {
            timedOut = true;
            reader.cancel().catch(() => {});
        }, timeoutMs);
        let buffer = "";
        try {
            for (;;) {
                const { done, value } = await reader.read();
                if (done) break;
                buffer += decoder.decode(value, { stream: true });
                const lines = buffer.split("\n");
                buffer = lines.pop();
                lines.forEach(handleLine);
                if (terminal) break;
            }
            buffer += decoder.decode();
            handleLine(buffer);
        } finally {
            clearTimeout(timer);
            if (terminal) reader.cancel().catch(() => {});
        }
    } else {
        // No streaming body (older engines, test doubles): the whole response
        // is still NDJSON, so read it in one go.
        String(await response.text()).split("\n").forEach(handleLine);
    }

    if (terminal) return terminal;
    const error = /** @type {Error & { interrupted?: boolean }} */ (
        new Error(tr(pageLang(), timedOut ? "ask_progress.err_too_long" : "ask_progress.err_interrupted")));
    error.interrupted = true;
    throw error;
}

export function isProgressResponse(response) {
    return String(response?.headers?.get?.("content-type") || "").toLowerCase().includes(NDJSON_TYPE);
}
