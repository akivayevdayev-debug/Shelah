/*
 * Interface text for the browser, from the same catalogs the server uses
 * (locales/<code>/<namespace>.json, registry in locales/meta.json).
 *
 * The server writes the client namespaces of every switched-on language into
 * the page as a data block, <script type="application/json" id="i18n-catalog">
 * (backend/i18n.py client_catalog). This file reads it once and exposes
 * window.ShelahI18n:
 *
 *   translate(lang, 'ns.key', { name })  the text, {name} placeholders filled
 *   languages                            [{ code, name, dir }], for a language menu
 *   direction(lang)                      'ltr' | 'rtl'
 *   normalize(value)                     a switched-on code for value ('he-IL' -> 'he'),
 *                                        else the default; the one test of "is this a
 *                                        language the site shows"
 *   chain(lang)                          lang, then the languages that fill its gaps,
 *                                        ending with the default
 *   loadNames(lang)                      fetch lang's proper names (GET /api/i18n/names);
 *                                        a promise, resolved once, then the
 *                                        'shelah:names' event fires on document
 *   name(lang, english)                  lang's own spelling of a name ("Genesis" ->
 *                                        "Genèse"), or null when it has none or the
 *                                        table hasn't arrived
 *   localName(lang, english)             the same, with the English name as fallback
 *
 * Names (books, parashot, holidays, prayers) are keyed by the English name, so
 * text that arrives in English from Sefaria, Hebcal or the siddur data can be
 * looked up as it is. They are not in the page block: each language's table is
 * fetched when that language is shown, and the one stored as the visitor's
 * choice is asked for as soon as this file runs.
 *
 * Counted text: when 'ns.key' itself is absent and the values carry a numeric
 * `count`, the text comes from 'ns.key.one' / '.two' / '.few' / '.many' /
 * '.other', chosen by the language's plural rules (Intl.PluralRules), with
 * '.other' as the fallback. "{count} places" never needs an n === 1 branch.
 *
 * A string missing in `lang` comes from its fallback language, then the
 * default (English). A key missing everywhere throws while the catalog is
 * strict (development and tests) and renders '' in production, with a
 * console error either way.
 *
 * The caller decides which language is on screen (shell.js t() passes its
 * own); this file only looks text up. Loaded inline in the head, before
 * topbar_shared.js, so every later script can use it. Node tests require it
 * and build a translator with createTranslator(catalog).
 */
(function (root) {
    'use strict';

    const PLACEHOLDER = /\{(\w+)\}/g;

    // A proper name's lookup key: the English with its spacing normalized.
    function nameKey(english) {
        return String(english ?? '').replace(/\s+/g, ' ').trim();
    }

    function fill(text, values) {
        if (!values) return text;
        return text.replace(PLACEHOLDER, (whole, name) => (
            Object.hasOwn(values, name) ? String(values[name]) : whole
        ));
    }

    function createTranslator(catalog) {
        const source = catalog || {};
        const strings = source.strings || {};
        const fallbackLang = source.default || 'en';
        const locales = Array.isArray(source.locales) ? source.locales : [];
        const byCode = new Map(locales.map((loc) => [loc.code, loc]));
        const chains = new Map();
        const pluralRules = new Map();

        function chain(lang) {
            if (chains.has(lang)) return chains.get(lang);
            const order = [];
            let current = byCode.has(lang) ? lang : fallbackLang;
            while (current && !order.includes(current)) {
                order.push(current);
                current = byCode.get(current)?.fallback || null;
            }
            if (!order.includes(fallbackLang)) order.push(fallbackLang);
            chains.set(lang, order);
            return order;
        }

        function find(lang, key) {
            for (const code of chain(lang)) {
                const text = strings[code]?.[key];
                if (typeof text === 'string') return text;
            }
            return null;
        }

        function missing(lang, key) {
            const message = `i18n: no text for "${key}" in any language (asked for ${lang})`;
            if (source.strict) throw new Error(message);
            if (root.console) root.console.error(message);
            return '';
        }

        function translate(lang, key, values) {
            let text = find(lang, key);
            if (text === null && typeof values?.count === 'number') {
                text = find(lang, `${key}.${category(lang, values.count)}`) ?? find(lang, `${key}.other`);
            }
            return text === null ? missing(lang, key) : fill(text, values);
        }

        function category(lang, n) {
            if (!pluralRules.has(lang)) {
                let rules = null;
                try { rules = new Intl.PluralRules(lang); } catch { rules = null; }
                pluralRules.set(lang, rules);
            }
            return pluralRules.get(lang)?.select(n) || 'other';
        }

        function direction(lang) {
            return byCode.get(lang)?.dir === 'rtl' ? 'rtl' : 'ltr';
        }

        function normalize(value) {
            const code = String(value || '').trim().toLowerCase().replace('_', '-').split('-')[0];
            return byCode.has(code) ? code : fallbackLang;
        }

        // Proper names: lang -> { English: own spelling }. Tests pass them in
        // the catalog (`names`); the page fetches them (loadNames).
        const nameTables = new Map(Object.entries(source.names || {}));
        const nameRequests = new Map();

        function name(lang, english) {
            const key = nameKey(english);
            if (!key) return null;
            const table = nameTables.get(lang);
            const text = table && Object.hasOwn(table, key) ? table[key] : null;
            return typeof text === 'string' && text ? text : null;
        }

        function localName(lang, english) {
            return name(lang, english) || nameKey(english);
        }

        function loadNames(lang) {
            if (!byCode.has(lang) || lang === fallbackLang) return Promise.resolve(false);
            if (nameTables.has(lang)) return Promise.resolve(true);
            if (nameRequests.has(lang)) return nameRequests.get(lang);
            const doc = root.document;
            if (typeof root.fetch !== 'function') return Promise.resolve(false);
            const url = `/api/i18n/names?lang=${encodeURIComponent(lang)}&v=${encodeURIComponent(source.names_version || '')}`;
            const request = root.fetch(url, { credentials: 'same-origin' })
                .then((response) => (response.ok ? response.json() : null))
                .then((body) => {
                    if (!body || typeof body.names !== 'object') throw new Error('no names');
                    nameTables.set(lang, body.names);
                    doc?.dispatchEvent?.(new root.CustomEvent('shelah:names', { detail: { lang } }));
                    return true;
                })
                .catch(() => {
                    // Names stay English; a later switch to this language asks again.
                    nameRequests.delete(lang);
                    return false;
                });
            nameRequests.set(lang, request);
            return request;
        }

        return Object.freeze({
            translate,
            name,
            localName,
            loadNames,
            hasNames: (lang) => lang === fallbackLang || nameTables.has(lang),
            direction,
            normalize,
            chain: (lang) => chain(lang).slice(),
            languages: Object.freeze(locales.map(({ code, name, dir }) => Object.freeze({ code, name, dir }))),
        });
    }

    function readPageCatalog(doc) {
        const block = doc?.getElementById?.('i18n-catalog');
        if (!block) return {};
        try { return JSON.parse(block.textContent || '{}'); } catch { return {}; }
    }

    if (typeof module === 'object' && module.exports) {
        module.exports = { createTranslator };
    } else {
        const translator = createTranslator(readPageCatalog(root.document));
        root.ShelahI18n = translator;
        // Ask early for the language this visit will most likely show: a
        // link's ?lang=, else the saved choice.
        try {
            const wanted = new URLSearchParams(root.location.search).get('lang')
                || root.localStorage.getItem('preferredLanguage');
            if (wanted) translator.loadNames(translator.normalize(wanted));
        } catch { /* storage blocked: the switch asks later */ }
    }
})(typeof window === 'undefined' ? globalThis : window);
