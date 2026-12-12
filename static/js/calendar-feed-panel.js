/**
 * "Add to my calendar": the panel inside the Jewish Calendar overlay that builds
 * a feed URL (static/js/calendar-feed.js; served by /api/calendar/feed.ics) and
 * offers Subscribe, Google Calendar, Copy link and Download.
 *
 * Layout (the skeleton is #calFeed in templates/index.html):
 *   - presets (Essentials / Learner / Custom), the place, then five accordion
 *     rows (Holidays, Shabbat and holidays, Zmanim, Daily study, Options), each
 *     a title + muted summary that opens in place;
 *   - an aside with the primary Subscribe button, a "More" menu (Google
 *     Calendar, Copy link, Download) and the "Next up" preview. Phones keep it
 *     as a sticky footer; at 760px and wider (class is-wide) it is a sticky
 *     right column beside the scrolling options.
 *
 * Behaviour: the panel covers the overlay and everything behind it is inert; Tab
 * stays inside; Escape closes the open menu or place search first, then the
 * panel (not the overlay), and focus returns to the button that opened it.
 * Any switch the reader changes flips the preset to Custom; picking a preset
 * rewrites the switches. Motion is CSS, reduced to opacity-only under
 * prefers-reduced-motion (calendar.css).
 */

import {
    DEFAULT_AHEAD, DEFAULT_BACK, MAX_CANDLES, MAX_HAVDALAH, MAX_REMINDER, ZMANIM, HOLIDAY_LETTERS, PRESETS,
    STUDY_GROUPS, STUDY_LETTERS,
    applyPreset, buildFeedQuery, defaultState, feedUrls, hasContent, parseIcsEvents, FEED_PATH,
} from './calendar-feed.js';
import { icon } from './icons.js';

// Holiday families get full rows; the smaller calendar marks share one chip group.
const HOLIDAY_MARKS = ['ykk', 'molad', 'mevarchim', 'yizkor'];
const HOLIDAY_FAMILIES = Object.keys(HOLIDAY_LETTERS).filter((name) => !HOLIDAY_MARKS.includes(name));

export const STORAGE_KEY = 'shelah:calendarFeed:v1';
export const PLACE_KEY = 'shelah:calendarFeed:place:v1';
const PREVIEW_DELAY = 350;
const PREVIEW_COUNT = 3;
const WIDE_PX = 760;
const SEARCH_DELAY = 250;
const FALLBACK_LANGUAGES = [['en', 'English'], ['he', 'עברית'], ['es', 'Español'], ['ru', 'Русский'], ['fr', 'Français'], ['de', 'Deutsch'], ['ar', 'العربية']];
const FOCUSABLE = 'a[href]:not([aria-disabled="true"]), button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex="0"]';
const ZMAN_GROUPS = [
    ['morning', ['al', 'mi', 'sr', 'sg', 'sb', 'tg', 'tb']],
    ['afternoon', ['ch', 'mg', 'pl', 'ss']],
    ['night', ['tz', 'mn']],
];
const ZMAN_NAME = Object.fromEntries(ZMANIM);

/**
 * @param {object} env
 * @param {Document} env.doc
 * @param {Window} env.win
 * @param {(key: string, values?: object) => string} env.t      full key, e.g. "calendar_detail.feed_title"
 * @param {() => ({lat:number, lon:number, label?:string, timezone?:string}|null)} env.getLocation
 * @param {() => string} env.getLang
 * @param {Storage} [env.storage]
 * @param {typeof fetch} [env.fetch]
 */
export function createFeedPanel(env) {
    const { doc, win, t } = env;
    const root = doc.getElementById('calFeed');
    const trigger = doc.getElementById('calFeedBtn');
    if (!root || !trigger) return null;
    const $ = (selector) => root.querySelector(selector);
    const body = $('[data-feed-body]');
    const subscribe = $('[data-feed-subscribe]');
    const google = $('[data-feed-google]');
    const copy = $('[data-feed-copy]');
    const copyLabel = $('[data-feed-copy-label]');
    const download = $('[data-feed-download]');
    const status = $('[data-feed-status]');
    const hint = $('[data-feed-hint]');
    const moreBtn = $('[data-feed-more]');
    const menu = $('[data-feed-menu]');
    const nextBox = $('[data-feed-next]');
    const nextToggle = $('[data-feed-next-toggle]');
    const previewList = $('[data-feed-preview]');
    const aside = $('.cal-feed__aside');
    const pinTemplate = /** @type {HTMLTemplateElement | null} */ ($('[data-feed-pin]'));
    const reduced = () => Boolean(win.matchMedia?.('(prefers-reduced-motion: reduce)').matches);

    let state = defaultState(null, 'en');
    let location = null;
    let isOpen = false;
    let previewTimer = 0;
    let previewAbort = null;
    let inerted = [];
    let sections = [];
    let openSection = '';
    let searchOpen = false;
    let searchTimer = 0;
    let searchAbort = null;
    let refs = {};
    let uid = 0;
    let presetUi = null; // built once per opening so its thumb can slide when the preset changes
    let hideToken = 0;

    const store = () => { try { return env.storage ?? win.localStorage; } catch { return null; } };
    const read = (key) => { try { return JSON.parse(store()?.getItem(key) || 'null'); } catch { return null; } };
    const write = (key, value) => { try { store()?.setItem(key, JSON.stringify(value)); } catch { /* storage may be blocked: choices just aren't remembered */ } };
    const isWide = () => root.classList.contains('is-wide');

    // ── Small DOM helpers ───────────────────────────────────────────────────
    function el(tag, props = {}, ...kids) {
        const node = doc.createElement(tag);
        for (const [name, value] of Object.entries(props)) {
            if (value == null || value === false) continue;
            if (name === 'class') node.className = value;
            else if (name === 'text') node.textContent = value;
            else node.setAttribute(name, value === true ? '' : String(value));
        }
        for (const kid of kids.flat()) if (kid != null && kid !== false) node.append(kid);
        return node;
    }

    /** A switch row (the site's .reader-toggle-row / .reader-switch). */
    function toggle(label, checked, onChange) {
        const input = el('input', { type: 'checkbox', class: 'reader-switch' });
        input.checked = Boolean(checked);
        input.addEventListener('change', () => onChange(input.checked));
        const row = el('label', { class: 'flex reader-toggle-row cal-feed__row' }, el('span', { class: 'cal-feed__label', text: label }), input);
        return { row, input };
    }

    /** A number stepper: - value + (a spinbutton, so arrows work too). */
    function stepper(label, value, { min, max, step = 1, format }, onChange) {
        const out = el('span', { class: 'cal-feed__value', role: 'spinbutton', tabindex: 0, 'aria-label': label, 'aria-valuemin': min, 'aria-valuemax': max });
        const less = el('button', { type: 'button', class: 'cal-feed__step', 'aria-label': t('calendar_detail.feed_fewer'), tabindex: -1, text: '−' });
        const more = el('button', { type: 'button', class: 'cal-feed__step', 'aria-label': t('calendar_detail.feed_more'), tabindex: -1, text: '+' });
        const set = (next) => {
            const clamped = Math.min(max, Math.max(min, next));
            out.setAttribute('aria-valuenow', clamped);
            out.setAttribute('aria-valuetext', format(clamped));
            out.textContent = format(clamped);
            less.disabled = clamped <= min;
            more.disabled = clamped >= max;
            return clamped;
        };
        let current = set(value);
        const move = (next) => {
            const before = current;
            current = set(next);
            if (current !== before) onChange(current);
        };
        less.addEventListener('click', () => move(current - step));
        more.addEventListener('click', () => move(current + step));
        out.addEventListener('keydown', (event) => {
            const keys = { ArrowUp: current + step, ArrowRight: current + step, ArrowDown: current - step, ArrowLeft: current - step,
                PageUp: current + step * 5, PageDown: current - step * 5, Home: min, End: max };
            if (event.key in keys) { event.preventDefault(); move(keys[event.key]); }
        });
        return { group: el('div', { class: 'cal-feed__stepper', role: 'group', 'aria-label': label }, less, out, more), out, value: () => current };
    }

    // ── State changes ───────────────────────────────────────────────────────
    function patch(changes) {
        state = { ...state, preset: 'custom', ...changes };
        syncPresetUi();
        update();
    }
    const toggled = (list, name, on) => (on ? [...new Set([...list, name])] : list.filter((item) => item !== name));
    const withPlace = () => ({ ...state, lat: location?.lat ?? null, lon: location?.lon ?? null });

    function choosePreset(preset) {
        state = preset === 'custom' ? { ...state, preset } : applyPreset(withPlace(), preset);
        state = { ...state, lang: state.lang, il: state.il, back: DEFAULT_BACK, ahead: DEFAULT_AHEAD };
        if (preset !== 'custom') { render(); }
        syncPresetUi();
        update();
    }

    // ── Body ────────────────────────────────────────────────────────────────
    function section(id, title, summary, build) {
        const headId = `calFeedHead${uid += 1}`;
        const panelId = `calFeedSec${uid}`;
        const head = el('button', { type: 'button', class: 'cal-feed__acc-head', id: headId, 'aria-expanded': 'false', 'aria-controls': panelId },
            el('span', { class: 'cal-feed__acc-text' },
                el('span', { class: 'cal-feed__acc-title', text: title }),
                el('span', { class: 'cal-feed__acc-sum' })),
            Object.assign(el('span', { class: 'cal-feed__chevron', 'aria-hidden': 'true' }), { innerHTML: icon('caret-right', { size: 16 }) }));
        const inner = el('div', { class: 'cal-feed__acc-inner' }, ...build());
        const panel = el('div', { class: 'cal-feed__acc-panel', id: panelId, role: 'region', 'aria-labelledby': headId, inert: true }, inner);
        const root_ = el('div', { class: 'cal-feed__acc' }, head, panel);
        const record = { id, head, panel, root: root_, summary, sum: head.querySelector('.cal-feed__acc-sum') };
        head.addEventListener('click', () => setSection(openSection === id && !isWide() ? '' : id, { toggleWide: true }));
        return record;
    }

    /** Opens section `id` ("" = none). One at a time on a phone; on the wide layout
     * several may be open, and `toggleWide` flips just `id`. */
    function setSection(id, { toggleWide = false } = {}) {
        for (const record of sections) {
            const was = record.head.getAttribute('aria-expanded') === 'true';
            let open = record.id === id;
            if (isWide()) open = record.id === id && toggleWide ? !was : was || (record.id === id && !toggleWide);
            record.head.setAttribute('aria-expanded', String(open));
            record.root.classList.toggle('is-open', open);
            if (open) record.panel.removeAttribute('inert'); else record.panel.setAttribute('inert', '');
        }
        openSection = isWide() ? '' : id;
    }

    const prompt = () => el('div', { class: 'cal-feed__prompt' },
        el('span', { text: t('calendar_detail.feed_location_prompt') }),
        Object.assign(el('button', { type: 'button', class: 'cal-feed__btn cal-feed__btn--small', 'data-feed-choose': '', text: t('calendar_detail.feed_location_choose') }), {
            onclick: () => openSearch(),
        }));

    function render() {
        const hasPlace = Boolean(location);
        refs = {};
        sections = [];
        const L = (key, values) => t(`calendar_detail.${key}`, values);

        // A labelled group of toggle chips (the Zmanim layout): `names` are the
        // options, `labelOf` names one, `isOn` / `onToggle` read and set it.
        const chipGroup = (label, names, labelOf, isOn, onToggle, dataKey) => {
            const chips = names.map((name) => {
                const chip = el('button', { type: 'button', class: 'cal-feed__chip', 'aria-pressed': String(isOn(name)), [`data-${dataKey}`]: name },
                    Object.assign(el('span', { class: 'cal-feed__chip-check', 'aria-hidden': 'true' }), { innerHTML: icon('check', { size: 14 }) }),
                    el('span', { text: labelOf(name) }));
                chip.addEventListener('click', () => {
                    const next = chip.getAttribute('aria-pressed') !== 'true';
                    chip.setAttribute('aria-pressed', String(next));
                    onToggle(name, next);
                });
                return chip;
            });
            const labelId = `calFeedG${uid += 1}`;
            return el('div', { class: 'cal-feed__zgroup', role: 'group', 'aria-labelledby': labelId },
                el('span', { class: 'cal-feed__zlabel', id: labelId, text: label }),
                el('div', { class: 'cal-feed__chips' }, ...chips));
        };

        // Holidays
        sections.push(section('holidays', L('feed_sec_holidays'), () => {
            const names = Object.keys(HOLIDAY_LETTERS).filter((family) => state.holidays.includes(family));
            if (!names.length) return L('feed_sum_none');
            const shown = names.slice(0, 2).map((family) => L(`feed_h_${family}`)).join(', ');
            return `${L('feed_sum_of', { n: names.length, total: Object.keys(HOLIDAY_LETTERS).length })} · ${shown}${names.length > 2 ? '…' : ''}`;
        }, () => [
            ...HOLIDAY_FAMILIES.map((family) => toggle(L(`feed_h_${family}`), state.holidays.includes(family), (on) => patch({
                holidays: toggled(state.holidays, family, on),
            })).row),
            // Smaller calendar marks as chips, so the list stays short.
            chipGroup(L('feed_hg_more'), HOLIDAY_MARKS, (name) => L(`feed_h_${name}`), (name) => state.holidays.includes(name),
                (name, on) => patch({ holidays: toggled(state.holidays, name, on) }), 'mark'),
            toggle(L('feed_israel'), state.il, (on) => patch({ il: on })).row,
        ]));

        // Shabbat and holidays
        sections.push(section('shabbat', L('feed_sec_shabbat'), () => {
            const parts = [];
            if (state.candles != null) parts.push(L('feed_sum_candles', { n: state.candles }));
            if (state.havdalah != null) parts.push(typeof state.havdalah === 'number' ? L('feed_sum_havdalah_min', { n: state.havdalah }) : L('feed_sum_havdalah_t'));
            if (state.parasha) parts.push(L('feed_sum_parasha'));
            if (state.fastTimes) parts.push(L('feed_sum_fasts'));
            if (state.chanukah) parts.push(L('feed_sum_chanukah'));
            return parts.length ? parts.join(' · ') : L('feed_sum_none');
        }, () => {
            const rows = [];
            if (hasPlace) {
                const candleToggle = toggle(L('feed_candles'), state.candles != null, (on) => {
                    patch({ candles: on ? candleStep.value() : null });
                    candleBox.hidden = !on;
                });
                const candleStep = stepper(L('feed_candles_minutes'), state.candles ?? 18, { min: 1, max: MAX_CANDLES, format: (n) => L('feed_minutes', { n }) }, (value) => patch({ candles: value }));
                const candleBox = el('div', { class: 'cal-feed__sub', hidden: state.candles == null },
                    el('span', { class: 'cal-feed__sub-label', text: L('feed_candles_minutes') }), candleStep.group);

                const minutesMode = { on: typeof state.havdalah === 'number' };
                const havdalahStep = stepper(L('feed_havdalah_minutes'), minutesMode.on ? state.havdalah : 50, { min: 1, max: MAX_HAVDALAH, format: (n) => L('feed_minutes', { n }) }, (value) => patch({ havdalah: value }));
                const stepWrap = el('div', { class: 'cal-feed__sub-step', hidden: !minutesMode.on }, havdalahStep.group);
                const pill = (value, label) => {
                    const input = el('input', { type: 'radio', name: 'calFeedHavdalah', class: 'cal-feed__radio', value });
                    input.checked = (value === 'minutes') === minutesMode.on;
                    input.addEventListener('change', () => {
                        minutesMode.on = value === 'minutes';
                        stepWrap.hidden = !minutesMode.on;
                        patch({ havdalah: minutesMode.on ? havdalahStep.value() : 't' });
                    });
                    return el('label', { class: 'cal-feed__pill' }, input, el('span', { text: label }));
                };
                const havdalahBox = el('div', { class: 'cal-feed__sub', hidden: state.havdalah == null },
                    el('div', { class: 'cal-feed__pills', role: 'radiogroup', 'aria-label': L('feed_havdalah') },
                        pill('tzeit', L('feed_havdalah_tzeit')), pill('minutes', L('feed_havdalah_minutes'))), stepWrap);
                const havdalahToggle = toggle(L('feed_havdalah'), state.havdalah != null, (on) => {
                    patch({ havdalah: on ? (minutesMode.on ? havdalahStep.value() : 't') : null });
                    havdalahBox.hidden = !on;
                });
                rows.push(candleToggle.row, candleBox, havdalahToggle.row, havdalahBox,
                    toggle(L('feed_fast_times'), state.fastTimes, (on) => patch({ fastTimes: on })).row,
                    toggle(L('feed_chanukah'), state.chanukah, (on) => patch({ chanukah: on })).row);
            } else {
                rows.push(prompt());
            }
            rows.push(toggle(L('feed_parasha'), state.parasha, (on) => patch({ parasha: on })).row);
            return rows;
        }));

        // Zmanim: chips by part of the day
        sections.push(section('zmanim', L('feed_sec_zmanim'), () => (hasPlace
            ? (state.zmanim.length ? L('feed_sum_selected', { n: state.zmanim.length }) : L('feed_sum_none'))
            : L('feed_location_prompt')), () => {
            if (!hasPlace) return [prompt()];
            const groups = ZMAN_GROUPS.map(([group, codes]) => {
                /** @type {string[]} */
                const members = /** @type {string[]} */ (codes);
                const chips = members.map((code) => {
                    const on = state.zmanim.includes(code);
                    const chip = el('button', { type: 'button', class: 'cal-feed__chip', 'aria-pressed': String(on), 'data-zman': code },
                        Object.assign(el('span', { class: 'cal-feed__chip-check', 'aria-hidden': 'true' }), { innerHTML: icon('check', { size: 14 }) }),
                        el('span', { text: t(`zmanim.feed_z_${ZMAN_NAME[code]}`) }));
                    chip.addEventListener('click', () => {
                        const next = chip.getAttribute('aria-pressed') !== 'true';
                        chip.setAttribute('aria-pressed', String(next));
                        patch({ zmanim: ZMANIM.map(([c]) => c).filter((c) => (c === code ? next : state.zmanim.includes(c))) });
                    });
                    return chip;
                });
                const labelId = `calFeedZ${uid += 1}`;
                return el('div', { class: 'cal-feed__zgroup', role: 'group', 'aria-labelledby': labelId },
                    el('span', { class: 'cal-feed__zlabel', id: labelId, text: L(`feed_zg_${group}`) }),
                    el('div', { class: 'cal-feed__chips' }, ...chips));
            });
            refs.remind = toggle(L('feed_zmanim_remind'), state.zmanimReminder, (on) => {
                const changes = { zmanimReminder: on };
                if (on && state.reminder == null) changes.reminder = 10;
                patch(changes);
                syncReminder();
            });
            return [...groups, toggle(L('feed_zmanim_all_day'), state.zmanimAllDay, (on) => patch({ zmanimAllDay: on })).row, refs.remind.row];
        }));

        // Daily study
        // Daily study: chips in four groups (calendar-feed.js STUDY_GROUPS).
        sections.push(section('study', L('feed_sec_study'), () => {
            const names = Object.keys(STUDY_LETTERS).filter((n) => state.study.includes(n)).map((n) => L(`feed_study_${n}`));
            if (!names.length) return L('feed_sum_none');
            return names.length > 2 ? `${names.slice(0, 2).join(', ')} +${names.length - 2}` : names.join(', ');
        }, () => STUDY_GROUPS.map(([group, members]) => chipGroup(L(`feed_study_group_${group}`), /** @type {string[]} */ (members),
            (name) => L(`feed_study_${name}`), (name) => state.study.includes(name),
            (name, on) => patch({ study: Object.keys(STUDY_LETTERS).filter((n) => (n === name ? on : state.study.includes(n))) }), 'study'))));

        // Options
        sections.push(section('options', L('feed_sec_options'), () => {
            const parts = [];
            if (state.hebrewDate) parts.push(L('feed_hebrew_date'));
            if (state.omer) parts.push(L('feed_omer'));
            if (state.reminder != null) parts.push(L('feed_sum_reminder', { n: state.reminder }));
            return parts.length ? parts.join(' · ') : L('feed_sum_default');
        }, () => {
            refs.reminderStep = stepper(L('feed_reminder_minutes'), state.reminder ?? 10, { min: 0, max: MAX_REMINDER, step: 5, format: (n) => L('feed_minutes', { n }) }, (value) => patch({ reminder: value }));
            refs.reminderBox = el('div', { class: 'cal-feed__sub', hidden: state.reminder == null },
                el('span', { class: 'cal-feed__sub-label', text: L('feed_reminder_minutes') }), refs.reminderStep.group);
            refs.reminderToggle = toggle(L('feed_reminder'), state.reminder != null, (on) => {
                patch({ reminder: on ? refs.reminderStep.value() : null, ...(on ? {} : { zmanimReminder: false }) });
                refs.reminderBox.hidden = !on;
                if (!on && refs.remind) refs.remind.input.checked = false;
            });
            const select = el('select', { class: 'reader-select cal-feed__select', 'aria-label': L('feed_language') });
            const languages = win.ShelahI18n?.languages?.length ? win.ShelahI18n.languages.map(({ code, name }) => [code, name]) : FALLBACK_LANGUAGES;
            for (const [code, name] of languages) {
                const option = el('option', { value: code, text: name });
                if (code === state.lang) option.selected = true;
                select.append(option);
            }
            select.addEventListener('change', () => patch({ lang: select.value }));
            return [
                toggle(L('feed_hebrew_date'), state.hebrewDate, (on) => patch({ hebrewDate: on })).row,
                toggle(L('feed_omer'), state.omer, (on) => patch({ omer: on })).row,
                refs.reminderToggle.row, refs.reminderBox,
                el('label', { class: 'cal-feed__field' }, el('span', { class: 'cal-feed__label', text: L('feed_language') }), select),
            ];
        }));

        const accordion = el('div', { class: 'cal-feed__accs' }, ...sections.map((record) => record.root));
        refs.accordion = accordion;
        const place = placeRow();
        if (presetUi && presetUi.node.parentNode === body) {
            // Keep the presets node in the DOM: a node that is removed and put back cannot animate.
            body.firstElementChild.replaceWith(place);
            body.lastElementChild.replaceWith(accordion);
        } else {
            body.replaceChildren(place, presetControl(), accordion);
        }
        const keep = openSection;
        openSection = '';
        if (keep) setSection(keep);
        refreshSummaries();
    }

    function syncReminder() {
        if (!refs.reminderToggle) return;
        refs.reminderToggle.input.checked = state.reminder != null;
        refs.reminderBox.hidden = state.reminder == null;
    }

    const refreshSummaries = () => { for (const record of sections) record.sum.textContent = record.summary(); };

    // ── Location row and place search ───────────────────────────────────────
    function placeText() {
        if (!location) return t('calendar_detail.feed_location_prompt');
        return location.label || `${location.lat.toFixed(2)}, ${location.lon.toFixed(2)}`;
    }

    function placeRow() {
        const pin = Object.assign(el('span', { class: 'cal-feed__place-pin', 'aria-hidden': 'true' }), { innerHTML: pinTemplate?.innerHTML ?? '' });
        const text = el('span', { class: 'cal-feed__place-text' },
            el('span', { class: 'cal-feed__place-name', text: location ? placeText() : t('calendar_detail.feed_location_choose') }),
            location?.timezone ? el('span', { class: 'cal-feed__place-zone', text: location.timezone }) : null);
        const chevron = Object.assign(el('span', { class: 'cal-feed__chevron', 'aria-hidden': 'true' }), { innerHTML: icon('caret-right', { size: 16 }) });
        // The whole card row is the control: one 44px+ target, no nested buttons.
        const change = el('button', { type: 'button', class: 'cal-feed__place', 'data-feed-change': '', 'aria-expanded': String(searchOpen), 'aria-controls': 'calFeedSearch' },
            pin, text, location ? el('span', { class: 'cal-feed__place-act', text: t('calendar_detail.feed_change') }) : null, chevron);
        change.addEventListener('click', () => (searchOpen ? closeSearch() : openSearch()));
        const input = el('input', { type: 'search', class: 'cal-feed__search-input', id: 'calFeedSearchInput', autocomplete: 'off', 'aria-label': t('calendar_detail.feed_place_search'), placeholder: t('calendar_detail.feed_place_search') });
        input.addEventListener('input', () => scheduleSearch(input.value));
        refs.results = el('ul', { class: 'cal-feed__results' });
        refs.search = el('div', { class: 'cal-feed__search', id: 'calFeedSearch', hidden: !searchOpen }, input, refs.results);
        refs.searchInput = input;
        refs.change = change;
        return el('div', { class: 'cal-feed__where' }, el('p', { class: 'cal-feed__eyebrow', text: t('calendar_detail.feed_sec_location') }), change, refs.search);
    }

    function openSearch() {
        searchOpen = true;
        refs.search.hidden = false;
        refs.change?.setAttribute('aria-expanded', 'true');
        refs.searchInput?.focus();
    }
    function closeSearch({ restoreFocus = true } = {}) {
        if (!searchOpen) return;
        searchOpen = false;
        win.clearTimeout(searchTimer);
        searchAbort?.abort?.();
        refs.search.hidden = true;
        refs.change?.setAttribute('aria-expanded', 'false');
        refs.results.replaceChildren();
        if (restoreFocus) refs.change?.focus();
    }

    function scheduleSearch(text) {
        win.clearTimeout(searchTimer);
        searchAbort?.abort?.();
        if (text.trim().length < 2) { refs.results.replaceChildren(); return; }
        searchTimer = win.setTimeout(() => void runSearch(text.trim()), SEARCH_DELAY);
    }

    async function runSearch(text) {
        const fetcher = env.fetch ?? win.fetch?.bind(win);
        if (!fetcher) return;
        searchAbort = typeof AbortController === 'function' ? new AbortController() : null;
        try {
            const response = await fetcher(`/api/geocode/suggest?q=${encodeURIComponent(text)}&lang=${encodeURIComponent(state.lang || 'en')}`, { signal: searchAbort?.signal });
            const { results = [] } = await response.json();
            refs.results.replaceChildren(...(results.length ? results.map((place) => {
                const choose = el('button', { type: 'button', class: 'cal-feed__result' },
                    el('span', { class: 'cal-feed__result-name', text: place.name }), el('span', { class: 'cal-feed__result-detail', text: place.detail || '' }));
                choose.addEventListener('click', () => setPlace({ lat: Number(place.lat), lon: Number(place.lon), label: place.name, timezone: place.timezone || '' }));
                return el('li', {}, choose);
            }) : [el('li', { class: 'cal-feed__result-none', text: t('calendar_detail.feed_place_none') })]));
        } catch { /* a cancelled or failed lookup just leaves the list as it was */ }
    }

    function setPlace(place) {
        if (!Number.isFinite(place.lat) || !Number.isFinite(place.lon)) return;
        location = place;
        write(PLACE_KEY, place);
        searchOpen = false;
        state = state.preset === 'custom'
            ? { ...state, candles: state.candles ?? applyPreset(withPlace(), 'essentials').candles, havdalah: state.havdalah ?? 't' }
            : applyPreset(withPlace(), state.preset);
        render();
        refs.change?.focus();
        update();
    }

    // ── Presets ─────────────────────────────────────────────────────────────
    function presetControl() {
        const radios = PRESETS.map((name) => {
            const input = el('input', { type: 'radio', name: 'calFeedPreset', class: 'cal-feed__radio', value: name });
            input.checked = state.preset === name;
            input.addEventListener('change', () => choosePreset(name));
            return el('label', { class: 'cal-feed__seg-item' }, input, el('span', { text: t(`calendar_detail.feed_preset_${name}`) }));
        });
        const desc = el('p', { class: 'cal-feed__preset-desc', 'aria-live': 'polite', text: t(`calendar_detail.feed_preset_${state.preset}_desc`) });
        const seg = el('div', { class: 'cal-feed__seg', role: 'radiogroup', 'aria-label': t('calendar_detail.feed_preset_label') },
            el('span', { class: 'cal-feed__seg-thumb', 'aria-hidden': 'true' }), ...radios);
        presetUi = { node: el('div', { class: 'cal-feed__presets' }, el('p', { class: 'cal-feed__eyebrow', text: t('calendar_detail.feed_sec_include') }), seg, desc), seg, desc, radios: radios.map((label) => label.querySelector('input')) };
        syncPresetUi();
        return presetUi.node;
    }

    function syncPresetUi() {
        if (!presetUi) return;
        for (const input of presetUi.radios) input.checked = input.value === state.preset;
        presetUi.seg.style.setProperty('--i', String(Math.max(0, PRESETS.indexOf(state.preset))));
        presetUi.desc.textContent = t(`calendar_detail.feed_preset_${state.preset}_desc`);
    }

    // ── Links, saving, preview ──────────────────────────────────────────────
    function currentState() {
        return { ...state, lat: location?.lat ?? null, lon: location?.lon ?? null, tz: location?.timezone || '' };
    }

    function update() {
        const { lat, lon, tz, ...rest } = currentState(); // the place is saved on its own
        write(STORAGE_KEY, rest);
        const full = currentState();
        const ok = hasContent(full);
        const urls = feedUrls(full, win.location.origin);
        /** @type {[HTMLElement, string][]} */
        const links = [[subscribe, urls.webcal], [google, urls.google], [download, urls.download]];
        for (const [node, href] of links) {
            node.setAttribute('href', ok ? href : '#');
            node.setAttribute('aria-disabled', ok ? 'false' : 'true');
        }
        copy.setAttribute('aria-disabled', ok ? 'false' : 'true');
        copy.dataset.url = urls.https;
        hint.textContent = ok ? t('calendar_detail.feed_actions_hint') : t('calendar_detail.feed_need_one');
        refreshSummaries();
        schedulePreview(full, ok);
    }

    function schedulePreview(full, ok) {
        win.clearTimeout(previewTimer);
        previewAbort?.abort?.();
        if (!ok) { setPreview([], t('calendar_detail.feed_preview_empty')); return; }
        setSkeleton();
        previewTimer = win.setTimeout(() => void runPreview(full), PREVIEW_DELAY);
    }

    function setSkeleton() {
        previewList.setAttribute('aria-busy', 'true');
        previewList.replaceChildren(...Array.from({ length: PREVIEW_COUNT }, () => el('li', { class: 'cal-feed__event cal-feed__skeleton', 'aria-hidden': 'true' },
            el('span', { class: 'cal-feed__sk-line cal-feed__sk-line--short' }), el('span', { class: 'cal-feed__sk-line' }))));
    }

    function setPreview(events, message = '') {
        previewList.removeAttribute('aria-busy');
        previewList.replaceChildren(...(events.length ? events.map((event) => el('li', { class: 'cal-feed__event' },
            el('time', { class: 'cal-feed__event-when', datetime: event.date, text: `${formatDay(event.date)} · ${event.time || t('calendar_detail.feed_preview_all_day')}` }),
            el('span', { class: 'cal-feed__event-title', text: event.title })))
            : [el('li', { class: 'cal-feed__event cal-feed__event--empty', text: message })]));
    }

    function formatDay(key) {
        const [y, m, d] = key.split('-').map(Number);
        try { return new Intl.DateTimeFormat(state.lang || 'en', { weekday: 'short', month: 'short', day: 'numeric' }).format(new Date(y, m - 1, d)); } catch { return key; }
    }

    async function runPreview(full) {
        const fetcher = env.fetch ?? win.fetch?.bind(win);
        if (!fetcher) return;
        previewAbort = typeof AbortController === 'function' ? new AbortController() : null;
        try {
            const query = buildFeedQuery({ ...full, back: 0, ahead: 30 });
            const response = await fetcher(`${FEED_PATH}?${query}`, { signal: previewAbort?.signal });
            if (!response.ok) throw new Error(String(response.status));
            setPreview(parseIcsEvents(await response.text(), PREVIEW_COUNT), t('calendar_detail.feed_preview_empty'));
        } catch (/** @type {any} */ error) {
            if (error?.name !== 'AbortError') setPreview([], t('calendar_detail.feed_preview_error'));
        }
    }

    // ── Actions and the More menu ───────────────────────────────────────────
    for (const link of [subscribe, google, download]) {
        link.addEventListener('click', (event) => { if (link.getAttribute('aria-disabled') === 'true') event.preventDefault(); });
    }
    google.setAttribute('target', '_blank');
    google.setAttribute('rel', 'noopener noreferrer');

    const menuItems = () => [...menu.querySelectorAll('[role="menuitem"]')];

    // The focus ring only helps keyboard users: a mouse or touch open moves focus without showing it.
    let keyboardLast = false;
    doc.addEventListener('keydown', () => { keyboardLast = true; }, true);
    doc.addEventListener('pointerdown', () => { keyboardLast = false; }, true);
    function openMenu() {
        if (!menu.hidden) return;
        menu.hidden = false;
        moreBtn.setAttribute('aria-expanded', 'true');
        if (reduced() || !win.requestAnimationFrame) menu.classList.add('is-open'); else win.requestAnimationFrame(() => menu.classList.add('is-open'));
        menuItems()[0]?.focus({ focusVisible: keyboardLast });
    }
    function closeMenu({ restoreFocus = false } = {}) {
        if (menu.hidden) return;
        menu.classList.remove('is-open');
        menu.hidden = true;
        moreBtn.setAttribute('aria-expanded', 'false');
        if (restoreFocus) moreBtn.focus({ focusVisible: keyboardLast });
    }
    moreBtn.addEventListener('click', () => (menu.hidden ? openMenu() : closeMenu()));
    menu.addEventListener('keydown', (event) => {
        const items = menuItems();
        const index = items.indexOf(doc.activeElement);
        const moves = { ArrowDown: (index + 1) % items.length, ArrowUp: (index - 1 + items.length) % items.length, Home: 0, End: items.length - 1 };
        if (event.key in moves) { event.preventDefault(); items[moves[event.key]].focus(); }
        else if (event.key === 'Tab') closeMenu();
    });
    doc.addEventListener('click', (event) => {
        if (!menu.hidden && !menu.contains(/** @type {Node} */ (event.target)) && !moreBtn.contains(/** @type {Node} */ (event.target))) closeMenu();
    });
    // Which way people add the calendar, and from which preset (fixed labels only).
    const track = (method) => win.ShelahAnalytics?.track?.('calendar_add', { method, preset: state.preset });
    subscribe.addEventListener('click', () => track('subscribe'));
    google.addEventListener('click', () => track('google'));
    download.addEventListener('click', () => track('download'));
    copy.addEventListener('click', () => track('copy'));
    for (const link of [google, download]) link.addEventListener('click', () => closeMenu());

    async function copyLink() {
        if (copy.getAttribute('aria-disabled') === 'true') return;
        const url = copy.dataset.url || '';
        let done = false;
        try { await win.navigator.clipboard.writeText(url); done = true; } catch { done = legacyCopy(url); }
        if (!done) return;
        copy.classList.add('is-done');
        if (copyLabel) copyLabel.textContent = t('calendar_detail.feed_copied_btn');
        status.textContent = t('calendar_detail.feed_copied');
        win.setTimeout(() => {
            copy.classList.remove('is-done');
            if (copyLabel) copyLabel.textContent = t('calendar_detail.feed_copy');
            status.textContent = '';
        }, 2000);
    }
    function legacyCopy(text) {
        const area = el('textarea', { class: 'sr-only', 'aria-hidden': 'true', tabindex: -1 });
        area.value = text;
        doc.body.append(area);
        area.select();
        let ok = false;
        try { ok = Boolean(doc.execCommand?.('copy')); } catch { ok = false; }
        area.remove();
        return ok;
    }
    copy.addEventListener('click', () => void copyLink());

    nextToggle.addEventListener('click', () => {
        if (isWide()) return;
        const open = nextToggle.getAttribute('aria-expanded') !== 'true';
        nextToggle.setAttribute('aria-expanded', String(open));
        nextBox.classList.toggle('is-open', open);
    });

    // ── Width: two columns when the card is wide enough ─────────────────────
    function syncWide() {
        const wide = root.clientWidth >= WIDE_PX;
        if (wide === isWide()) return;
        root.classList.toggle('is-wide', wide);
        nextToggle.setAttribute('aria-expanded', String(wide));
        nextToggle.setAttribute('tabindex', wide ? '-1' : '0');
        nextBox.classList.toggle('is-open', wide);
    }
    const resizeObserver = typeof ResizeObserver === 'function' ? new ResizeObserver(syncWide) : null;
    // On a phone the footer floats over the options (glass), so the options reserve its height.
    const footObserver = typeof ResizeObserver === 'function' && aside
        ? new ResizeObserver(() => root.style.setProperty('--feed-foot', `${aside.offsetHeight}px`)) : null;

    // ── Open / close ────────────────────────────────────────────────────────
    function labels() {
        for (const node of root.querySelectorAll('[data-feed-t]')) node.textContent = t(`calendar_detail.${node.dataset.feedT}`);
        root.querySelector('[data-feed-close]')?.setAttribute('aria-label', t('calendar_detail.back'));
        trigger.setAttribute('aria-label', t('calendar_detail.feed_open'));
    }

    function open() {
        if (isOpen) return;
        const lang = env.getLang();
        location = read(PLACE_KEY) ?? env.getLocation?.() ?? null;
        if (location && !Number.isFinite(location.lat)) location = null;
        const saved = read(STORAGE_KEY) || {};
        state = { ...defaultState(location, lang), ...saved };
        for (const key of ['holidays', 'zmanim', 'study']) if (!Array.isArray(state[key])) state[key] = [];
        if (!PRESETS.includes(state.preset)) state.preset = saved.preset ? 'custom' : state.preset;
        if (saved && Object.keys(saved).length && !saved.preset) state.preset = 'custom';
        if (!location) Object.assign(state, { candles: null, havdalah: null, fastTimes: false, chanukah: false, zmanim: [], zmanimAllDay: false });
        else if (state.candles === undefined) state.candles = defaultState(location, lang).candles;
        state.back = DEFAULT_BACK;
        state.ahead = DEFAULT_AHEAD;
        root.dir = win.ShelahI18n?.direction?.(lang) || 'ltr';
        root.lang = lang;
        labels();
        searchOpen = false;
        openSection = '';
        presetUi = null;
        body.replaceChildren();
        render();
        hideToken += 1;
        root.hidden = false;
        isOpen = true;
        syncWide();
        resizeObserver?.observe(root);
        footObserver?.observe(aside);
        trigger.setAttribute('aria-expanded', 'true');
        inerted = [...root.parentElement.children].filter((node) => node !== root && !node.hasAttribute('inert'));
        for (const node of inerted) node.setAttribute('inert', '');
        update();
        const show = () => root.classList.add('is-open');
        if (reduced() || !win.requestAnimationFrame) show(); else win.requestAnimationFrame(show);
        root.querySelector('[data-feed-close]')?.focus({ focusVisible: keyboardLast });
    }

    function close({ restoreFocus = true } = {}) {
        if (!isOpen) return;
        isOpen = false;
        win.clearTimeout(previewTimer);
        win.clearTimeout(searchTimer);
        previewAbort?.abort?.();
        searchAbort?.abort?.();
        resizeObserver?.disconnect();
        footObserver?.disconnect();
        closeMenu();
        root.classList.remove('is-open');
        // Back is the entrance in reverse: the card slides out the way it came in, then the
        // panel is hidden. No running transition (reduced motion, jsdom) hides it at once.
        const token = hideToken += 1;
        const finish = () => { if (token === hideToken && !isOpen) root.hidden = true; };
        const running = reduced() ? [] : (root.getAnimations?.({ subtree: true }) ?? []);
        if (running.length) void Promise.allSettled(running.map((animation) => animation.finished)).then(finish); else finish();
        for (const node of inerted) node.removeAttribute('inert');
        inerted = [];
        trigger.setAttribute('aria-expanded', 'false');
        if (restoreFocus) trigger.focus({ focusVisible: keyboardLast });
    }

    /** Escape closes the innermost thing that is open: menu, place search, then the panel. */
    function escape(event) {
        event.preventDefault();
        event.stopPropagation();
        if (!menu.hidden) closeMenu({ restoreFocus: true });
        else if (searchOpen) closeSearch();
        else close();
    }

    root.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') escape(event);
        else if (event.key === 'Tab') {
            const items = [...root.querySelectorAll(FOCUSABLE)].filter((node) => !node.closest('[hidden], [inert]') && node.getAttribute('tabindex') !== '-1');
            if (!items.length) return;
            const first = items[0];
            const last = items[items.length - 1];
            if (event.shiftKey && doc.activeElement === first) { event.preventDefault(); last.focus(); }
            else if (!event.shiftKey && doc.activeElement === last) { event.preventDefault(); first.focus(); }
        }
    });
    // Escape reaches the dialog's own cancel handler first when focus is outside the panel.
    doc.addEventListener('keydown', (event) => {
        if (isOpen && event.key === 'Escape' && !root.contains(/** @type {Node} */ (event.target))) escape(event);
    }, true);
    root.querySelector('[data-feed-close]')?.addEventListener('click', () => close());
    trigger.addEventListener('click', () => (isOpen ? close() : open()));

    return { open, close, isOpen: () => isOpen, state: () => ({ ...state }) };
}
