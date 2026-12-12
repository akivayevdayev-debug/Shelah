"""
The Jewish calendar's days, worked out from the Hebrew date alone.

Used by the calendar feed (backend/ics_feed.py): holidays by family, Rosh
Chodesh, the special Shabbatot, the weekly portion, the Omer, and the daily
Daf Yomi and Mishnah Yomit schedules. Everything here is a pure function of a
date (and the Israel/diaspora choice), so a feed can be built for any window
without a network call.

Daf Yomi and Mishnah Yomit are computed here rather than through the zmanim
library's limudim calculators, which compare against ``None.__ne__`` and fail
on Python 3.14; only that library's page and mishnah counts are reused.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from pyluach import dates, parshios

# ── Hebrew date helpers ──────────────────────────────────────────────────────

MONTH_NAMES = {
    1: "Nissan", 2: "Iyar", 3: "Sivan", 4: "Tammuz", 5: "Av", 6: "Elul",
    7: "Tishrei", 8: "Cheshvan", 9: "Kislev", 10: "Tevet", 11: "Shevat",
}

_WEEKDAY_SHABBAT = 5  # date.weekday(): Monday is 0


def hebrew_date(day: date) -> dates.HebrewDate:
    return dates.GregorianDate(day.year, day.month, day.day).to_heb()


def is_leap(year: int) -> bool:
    return (7 * year + 1) % 19 < 7


def month_name(year: int, month: int) -> str:
    """The month's name the way the site's name catalog spells it."""
    if month == 12:
        return "Adar I" if is_leap(year) else "Adar"
    if month == 13:
        return "Adar II"
    return MONTH_NAMES[month]


def _civil(year: int, month: int, day: int) -> date | None:
    try:
        return dates.HebrewDate(year, month, day).to_pydate()
    except ValueError:
        return None


def _last_adar(year: int) -> int:
    return 13 if is_leap(year) else 12


# ── Holidays ─────────────────────────────────────────────────────────────────

FAMILY_MAJOR = "major"
FAMILY_MINOR = "minor"
FAMILY_MODERN = "modern"
FAMILY_ROSH_CHODESH = "roshchodesh"
FAMILY_FAST = "fast"
FAMILY_SPECIAL = "special"

HOLIDAY_FAMILIES = (
    FAMILY_MAJOR, FAMILY_MINOR, FAMILY_MODERN, FAMILY_ROSH_CHODESH, FAMILY_FAST, FAMILY_SPECIAL,
)

# How the feed words a day: "plain" is the name alone, "numbered" adds the
# festival day in roman numerals (Pesach II), "erev" and "chol" are wrapped
# in the catalog's phrases, "chanukah" counts the day, "roshchodesh" names the
# month.
PLAIN, NUMBERED, EREV, CHOL, CHANUKAH, ROSH_CHODESH = (
    "plain", "numbered", "erev", "chol", "chanukah", "roshchodesh",
)


@dataclass(frozen=True)
class Holiday:
    family: str
    key: str          # stable id, part of the event's UID
    name: str         # English name, the key into the name catalog
    form: str = PLAIN
    n: int = 0        # festival day for NUMBERED / CHOL / CHANUKAH


_ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII", 8: "VIII"}


def roman(n: int) -> str:
    return _ROMAN.get(n, str(n))


def _shabbat_on_or_before(day: date) -> date:
    return day - timedelta(days=(day.weekday() - _WEEKDAY_SHABBAT) % 7)


def _shabbat_before(day: date) -> date:
    return day - timedelta(days=((day.weekday() - _WEEKDAY_SHABBAT) % 7) or 7)


@dataclass(frozen=True)
class _Year:
    by_day: dict[date, tuple[Holiday, ...]]
    yom_tov: frozenset[date]


@lru_cache(maxsize=16)
def _year(year: int, il: bool) -> _Year:
    """Every holiday that starts in Hebrew `year` (Tishrei to Elul), by civil
    date. Erev Rosh Hashana, on 29 Elul of the year before, is filed here."""
    found: dict[date, list[Holiday]] = {}
    yom_tov: set[date] = set()

    def put(when: date | None, item: Holiday, *, sacred: bool = False) -> None:
        if when is None:
            return
        found.setdefault(when, []).append(item)
        if sacred:
            yom_tov.add(when)

    def after(start: date, offset: int) -> date:
        return start + timedelta(days=offset)

    last_adar = _last_adar(year)

    # Tishrei
    rosh_hashana = _civil(year, 7, 1)
    if rosh_hashana is not None:
        put(after(rosh_hashana, -1), Holiday(FAMILY_MAJOR, "erev-rosh-hashana", "Rosh Hashana", EREV))
        for number in (1, 2):
            put(after(rosh_hashana, number - 1), Holiday(FAMILY_MAJOR, f"rosh-hashana-{number}", "Rosh Hashana", NUMBERED, number), sacred=True)
    put(_civil(year, 7, 9), Holiday(FAMILY_MAJOR, "erev-yom-kippur", "Yom Kippur", EREV))
    put(_civil(year, 7, 10), Holiday(FAMILY_MAJOR, "yom-kippur", "Yom Kippur"), sacred=True)
    sukkot = _civil(year, 7, 15)
    if sukkot is not None:
        put(after(sukkot, -1), Holiday(FAMILY_MAJOR, "erev-sukkot", "Sukkot", EREV))
        put(sukkot, Holiday(FAMILY_MAJOR, "sukkot-1", "Sukkot", NUMBERED, 1), sacred=True)
        if not il:
            put(after(sukkot, 1), Holiday(FAMILY_MAJOR, "sukkot-2", "Sukkot", NUMBERED, 2), sacred=True)
        for index, offset in enumerate(range(1 if il else 2, 6), start=1):
            put(after(sukkot, offset), Holiday(FAMILY_MINOR, f"sukkot-chol-{index}", "Sukkot", CHOL, index))
        put(after(sukkot, 6), Holiday(FAMILY_MINOR, "hoshana-raba", "Hoshana Raba"))
        if il:
            put(after(sukkot, 7), Holiday(FAMILY_MAJOR, "shemini-atzeret", "Shemini Atzeret / Simchat Torah"), sacred=True)
        else:
            put(after(sukkot, 7), Holiday(FAMILY_MAJOR, "shemini-atzeret", "Shemini Atzeret"), sacred=True)
            put(after(sukkot, 8), Holiday(FAMILY_MAJOR, "simchat-torah", "Simchat Torah"), sacred=True)

    # Chanukah: 25 Kislev for eight days.
    chanukah = _civil(year, 9, 25)
    if chanukah is not None:
        for offset in range(8):
            put(after(chanukah, offset), Holiday(FAMILY_MINOR, f"chanukah-{offset + 1}", "Chanukah", CHANUKAH, offset + 1))
    put(_civil(year, 8, 29), Holiday(FAMILY_MODERN, "sigd", "Sigd"))

    # Fasts
    gedaliah = _civil(year, 7, 3)
    if gedaliah is not None:
        put(after(gedaliah, 1 if gedaliah.weekday() == _WEEKDAY_SHABBAT else 0), Holiday(FAMILY_FAST, "fast-gedaliah", "Fast of Gedalya"))
    put(_civil(year, 10, 10), Holiday(FAMILY_FAST, "fast-tevet", "Asara B'Tevet"))
    esther = _civil(year, last_adar, 13)
    if esther is not None:
        put(after(esther, -2 if esther.weekday() == _WEEKDAY_SHABBAT else 0), Holiday(FAMILY_FAST, "fast-esther", "Fast of Esther"))
    tammuz = _civil(year, 4, 17)
    if tammuz is not None:
        put(after(tammuz, 1 if tammuz.weekday() == _WEEKDAY_SHABBAT else 0), Holiday(FAMILY_FAST, "fast-tammuz", "Fast of 17 Tammuz"))
    av9 = _civil(year, 5, 9)
    if av9 is not None:
        put(after(av9, 1 if av9.weekday() == _WEEKDAY_SHABBAT else 0), Holiday(FAMILY_MAJOR, "tisha-bav", "Tisha BAv"))

    # Winter and spring
    put(_civil(year, 11, 15), Holiday(FAMILY_MINOR, "tu-bishvat", "Tu BiShvat"))
    if is_leap(year):
        put(_civil(year, 12, 14), Holiday(FAMILY_MINOR, "purim-katan", "Purim Katan"))
        put(_civil(year, 12, 15), Holiday(FAMILY_MINOR, "shushan-purim-katan", "Shushan Purim Katan"))
    put(_civil(year, last_adar, 14), Holiday(FAMILY_MINOR, "purim", "Purim"))
    put(_civil(year, last_adar, 15), Holiday(FAMILY_MINOR, "shushan-purim", "Shushan Purim"))

    # Pesach: the first and last days are Yom Tov, Chol HaMoed between them.
    pesach = _civil(year, 1, 15)
    if pesach is not None:
        put(after(pesach, -1), Holiday(FAMILY_MAJOR, "erev-pesach", "Pesach", EREV))
        put(pesach, Holiday(FAMILY_MAJOR, "pesach-1", "Pesach", NUMBERED, 1), sacred=True)
        if not il:
            put(after(pesach, 1), Holiday(FAMILY_MAJOR, "pesach-2", "Pesach", NUMBERED, 2), sacred=True)
        for index, offset in enumerate(range(1 if il else 2, 6), start=1):
            put(after(pesach, offset), Holiday(FAMILY_MINOR, f"pesach-chol-{index}", "Pesach", CHOL, index))
        put(after(pesach, 6), Holiday(FAMILY_MAJOR, "pesach-7", "Pesach", NUMBERED, 7), sacred=True)
        if not il:
            put(after(pesach, 7), Holiday(FAMILY_MAJOR, "pesach-8", "Pesach", NUMBERED, 8), sacred=True)

    # Modern days, moved off Friday, Shabbat and Sunday as the rabbinate does.
    shoah = _civil(year, 1, 27)
    if shoah is not None:
        put(after(shoah, {4: -1, 6: 1}.get(shoah.weekday(), 0)), Holiday(FAMILY_MODERN, "yom-hashoah", "Yom HaShoah"))
    put(_civil(year, 1, 10), Holiday(FAMILY_MODERN, "yom-haaliyah", "Yom HaAliyah"))
    independence = _civil(year, 2, 5)
    if independence is not None:
        moved = after(independence, {4: -1, 5: -2, 0: 1}.get(independence.weekday(), 0))
        put(after(moved, -1), Holiday(FAMILY_MODERN, "yom-hazikaron", "Yom HaZikaron"))
        put(moved, Holiday(FAMILY_MODERN, "yom-haatzmaut", "Yom HaAtzmaut"))
    put(_civil(year, 2, 14), Holiday(FAMILY_MINOR, "pesach-sheni", "Pesach Sheni"))
    put(_civil(year, 2, 18), Holiday(FAMILY_MINOR, "lag-baomer", "Lag BaOmer"))
    put(_civil(year, 2, 28), Holiday(FAMILY_MODERN, "yom-yerushalayim", "Yom Yerushalayim"))

    shavuot = _civil(year, 3, 6)
    if shavuot is not None:
        put(after(shavuot, -1), Holiday(FAMILY_MAJOR, "erev-shavuot", "Shavuot", EREV))
        put(shavuot, Holiday(FAMILY_MAJOR, "shavuot-1", "Shavuot", PLAIN if il else NUMBERED, 1), sacred=True)
        if not il:
            put(after(shavuot, 1), Holiday(FAMILY_MAJOR, "shavuot-2", "Shavuot", NUMBERED, 2), sacred=True)
    put(_civil(year, 5, 15), Holiday(FAMILY_MINOR, "tu-bav", "Tu B'Av"))

    _put_special_shabbatot(year, put)

    # Rosh Chodesh: the 1st of every month but Tishrei, and the 30th of the
    # month before when it ran thirty days.
    for month in range(1, 14):
        if month == 7 or (month == 13 and not is_leap(year)):
            continue
        name = month_name(year, month)
        put(_civil(year, month, 1), Holiday(FAMILY_ROSH_CHODESH, f"rosh-chodesh-{month}-1", name, ROSH_CHODESH, 1))
        previous = {1: None, 8: 7, 13: 12}.get(month, month - 1)
        if previous is not None:
            put(_civil(year, previous, 30), Holiday(FAMILY_ROSH_CHODESH, f"rosh-chodesh-{month}-0", name, ROSH_CHODESH, 0))

    return _Year({when: tuple(items) for when, items in found.items()}, frozenset(yom_tov))


def _put_special_shabbatot(year: int, put) -> None:
    last_adar = _last_adar(year)
    adar1 = _civil(year, last_adar, 1)
    purim = _civil(year, last_adar, 14)
    nissan1 = _civil(year, 1, 1)
    pesach = _civil(year, 1, 15)
    av9 = _civil(year, 5, 9)
    specials: list[tuple[date, str, str]] = []
    if adar1:
        specials.append((_shabbat_on_or_before(adar1), "shekalim", "Shabbat Shekalim"))
    if purim:
        specials.append((_shabbat_before(purim), "zachor", "Shabbat Zachor"))
    if nissan1:
        chodesh = _shabbat_on_or_before(nissan1)
        specials.append((chodesh - timedelta(days=7), "parah", "Shabbat Parah"))
        specials.append((chodesh, "hachodesh", "Shabbat HaChodesh"))
    if pesach:
        specials.append((_shabbat_before(pesach), "hagadol", "Shabbat HaGadol"))
    if av9:
        chazon = _shabbat_on_or_before(av9)
        specials.append((chazon, "chazon", "Shabbat Chazon"))
        specials.append((chazon + timedelta(days=7), "nachamu", "Shabbat Nachamu"))
    for offset in range(3, 10):
        day = _civil(year, 7, offset)
        if day is not None and day.weekday() == _WEEKDAY_SHABBAT:
            specials.append((day, "shuva", "Shabbat Shuva"))
    for when, key, name in specials:
        put(when, Holiday(FAMILY_SPECIAL, key, name))


_BESHALACH = 15  # index of Beshalach among the 54 portions


def holidays_on(day: date, il: bool) -> tuple[Holiday, ...]:
    """The holidays of `day` (every family), in a stable order."""
    h = hebrew_date(day)
    items = list(_year(h.year, il).by_day.get(day, ()))
    if h.month == 6:  # Erev Rosh Hashana is filed under the coming year
        items += _year(h.year + 1, il).by_day.get(day, ())
    if day.weekday() == _WEEKDAY_SHABBAT and parasha_index(day, il) == (_BESHALACH,):
        items.append(Holiday(FAMILY_SPECIAL, "shirah", "Shabbat Shirah"))
    order = {family: index for index, family in enumerate(HOLIDAY_FAMILIES)}
    unique = {item.key: item for item in items}
    return tuple(sorted(unique.values(), key=lambda item: (order[item.family], item.key)))


def is_yom_tov(day: date, il: bool) -> bool:
    """A day on which a festival forbids work (Shabbat not counted)."""
    return day in _year(hebrew_date(day).year, il).yom_tov


# ── Weekly portion ───────────────────────────────────────────────────────────

def parasha_index(day: date, il: bool) -> tuple[int, ...] | None:
    """Indexes (0-53, Torah order) of the portion read on the Shabbat `day`,
    two for a combined portion, or None on a Shabbat with a festival reading."""
    if day.weekday() != _WEEKDAY_SHABBAT:
        return None
    found = parshios.getparsha(dates.GregorianDate(day.year, day.month, day.day), il)
    return tuple(found) if found else None


def omer_day(day: date) -> int | None:
    """Day 1-49 of the Omer, 16 Nissan being day 1 (the site's own count,
    backend/zmanim_engine.py), or None out of season."""
    h = hebrew_date(day)
    start = _civil(h.year, 1, 16)
    if start is None:
        return None
    n = (day - start).days + 1
    return n if 1 <= n <= 49 else None


# ── Daily study ──────────────────────────────────────────────────────────────

# Page (daf) and mishnah counts come from the zmanim library's tables.
from zmanim.limudim.calculators.daf_yomi_bavli import DafYomiBavli  # noqa: E402
from zmanim.limudim.calculators.mishna_yomis import MishnaYomis  # noqa: E402

DAF_START = date(1923, 9, 11)
_DAF_FIRST_PAGE = {"kinnim": 23, "tamid": 26, "midos": 34}
_DAF_CYCLE_8 = date(1975, 6, 24)

MISHNAH_START = date(1947, 5, 20)
MISHNAH_CYCLE_DAYS = 2096

# The library's tractate keys, as Sefaria and the site name them.
TRACTATE_NAMES = {
    "berachos": "Berakhot", "peah": "Peah", "demai": "Demai", "kilayim": "Kilayim", "sheviis": "Sheviit",
    "terumos": "Terumot", "maasros": "Maasrot", "maaser_sheni": "Maaser Sheni", "chalah": "Challah",
    "orlah": "Orlah", "bikurim": "Bikkurim", "shabbos": "Shabbat", "eruvin": "Eruvin", "pesachim": "Pesachim",
    "shekalim": "Shekalim", "yoma": "Yoma", "sukkah": "Sukkah", "beitzah": "Beitzah",
    "rosh_hashanah": "Rosh Hashanah", "taanis": "Taanit", "megillah": "Megillah", "moed_katan": "Moed Katan",
    "chagigah": "Chagigah", "yevamos": "Yevamot", "kesubos": "Ketubot", "nedarim": "Nedarim", "nazir": "Nazir",
    "sotah": "Sotah", "gitin": "Gittin", "kiddushin": "Kiddushin", "bava_kamma": "Bava Kamma",
    "bava_metzia": "Bava Metzia", "bava_basra": "Bava Batra", "sanhedrin": "Sanhedrin", "makkos": "Makkot",
    "shevuos": "Shevuot", "eduyos": "Eduyot", "avodah_zarah": "Avodah Zarah", "avos": "Pirkei Avot",
    "horiyos": "Horayot", "zevachim": "Zevachim", "menachos": "Menachot", "chullin": "Chullin",
    "bechoros": "Bekhorot", "arachin": "Arakhin", "temurah": "Temurah", "kerisos": "Keritot",
    "meilah": "Meilah", "kinnim": "Kinnim", "tamid": "Tamid", "midos": "Middot", "keilim": "Kelim",
    "ohalos": "Oholot", "negaim": "Negaim", "parah": "Parah", "taharos": "Tahorot", "mikvaos": "Mikvaot",
    "niddah": "Niddah", "machshirin": "Makhshirin", "zavim": "Zavim", "tevul_yom": "Tevul Yom",
    "yadayim": "Yadayim", "uktzin": "Oktzin",
}


@dataclass(frozen=True)
class Study:
    kind: str        # "daf" | "mishnah" | a LEARNING_KINDS key
    title_name: str  # tractate / book, as the name catalog spells it
    label: str       # "2" / "1:1-2"
    ref: str         # Sefaria ref the site opens, or a full URL for another site
    hebrew: str = "" # the whole line in Hebrew, when the table has it


def _daf_cycle(day: date) -> tuple[int, date]:
    """(iteration, first day) of the Daf Yomi cycle that `day` falls in."""
    start, iteration = DAF_START, 1
    while True:
        length = 2702 if iteration < 8 else 2711
        if day < start + timedelta(days=length):
            return iteration, start
        start += timedelta(days=length)
        iteration += 1


def daf_yomi(day: date) -> Study | None:
    if day < DAF_START:
        return None
    iteration, start = _daf_cycle(day)
    offset = (day - start).days
    for key, last in DafYomiBavli.Units.items():
        first = _DAF_FIRST_PAGE.get(key, 2)
        if key == "shekalim" and iteration < 8:
            last = 13
        count = last - first + 1
        if offset < count:
            page = first + offset
            name = TRACTATE_NAMES[key]
            return Study("daf", name, str(page), f"{name} {page}a")
        offset -= count
    return None


@lru_cache(maxsize=1)
def _mishnayot() -> tuple[tuple[str, int, int], ...]:
    rows: list[tuple[str, int, int]] = []
    for key, chapters in MishnaYomis.Units.items():
        for chapter, count in chapters.items():
            rows.extend((key, chapter, number) for number in range(1, count + 1))
    return tuple(rows)


def mishnah_yomit(day: date) -> Study | None:
    if day < MISHNAH_START:
        return None
    rows = _mishnayot()
    offset = ((day - MISHNAH_START).days % MISHNAH_CYCLE_DAYS) * 2
    first, last = rows[offset], rows[offset + 1]
    name = TRACTATE_NAMES[first[0]]
    base = name if name == "Pirkei Avot" else f"Mishnah {name}"
    if first[0] == last[0] and first[1] == last[1]:
        label = f"{first[1]}:{first[2]}-{last[2]}"
        ref = f"{base} {label}"
    elif first[0] == last[0]:
        label = f"{first[1]}:{first[2]}-{last[1]}:{last[2]}"
        ref = f"{base} {label}"
    else:
        label = f"{first[1]}:{first[2]} - {TRACTATE_NAMES[last[0]]} {last[1]}:{last[2]}"
        ref = f"{base} {first[1]}:{first[2]}"
    return Study("mishnah", name, label, ref)


# ── Published learning schedules and calendar marks ─────────────────────────
# Fixed tables (Daily Rambam stops at a book's end with fewer chapters, Nach
# Yomi skips Shabbat, ...) copied from Hebcal into
# data/learning_schedule.json.gz by scripts/generate_learning_schedule.py, for
# a window of years ({"start", "end"}). Outside it every lookup is None; a
# test fails a year before the window runs out, so it gets regenerated.

_LEARNING_FILE = Path(__file__).resolve().parent.parent / "data" / "learning_schedule.json.gz"
_TAIL = re.compile(r"^(.*?\D)\s(\d[\d:.\-]*)$")

# Daily (or weekly) study tables, in the order the feed lists them.
LEARNING_KINDS = (
    "rambam3", "rambam1", "sefermitzvot", "dafweek", "yerushalmi", "nach", "tanakh", "tehillim",
    "kitzur", "arukh", "chofetzchaim", "shemirat", "avot",
)
# Calendar marks: Yom Kippur Katan, the molad, Shabbat Mevarchim, Yizkor.
MARK_KINDS = ("ykk", "molad", "mevarchim", "yizkor")


@lru_cache(maxsize=1)
def _learning_table() -> dict:
    import gzip

    try:
        return json.loads(gzip.decompress(_LEARNING_FILE.read_bytes()).decode("utf-8"))
    except FileNotFoundError:
        return {"start": "1900-01-01", "end": "1900-01-01", "items": {}}


def learning_window() -> tuple[date, date]:
    table = _learning_table()
    return date.fromisoformat(table["start"]), date.fromisoformat(table["end"])


def _row(kind: str, day: date, israel: bool) -> list[str] | None:
    items = _learning_table()["items"]
    table = items.get(f"{kind}_il") if israel and f"{kind}_il" in items else items.get(kind)
    return (table or {}).get(day.isoformat())


def learning(kind: str, day: date, israel: bool = False) -> Study | None:
    """The day's portion of one of the LEARNING_KINDS tables, or None (no
    learning that day, or a day outside the table's window)."""
    row = _row(kind, day, israel)
    if not row:
        return None
    english, hebrew, ref = row
    match = _TAIL.match(english)
    book, label = (match.group(1), match.group(2)) if match else (english, "")
    return Study(kind, book, label, ref, hebrew)


def calendar_marks(kind: str, day: date, israel: bool = False) -> tuple[str, str] | None:
    """(english, hebrew) title of one of the MARK_KINDS on `day`, or None."""
    row = _row(kind, day, israel)
    return (row[0], row[1]) if row else None


def daily_rambam(day: date, chapters: int = 3) -> Study | None:
    """The day's Rambam: three chapters a day or one."""
    return learning("rambam3" if chapters == 3 else "rambam1", day)
