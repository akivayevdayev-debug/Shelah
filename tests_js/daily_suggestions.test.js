// static/js/daily-suggestions.js: a seasonal question takes the first slot for
// everyone; a signed-in reader's own daily questions fill the rest. Each source
// is asked once per key and kept in storage.
const test = require("node:test");
const assert = require("node:assert/strict");
const { JSDOM } = require("jsdom");
const { loadEsmModule } = require("./helpers/esm_harness");

const load = async () => (await loadEsmModule("static/js/daily-suggestions.js", {})).namespace;

function setup() {
    const dom = new JSDOM(`<ul class="conv-suggest">
        <li><button data-conv-suggest data-en="Built in one" data-he="מובנה">Built in one</button></li>
        <li><button data-conv-suggest data-en="Built in two">Built in two</button></li>
    </ul>`);
    const list = dom.window.document.querySelector(".conv-suggest");
    const mem = new Map();
    const storage = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) };
    const texts = () => Array.from(list.querySelectorAll("button")).map((b) => b.textContent);
    return { list, storage, texts, mem };
}

const flush = () => new Promise((r) => setTimeout(r, 0));
// Answers by endpoint; the seasonal one is empty unless a test gives one.
const routes = (daily, seasonal = null, calls = []) => async (url) => {
    calls.push(url);
    if (url.startsWith("/api/suggestions/seasonal")) return { item: seasonal };
    if (typeof daily === "function") return daily(url);
    return { items: daily };
};
const now = () => new Date("2026-12-01T09:00:00Z");

test("a signed-in reader gets today's questions, once", async () => {
    const { createDailySuggestions } = await load();
    const { list, storage, texts } = setup();
    const calls = [];
    const fetchJson = routes(["What is a kezayit?", "Who wrote it?", 5], null, calls);
    const daily = createDailySuggestions({ list, fetchJson, storage, now });
    daily.sync({ signedIn: true, userId: "u1", lang: "en" });
    daily.sync({ signedIn: true, userId: "u1", lang: "en" });
    await flush();
    assert.deepEqual(texts(), ["What is a kezayit?", "Who wrote it?"]);
    assert.deepEqual(calls.filter((u) => u.includes("/daily")), ["/api/suggestions/daily?lang=en"]);
    assert.equal(calls.length, 2, "one seasonal and one daily request");
    const first = list.querySelector("button");
    assert.equal(first.getAttribute("data-en"), null, "the language switch must not overwrite it");
    assert.ok(first.hasAttribute("data-conv-suggest"));
    assert.ok(list.classList.contains("conv-suggest--daily"));

    // Same day, fresh page: from storage, no request.
    const again = setup();
    again.mem.set("shelah.dailySuggest.v1", storage.getItem("shelah.dailySuggest.v1"));
    again.mem.set("shelah.seasonalSuggest.v1", storage.getItem("shelah.seasonalSuggest.v1"));
    createDailySuggestions({ list: again.list, fetchJson: () => assert.fail("asked again"), storage: again.storage, now })
        .sync({ signedIn: true, userId: "u1", lang: "en" });
    assert.deepEqual(again.texts(), ["What is a kezayit?", "Who wrote it?"]);
});

test("sign-out and an empty answer bring the built-in questions back", async () => {
    const { createDailySuggestions } = await load();
    const { list, storage, texts } = setup();
    const daily = createDailySuggestions({ list, fetchJson: routes(["Fresh one?"]), storage, now });
    daily.sync({ signedIn: true, userId: "u1", lang: "en" });
    await flush();
    assert.deepEqual(texts(), ["Fresh one?", "Built in two"]);
    daily.sync({ signedIn: false, userId: "", lang: "en" });
    assert.deepEqual(texts(), ["Built in one", "Built in two"]);
    assert.equal(list.querySelector("button").getAttribute("data-he"), "מובנה");

    const other = setup();
    createDailySuggestions({ list: other.list, fetchJson: routes([]), storage: other.storage, now })
        .sync({ signedIn: true, userId: "u2", lang: "en" });
    await flush();
    assert.deepEqual(other.texts(), ["Built in one", "Built in two"]);
});

test("a failed request keeps the built-in questions and another reader is asked for separately", async () => {
    const { createDailySuggestions } = await load();
    const { list, storage, texts } = setup();
    const daily = createDailySuggestions({ list, fetchJson: async () => { throw new Error("offline"); }, storage, now });
    daily.sync({ signedIn: true, userId: "u1", lang: "en" });
    await flush();
    assert.deepEqual(texts(), ["Built in one", "Built in two"]);

    let asked = 0;
    const second = createDailySuggestions({ list, fetchJson: routes(() => { asked += 1; return { items: ["Q?"] }; }), storage, now });
    second.sync({ signedIn: true, userId: "u3", lang: "he" });
    await flush();
    assert.equal(asked, 1);
    assert.equal(list.querySelector("button").getAttribute("lang"), "he");
});

test("guests get the seasonal question in the first slot, and the rest stay built in", async () => {
    const { createDailySuggestions } = await load();
    const { list, storage, texts, mem } = setup();
    mem.set("shelah.siddur.il", "1");
    const calls = [];
    const daily = createDailySuggestions({
        list, storage, now,
        fetchJson: routes(() => assert.fail("guests have no history"), { question: "Why do we light Chanukah candles?" }, calls),
    });
    daily.sync({ signedIn: false, userId: "", lang: "he" });
    await flush();
    assert.deepEqual(calls, ["/api/suggestions/seasonal?date=2026-12-01&il=1&lang=he"]);
    assert.deepEqual(texts(), ["Why do we light Chanukah candles?", "Built in two"]);
    const first = list.querySelector("button");
    assert.ok(first.hasAttribute("data-conv-suggest-seasonal"));
    assert.equal(first.getAttribute("data-en"), null);
    assert.equal(list.querySelectorAll("button")[1].getAttribute("data-en"), "Built in two");
});

test("beside a seasonal question a reader's own questions fill the other slots", async () => {
    const { createDailySuggestions } = await load();
    const { list, storage, texts } = setup();
    const daily = createDailySuggestions({
        list, storage, now,
        fetchJson: routes(["Mine one?", "Mine two?"], { question: "What is Parashat Vayeshev about?" }),
    });
    daily.sync({ signedIn: true, userId: "u1", lang: "en" });
    await flush();
    assert.deepEqual(texts(), ["What is Parashat Vayeshev about?", "Mine one?"]);
    daily.sync({ signedIn: false, userId: "", lang: "en" });
    assert.deepEqual(texts(), ["What is Parashat Vayeshev about?", "Built in two"]);
    assert.equal(list.querySelectorAll("button")[1].getAttribute("data-en"), "Built in two");
});

test("no list means a harmless no-op", async () => {
    const { createDailySuggestions, utcDay } = await load();
    createDailySuggestions({}).sync({ signedIn: true, userId: "u", lang: "en" });
    assert.equal(utcDay(new Date("2026-12-01T23:59:59Z")), "2026-12-01");
    const { localDay } = await load();
    assert.equal(localDay(new Date(2026, 0, 5, 23, 30)), "2026-01-05");
});
