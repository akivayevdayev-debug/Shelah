// The chat's four "questions to start with", from two sources:
//
// - Seasonal (GET /api/suggestions/seasonal, backend/seasonal_question.py):
//   one question about the holiday or fast coming this week, else this
//   Shabbat's parashah. For everyone, guests included; it takes the first slot.
// - Personal (GET /api/suggestions/daily, backend/daily_suggestions.py): drawn
//   from what a signed-in reader asked before, new each UTC day. They fill the
//   remaining slots (three beside a seasonal question, else all four).
//
// A slot neither source fills keeps its built-in question, and every slot gets
// its built-in question back on sign-out or when the answers come back empty.
// Each source is asked at most once per key (reader, language and day; for the
// seasonal one the reader's local date and Israel setting) and the reply is
// kept in localStorage, so a reload that day costs no request.

const SAVED_LIST_NAME = "shelah.dailySuggest.v1";
const SAVED_SEASONAL_NAME = "shelah.seasonalSuggest.v1";
// static/js/siddur-day.js keeps the "I'm in Israel" choice here ("1" / "0").
const ISRAEL_NAME = "shelah.siddur.il";
const QUESTION_MAX = 110;

export function utcDay(now = new Date()) {
    return now.toISOString().slice(0, 10);
}

/** The reader's own calendar day, YYYY-MM-DD: what "this week" means to them. */
export function localDay(now = new Date()) {
    const pad = (n) => String(n).padStart(2, "0");
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function cleanQuestion(q) {
    if (typeof q !== "string") return "";
    const text = q.replace(/\s+/g, " ").trim();
    return text.length <= QUESTION_MAX ? text : "";
}

function cleanItems(items) {
    if (!Array.isArray(items)) return [];
    return items.map(cleanQuestion).filter(Boolean).slice(0, 4);
}

function readStore(storage, name) {
    try {
        const parsed = JSON.parse(storage?.getItem(name) || "null");
        return parsed && typeof parsed === "object" ? parsed : null;
    } catch {
        return null;
    }
}

function writeStore(storage, name, value) {
    try {
        storage?.setItem(name, JSON.stringify(value));
    } catch { /* private mode or full: ask again next time */ }
}

function readIsrael(storage) {
    try {
        return storage?.getItem(ISRAEL_NAME) === "1";
    } catch {
        return false;
    }
}

/** @param {{ list?: HTMLElement | null, fetchJson?: Function, storage?: Storage, now?: () => Date }} [options] */
export function createDailySuggestions({ list, fetchJson, storage, now = () => new Date() } = {}) {
    if (!list) return { sync() {} };
    if (storage === undefined) storage = globalThis.localStorage;
    const buttons = () => Array.from(list.querySelectorAll("[data-conv-suggest]"));
    // The built-in buttons, attributes and all (their per-language data-* text
    // is what the language switch reads), so they can be put back.
    const original = buttons().map((btn) => btn.cloneNode(true));
    // What each source currently says, for the current key ("" = nothing).
    const state = {
        personal: { key: "", items: [], pending: "" },
        seasonal: { key: "", item: "", pending: "" },
    };
    let lang = "en";
    let shownKey = "";

    function slots() {
        const seasonal = state.seasonal.item;
        const personal = state.personal.items.slice(0, seasonal ? 3 : 4);
        return seasonal ? [seasonal, ...personal] : personal;
    }

    function render() {
        const questions = slots();
        const key = questions.length ? `${lang}\n${questions.join("\n")}` : "";
        if (key === shownKey) return;
        buttons().forEach((btn, i) => {
            const question = questions[i];
            if (!question) {
                if (original[i] && "convSuggestFilled" in btn.dataset) btn.replaceWith(original[i].cloneNode(true));
                return;
            }
            for (const attr of Array.from(btn.attributes)) {
                if (attr.name.startsWith("data-") && attr.name !== "data-conv-suggest") btn.removeAttribute(attr.name);
            }
            btn.dataset.convSuggestFilled = "";
            if (i === 0 && state.seasonal.item) btn.dataset.convSuggestSeasonal = "";
            btn.setAttribute("lang", lang);
            btn.textContent = question;
        });
        list.classList.remove("conv-suggest--daily");
        if (key) {
            // Reflow so the entrance plays again when a new set replaces one.
            list.getBoundingClientRect();
            list.classList.add("conv-suggest--daily");
        }
        shownKey = key;
    }

    // Ask one source for `key` unless its answer is saved or on the way.
    function load(source, key, storeName, url, pick) {
        const entry = state[source];
        if (entry.key === key) return;
        const saved = readStore(storage, storeName);
        if (saved?.key === key) {
            Object.assign(entry, { key }, pick(saved));
            return;
        }
        // Until the answer arrives, the slot keeps whatever it shows now only
        // if it was for this key; a stale answer is dropped.
        Object.assign(entry, { key: "" }, pick({}));
        if (entry.pending === key || typeof fetchJson !== "function") return;
        entry.pending = key;
        Promise.resolve()
            .then(() => fetchJson(url))
            .then((payload) => {
                const value = pick(payload || {});
                writeStore(storage, storeName, { key, ...value });
                if (entry.pending === key) {
                    Object.assign(entry, { key }, value);
                    render();
                }
            })
            .catch(() => { /* the built-in suggestion stays */ })
            .finally(() => {
                if (entry.pending === key) entry.pending = "";
            });
    }

    function sync({ signedIn, userId, lang: nextLang }) {
        lang = nextLang || "en";
        const enc = encodeURIComponent;

        const date = localDay(now());
        const israel = readIsrael(storage) ? 1 : 0;
        load(
            "seasonal",
            `${lang}:${date}:${israel}`,
            SAVED_SEASONAL_NAME,
            `/api/suggestions/seasonal?date=${date}&il=${israel}&lang=${enc(lang)}`,
            (data) => ({ item: cleanQuestion(data.item?.question ?? data.item) }),
        );

        if (signedIn && userId) {
            load(
                "personal",
                `${userId}:${lang}:${utcDay(now())}`,
                SAVED_LIST_NAME,
                `/api/suggestions/daily?lang=${enc(lang)}`,
                (data) => ({ items: cleanItems(data.items) }),
            );
        } else {
            Object.assign(state.personal, { key: "", items: [], pending: "" });
        }
        render();
    }

    return { sync };
}
