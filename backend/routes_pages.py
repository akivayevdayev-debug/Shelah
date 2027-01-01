"""
Product-surface pages blueprint for Sh'elah.

Covers /about, /help, /glossary, /robots.txt, and /sitemap.xml.

robots.txt/sitemap.xml are served as Flask routes rather than physical files
in static/, matching the existing pattern for favicon.ico/manifest.webmanifest/
service-worker.js in app.py (all three are Flask routes, not root-level static
files). vercel.json has no rewrites array, so serving them as plain static
files at the root is not an option.
"""

import json
import os
from datetime import datetime, timezone
from functools import lru_cache
from xml.sax.saxutils import escape

from flask import Blueprint, render_template, Response

from app import (
    CLERK_PUBLISHABLE_KEY,
    CLERK_ENFORCE_AUTH,
    SIDDUR_SECTION_MAP,
)
from backend import i18n, page_meta, parasha_daily, siddur_data
from backend.helpers import COMMUNITIES

routes_pages = Blueprint("pages", __name__)

# One canonical host for the sitemap, robots.txt, llms.txt and the pages' own
# canonical/og tags.
_SITE_BASE_URL = page_meta.SITE_BASE_URL

# The site's own pages -- no /ask (personalized/dynamic), no
# devtools/api. /llms.txt lists these; /sitemap.xml adds the library's
# content pages (_library_sitemap_paths) now that each has its own canonical
# (audit U-1).
_SITEMAP_PATHS = [
    ("/", "weekly", "1.0"),
    ("/about", "monthly", "0.6"),
    ("/help", "monthly", "0.6"),
    ("/glossary", "monthly", "0.6"),
    (page_meta.TANAKH_HUB_PATH, "monthly", "0.7"),
    (parasha_daily.HUB_PATH, "monthly", "0.7"),
    ("/terms", "yearly", "0.3"),
    ("/privacy", "yearly", "0.3"),
    ("/ai-disclosure", "yearly", "0.3"),
    ("/acceptable-use", "yearly", "0.3"),
    ("/dmca", "yearly", "0.3"),
    ("/accessibility", "yearly", "0.3"),
    ("/licenses", "yearly", "0.3"),
]


# Tanakh's chapters, book by book: mirrors CHAPTER_GRID_BOOKS in
# templates/index.html (a test keeps the two equal). The rest of the library
# has no fixed list of sections to enumerate without asking Sefaria.
_TANAKH_CHAPTERS = (
    ("Genesis", 50), ("Exodus", 40), ("Leviticus", 27), ("Numbers", 36),
    ("Deuteronomy", 34), ("Joshua", 24), ("Judges", 21), ("I Samuel", 31),
    ("II Samuel", 24), ("I Kings", 22), ("II Kings", 25), ("Isaiah", 66),
    ("Jeremiah", 52), ("Ezekiel", 48), ("Hosea", 14), ("Joel", 4), ("Amos", 9),
    ("Obadiah", 1), ("Jonah", 4), ("Micah", 7), ("Nahum", 3), ("Habakkuk", 3),
    ("Zephaniah", 3), ("Haggai", 2), ("Zechariah", 14), ("Malachi", 3),
    ("Psalms", 150), ("Proverbs", 31), ("Job", 42), ("Song of Songs", 8),
    ("Ruth", 4), ("Lamentations", 5), ("Ecclesiastes", 12), ("Esther", 10),
    ("Daniel", 12), ("Ezra", 10), ("Nehemiah", 13), ("I Chronicles", 29),
    ("II Chronicles", 36),
)


# The three divisions of the Tanakh, as consecutive runs of _TANAKH_CHAPTERS:
# (English name, Hebrew name, number of books).
_TANAKH_DIVISIONS = (
    ("Torah", "תורה", 5),
    ("Prophets", "נביאים", 21),
    ("Writings", "כתובים", 13),
)


def _tanakh_hub_divisions():
    """The hub page's data: each division with its books and, for every
    chapter, the canonical /text/ path. Static, like the sitemap."""
    divisions, start = [], 0
    for name_en, name_he, book_count in _TANAKH_DIVISIONS:
        books = [
            {
                "name": book,
                "chapters": [(chapter, page_meta.text_path(f"{book} {chapter}")) for chapter in range(1, chapters + 1)],
            }
            for book, chapters in _TANAKH_CHAPTERS[start:start + book_count]
        ]
        divisions.append({"name_en": name_en, "name_he": name_he, "books": books})
        start += book_count
    return divisions


def _library_sitemap_paths():
    """The library's content pages, each at its canonical path: every
    Tanakh chapter, the fixed prayer services and the community pages.
    Static data only -- nothing here waits on Sefaria."""
    for book, chapters in _TANAKH_CHAPTERS:
        for chapter in range(1, chapters + 1):
            yield page_meta.text_path(f"{book} {chapter}"), "yearly", "0.5"
    for name in SIDDUR_SECTION_MAP:
        yield page_meta.prayer_path(name), "yearly", "0.5"
    # The siddur: its contents, every service, and each section of a
    # multi-section service (backend/siddur_data.py; checked-in, no fetch).
    yield siddur_data.siddur_path(siddur_data.DEFAULT_RITE), "monthly", "0.6"
    for _occasion, service in siddur_data.iter_services():
        yield siddur_data.siddur_path(siddur_data.DEFAULT_RITE, service["slug"]), "yearly", "0.6"
        if len(service["sections"]) > 1:
            for section in service["sections"]:
                yield siddur_data.siddur_path(siddur_data.DEFAULT_RITE, service["slug"], section["slug"]), "yearly", "0.5"
    for entry in parasha_daily.entries():
        yield parasha_daily.path(entry["slug"]), "yearly", "0.6"
    for name in sorted(COMMUNITIES):
        yield page_meta.community_path(name), "monthly", "0.5"


# The Mishnah, Talmud Bavli and Mishneh Torah pages: static/data/sitemap_leaves.json,
# written by scripts/generate_sitemap_leaves.py (section counts from Sefaria's
# index, so it needs the network and is run by hand, not at build time).
_SITEMAP_LEAVES_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "data", "sitemap_leaves.json")

# The sitemap protocol allows 50,000 URLs per file; past that /sitemap.xml
# becomes an index of /sitemap-<n>.xml files.
SITEMAP_MAX_URLS = 50000

# English-only pages: no language alternates to point at.
_NO_ALTERNATES = frozenset(
    ("/terms", "/privacy", "/ai-disclosure", "/acceptable-use", "/dmca", "/accessibility", "/licenses"))


@lru_cache(maxsize=1)
def _sitemap_leaves():
    try:
        with open(_SITEMAP_LEAVES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _talmud_pages(title, sections):
    """"Berakhot 2a" ... : Sefaria counts a tractate's sections from 1 with the
    first two empty, so section 3 is 2a, 4 is 2b and so on up to ``sections``."""
    for index in range(3, int(sections) + 1):
        yield f"{title} {(index + 1) // 2}{'a' if index % 2 else 'b'}"


def _leaf_sitemap_paths():
    """Mishnah chapters, Talmud pages and Rambam chapters from the checked-in
    list; nothing at all when the file is missing."""
    leaves = _sitemap_leaves()
    for title, chapters in leaves.get("mishnah", []):
        for chapter in range(1, int(chapters) + 1):
            yield page_meta.text_path(f"{title} {chapter}"), "yearly", "0.4"
    for title, sections in leaves.get("talmud", []):
        for ref in _talmud_pages(title, sections):
            yield page_meta.text_path(ref), "yearly", "0.4"
    for title, chapters in leaves.get("rambam", []):
        for chapter in range(1, int(chapters) + 1):
            yield page_meta.text_path(f"{title} {chapter}"), "yearly", "0.4"


@lru_cache(maxsize=1)
def _sitemap_lastmod():
    """The build date: the newest of the page list's own files (a deploy
    checks them out together, so this moves with each release)."""
    mtimes = []
    for path in (_SITEMAP_LEAVES_PATH, os.path.abspath(__file__)):
        try:
            mtimes.append(os.path.getmtime(path))
        except OSError:
            pass
    stamp = max(mtimes) if mtimes else 0
    return datetime.fromtimestamp(stamp, tz=timezone.utc).strftime("%Y-%m-%d")


def _sitemap_entries():
    return [*_SITEMAP_PATHS, *_library_sitemap_paths(), *_leaf_sitemap_paths()]


def _url_element(path, changefreq, priority):
    loc = escape(_SITE_BASE_URL + path)
    rows = [
        "  <url>",
        f"    <loc>{loc}</loc>",
        f"    <lastmod>{_sitemap_lastmod()}</lastmod>",
        f"    <changefreq>{changefreq}</changefreq>",
        f"    <priority>{priority}</priority>",
    ]
    if path not in _NO_ALTERNATES:
        # The site's own ?lang= form (backend/i18n.py::locale_head): English is
        # the bare canonical, the others add ?lang=<code>.
        for code in i18n.CATALOGS.enabled:
            href = loc if code == i18n.CATALOGS.default else escape(f"{_SITE_BASE_URL}{path}?lang={code}")
            rows.append(f'    <xhtml:link rel="alternate" hreflang="{code}" href="{href}"/>')
        rows.append(f'    <xhtml:link rel="alternate" hreflang="x-default" href="{loc}"/>')
    rows.append("  </url>")
    return "\n".join(rows)


def _sitemap_chunks():
    entries = _sitemap_entries()
    return [entries[i:i + SITEMAP_MAX_URLS] for i in range(0, len(entries), SITEMAP_MAX_URLS)] or [[]]


def _urlset(entries):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
        + "\n".join(_url_element(*entry) for entry in entries)
        + "\n</urlset>\n"
    )


def _sitemap_index(count):
    items = "\n".join(
        f"  <sitemap>\n    <loc>{_SITE_BASE_URL}/sitemap-{n}.xml</loc>\n"
        f"    <lastmod>{_sitemap_lastmod()}</lastmod>\n  </sitemap>"
        for n in range(1, count + 1))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{items}\n</sitemapindex>\n"
    )


def _sitemap_body():
    chunks = _sitemap_chunks()
    return _urlset(chunks[0]) if len(chunks) == 1 else _sitemap_index(len(chunks))


def _sitemap_part(number):
    chunks = _sitemap_chunks()
    if len(chunks) == 1 or not 1 <= number <= len(chunks):
        return None
    return _urlset(chunks[number - 1])


def sitemap_files():
    """Every sitemap file by name, for scripts/vercel_build.py to publish."""
    chunks = _sitemap_chunks()
    parts = {f"sitemap-{n}.xml": _sitemap_part(n) for n in range(1, len(chunks) + 1)} if len(chunks) > 1 else {}
    return {"sitemap.xml": _sitemap_body(), **parts}


@routes_pages.route("/about", methods=["GET"])
def about():
    return render_template(
        "about.html",
        clerk_publishable_key=CLERK_PUBLISHABLE_KEY,
        clerk_enforce_auth=CLERK_ENFORCE_AUTH,
    )


@routes_pages.route("/help", methods=["GET"])
def help_page():
    return render_template(
        "help.html",
        clerk_publishable_key=CLERK_PUBLISHABLE_KEY,
        clerk_enforce_auth=CLERK_ENFORCE_AUTH,
    )


def _read_json(*parts):
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), *parts)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _glossary_entries():
    """The glossary with each definition's translations attached.

    static/data/glossary.json is generated (scripts/generate_glossary_json.py)
    and holds the English definitions; the other languages' are kept beside
    it in glossary_i18n.json, keyed by the English term, so a regeneration
    never drops them. A term with no translation (or a language missing for
    it) shows the English one."""
    try:
        entries = _read_json("static", "data", "glossary.json")
    except (OSError, ValueError):
        return []
    try:
        translations = _read_json("static", "data", "glossary_i18n.json")
    except (OSError, ValueError):
        translations = {}
    try:
        term_scripts = _read_json("static", "data", "glossary_terms_i18n.json")
    except (OSError, ValueError):
        term_scripts = {}
    if not isinstance(entries, list):
        return []
    for entry in entries:
        found = translations.get(entry.get("term_en")) if isinstance(translations, dict) else None
        entry["definitions"] = {
            code: text for code, text in (found or {}).items() if code != "en" and isinstance(text, str) and text
        }
        # The term itself in the script of a language that does not read Latin
        # (ru, ar): "Галаха" for "Halacha". Absent for the languages that do.
        own_terms = term_scripts.get(entry.get("term_en")) if isinstance(term_scripts, dict) else None
        entry["terms"] = {
            code: text for code, text in own_terms.items() if isinstance(text, str) and text
        } if isinstance(own_terms, dict) else {}
    return entries


@routes_pages.route("/glossary", methods=["GET"])
def glossary():
    return render_template(
        "glossary.html",
        glossary_entries=_glossary_entries(),
        clerk_publishable_key=CLERK_PUBLISHABLE_KEY,
        clerk_enforce_auth=CLERK_ENFORCE_AUTH,
    )


@routes_pages.route(page_meta.TANAKH_HUB_PATH, methods=["GET"])
def tanakh_hub():
    """A plain-HTML index of every Tanakh chapter: real links to /text/<ref>
    that a crawler (or a visitor without JavaScript) can follow."""
    return render_template(
        "tanakh.html",
        divisions=_tanakh_hub_divisions(),
        clerk_publishable_key=CLERK_PUBLISHABLE_KEY,
        clerk_enforce_auth=CLERK_ENFORCE_AUTH,
    )


# Crawlers asked to wait between pages. ClaudeBot and AhrefsBot walked the
# 8,000-page sitemap at ~100 pages a minute (2026-12-13), every page a cache
# miss, and pushed Vercel's Fast Origin Transfer past the free tier. Both
# honour Crawl-delay; 600 s is ~144 pages a day each (~1.2 GB a month for both
# at the compressed page size), deliberately severe after the overage paused
# the site. A crawler that has its own group ignores the "*" group, so each
# group repeats the shared rules.
_SLOWED_CRAWLERS = ("ClaudeBot", "Claude-SearchBot", "AhrefsBot")
_CRAWL_DELAY_SECONDS = 600
_ROBOTS_RULES = ("Allow: /", "Disallow: /api/", "Disallow: /devtools/")


@routes_pages.route("/robots.txt", methods=["GET"])
def robots_txt():
    lines = ["User-agent: *", *_ROBOTS_RULES, ""]
    for crawler in _SLOWED_CRAWLERS:
        lines += [f"User-agent: {crawler}", f"Crawl-delay: {_CRAWL_DELAY_SECONDS}", *_ROBOTS_RULES, ""]
    lines += [f"Sitemap: {_SITE_BASE_URL}/sitemap.xml", ""]
    return Response("\n".join(lines), mimetype="text/plain")


@routes_pages.route("/sitemap.xml", methods=["GET"])
def sitemap_xml():
    return Response(_sitemap_body(), mimetype="application/xml")


@routes_pages.route("/sitemap-<int:number>.xml", methods=["GET"])
def sitemap_part_xml(number):
    """One file of a split sitemap; 404 while the whole thing fits in /sitemap.xml."""
    body = _sitemap_part(number)
    if body is None:
        return Response("Not found\n", status=404, mimetype="text/plain")
    return Response(body, mimetype="application/xml")


# What /llms.txt says about each of the site's own pages: (section, title,
# description). Keyed by the _SITEMAP_PATHS path so the two cannot drift -- a
# test fails when a sitemap page has no entry here.
_LEGAL_SECTION = "Legal and policies"
_LLMS_PAGES = {
    "/": ("Ask and study", "Sh'elah home", "Ask a halachic or Torah question in plain language; every answer cites its sources."),
    "/about": ("About", "About Sh'elah", "A solo-built Torah library with community-aware customs and an AI assistant that cites primary sources and points back to your rabbi."),
    "/help": ("About", "Help", "How to ask a good question, what the answer modes mean, reader features like Shul Mode and bookmarks, and a tour of the calendar and zmanim."),
    "/glossary": ("About", "Glossary", "Halachic terms such as kezayit, muktzeh and eruv, defined the way the AI assistant defines them."),
    page_meta.TANAKH_HUB_PATH: ("Library", "Tanakh chapters", "Every chapter of the Hebrew Bible, book by book, each linking to its Hebrew and English text."),
    parasha_daily.HUB_PATH: ("Library", "Daily parasha", "A pasuk for every day of the week from each parasha, one from each aliyah, with the classic commentators."),
    "/ai-disclosure": ("About", "AI disclosure", "Which AI models are used, how retrieval works, the risk of hallucination, and what the AI does not do."),
    "/terms": (_LEGAL_SECTION, "Terms of service", "The rules, disclaimers and legal terms for using the service."),
    "/privacy": (_LEGAL_SECTION, "Privacy policy", "What data is collected, how it is used, who it is shared with, and your rights."),
    "/acceptable-use": (_LEGAL_SECTION, "Acceptable use policy", "The rules for using the service responsibly."),
    "/dmca": (_LEGAL_SECTION, "Copyright (DMCA) policy", "How to report claimed copyright infringement."),
    "/accessibility": (_LEGAL_SECTION, "Accessibility statement", "The commitment to an accessible experience, what is implemented, and how to report an issue."),
    "/licenses": (_LEGAL_SECTION, "Content licenses and credits", "Credit and license terms for the sources and libraries Sh'elah depends on."),
}


def _llms_library_links():
    """Entry points into the library -- one representative page each. The
    ~950 chapter and prayer pages are in /sitemap.xml, not repeated here."""
    return [
        (page_meta.text_path("Genesis 1"), "Tanakh reader", "Read any chapter of the Hebrew Bible, Hebrew and English side by side (shown: Genesis 1)."),
        (siddur_data.siddur_path(siddur_data.DEFAULT_RITE), "Siddur", "The prayer book by service, in the Edot HaMizrach rite."),
    ]


@routes_pages.route("/llms.txt", methods=["GET"])
def llms_txt():
    """A Markdown map of the site for language-model agents (llmstxt.org): an
    H1, a one-paragraph summary, then sections of `- [title](url): note`
    links, every URL on the canonical host."""
    sections: dict[str, list[tuple[str, str, str]]] = {}
    for path, _changefreq, _priority in _SITEMAP_PATHS:
        section, title, note = _LLMS_PAGES[path]
        sections.setdefault(section, []).append((path, title, note))
    sections.setdefault("Library", []).extend(_llms_library_links())
    sections["For crawlers"] = [("/sitemap.xml", "Sitemap", "Every public page, including each Tanakh chapter, prayer, siddur service and community.")]

    lines = [
        "# Sh'elah",
        "",
        "> Sh'elah is an AI-powered Torah encyclopedia: ask a halachic or",
        "> Torah-study question in plain language and get an answer grounded",
        "> in primary sources (Talmud, Tanakh, halachic codes) via Sefaria,",
        "> with citations and awareness of differing community customs.",
        "",
    ]
    for section, links in sections.items():
        lines += [f"## {section}", ""]
        lines += [f"- [{title}]({_SITE_BASE_URL}{path}): {note}" for path, title, note in links]
        lines.append("")
    return Response("\n".join(lines), mimetype="text/plain", headers={"Content-Type": "text/plain; charset=utf-8"})
