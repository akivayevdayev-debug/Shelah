#!/usr/bin/env python3
"""Write data/learning_schedule.json.gz: the daily learning schedules and the
calendar marks the iCalendar feed offers beyond what pyluach and the zmanim
library compute (backend/jewish_days.py reads it; backend/ics_feed.py uses it).

The schedules are fixed published tables (Daily Rambam stops at a book's end
with fewer chapters, Nach Yomi skips Shabbat, ...), so they are copied from
Hebcal's calendar API rather than recomputed. Network required: about 24
requests to hebcal.com, 200 days each (Hebcal's cap), one a second. Never use
Sefaria's calendar API for this: it rate-limits a bulk pull (HTTP 429).

Run it when the window below is within a year of its end (a test fails then),
review the diff, commit the file:

    .venv/bin/python scripts/generate_learning_schedule.py

Output, gzip-compressed JSON:
    {"start": "2026-01-01", "end": "2031-12-31",
     "items": {key: {"YYYY-MM-DD": [english, hebrew, ref_or_url]}}}
`ref_or_url` is a Sefaria ref the site opens, a full URL for a source the
site does not carry (Sefer HaMitzvot on chabad.org), or "" for marks with no
text (Yom Kippur Katan, the molad, Shabbat Mevarchim, Yizkor). Keys ending in
"_il" are the Israel variant of the same item, stored only where it differs.
"""

from __future__ import annotations

import gzip
import json
import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx

START, END = date(2026, 1, 1), date(2031, 12, 31)
CHUNK_DAYS = 200
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "learning_schedule.json.gz"
LEAVES = ROOT / "static" / "data" / "sitemap_leaves.json"

BASE = ("https://www.hebcal.com/hebcal?v=1&cfg=json&maj=off&min=off&mod=off&nx=off&ss=off&mf=off"
        "&c=off&s=off&lg=s")
STUDY_PARAMS = "&dr1=on&dr3=on&dw=on&yyomi=on&nyomi=on&dty=on&dps=on&dsm=on&dksa=on&ahsy=on&dcc=on&dshl=on&dpa=on"
MARK_PARAMS = "&ykk=on&molad=on&mvch=on&yzkr=on"
# Items whose days can differ in Israel: fetched a second time with i=on.
ISRAEL_KEYS = ("avot", "yizkor")

# Hebcal category (and subcategory) -> our key.
CATEGORIES = {
    "dailyRambam1": "rambam1", "dailyRambam3": "rambam3", "dafWeekly": "dafweek",
    "yerushalmi": "yerushalmi", "nachyomi": "nach", "tanakhYomi": "tanakh", "dailyPsalms": "tehillim",
    "seferHaMitzvot": "sefermitzvot", "kitzurShulchanAruch": "kitzur", "arukhHaShulchanYomi": "arukh",
    "chofetzChaim": "chofetzchaim", "shemiratHaLashon": "shemirat", "pirkeiAvotSummer": "avot",
    "molad": "molad", "mevarchim": "mevarchim", "yizkor": "yizkor",
}
SEFARIA = "www.sefaria.org"


def fetch(first: date, last: date, extra: str) -> list[dict]:
    url = f"{BASE}{extra}&start={first.isoformat()}&end={last.isoformat()}"
    for attempt in range(6):
        try:
            resp = httpx.get(url, headers={"User-Agent": "shelah-calendar-build"}, timeout=90)
            resp.raise_for_status()
            return resp.json()["items"]
        except Exception:  # noqa: BLE001 - network hiccup or rate limit: back off and retry
            time.sleep(5 * 2 ** attempt)
    raise RuntimeError(f"could not fetch {first}..{last}")


def link_ref(link: str | None) -> str:
    """Hebcal's link as a Sefaria ref ("Psalms.108-112" -> "Psalms 108-112"),
    or the URL itself (minus tracking) for a site other than Sefaria."""
    if not link:
        return ""
    parts = urlsplit(link)
    if parts.netloc != SEFARIA:
        query = "&".join(p for p in parts.query.split("&") if p and not p.startswith("utm_"))
        return f"{parts.scheme}://{parts.netloc}{parts.path}" + (f"?{query}" if query else "")
    ref = unquote(parts.path.lstrip("/")).replace("_", " ")
    # "Book.12.3-14.2" -> "Book 12:3-14:2" when the title does not end in a
    # number itself (Sefaria's dotted form otherwise stays as it is).
    head, dot, tail = ref.partition(".")
    if dot and tail[:1].isdigit() and not head[-1:].isdigit():
        ref = f"{head} {tail.replace('.', ':')}"
    return ref


def respell(text: str, books: re.Pattern, canonical: dict[str, str]) -> str:
    """Rambam book names in Sefaria's own spelling ("within their" -> "within Their")."""
    return books.sub(lambda m: canonical[m.group(0).lower()], text)


def entry(item: dict, key: str, books: re.Pattern, canonical: dict[str, str]) -> list[str]:
    title, hebrew = item.get("title", ""), item.get("hebrew") or ""
    if key in ("molad", "mevarchim", "yizkor") or item.get("category") == "holiday":
        return [title, hebrew, ""]
    ref = link_ref(item.get("link"))
    if key.startswith("rambam"):
        # A day can run from one book's end into the next ("Fasts 5, Scroll
        # of Esther and Hanukkah 1-3"); the link opens the first part.
        title, ref = respell(title, books, canonical), respell(ref, books, canonical)
    return [title, hebrew, ref]


def key_of(item: dict) -> str | None:
    if item.get("category") == "holiday" and item.get("title") == "Yom Kippur Katan":
        return "ykk"
    return CATEGORIES.get(item.get("category", ""))


def pull(extra: str, books: re.Pattern, canonical: dict[str, str]) -> dict[str, dict[str, list[str]]]:
    out: dict[str, dict[str, list[str]]] = {}
    first = START
    while first <= END:
        last = min(first + timedelta(days=CHUNK_DAYS - 1), END)
        for item in fetch(first, last, extra):
            key = key_of(item)
            if key:
                out.setdefault(key, {})[item["date"][:10]] = entry(item, key, books, canonical)
        print(f"  {first} .. {last}", file=sys.stderr)
        first = last + timedelta(days=1)
        time.sleep(1)
    return out


def main() -> int:
    names = [title.removeprefix("Mishneh Torah, ") for title, _ in json.loads(LEAVES.read_text(encoding="utf-8"))["rambam"]]
    canonical = {book.lower(): book for book in names}
    books = re.compile("|".join(re.escape(b) for b in sorted(names, key=len, reverse=True)), re.I)
    items = pull(STUDY_PARAMS + MARK_PARAMS, books, canonical)
    israel = pull("&i=on&dpa=on&yzkr=on", books, canonical)
    for key in ISRAEL_KEYS:
        theirs, ours = israel.get(key, {}), items.get(key, {})
        if theirs != ours:
            items[f"{key}_il"] = theirs

    total = (END - START).days + 1
    for key in ("rambam1", "rambam3", "nach", "tehillim", "kitzur", "arukh"):
        if len(items.get(key, {})) < total * 0.95:
            print(f"{key}: only {len(items.get(key, {}))} of {total} days", file=sys.stderr)
            return 1

    body = json.dumps({"start": START.isoformat(), "end": END.isoformat(),
                       "items": {k: dict(sorted(v.items())) for k, v in sorted(items.items())}},
                      ensure_ascii=False, separators=(",", ":"))
    # mtime=0: the same tables give the same bytes, so a rerun shows no diff.
    OUT.write_bytes(gzip.compress(body.encode("utf-8"), compresslevel=9, mtime=0))
    print(f"wrote {OUT}: {len(body) // 1024} KB JSON, {OUT.stat().st_size // 1024} KB gzipped; "
          + ", ".join(f"{k} {len(v)}" for k, v in sorted(items.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
