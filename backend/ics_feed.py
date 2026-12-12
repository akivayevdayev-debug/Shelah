"""
Customisable iCalendar (RFC 5545) feeds, built on the site's own engines.

GET /api/calendar/feed.ics (backend/routes_calendar.py) turns a short query
string into a calendar a phone or desktop calendar can subscribe to: holidays
by family, Shabbat candle lighting and havdalah, the weekly portion, the Hebrew
date, the Omer, Daf Yomi and Mishnah Yomit, and any subset of the day's
zmanim, titled in any of the site's languages. Nothing here calls Hebcal or
any other service: dates come from pyluach (backend/jewish_days.py) and solar
times from the zmanim library, as /api/zmanim does. The published learning tables and a few
calendar marks are copied from Hebcal once, offline (scripts/
generate_learning_schedule.py), never fetched while serving a feed.

The query string is the contract. ``parse_options`` reads it strictly,
``encode_options`` writes the one canonical spelling of an option set, and
static/js/calendar-feed.js mirrors the writer; tests/data/
calendar_feed_vectors.json pins both to the same strings.

Short keys (all optional; a feed with none of the content keys gets the
defaults, below):

====  =============================================================
lat, lon, tz   the place (decimal degrees; an IANA zone, found from the
               coordinates when missing)
il    1 = Israel's festival days, 0 = the diaspora's (default)
h     holiday families, letters from M N O R F S K L B Y:
      Major, miNor, mOdern, Rosh chodesh, minor Fasts, Special shabbatot,
      yom Kippur katan, moLad, shaBbat mevarchim, Yizkor
c     candle lighting, minutes before sunset (1-90; "d" = 18, or 40 in
      Jerusalem)
hm    havdalah: "t" = nightfall at 8.5 degrees, or minutes after sunset
p     the weekly portion        d   the Hebrew date, daily
o     the Omer                  s   daily study, letters of STUDY_LETTERS:
      D Daf Yomi, M Mishnah Yomit, R Rambam 3 chapters, O Rambam 1 chapter,
      W Daf a week, Y Yerushalmi Yomi, N Nach Yomi, T Tanakh Yomi, P daily
      Psalms, S Sefer HaMitzvot, K Kitzur Shulchan Arukh Yomi, A Arukh
      HaShulchan Yomi, C Chofetz Chaim, L Shemirat HaLashon, V pirkei aVot
      (summer Shabbatot). All but D and M come from Hebcal's published tables
      (data/learning_schedule.json.gz, a window of years; see jewish_days).
z     zmanim, comma-separated codes (ZMANIM below)
zf    "a" = zmanim as all-day items with the time in the title (default:
      15-minute events)
r     a reminder N minutes before candle lighting and havdalah (0-120)
zr    1 = the reminder also covers the zmanim
lg    title language (en he es ru fr de ar)
wb    days of history (0-60, default 30)
wf    days ahead (30-456, default 456, about 15 months)
====  =============================================================
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend import jewish_days
from backend.cache import TTLCache

SITE_BASE_URL = "https://shelah.org"
PRODID = "-//Sh'elah//Jewish calendar feed 1.0//EN"
UID_DOMAIN = "shelah.org"

LOCALES_DIR = Path(__file__).resolve().parent.parent / "locales"
LANGUAGES = ("en", "he", "es", "ru", "fr", "de", "ar")

DEFAULT_BACK_DAYS = 30
DEFAULT_AHEAD_DAYS = 456
MAX_BACK_DAYS = 60
MIN_AHEAD_DAYS = 30
MAX_AHEAD_DAYS = 456
DEFAULT_CANDLE_MINUTES = 18
JERUSALEM_CANDLE_MINUTES = 40
MAX_CANDLE_MINUTES = 90
MAX_HAVDALAH_MINUTES = 120
MAX_REMINDER_MINUTES = 120
EVENT_MINUTES = 15

HOLIDAY_LETTERS = "MNORFSKLBY"
_LETTER_FAMILY = {
    "M": jewish_days.FAMILY_MAJOR, "N": jewish_days.FAMILY_MINOR, "O": jewish_days.FAMILY_MODERN,
    "R": jewish_days.FAMILY_ROSH_CHODESH, "F": jewish_days.FAMILY_FAST, "S": jewish_days.FAMILY_SPECIAL,
}
STUDY_LETTERS = "DMROWYNTPSKACLV"
# Holiday letters that name a calendar mark (jewish_days.MARK_KINDS), not a family.
_LETTER_MARK = {"K": "ykk", "L": "molad", "B": "mevarchim", "Y": "yizkor"}
# Study letter -> (jewish_days learning kind, English name for the title).
_LETTER_LEARNING = {
    "R": ("rambam3", "Daily Rambam"), "O": ("rambam1", "Daily Rambam"),
    "W": ("dafweek", "Daf a Week"), "Y": ("yerushalmi", "Yerushalmi Yomi"), "N": ("nach", "Nach Yomi"),
    "T": ("tanakh", "Tanakh Yomi"), "P": ("tehillim", "Daily Tehillim"), "S": ("sefermitzvot", "Sefer HaMitzvot"),
    "K": ("kitzur", "Kitzur Shulchan Arukh Yomi"), "A": ("arukh", "Arukh HaShulchan Yomi"),
    "C": ("chofetzchaim", "Chofetz Chaim"), "L": ("shemirat", "Shemirat HaLashon"), "V": ("avot", "Pirkei Avot"),
}
DEFAULT_HOLIDAYS = "MNRFS"

# code -> name used in the catalog (feed_z_<name>), in the order they appear.
ZMANIM = (
    ("al", "alos"), ("mi", "misheyakir"), ("sr", "sunrise"), ("sg", "shema_gra"), ("sb", "shema_bht"),
    ("tg", "tfila_gra"), ("tb", "tfila_bht"), ("ch", "chatzot"), ("mg", "mincha_gedola"), ("pl", "plag"),
    ("ss", "sunset"), ("tz", "tzeit"), ("mn", "midnight"),
)
ZMAN_CODES = tuple(code for code, _ in ZMANIM)

ALLOWED_KEYS = (
    "lat", "lon", "tz", "il", "h", "c", "hm", "fs", "hc", "p", "d", "o", "s", "z", "zf", "r", "zr", "lg", "wb", "wf",
)
_CONTENT_KEYS = frozenset({"h", "c", "hm", "fs", "hc", "p", "d", "o", "s", "z"})

_TZ_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+){0,2}$")
_MAX_VALUE_LENGTH = 200


class FeedOptionError(ValueError):
    """A query value the feed refuses; the message goes back to the caller."""


@dataclass(frozen=True)
class FeedOptions:
    lat: float | None = None
    lon: float | None = None
    tz: str | None = None
    il: bool = False
    holidays: str = ""           # letters of HOLIDAY_LETTERS, canonical order
    candles: int | None = None
    havdalah: str | int | None = None   # "t" or minutes after sunset
    fast_times: bool = False     # fs: dawn/nightfall (or the evening before) of fast days
    chanukah: bool = False       # hc: the eight nights' candle lighting
    parasha: bool = False
    hebrew_date: bool = False
    omer: bool = False
    study: str = ""              # letters of STUDY_LETTERS
    zmanim: tuple[str, ...] = ()
    zmanim_all_day: bool = False
    reminder: int | None = None
    zmanim_reminder: bool = False
    lang: str = "en"
    back: int = DEFAULT_BACK_DAYS
    ahead: int = DEFAULT_AHEAD_DAYS

    @property
    def located(self) -> bool:
        return self.lat is not None and self.lon is not None

    @property
    def needs_location(self) -> bool:
        return (
            self.candles is not None or self.havdalah is not None or bool(self.zmanim)
            or self.fast_times or self.chanukah
        )


# ── Reading and writing the query string ─────────────────────────────────────

def _is_jerusalem(lat: float, lon: float) -> bool:
    return abs(lat - 31.778) < 0.12 and abs(lon - 35.235) < 0.12


def _number(raw: str, key: str, low: float, high: float) -> float:
    try:
        value = float(raw)
    except ValueError:
        raise FeedOptionError(f"{key} must be a number") from None
    if value != value or not low <= value <= high:  # NaN fails both tests
        raise FeedOptionError(f"{key} must be between {low:g} and {high:g}")
    return value


def _whole(raw: str, key: str, low: int, high: int) -> int:
    if not re.fullmatch(r"\d{1,4}", raw):
        raise FeedOptionError(f"{key} must be a whole number between {low} and {high}")
    value = int(raw)
    if not low <= value <= high:
        raise FeedOptionError(f"{key} must be between {low} and {high}")
    return value


def _flag(raw: str, key: str) -> bool:
    if raw not in ("0", "1"):
        raise FeedOptionError(f"{key} must be 0 or 1")
    return raw == "1"


def _letters(raw: str, key: str, allowed: str) -> str:
    if len(set(raw)) != len(raw) or any(ch not in allowed for ch in raw):
        raise FeedOptionError(f"{key} may only contain the letters {allowed}, once each")
    return "".join(ch for ch in allowed if ch in raw)


def _zone(raw: str) -> str:
    if not _TZ_RE.match(raw):
        raise FeedOptionError("tz is not a time zone name")
    try:
        ZoneInfo(raw)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise FeedOptionError("tz is not a known time zone") from None
    return raw


def parse_options(args: Mapping[str, str]) -> FeedOptions:
    """The options a query string asks for.

    Keys outside ALLOWED_KEYS, values out of range, and timed items without a
    place all raise FeedOptionError; nothing is silently clamped, so a URL
    always means exactly one calendar. A query with none of the content keys
    gets the defaults (the usual holidays, candle lighting, havdalah and the
    weekly portion).
    """
    unknown = sorted(set(args) - set(ALLOWED_KEYS))
    if unknown:
        raise FeedOptionError(f"unknown option: {unknown[0][:40]}")
    for key, value in args.items():
        if not isinstance(value, str) or len(value) > _MAX_VALUE_LENGTH:
            raise FeedOptionError(f"{key} is not valid")

    lat = lon = None
    if ("lat" in args) != ("lon" in args):
        raise FeedOptionError("lat and lon go together")
    if "lat" in args:
        lat = round(_number(args["lat"], "lat", -90, 90), 4)
        lon = round(_number(args["lon"], "lon", -180, 180), 4)
    tz = _zone(args["tz"]) if "tz" in args else None
    if tz and lat is None:
        raise FeedOptionError("tz needs lat and lon")

    values: dict[str, Any] = {"lat": lat, "lon": lon, "tz": tz}
    values["il"] = _flag(args["il"], "il") if "il" in args else False
    values["lang"] = args.get("lg", "en")
    if values["lang"] not in LANGUAGES:
        raise FeedOptionError("lg is not a supported language")
    values["back"] = _whole(args["wb"], "wb", 0, MAX_BACK_DAYS) if "wb" in args else DEFAULT_BACK_DAYS
    values["ahead"] = _whole(args["wf"], "wf", MIN_AHEAD_DAYS, MAX_AHEAD_DAYS) if "wf" in args else DEFAULT_AHEAD_DAYS
    values["zmanim_all_day"] = _parse_zf(args.get("zf"))
    values["zmanim_reminder"] = _flag(args["zr"], "zr") if "zr" in args else False
    values["reminder"] = _whole(args["r"], "r", 0, MAX_REMINDER_MINUTES) if "r" in args else None

    if not _CONTENT_KEYS & set(args):
        values.update(holidays=DEFAULT_HOLIDAYS, parasha=True)
        if lat is not None:
            values.update(candles=_default_candles(lat, lon), havdalah="t")
    else:
        values.update(_parse_content(args, lat, lon))

    options = FeedOptions(**values)
    if options.needs_location and not options.located:
        raise FeedOptionError("lat and lon are required for timed items (candles, havdalah, fasts, Chanukah, zmanim)")
    if options.zmanim_reminder and options.reminder is None:
        raise FeedOptionError("zr needs r")
    return options


def _parse_zf(raw: str | None) -> bool:
    if raw is None:
        return False
    if raw not in ("a", "e"):
        raise FeedOptionError("zf must be a or e")
    return raw == "a"


def _default_candles(lat: float | None, lon: float | None) -> int:
    if lat is not None and lon is not None and _is_jerusalem(lat, lon):
        return JERUSALEM_CANDLE_MINUTES
    return DEFAULT_CANDLE_MINUTES


def _parse_content(args: Mapping[str, str], lat: float | None, lon: float | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    out["holidays"] = _letters(args["h"], "h", HOLIDAY_LETTERS) if "h" in args else ""
    if "c" in args:
        out["candles"] = (
            _default_candles(lat, lon) if args["c"] == "d" else _whole(args["c"], "c", 1, MAX_CANDLE_MINUTES)
        )
    if "hm" in args:
        out["havdalah"] = "t" if args["hm"] == "t" else _whole(args["hm"], "hm", 1, MAX_HAVDALAH_MINUTES)
    out["fast_times"] = _flag(args["fs"], "fs") if "fs" in args else False
    out["chanukah"] = _flag(args["hc"], "hc") if "hc" in args else False
    out["parasha"] = _flag(args["p"], "p") if "p" in args else False
    out["hebrew_date"] = _flag(args["d"], "d") if "d" in args else False
    out["omer"] = _flag(args["o"], "o") if "o" in args else False
    out["study"] = _letters(args["s"], "s", STUDY_LETTERS) if "s" in args else ""
    if "z" in args:
        codes = [code for code in args["z"].split(",") if code]
        if len(set(codes)) != len(codes) or any(code not in ZMAN_CODES for code in codes):
            raise FeedOptionError("z holds zman codes, once each")
        out["zmanim"] = tuple(code for code in ZMAN_CODES if code in codes)
    return out


def _coordinate(value: float) -> str:
    text = f"{round(float(value), 4):.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _query_value(text: str) -> str:
    return quote(text, safe="/,")


def encode_options(options: FeedOptions) -> str:
    """The one canonical query string for `options` (no leading "?"). Keys in
    ALLOWED_KEYS order, defaults left out; parse_options reads it back to the
    same options."""
    pairs: list[tuple[str, str]] = []
    if options.located:
        pairs += [("lat", _coordinate(options.lat)), ("lon", _coordinate(options.lon))]  # type: ignore[arg-type]
    if options.tz:
        pairs.append(("tz", options.tz))
    if options.il:
        pairs.append(("il", "1"))
    if options.holidays:
        pairs.append(("h", "".join(ch for ch in HOLIDAY_LETTERS if ch in options.holidays)))
    if options.candles is not None:
        pairs.append(("c", str(options.candles)))
    if options.havdalah is not None:
        pairs.append(("hm", str(options.havdalah)))
    for key, on in (("fs", options.fast_times), ("hc", options.chanukah), ("p", options.parasha), ("d", options.hebrew_date), ("o", options.omer)):
        if on:
            pairs.append((key, "1"))
    if options.study:
        pairs.append(("s", "".join(ch for ch in STUDY_LETTERS if ch in options.study)))
    if options.zmanim:
        pairs.append(("z", ",".join(code for code in ZMAN_CODES if code in options.zmanim)))
    if options.zmanim_all_day:
        pairs.append(("zf", "a"))
    if options.reminder is not None:
        pairs.append(("r", str(options.reminder)))
    if options.zmanim_reminder:
        pairs.append(("zr", "1"))
    if options.lang != "en":
        pairs.append(("lg", options.lang))
    if options.back != DEFAULT_BACK_DAYS:
        pairs.append(("wb", str(options.back)))
    if options.ahead != DEFAULT_AHEAD_DAYS:
        pairs.append(("wf", str(options.ahead)))
    return "&".join(f"{key}={_query_value(value)}" for key, value in pairs)


def options_from_state(state: Mapping[str, Any]) -> FeedOptions:
    """Options from the UI's state object (static/js/calendar-feed.js uses the
    same names), for the shared test vectors."""
    holiday_names = {"major": "M", "minor": "N", "modern": "O", "roshchodesh": "R", "fast": "F", "special": "S",
                     "ykk": "K", "molad": "L", "mevarchim": "B", "yizkor": "Y"}
    study_names = {"daf": "D", "mishnah": "M", **{kind: letter for letter, (kind, _) in _LETTER_LEARNING.items()}}
    return FeedOptions(
        lat=state.get("lat"), lon=state.get("lon"), tz=state.get("tz") or None,
        il=bool(state.get("il")),
        holidays="".join(ch for ch in HOLIDAY_LETTERS if ch in {holiday_names[n] for n in state.get("holidays", [])}),
        candles=state.get("candles"), havdalah=state.get("havdalah"),
        fast_times=bool(state.get("fastTimes")), chanukah=bool(state.get("chanukah")),
        parasha=bool(state.get("parasha")), hebrew_date=bool(state.get("hebrewDate")), omer=bool(state.get("omer")),
        study="".join(ch for ch in STUDY_LETTERS if ch in {study_names[n] for n in state.get("study", [])}),
        zmanim=tuple(code for code in ZMAN_CODES if code in state.get("zmanim", [])),
        zmanim_all_day=bool(state.get("zmanimAllDay")),
        reminder=state.get("reminder"), zmanim_reminder=bool(state.get("zmanimReminder")),
        lang=state.get("lang") or "en",
        back=state.get("back", DEFAULT_BACK_DAYS), ahead=state.get("ahead", DEFAULT_AHEAD_DAYS),
    )


# ── Catalog text ─────────────────────────────────────────────────────────────

@lru_cache(maxsize=None)
def _catalog(lang: str) -> dict[str, str]:
    """Every string of `lang` the feed reads, as "namespace.key"."""
    table: dict[str, str] = {}
    for namespace in ("zmanim", "calendar_detail", "names"):
        path = LOCALES_DIR / lang / f"{namespace}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key, text in data.items():
            table[f"{namespace}.{key}"] = text
    return table


def tr(lang: str, key: str, **values: Any) -> str:
    """Text for "namespace.key" in `lang`, English when the language has none."""
    text = _catalog(lang).get(key)
    if text is None:
        text = _catalog("en").get(key, key)
    for name, value in values.items():
        text = text.replace("{" + name + "}", str(value))
    return text


def _slug(english: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", english.lower()).strip("_")


def name(lang: str, english: str) -> str:
    """A proper name (holiday, month, tractate) in `lang`: the feed's own
    spelling first, then the site's name catalog, then the English."""
    catalog = _catalog(lang)
    return catalog.get(f"zmanim.feed_name_{_slug(english)}") or catalog.get(f"names.{english}") or english


# ── RFC 5545 text ────────────────────────────────────────────────────────────

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def escape_text(value: str) -> str:
    value = _CONTROL.sub("", str(value)).replace("\r\n", "\n").replace("\r", "\n")
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def fold_line(line: str) -> str:
    """Fold `line` into physical lines of at most 75 octets, breaking only
    between characters (RFC 5545 section 3.1)."""
    if len(line.encode("utf-8")) <= 75:
        return line
    parts: list[str] = []
    current = bytearray()
    for char in line:
        encoded = char.encode("utf-8")
        if len(current) + len(encoded) > 75:
            parts.append(current.decode("utf-8"))
            current = bytearray(b" ")
        current += encoded
    parts.append(current.decode("utf-8"))
    return "\r\n".join(parts)


def _utc_stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _offset_text(offset: timedelta) -> str:
    seconds = int(offset.total_seconds())
    sign = "-" if seconds < 0 else "+"
    seconds = abs(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{sign}{hours:02d}{minutes:02d}" + (f"{secs:02d}" if secs else "")


def vtimezone(tz_name: str, start: date, end: date) -> list[str]:
    """A VTIMEZONE for `tz_name` that is right between `start` and `end`: one
    observance for the offset in force at the start, and one per change after
    it. Written from zoneinfo, so it needs no RRULE and cannot drift."""
    zone = ZoneInfo(tz_name)

    def at(moment: datetime) -> tuple[timedelta, str, bool]:
        local = moment.astimezone(zone)
        return local.utcoffset() or timedelta(0), local.tzname() or tz_name, bool(local.dst())

    first = datetime.combine(start - timedelta(days=2), time(12), tzinfo=timezone.utc)
    last = datetime.combine(end + timedelta(days=2), time(12), tzinfo=timezone.utc)
    offset, label, dst = at(first)
    lines = ["BEGIN:VTIMEZONE", f"TZID:{tz_name}"]

    def observance(dst_flag: bool, begins: str, was: timedelta, now: timedelta, text: str) -> list[str]:
        kind = "DAYLIGHT" if dst_flag else "STANDARD"
        return [
            f"BEGIN:{kind}", f"DTSTART:{begins}", f"TZOFFSETFROM:{_offset_text(was)}",
            f"TZOFFSETTO:{_offset_text(now)}", f"TZNAME:{escape_text(text)}", f"END:{kind}",
        ]

    lines += observance(dst, "19700101T000000", offset, offset, label)
    cursor = first
    while cursor < last:
        following = cursor + timedelta(days=1)
        new_offset, new_label, new_dst = at(following)
        if new_offset != offset:
            low, high = cursor, following  # the change is in (low, high]
            while high - low > timedelta(seconds=1):
                middle = low + (high - low) / 2
                if (at(middle)[0]) == offset:
                    low = middle
                else:
                    high = middle
            local_before = (high.astimezone(timezone.utc) + offset).replace(tzinfo=None)
            begins = local_before.strftime("%Y%m%dT%H%M%S")
            lines += observance(new_dst, begins, offset, new_offset, new_label)
            offset, label, dst = new_offset, new_label, new_dst
        cursor = following
    lines.append("END:VTIMEZONE")
    return lines


# ── Events ───────────────────────────────────────────────────────────────────

@dataclass
class Event:
    uid: str
    summary: str
    day: date                       # the civil day (all-day events) or start day
    start: datetime | None = None   # local wall clock in the feed's zone, naive
    absolute: datetime | None = None  # the same moment, timezone-aware
    description: str = ""
    url: str = ""
    category: str = ""
    alarm_minutes: int | None = None

    @property
    def all_day(self) -> bool:
        return self.start is None

    def sort_key(self) -> tuple:
        return (self.start or datetime.combine(self.day, time(0)), self.uid)


def _uid(kind: str, day: date, suffix: str = "", place: str = "") -> str:
    parts = [kind, day.isoformat()]
    if suffix:
        parts.append(suffix)
    if place:
        parts.append(place)
    return "-".join(parts) + "@" + UID_DOMAIN


def _place_tag(options: FeedOptions) -> str:
    seed = f"{options.lat:.4f},{options.lon:.4f}" if options.located else ""
    return hashlib.sha1(seed.encode(), usedforsecurity=False).hexdigest()[:6] if seed else ""


def _text_url(ref: str) -> str:
    from backend.page_meta import text_path

    return f"{SITE_BASE_URL}{text_path(ref)}"


def _kind(lang: str, family: str) -> str:
    key = {
        jewish_days.FAMILY_MAJOR: "kind_holiday", jewish_days.FAMILY_MINOR: "kind_minor",
        jewish_days.FAMILY_MODERN: "kind_modern", jewish_days.FAMILY_ROSH_CHODESH: "kind_rosh_chodesh",
        jewish_days.FAMILY_FAST: "kind_fast", jewish_days.FAMILY_SPECIAL: "kind_special_shabbat",
    }[family]
    return tr(lang, f"calendar_detail.{key}")


def holiday_title(lang: str, item: jewish_days.Holiday) -> str:
    label = name(lang, item.name)
    if item.form == jewish_days.NUMBERED:
        return f"{label} {jewish_days.roman(item.n)}"
    if item.form == jewish_days.EREV:
        return tr(lang, "zmanim.feed_erev", name=label)
    if item.form == jewish_days.CHOL:
        return tr(lang, "zmanim.feed_chol_hamoed", name=label, n=item.n)
    if item.form == jewish_days.CHANUKAH:
        return tr(lang, "zmanim.feed_chanukah_day", name=label, n=item.n)
    if item.form == jewish_days.ROSH_CHODESH:
        return f"{name(lang, 'Rosh Chodesh')} {label}"
    return label


def _holiday_events(options: FeedOptions, day: date) -> Iterable[Event]:
    wanted = {_LETTER_FAMILY[ch] for ch in options.holidays if ch in _LETTER_FAMILY}
    for item in jewish_days.holidays_on(day, options.il) if wanted else ():
        if item.family in wanted:
            yield Event(
                uid=_uid("holiday", day, item.key), summary=holiday_title(options.lang, item), day=day,
                description=_kind(options.lang, item.family), category=_kind(options.lang, item.family),
            )


_MOLAD = re.compile(r"^Molad (.+?): (\w+), (\d+):(\d+)(am|pm) and (\d+) chalak", re.I)
_WEEKDAYS = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
_MEVARCHIM = re.compile(r"^Mevarchim Chodesh (.+)$")


def mark_title(lang: str, kind: str, english: str, hebrew: str) -> str:
    """The title of a calendar mark (jewish_days.MARK_KINDS) in `lang`."""
    if kind == "molad":
        match = _MOLAD.match(english)
        if match:
            month, weekday, hour, minute, half, parts = match.groups()
            hour = int(hour) % 12 + (12 if half.lower() == "pm" else 0)
            day_name = tr(lang, f"zmanim.feed_weekday_{weekday.lower()}") if weekday.lower() in _WEEKDAYS else weekday
            return tr(lang, "zmanim.feed_molad", month=name(lang, month), day=day_name,
                      time=f"{hour:02d}:{int(minute):02d}", parts=parts)
    if kind == "mevarchim":
        match = _MEVARCHIM.match(english)
        if match:
            return tr(lang, "zmanim.feed_mevarchim", month=name(lang, match.group(1)))
    if lang == "he" and hebrew:
        return hebrew
    return name(lang, english)


def _mark_events(options: FeedOptions, day: date) -> Iterable[Event]:
    for letter, kind in _LETTER_MARK.items():
        if letter not in options.holidays:
            continue
        mark = jewish_days.calendar_marks(kind, day, options.il)
        if mark is None:
            continue
        category = _kind(options.lang, jewish_days.FAMILY_FAST) if kind == "ykk" else tr(options.lang, "zmanim.feed_cat_marks")
        yield Event(
            uid=_uid(kind, day), summary=mark_title(options.lang, kind, *mark), day=day,
            description=category, category=category,
        )


def _parasha_event(options: FeedOptions, day: date) -> Event | None:
    indexes = jewish_days.parasha_index(day, options.il)
    if not indexes:
        return None
    from backend.parasha import _portions

    portions = _portions()
    if max(indexes) >= len(portions):
        return None
    chosen = [portions[i] for i in indexes]
    label = "-".join(name(options.lang, entry[3]) for entry in chosen)
    key = "zmanim.feed_parashot" if len(chosen) > 1 else "zmanim.feed_parasha"
    book, chapter, verse, _ = chosen[0]
    ref = f"{book} {chapter}:{verse}"
    return Event(
        uid=_uid("parasha", day), summary=tr(options.lang, key, name=label), day=day,
        description=f"{tr(options.lang, 'zmanim.feed_read_on_site')} {_text_url(ref)}",
        url=_text_url(ref), category=tr(options.lang, "zmanim.feed_cat_parasha"),
    )


def hebrew_date_title(lang: str, day: date) -> str:
    h = jewish_days.hebrew_date(day)
    if lang == "he":
        return h.hebrew_date_string()
    month = name(lang, jewish_days.month_name(h.year, h.month))
    return tr(lang, "zmanim.feed_hebdate", day=h.day, month=month, year=h.year)


def _study_events(options: FeedOptions, day: date) -> Iterable[Event]:
    lang = options.lang
    finders = [
        ("D", jewish_days.daf_yomi, "Daf Yomi"),
        ("M", jewish_days.mishnah_yomit, "Mishnah Yomi"),
    ] + [
        (letter, lambda d, k=kind: jewish_days.learning(k, d, options.il), english)
        for letter, (kind, english) in _LETTER_LEARNING.items()
    ]
    for letter, finder, kind in finders:
        if letter not in options.study:
            continue
        study = finder(day)
        if study is None:
            continue
        if study.title_name == kind:
            # The schedule is the book (Pirkei Avot 1): no "Pirkei Avot: Pirkei Avot 1".
            title = f"{name(lang, kind)} {study.label}"
        else:
            if lang == "he" and study.hebrew:
                line, label = study.hebrew, ""
            else:
                line, label = name(lang, study.title_name), study.label
            title = tr(lang, "zmanim.feed_study_line", kind=name(lang, kind), name=line, label=label)
        if study.ref.startswith("http"):
            url, description = study.ref, study.ref
        else:
            url = _text_url(study.ref)
            description = f"{tr(lang, 'zmanim.feed_read_on_site')} {url}"
        yield Event(
            uid=_uid(study.kind, day), summary=title.rstrip(), day=day,
            description=description, url=url, category=tr(lang, "zmanim.feed_cat_study"),
        )


# ── Solar times ──────────────────────────────────────────────────────────────

def _fast_location(name_: str, lat: float, lon: float, zone_name: str):
    """A GeoLocation whose zone offsets are worked out once. The library asks
    for the zone's standard offset (a datetime.now() and two utcoffset calls)
    dozens of times per solar time, and it never changes for a place; asking
    once cuts a year of zmanim from seconds to a fraction of one."""
    from zmanim.util.geo_location import GeoLocation

    class _Location(GeoLocation):
        _standard: int | None = None

        def standard_time_offset(self) -> int:
            if self._standard is None:
                self._standard = super().standard_time_offset()
            return self._standard

    return _Location(name_, lat, lon, zone_name, 0)


class _Sun:
    """The solar times of one civil day at the feed's place, in its zone."""

    def __init__(self, location, zone: ZoneInfo, day: date):
        from zmanim.zmanim_calendar import ZmanimCalendar

        self.zone = zone
        self.day = day
        self._location = location
        self._calendar = ZmanimCalendar(geo_location=location, date=day)
        self._cache: dict[str, datetime | None] = {}

    def _get(self, key: str, compute) -> datetime | None:
        if key not in self._cache:
            try:
                moment = compute()
            except Exception:
                moment = None
            self._cache[key] = moment.astimezone(self.zone) if moment else None
        return self._cache[key]

    def sunset(self):
        return self._get("sunset", self._calendar.sunset)

    def sunrise(self):
        return self._get("sunrise", self._calendar.sunrise)

    def tzeit(self):
        return self._get("tzeit", lambda: self._calendar.tzais({"degrees": 8.5}))

    def compute(self, name_: str) -> datetime | None:
        cal = self._calendar
        sunrise, sunset = self.sunrise(), self.sunset()
        table = {
            "alos": lambda: cal.alos({"degrees": 16.1}),
            "misheyakir": lambda: cal.sunrise_offset_by_degrees(100.2),
            "sunrise": lambda: sunrise,
            "shema_gra": cal.sof_zman_shma_gra,
            "shema_bht": lambda: cal.sof_zman_shma(day_start=sunrise, day_end=sunset) if sunrise and sunset else None,
            "tfila_gra": cal.sof_zman_tfila_gra,
            "tfila_bht": lambda: cal.sof_zman_tfila(day_start=sunrise, day_end=sunset) if sunrise and sunset else None,
            "chatzot": cal.chatzos,
            "mincha_gedola": cal.mincha_gedola,
            "plag": cal.plag_hamincha,
            "sunset": lambda: sunset,
            "tzeit": lambda: self.tzeit(),
            "midnight": self._midnight,
        }
        return self._get(name_, table[name_])

    def _midnight(self):
        from zmanim.zmanim_calendar import ZmanimCalendar

        sunset = self.sunset()
        following = ZmanimCalendar(geo_location=self._location, date=self.day + timedelta(days=1))
        dawn = following.alos({"degrees": 16.1})
        if sunset and dawn and dawn > sunset:
            return sunset + (dawn - sunset) / 2
        return None


def _floor_minute(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


def _ceil_minute(moment: datetime) -> datetime:
    floored = _floor_minute(moment)
    return floored if floored == moment else floored + timedelta(minutes=1)


def _round_minute(moment: datetime) -> datetime:
    return _floor_minute(moment + timedelta(seconds=30))


def _timed(uid: str, summary: str, when: datetime, **fields: Any) -> Event:
    return Event(
        uid=uid, summary=summary, day=when.date(),
        start=when.replace(tzinfo=None), absolute=when, **fields,
    )


def _format_clock(lang: str, when: datetime) -> str:
    if lang == "en":
        return when.strftime("%I:%M %p").lstrip("0")
    return when.strftime("%H:%M")


def _is_sacred(day: date, il: bool) -> bool:
    return day.weekday() == 5 or jewish_days.is_yom_tov(day, il)


_FAST_KEYS = frozenset({"fast-gedaliah", "fast-tevet", "fast-esther", "fast-tammuz", "tisha-bav", "yom-kippur"})
_FAST_FROM_SUNSET = frozenset({"tisha-bav", "yom-kippur"})


def _fast_events(options: FeedOptions, day: date, sun: _Sun, evening_before: _Sun, place: str) -> Iterable[Event]:
    """Begin and end of the day's fast. Minor fasts start at dawn (16.1 degrees);
    Tisha BAv and Yom Kippur at the previous sunset. All end at nightfall."""
    lang = options.lang
    for item in jewish_days.holidays_on(day, options.il):
        if item.key not in _FAST_KEYS:
            continue
        label = name(lang, item.name)
        if item.key in _FAST_FROM_SUNSET:
            begin = evening_before.sunset()
            begin = _floor_minute(begin) if begin else None
        else:
            begin = sun.compute("alos")
            begin = _floor_minute(begin) if begin else None
        end = sun.tzeit()
        if begin:
            yield _timed(_uid(f"fast-begin-{item.key}", day, place=place), tr(lang, "zmanim.feed_fast_begins", name=label), begin)
        if end:
            yield _timed(
                _uid(f"fast-end-{item.key}", day, place=place), tr(lang, "zmanim.feed_fast_ends", name=label),
                _ceil_minute(end),
            )


def _chanukah_event(options: FeedOptions, day: date, sun: _Sun, place: str) -> Iterable[Event]:
    """The candle lighting of the night that starts this evening: the lights of
    Chanukah day n are kindled on the evening before it."""
    lang = options.lang
    night = next((h.n for h in jewish_days.holidays_on(day + timedelta(days=1), options.il) if h.form == jewish_days.CHANUKAH), 0)
    if not night:
        return
    sunset, note = sun.sunset(), ""
    if day.weekday() == 4:   # Friday: before the Shabbat candles
        when = _floor_minute(sunset - timedelta(minutes=(options.candles or DEFAULT_CANDLE_MINUTES) + 15)) if sunset else None
        note = tr(lang, "zmanim.feed_chanukah_friday")
    elif day.weekday() == 5:  # Motzaei Shabbat: after Havdalah
        if isinstance(options.havdalah, int) and sunset:
            base = sunset + timedelta(minutes=options.havdalah)
        else:
            base = sun.tzeit()
        when = _ceil_minute(base) + timedelta(minutes=5) if base else None
        note = tr(lang, "zmanim.feed_chanukah_motzaei")
    else:
        base = sun.tzeit()
        when = _ceil_minute(base) if base else None
    if when:
        key = "feed_chanukah_one" if night == 1 else "feed_chanukah_many"
        yield _timed(
            _uid("chanukah-lights", day, place=place), tr(lang, f"zmanim.{key}", n=night), when, description=note,
            alarm_minutes=options.reminder,
        )


def _timed_events(options: FeedOptions, day: date, sun: _Sun, place: str) -> Iterable[Event]:
    lang = options.lang
    today_sacred = _is_sacred(day, options.il)
    tomorrow_sacred = _is_sacred(day + timedelta(days=1), options.il)
    alarm = options.reminder

    if options.candles is not None and tomorrow_sacred:
        # The evening before Shabbat or a festival is lit before sunset; the
        # second night of a festival, or the night after Shabbat, only once it
        # is dark and from an existing flame.
        if not today_sacred:
            after_dark = False
        elif day.weekday() == 5:
            after_dark = True
        else:
            after_dark = jewish_days.is_yom_tov(day + timedelta(days=1), options.il)
        sunset = sun.sunset()
        when = None
        if after_dark:
            tzeit = sun.tzeit()
            when = _ceil_minute(tzeit) if tzeit else None
        elif sunset:
            when = _floor_minute(sunset - timedelta(minutes=options.candles))
        if when:
            yield _timed(
                _uid("candles", day, place=place), tr(lang, "zmanim.feed_candles"), when,
                description=tr(lang, "zmanim.feed_candles_after_nightfall") if after_dark else "",
                category=tr(lang, "zmanim.feed_cat_shabbat"), alarm_minutes=alarm,
            )

    if options.havdalah is not None and today_sacred and not tomorrow_sacred:
        if options.havdalah == "t":
            base, note = sun.tzeit(), tr(lang, "zmanim.feed_havdalah_tzeit")
        else:
            sunset = sun.sunset()
            base = sunset + timedelta(minutes=int(options.havdalah)) if sunset else None
            note = tr(lang, "zmanim.feed_havdalah_minutes", n=options.havdalah)
        if base:
            yield _timed(
                _uid("havdalah", day, place=place), tr(lang, "zmanim.feed_havdalah"), _ceil_minute(base),
                description=note, category=tr(lang, "zmanim.feed_cat_shabbat"), alarm_minutes=alarm,
            )

    if options.chanukah:
        yield from _chanukah_event(options, day, sun, place)

    for code in options.zmanim:
        zman = dict(ZMANIM)[code]
        moment = sun.compute(zman)
        if not moment:
            continue
        moment = _round_minute(moment)
        label = tr(lang, f"zmanim.feed_z_{zman}")
        reminder = alarm if options.zmanim_reminder else None
        uid = _uid(f"zman-{code}", day, place=place)
        category = tr(lang, "zmanim.feed_cat_zmanim")
        if options.zmanim_all_day:
            yield Event(
                uid=uid, summary=f"{label}: {_format_clock(lang, moment)}", day=day, absolute=moment,
                category=category, alarm_minutes=reminder,
            )
        else:
            yield _timed(uid, label, moment, category=category, alarm_minutes=reminder)


# ── The feed ─────────────────────────────────────────────────────────────────

def _resolve_zone(options: FeedOptions) -> str:
    if options.tz:
        return options.tz
    from backend.zmanim_engine import _resolve_timezone

    return _resolve_timezone(options.lat, options.lon)[1]


def build_events(options: FeedOptions, today: date, zone_name: str | None = None) -> list[Event]:
    start, end = today - timedelta(days=options.back), today + timedelta(days=options.ahead)
    events: list[Event] = []
    place = _place_tag(options)
    zone = location = None
    if options.needs_location:
        zone_name = zone_name or _resolve_zone(options)
        zone = ZoneInfo(zone_name)
        location = _fast_location("Feed location", float(options.lat), float(options.lon), zone_name)  # type: ignore[arg-type]

    day = start
    while day <= end:
        if options.holidays:
            events.extend(_holiday_events(options, day))
            events.extend(_mark_events(options, day))
        if options.parasha and day.weekday() == 5:
            event = _parasha_event(options, day)
            if event:
                events.append(event)
        if options.hebrew_date:
            events.append(Event(uid=_uid("hebdate", day), summary=hebrew_date_title(options.lang, day), day=day))
        if options.omer:
            count = jewish_days.omer_day(day)
            if count:
                events.append(Event(
                    uid=_uid("omer", day), summary=tr(options.lang, "zmanim.feed_omer", n=count), day=day,
                    description=tr(options.lang, "zmanim.feed_omer_desc", n=count),
                    category=tr(options.lang, "zmanim.feed_cat_omer"),
                ))
        if options.study:
            events.extend(_study_events(options, day))
        if zone is not None:
            sun = _Sun(location, zone, day)
            events.extend(_timed_events(options, day, sun, place))
            if options.fast_times:
                events.extend(_fast_events(options, day, sun, _Sun(location, zone, day - timedelta(days=1)), place))
        day += timedelta(days=1)
    events.sort(key=Event.sort_key)
    return events


def _prop(name_: str, value: str, **params: str) -> str:
    head = name_ + "".join(f";{key}={val}" for key, val in params.items())
    return fold_line(f"{head}:{value}")


def _event_lines(event: Event, stamp: str, zone_name: str | None) -> list[str]:
    lines = ["BEGIN:VEVENT", _prop("UID", event.uid), f"DTSTAMP:{stamp}", f"LAST-MODIFIED:{stamp}"]
    if event.all_day:
        lines.append(f"DTSTART;VALUE=DATE:{event.day.strftime('%Y%m%d')}")
        lines.append(f"DTEND;VALUE=DATE:{(event.day + timedelta(days=1)).strftime('%Y%m%d')}")
        lines.append("TRANSP:TRANSPARENT")
    else:
        assert event.start is not None and zone_name
        lines.append(f"DTSTART;TZID={zone_name}:{event.start.strftime('%Y%m%dT%H%M%S')}")
        finish = event.start + timedelta(minutes=EVENT_MINUTES)
        lines.append(f"DTEND;TZID={zone_name}:{finish.strftime('%Y%m%dT%H%M%S')}")
        lines.append("TRANSP:TRANSPARENT")
    lines.append(_prop("SUMMARY", escape_text(event.summary)))
    if event.description:
        lines.append(_prop("DESCRIPTION", escape_text(event.description)))
    if event.url:
        lines.append(_prop("URL", event.url))
    if event.category:
        lines.append(_prop("CATEGORIES", escape_text(event.category)))
    if event.alarm_minutes is not None:
        lines += _alarm(event)
    lines.append("END:VEVENT")
    return lines


def _alarm(event: Event) -> list[str]:
    minutes = int(event.alarm_minutes or 0)
    if event.all_day:
        # An all-day item has no start time to count back from, so the alarm
        # is the absolute moment of the zman itself.
        assert event.absolute is not None
        trigger = f"TRIGGER;VALUE=DATE-TIME:{_utc_stamp(event.absolute - timedelta(minutes=minutes))}"
    else:
        trigger = f"TRIGGER:-PT{minutes}M" if minutes else "TRIGGER:PT0S"
    return [
        "BEGIN:VALARM", "ACTION:DISPLAY", _prop("DESCRIPTION", escape_text(event.summary)), trigger, "END:VALARM",
    ]


def calendar_name(options: FeedOptions) -> str:
    return tr(options.lang, "zmanim.feed_calname")


def render_ics(options: FeedOptions, today: date, zone_name: str | None = None) -> str:
    """The feed as RFC 5545 text, CRLF line ends, for the window around
    `today`. Same options and day give byte-identical output."""
    zone_name = zone_name or (_resolve_zone(options) if options.needs_location else None)
    events = build_events(options, today, zone_name)
    stamp = _utc_stamp(datetime.combine(today, time(0), tzinfo=timezone.utc))
    start, end = today - timedelta(days=options.back), today + timedelta(days=options.ahead)
    head = [
        "BEGIN:VCALENDAR", "VERSION:2.0", _prop("PRODID", PRODID), "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        _prop("X-WR-CALNAME", escape_text(calendar_name(options))),
        _prop("X-WR-CALDESC", escape_text(tr(options.lang, "zmanim.feed_caldesc"))),
        "REFRESH-INTERVAL;VALUE=DURATION:P1D", "X-PUBLISHED-TTL:P1D",
    ]
    if zone_name:
        head.append(_prop("X-WR-TIMEZONE", zone_name))
    lines = head + (vtimezone(zone_name, start, end) if zone_name else [])
    for event in events:
        lines += _event_lines(event, stamp, zone_name)
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


_FEED_CACHE = TTLCache(maxsize=12, ttl=3600.0)


def render_cached(options: FeedOptions, today: date) -> str:
    key = (encode_options(options), today.isoformat())
    cached = _FEED_CACHE.get(key)
    if cached is None:
        cached = render_ics(options, today)
        _FEED_CACHE.set(key, cached)
    return cached


def etag_for(body: str) -> str:
    return '"' + hashlib.sha256(body.encode("utf-8")).hexdigest()[:32] + '"'
