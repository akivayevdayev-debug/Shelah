"""
The daily pasuk: for each parasha, a weekly introduction and seven entries,
Sunday to Shabbat, one from each aliyah, with the classic commentators.

The text is checked in (data/parasha_daily.json, written by
scripts/build_parasha.py), so nothing here makes an outbound call. A parasha
with no entry yet is simply absent: callers get None or an empty list.
"""

import json
import re
from functools import lru_cache
from pathlib import Path

from markupsafe import Markup, escape

from backend import i18n, parasha

HUB_PATH = "/parasha"
_DATA = Path(__file__).resolve().parent.parent / "data" / "parasha_daily.json"
_BOOK_REFS = {
    "Bereishit": "Genesis", "Shemot": "Exodus", "Vayikra": "Leviticus",
    "Bamidbar": "Numbers", "Devarim": "Deuteronomy",
}
_START_RE = re.compile(r"^(Genesis|Exodus|Leviticus|Numbers|Deuteronomy) (\d+):(\d+)$")
_SPAN_RE = re.compile(r"^(Genesis|Exodus|Leviticus|Numbers|Deuteronomy) (\d+):(\d+)-(?:(\d+):)?(\d+)$")


@lru_cache(maxsize=1)
def entries():
    """Every parasha that has been written, in Torah order."""
    try:
        data = json.loads(_DATA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    return tuple(data) if isinstance(data, list) else ()


def path(slug):
    return f"{HUB_PATH}/{slug}"


def find(slug):
    return next((entry for entry in entries() if entry["slug"] == slug), None)


def neighbours(slug):
    """(previous, next) in Torah order, None at either end."""
    slugs = [entry["slug"] for entry in entries()]
    at = slugs.index(slug)
    before = entries()[at - 1] if at else None
    after = entries()[at + 1] if at + 1 < len(slugs) else None
    return before, after


def by_book():
    """[(book, entries)] for the index page, books in order, empty ones left out."""
    groups = [(book, [e for e in entries() if e["book"] == book]) for book in _BOOK_REFS]
    return [(book, found) for book, found in groups if found]


def for_reading(ref):
    """The entries whose parasha begins inside ``ref``, the week's Torah reading
    ("Exodus 35:1-40:38" is Vayakhel and Pekudei). Matching on the reading
    rather than its name avoids every spelling difference between calendars."""
    span = _SPAN_RE.match(str(ref or "").strip())
    if not span:
        return []
    book, first = span[1], (int(span[2]), int(span[3]))
    last = (int(span[4] or span[2]), int(span[5]))
    found = []
    for entry in entries():
        start = _START_RE.match(entry["start"])
        if start and start[1] == book and first <= (int(start[2]), int(start[3])) <= last:
            found.append(entry)
    return found


def summary(entry):
    """What the home page needs of one parasha: each day's verse."""
    return {
        "path": path(entry["slug"]),
        "title": entry["title"],
        "heTitle": entry["title_he"],
        "days": [{key: day[key] for key in ("day", "ref", "he", "en")} for day in entry["days"]],
    }


def rich(text):
    """The drafts' own **bold** and *italic* as HTML; everything else escaped."""
    html = str(escape(text))
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html)
    html = re.sub(r"\*(.+?)\*", r"<em>\1</em>", html)
    return Markup(html)  # nosec B704 -- escaped above; only the two tags are added


def titles(entry):
    """The parasha's name by language: the entry's own in English and Hebrew,
    the catalogs' spelling in any other language that has one."""
    english = parasha.label(entry["start"]).removeprefix("Parashat ")
    names = {"en": entry["title"], "he": entry["title_he"]}
    for code in i18n.CATALOGS.enabled:
        own = None if code in names else i18n.CATALOGS.lookup(code, i18n.NAMES_PREFIX + english)
        if own:
            names[code] = own
    return names


def title_attrs(entry):
    """``data-en="Noach" data-he="נֹחַ" ...`` for the client-side language switch."""
    pair = Markup('data-{}="{}"')
    return Markup(" ").join(pair.format(code, text) for code, text in titles(entry).items())


def page_title_attrs(entry):
    """The same switch for the page's <title>, "Noach ... | Sh'elah"."""
    names = titles(entry)
    pair = Markup('data-{}="{}"')
    patterns = {code: i18n.CATALOGS.lookup(code, "page_meta.parasha_page_title") for code in i18n.CATALOGS.enabled}
    return Markup(" ").join(
        pair.format(code, pattern.format(name=names.get(code, names["en"]))) for code, pattern in patterns.items() if pattern
    )


def title_now(entry):
    """The name in this request's language."""
    names = titles(entry)
    return names.get(i18n.request_lang(), names["en"])


def _book_names(book):
    names = {"en": book}
    for code in i18n.CATALOGS.enabled:
        own = None if code == "en" else i18n.CATALOGS.lookup(code, i18n.NAMES_PREFIX + _BOOK_REFS[book])
        if own:
            names[code] = own
    return names


def book_attrs(book):
    pair = Markup('data-{}="{}"')
    return Markup(" ").join(pair.format(code, text) for code, text in _book_names(book).items())


def book_now(book):
    return _book_names(book).get(i18n.request_lang(), book)
