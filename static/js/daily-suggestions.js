// Today's "questions to start with" for a signed-in reader (GET
// /api/suggestions/daily, backend/daily_suggestions.py): drawn from what they
// asked before, new each UTC day. The buttons keep their built-in questions
// until an answer arrives, and get them back on sign-out or an empty answer.
//
// Asks at most once per reader, language and day: the reply is kept in
// localStorage under the reader's id, so a reload or a second visit that day
// costs no request at all.

const SAVED_LIST_NAME = "shelah.dailySuggest.v1";
const QUESTION_MAX = 110;

export function utcDay(now = new Date()) {
    return now.toISOString().slice(0, 10);
}

function cleanItems(items) {
    if (!Array.isArray(items)) return [];
    return items
        .filter((q) => typeof q === "string")
        .map((q) => q.replace(/\s+/g, " ").trim())
        .filter((q) => q && q.length <= QUESTION_MAX)
        .slice(0, 4);
}

function readStore(storage) {
    try {
        const parsed = JSON.parse(storage?.getItem(SAVED_LIST_NAME) || "null");
        return parsed && typeof parsed === "object" ? parsed : null;
    } catch {
        return null;
    }
}

function writeStore(storage, value) {
    try {
        storage?.setItem(SAVED_LIST_NAME, JSON.stringify(value));
    } catch { /* private mode or full: ask again next time */ }
}

export function createDailySuggestions({ list, fetchJson, storage, now = () => new Date() } = {}) {
    if (!list) return { sync() {} };
    if (storage === undefined) storage = globalThis.localStorage;
    const buttons = () => Array.from(list.querySelectorAll("[data-conv-suggest]"));
    // The built-in buttons, attributes and all (their per-language data-* text
    // is what the language switch reads), so they can be put back.
    const original = buttons().map((btn) => btn.cloneNode(true));
    let shownKey = "";
    let pending = "";

    function restore() {
        if (shownKey === "") return;
        buttons().forEach((btn, i) => original[i] && btn.replaceWith(original[i].cloneNode(true)));
        list.classList.remove("conv-suggest--daily");
        shownKey = "";
    }

    function show(items, lang, key) {
        if (!items.length) {
            restore();
            return;
        }
        if (shownKey === key) return;
        buttons().forEach((btn, i) => {
            const question = items[i];
            if (!question) return;
            for (const attr of Array.from(btn.attributes)) {
                if (attr.name.startsWith("data-") && attr.name !== "data-conv-suggest") btn.removeAttribute(attr.name);
            }
            btn.setAttribute("lang", lang);
            btn.textContent = question;
        });
        list.classList.remove("conv-suggest--daily");
        // Reflow so the entrance plays again when a new day's set replaces one.
        void list.offsetWidth;
        list.classList.add("conv-suggest--daily");
        shownKey = key;
    }

    function sync({ signedIn, userId, lang }) {
        if (!signedIn || !userId) {
            restore();
            return;
        }
        const day = utcDay(now());
        const key = `${userId}:${lang}:${day}`;
        const saved = readStore(storage);
        if (saved?.key === key) {
            show(cleanItems(saved.items), lang, key);
            return;
        }
        if (pending === key || typeof fetchJson !== "function") return;
        pending = key;
        Promise.resolve()
            .then(() => fetchJson(`/api/suggestions/daily?lang=${encodeURIComponent(lang)}`))
            .then((payload) => {
                const items = cleanItems(payload?.items);
                writeStore(storage, { key, items });
                if (pending === key) show(items, lang, key);
            })
            .catch(() => { /* the built-in suggestions stay */ })
            .finally(() => {
                if (pending === key) pending = "";
            });
    }

    return { sync };
}
