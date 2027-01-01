"""Turn the daily parasha drafts into data/parasha_daily.json.

    .venv/bin/python scripts/build_parasha.py DRAFTS_DIR

DRAFTS_DIR holds one Markdown file per parasha, NN-name.md, NN being its place
in the Torah. The app reads only the JSON (backend/parasha_daily.py); inline
**bold** and *italic* are kept as written and turned into HTML when served.
Any file that does not have the full shape (weekly section, seven days, sources)
stops the build: a page is never published half-written.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

OUTPUT = Path(__file__).resolve().parent.parent / "data" / "parasha_daily.json"

BOOKS = {
    "Bereishit": "Genesis", "Shemot": "Exodus", "Vayikra": "Leviticus",
    "Bamidbar": "Numbers", "Devarim": "Deuteronomy",
}
DAYS = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "shabbat")

_FILE = re.compile(r"^(\d\d)-([a-z-]+)\.md$")
_TITLE = re.compile(r"^## Parashat (.+?) \((.+)\)$")
_RANGE = re.compile(r"\((\w+) (\d+:\d+) to (\d+:\d+)\)")
_VERSE = re.compile(r"^\*\*(\w+) (\d+:\d+(?:-(?:\d+:)?\d+)?)\*\*$")
_JPS = re.compile(r"^(“.*”) \(JPS 1917\)$", re.S)
_MESSAGE = "**Main message:** "
_TAKEAWAY = "**Takeaway:** "


class DraftError(ValueError):
    """A draft that is missing a part."""


def _paragraphs(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]


def _take(paragraphs: list[str], label: str, where: str) -> str:
    """Remove the one paragraph that starts with ``label`` and return the rest of it."""
    found = [p for p in paragraphs if p.startswith(label)]
    if len(found) != 1:
        raise DraftError(f"{where}: expected one {label.strip()} paragraph, found {len(found)}")
    paragraphs.remove(found[0])
    return found[0][len(label):].strip()


def _day(section: str, slug: str, where: str) -> dict:
    where = f"{where} {slug}"
    paragraphs = _paragraphs(section)[1:]
    if len(paragraphs) < 5:
        raise DraftError(f"{where}: too short")
    verse = _VERSE.match(paragraphs.pop(0))
    if not verse or verse[1] not in BOOKS:
        raise DraftError(f"{where}: no verse reference")
    hebrew = paragraphs.pop(0)
    english = _JPS.match(paragraphs.pop(0))
    if not english or not re.search("[\u05d0-\u05ea]", hebrew):
        raise DraftError(f"{where}: verse text missing")
    message = _take(paragraphs, _MESSAGE, where)
    takeaway = _take(paragraphs, _TAKEAWAY, where)
    return {
        "day": slug,
        "ref": f"{verse[1]} {verse[2]}",
        "text_ref": f"{BOOKS[verse[1]]} {verse[2]}",
        "he": hebrew,
        "en": english[1],
        "message": message,
        "body": paragraphs,
        "takeaway": takeaway,
    }


def parse(text: str, slug: str) -> dict:
    head, *sections = re.split(r"^### ", text, flags=re.M)
    title_line, opening, *weekly = _paragraphs(head)
    title = _TITLE.match(title_line)
    span = _RANGE.search(opening)
    if not title or not span or span[1] not in BOOKS:
        raise DraftError(f"{slug}: bad title or opening line")
    if len(sections) != 8 or not sections[7].startswith("Sources for "):
        raise DraftError(f"{slug}: expected seven days and a sources section, found {len(sections)}")
    # The opening line says which date it is read on this year; the calendar
    # already answers that, and a printed date would go stale.
    sources = _paragraphs(sections[7])[1:]
    listed = [line[2:].strip() for part in sources for line in part.split("\n") if line.startswith("- ")]
    quoted = [part for part in sources if part.startswith("Cited only")]
    message = _take(weekly, _MESSAGE, slug)
    takeaway = _take(weekly, _TAKEAWAY, slug)
    return {
        "slug": slug,
        "title": title[1],
        "title_he": title[2],
        "book": span[1],
        "start": f"{BOOKS[span[1]]} {span[2]}",
        "end": f"{BOOKS[span[1]]} {span[3]}",
        "message": message,
        "body": weekly,
        "takeaway": takeaway,
        "days": [_day(section, day, slug) for section, day in zip(sections, DAYS)],
        "sources": listed,
        "quoted": quoted,
    }


def build(folder: Path) -> list[dict]:
    entries = []
    for path in sorted(folder.iterdir()):
        name = _FILE.match(path.name)
        if name:
            entries.append(parse(path.read_text(encoding="utf-8"), name[2]))
    if not entries:
        raise DraftError(f"no NN-name.md files in {folder}")
    return entries


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    entries = build(Path(sys.argv[1]).expanduser())
    OUTPUT.write_text(json.dumps(entries, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(entries)} parashot -> {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
