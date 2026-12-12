/**
 * The calendar feed's URL: which options a reader chose, and the one canonical
 * query string for them. backend/ics_feed.py (encode_options) writes the same
 * strings; tests/data/calendar_feed_vectors.json pins the two together.
 *
 * State shape (the panel's, and the vectors'):
 *   { lat, lon, tz, il, holidays[], candles, havdalah, fastTimes, chanukah, parasha, hebrewDate, omer,
 *     study[], zmanim[], zmanimAllDay, reminder, zmanimReminder, lang, back, ahead }
 * candles / havdalah / reminder are null when off; havdalah is 't' or minutes.
 */

export const FEED_PATH = '/api/calendar/feed.ics';
export const DEFAULT_BACK = 30;
export const DEFAULT_AHEAD = 456;
export const DEFAULT_CANDLES = 18;
export const JERUSALEM_CANDLES = 40;
export const MAX_CANDLES = 90;
export const MAX_HAVDALAH = 120;
export const MAX_REMINDER = 120;

export const HOLIDAY_LETTERS = {
    major: 'M', minor: 'N', modern: 'O', roshchodesh: 'R', fast: 'F', special: 'S',
    ykk: 'K', molad: 'L', mevarchim: 'B', yizkor: 'Y',
};
export const STUDY_LETTERS = {
    daf: 'D', mishnah: 'M', rambam3: 'R', rambam1: 'O', dafweek: 'W', yerushalmi: 'Y', nach: 'N', tanakh: 'T',
    tehillim: 'P', sefermitzvot: 'S', kitzur: 'K', arukh: 'A', chofetzchaim: 'C', shemirat: 'L', avot: 'V',
};
// The panel's Daily study chips, grouped (catalog: calendar_detail.feed_study_group_<group>).
export const STUDY_GROUPS = [
    ['talmud', ['daf', 'dafweek', 'yerushalmi', 'mishnah']],
    ['tanakh', ['tanakh', 'nach', 'tehillim']],
    ['halakha', ['kitzur', 'arukh', 'chofetzchaim', 'shemirat', 'avot']],
    ['rambam', ['rambam3', 'rambam1', 'sefermitzvot']],
];
// code -> catalog name (zmanim.feed_z_<name>), in the feed's order.
export const ZMANIM = [
    ['al', 'alos'], ['mi', 'misheyakir'], ['sr', 'sunrise'], ['sg', 'shema_gra'], ['sb', 'shema_bht'],
    ['tg', 'tfila_gra'], ['tb', 'tfila_bht'], ['ch', 'chatzot'], ['mg', 'mincha_gedola'], ['pl', 'plag'],
    ['ss', 'sunset'], ['tz', 'tzeit'], ['mn', 'midnight'],
];

const coordinate = (value) => {
    const text = Number(value).toFixed(4).replace(/0+$/, '').replace(/\.$/, '');
    return text === '-0' || text === '' ? '0' : text;
};
const encodeValue = (text) => encodeURIComponent(text).replace(/%2F/g, '/').replace(/%2C/g, ',');
const inOrder = (letters, chosen) => Object.entries(letters).filter(([name]) => chosen.includes(name)).map(([, letter]) => letter).join('');

export function isJerusalem(lat, lon) {
    return Math.abs(lat - 31.778) < 0.12 && Math.abs(lon - 35.235) < 0.12;
}

export function defaultCandles(lat, lon) {
    return Number.isFinite(lat) && Number.isFinite(lon) && isJerusalem(lat, lon) ? JERUSALEM_CANDLES : DEFAULT_CANDLES;
}

/** The canonical query string (no "?"). */
export function buildFeedQuery(state) {
    const pairs = [];
    const located = Number.isFinite(state.lat) && Number.isFinite(state.lon);
    if (located) pairs.push(['lat', coordinate(state.lat)], ['lon', coordinate(state.lon)]);
    if (located && state.tz) pairs.push(['tz', state.tz]);
    if (state.il) pairs.push(['il', '1']);
    const holidays = inOrder(HOLIDAY_LETTERS, state.holidays || []);
    if (holidays) pairs.push(['h', holidays]);
    if (state.candles != null) pairs.push(['c', String(state.candles)]);
    if (state.havdalah != null) pairs.push(['hm', String(state.havdalah)]);
    if (state.fastTimes) pairs.push(['fs', '1']);
    if (state.chanukah) pairs.push(['hc', '1']);
    if (state.parasha) pairs.push(['p', '1']);
    if (state.hebrewDate) pairs.push(['d', '1']);
    if (state.omer) pairs.push(['o', '1']);
    const study = inOrder(STUDY_LETTERS, state.study || []);
    if (study) pairs.push(['s', study]);
    const zmanim = ZMANIM.map(([code]) => code).filter((code) => (state.zmanim || []).includes(code));
    if (zmanim.length) pairs.push(['z', zmanim.join(',')]);
    if (state.zmanimAllDay) pairs.push(['zf', 'a']);
    if (state.reminder != null) pairs.push(['r', String(state.reminder)]);
    if (state.zmanimReminder) pairs.push(['zr', '1']);
    if (state.lang && state.lang !== 'en') pairs.push(['lg', state.lang]);
    if (state.back != null && state.back !== DEFAULT_BACK) pairs.push(['wb', String(state.back)]);
    if (state.ahead != null && state.ahead !== DEFAULT_AHEAD) pairs.push(['wf', String(state.ahead)]);
    return pairs.map(([key, value]) => `${key}=${encodeValue(value)}`).join('&');
}

/** True when the feed would hold something: the backend treats a query with no
 * content keys as "use the defaults", so the panel never sends one. */
export function hasContent(state) {
    return Boolean(
        (state.holidays || []).length || state.candles != null || state.havdalah != null || state.fastTimes || state.chanukah || state.parasha
        || state.hebrewDate || state.omer || (state.study || []).length || (state.zmanim || []).length,
    );
}

/** The links for a state, against `origin` ("https://shelah.org"). */
export function feedUrls(state, origin) {
    const query = buildFeedQuery(state);
    const https = `${origin}${FEED_PATH}${query ? `?${query}` : ''}`;
    const webcal = https.replace(/^https?:/, 'webcal:');
    return {
        https,
        webcal,
        google: `https://calendar.google.com/calendar/r?cid=${encodeURIComponent(webcal)}`,
        download: `${https}${query ? '&' : '?'}download=1`,
    };
}

export const PRESETS = ['essentials', 'learner', 'custom'];
const PRESET_CHOICES = {
    essentials: { holidays: ['major', 'roshchodesh', 'fast'], parasha: true, study: [] },
    learner: { holidays: ['major', 'roshchodesh', 'fast'], parasha: true, study: ['daf', 'mishnah'] },
};

/**
 * The state with a preset's choices written over it: "Essentials" is the major
 * holidays, Rosh Chodesh, fasts, candle lighting, havdalah and the weekly portion;
 * "Learner" adds Daf Yomi and Mishnah Yomit. Everything else the presets don't
 * name (zmanim, Omer, Hebrew date, reminders...) is switched off, so a preset is
 * always the same calendar. "custom" keeps the state as it is.
 */
export function applyPreset(state, preset) {
    if (!PRESET_CHOICES[preset]) return { ...state, preset: 'custom' };
    const located = Number.isFinite(state.lat) && Number.isFinite(state.lon);
    return {
        ...state,
        ...PRESET_CHOICES[preset],
        preset,
        holidays: [...PRESET_CHOICES[preset].holidays],
        study: [...PRESET_CHOICES[preset].study],
        candles: located ? defaultCandles(state.lat, state.lon) : null,
        havdalah: located ? 't' : null,
        fastTimes: false,
        chanukah: false,
        hebrewDate: false,
        omer: false,
        zmanim: [],
        zmanimAllDay: false,
        reminder: null,
        zmanimReminder: false,
    };
}

/** A fresh state (the Essentials preset) for the zmanim location (or none) and site language. */
export function defaultState(location, lang = 'en') {
    const located = location && Number.isFinite(location.lat) && Number.isFinite(location.lon);
    return applyPreset({
        lat: located ? location.lat : null,
        lon: located ? location.lon : null,
        tz: located && location.timezone ? location.timezone : '',
        il: Boolean(located && isJerusalem(location.lat, location.lon)),
        lang,
        back: DEFAULT_BACK,
        ahead: DEFAULT_AHEAD,
    }, 'essentials');
}

/** Reads the preview feed's first events: [{ date, time, title }]. */
export function parseIcsEvents(text, limit = 6) {
    const lines = String(text).replace(/\r?\n[ \t]/g, '').split(/\r?\n/);
    const unescape = (value) => value.replace(/\\n/gi, ' ').replace(/\\([,;\\])/g, '$1');
    const events = [];
    let current = null;
    for (const line of lines) {
        if (line === 'BEGIN:VEVENT') current = {};
        else if (line === 'END:VEVENT') { if (current?.date && current.title) events.push(current); current = null; }
        else if (current && line.startsWith('DTSTART')) {
            const value = line.slice(line.indexOf(':') + 1);
            current.date = `${value.slice(0, 4)}-${value.slice(4, 6)}-${value.slice(6, 8)}`;
            current.time = value.length > 8 ? `${value.slice(9, 11)}:${value.slice(11, 13)}` : '';
        } else if (current && line.startsWith('SUMMARY:') && !current.title) current.title = unescape(line.slice(8));
    }
    events.sort((a, b) => `${a.date}${a.time}`.localeCompare(`${b.date}${b.time}`));
    return events.slice(0, limit);
}
