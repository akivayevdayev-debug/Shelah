"""
One "question to start with" tied to the Jewish calendar: the holiday or fast
in progress or coming within the week, otherwise this Shabbat's parashah.

It takes the first of the chat's four suggestion slots (static/js/daily-
suggestions.js), for guests and signed-in readers alike. Everything is worked
out locally with pyluach, the same library the holiday fallback uses: no
network call, no model call, and the answer is a pure function of
(date, Israel or not, language), so GET /api/suggestions/seasonal can sit in
the CDN for the hour.

The wording holds for every day of a stretch ("How do we light Chanukah
candles...?", not "tonight"), so a reader whose local date is a day off the
Hebrew one never sees a wrong question. Text comes from the seasonal.json
catalogs (locales/<code>/seasonal.json); parashah names are the spellings the
reader uses (static/js/hebrew-ref.js), in Hebrew for the Hebrew site.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from pyluach import dates, parshios

from backend import i18n

# A holiday or fast this many days ahead (or today) wins over the parashah.
LOOKAHEAD_DAYS = 7

# pyluach's holiday names (Ashkenazi transliterations) -> our catalog keys.
# Purim Katan is left out on purpose: too minor to lead the list.
HOLIDAY_KEYS = {
    "Rosh Hashana": "rosh_hashanah",
    "Tzom Gedalia": "fast_gedaliah",
    "Yom Kippur": "yom_kippur",
    "Succos": "sukkot",
    "Shmini Atzeres": "shemini_atzeret",
    "Simchas Torah": "shemini_atzeret",
    "Chanuka": "chanukah",
    "10 of Teves": "fast_tevet",
    "Tu B'shvat": "tu_bishvat",
    "Taanis Esther": "fast_esther",
    "Purim": "purim",
    "Shushan Purim": "purim",
    "Pesach": "pesach",
    "Pesach Sheni": "pesach_sheni",
    "Lag Ba'omer": "lag_baomer",
    "Shavuos": "shavuot",
    "17 of Tamuz": "fast_tammuz",
    "9 of Av": "tisha_bav",
    "Tu B'av": "tu_bav",
}

# In pyluach's order (parshios.PARSHIOS), spelled as the site spells them.
PARASHOT = (
    ("Bereshit", "בראשית"), ("Noach", "נח"), ("Lech-Lecha", "לך לך"), ("Vayera", "וירא"),
    ("Chayei Sara", "חיי שרה"), ("Toldot", "תולדות"), ("Vayetze", "ויצא"), ("Vayishlach", "וישלח"),
    ("Vayeshev", "וישב"), ("Miketz", "מקץ"), ("Vayigash", "ויגש"), ("Vayechi", "ויחי"),
    ("Shemot", "שמות"), ("Vaera", "וארא"), ("Bo", "בא"), ("Beshalach", "בשלח"),
    ("Yitro", "יתרו"), ("Mishpatim", "משפטים"), ("Terumah", "תרומה"), ("Tetzaveh", "תצוה"),
    ("Ki Tisa", "כי תשא"), ("Vayakhel", "ויקהל"), ("Pekudei", "פקודי"), ("Vayikra", "ויקרא"),
    ("Tzav", "צו"), ("Shemini", "שמיני"), ("Tazria", "תזריע"), ("Metzora", "מצורע"),
    ("Achrei Mot", "אחרי מות"), ("Kedoshim", "קדושים"), ("Emor", "אמור"), ("Behar", "בהר"),
    ("Bechukotai", "בחוקותי"), ("Bamidbar", "במדבר"), ("Naso", "נשא"), ("Behaalotecha", "בהעלותך"),
    ("Shelach", "שלח"), ("Korach", "קרח"), ("Chukat", "חקת"), ("Balak", "בלק"),
    ("Pinchas", "פינחס"), ("Matot", "מטות"), ("Masei", "מסעי"), ("Devarim", "דברים"),
    ("Vaetchanan", "ואתחנן"), ("Eikev", "עקב"), ("Reeh", "ראה"), ("Shoftim", "שופטים"),
    ("Ki Teitzei", "כי תצא"), ("Ki Tavo", "כי תבוא"), ("Nitzavim", "נצבים"), ("Vayelech", "וילך"),
    ("Haazinu", "האזינו"), ("Vezot Haberakhah", "וזאת הברכה"),
)


def occasion(today: date, israel: bool = False) -> Optional[dict]:
    """What the question is about: ``{"kind": "holiday", "key", "date"}`` for
    the nearest holiday or fast from today to LOOKAHEAD_DAYS ahead, else
    ``{"kind": "parasha", "key": "parasha", "indices", "date"}`` for the
    coming (or current) Shabbat, else None (a Shabbat that is a festival
    reads no weekly portion)."""
    for offset in range(LOOKAHEAD_DAYS + 1):
        day = today + timedelta(days=offset)
        key = HOLIDAY_KEYS.get(dates.GregorianDate.from_pydate(day).holiday(israel=israel) or "")
        if key:
            return {"kind": "holiday", "key": key, "date": day.isoformat()}
    shabbat = today + timedelta(days=(5 - today.weekday()) % 7)
    indices = parshios.getparsha(dates.GregorianDate.from_pydate(shabbat), israel=israel)
    if indices:
        return {"kind": "parasha", "key": "parasha", "indices": list(indices), "date": shabbat.isoformat()}
    return None


def parasha_name(indices: list[int], lang: str) -> str:
    """A (possibly joined) portion's name in the reader's spelling."""
    column = 1 if lang == "he" else 0
    return "-".join(PARASHOT[i][column] for i in indices)


def question(today: date, lang: str, israel: bool = False) -> Optional[dict]:
    """``{"question", "kind", "key", "date"}`` in ``lang``, or None when there
    is nothing seasonal to ask (the built-in suggestion stays)."""
    found = occasion(today, israel)
    if not found:
        return None
    if found["kind"] == "parasha":
        text = i18n.translate(lang, "seasonal.parasha", name=parasha_name(found["indices"], lang))
    else:
        text = i18n.translate(lang, f"seasonal.{found['key']}")
    return {"question": text, "kind": found["kind"], "key": found["key"], "date": found["date"]}
