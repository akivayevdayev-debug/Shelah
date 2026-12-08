"""
Per-URL <head> values for the SPA shell (templates/index.html).

Every path the router owns serves the same shell, and it used to declare
itself the homepage on all of them -- one title, one og:url and
``<link rel="canonical" href="/">`` -- which tells a crawler to fold every
text and prayer page into ``/``. These builders give each URL its own title,
og:url and canonical instead.

The values are a pure function of the URL (never of cookies or the session):
the shell is sent ``Cache-Control: public`` and a CDN may hand one response
to every visitor of that URL. The one input besides the path is the link's own
``?lang=`` (the query string is part of the URL a CDN keys on), which picks the
language of the title and description; with no ``?lang=`` they are English and
the client localizes ``document.title`` after load (syncDocumentTitle in
index.html). The texts live in locales/<code>/page_meta.json.

Private views (one person's answers, their history, a shared answer) get no
canonical at all -- the route sends ``X-Robots-Tag: noindex`` and a canonical
beside it would be a mixed signal.
"""

import re
from urllib.parse import quote

from flask import has_request_context, request

from backend import i18n, siddur_data

SITE_BASE_URL = "https://shelah.org"
SITE_NAME = "Sh'elah"
# The crawlable index of the Tanakh's chapters (backend/routes_pages.py).
TANAKH_HUB_PATH = "/tanakh"
SITE_TITLE = "Sh'elah - Torah Encyclopedia"
_TITLE_SEPARATOR = " · "
# The JSON-LD key that names a node's schema.org type.
_LD_TYPE = "@type"

_NAMES = i18n.NAMES_PREFIX


def page_language():
    """The language this request's <head> is written in: the link's ``?lang=``
    when it names a switched-on language, else English. No request (the
    sitemap) is English."""
    if not has_request_context():
        return i18n.CATALOGS.default
    return i18n.CATALOGS.normalize(request.args.get("lang"))


def _t(key, **values):
    return i18n.translate(page_language(), key if "." in key else f"page_meta.{key}", **values)


def _own_ref(ref):
    """``ref`` with its book in the page's language ("Genesis 2" ->
    "Genèse 2"); a book no catalog knows stays as it is."""
    lang = page_language()
    if lang == i18n.CATALOGS.default:
        return ref
    whole = i18n.CATALOGS.lookup(lang, _NAMES + ref)
    if whole:
        return whole
    match = _REF_SECTIONS_RE.match(ref)
    if not match:
        return ref
    book = i18n.CATALOGS.lookup(lang, _NAMES + match.group(1))
    return f"{book} {match.group(2)}" if book else ref


# The query forms of the private views (router.js rewrites them to their
# paths on load, but a crawler reads the response it was sent), and the
# conversation overlay, which is one person's thread on any page.
PRIVATE_QUERY_KEYS = ("chat", "a", "history", "conversation")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Mirrors static/js/router.js refToSlug/slugToRef: "Genesis 2" <->
# "Genesis.2", "Shulchan Arukh, Orach Chayim 345:1" <->
# "Shulchan_Arukh,_Orach_Chayim.345.1".
_SECTION = r"\d+[ab]?"
_SECTIONS = rf"{_SECTION}(?:[:.]{_SECTION})*(?:-{_SECTION}(?:[:.]{_SECTION})*)?"
_REF_SECTIONS_RE = re.compile(rf"^(.+?) ({_SECTIONS})$", re.IGNORECASE)
_SLUG_SECTIONS_RE = re.compile(rf"^(.+?)\.({_SECTIONS})$", re.IGNORECASE)


def ref_to_slug(ref):
    text = str(ref).strip()
    match = _REF_SECTIONS_RE.match(text)
    if not match:
        return text.replace(" ", "_")
    return f"{match.group(1).replace(' ', '_')}.{match.group(2).replace(':', '.')}"


def slug_to_ref(slug):
    text = str(slug).replace("_", " ")
    match = _SLUG_SECTIONS_RE.match(text)
    return f"{match.group(1)} {match.group(2).replace('.', ':')}" if match else text


def _encode_segment(value):
    # router.js encodeSegment: encodeURIComponent, then `:` and `,` unescaped.
    return quote(value, safe="!*'():,")


def _path_value(raw):
    # Flask's <path:> hands over the decoded value; a trailing slash is the
    # same view (router.js parsePath strips it too, and the slashed form
    # 308s to the bare one, routes_spa_paths.py).
    return str(raw or "").rstrip("/").strip()


def _slug_value(raw):
    # A typed or form-encoded "+" means a space here: refs and prayer names
    # never contain one (router.js parsePath reads it the same way).
    return _path_value(raw).replace("+", " ")


def _own_name(name):
    """``name`` spelled in the page's language when a catalog has it."""
    lang = page_language()
    if lang == i18n.CATALOGS.default:
        return name
    return i18n.CATALOGS.lookup(lang, _NAMES + name) or name


def _meta(title=None, description=None, canonical_path="/", og_path=None):
    full_title = f"{title}{_TITLE_SEPARATOR}{_t('site_name')}" if title else _t("site_title")
    og_path = og_path if og_path is not None else (canonical_path or "/")
    return {
        "title": full_title,
        "description": description or _t("home_description"),
        "og_description": description or _t("home_og_description"),
        "url": f"{SITE_BASE_URL}{og_path}",
        "canonical": f"{SITE_BASE_URL}{canonical_path}" if canonical_path else None,
    }


def home_meta():
    return _meta()


def private_meta(path="/"):
    return _meta(canonical_path=None, og_path=path)


# The canonical paths, shared by the <head> builders below and the sitemap
# (routes_pages.py), so a sitemap <loc> is always the page's own canonical.
def text_path(ref):
    return f"/text/{_encode_segment(ref_to_slug(ref))}"


def prayer_path(name):
    return f"/prayer/{_encode_segment(name.replace(' ', '_'))}"


def community_path(name):
    return f"/community/{_encode_segment(name.replace(' ', '_'))}"


def text_ref(raw_slug):
    # The ref the reader asks /api/text for (router.js slugToRef).
    return slug_to_ref(_slug_value(raw_slug)).strip()


def ref_has_sections(ref):
    """True for a ref that names a page of text ("Genesis 1", "Berakhot 2a"),
    False for a book on its own ("Genesis"), which the reader opens as a
    chapter grid."""
    return bool(_REF_SECTIONS_RE.match(str(ref or "").strip()))


def text_meta(raw_slug):
    ref = text_ref(raw_slug)
    if not ref:
        return home_meta()
    return _meta(
        title=_own_ref(ref),
        description=_t("text_description", ref=_own_ref(ref)),
        canonical_path=text_path(ref),
    )


def text_jsonld(raw_slug, categories=()):
    """Structured data for a text page whose body is server-rendered
    (backend/text_ssr.py): a BreadcrumbList and an Article, both naming the
    page's own canonical. Replaces the shell's static one-item breadcrumb.
    The Tanakh hub is a breadcrumb step only for Tanakh texts; there is no
    page to name for the other categories."""
    meta = text_meta(raw_slug)
    ref = text_ref(raw_slug)
    canonical = meta["canonical"]
    home = f"{SITE_BASE_URL}/"
    steps = [(SITE_NAME, home)]
    if categories and categories[0] == "Tanakh":
        steps.append(("Tanakh", f"{SITE_BASE_URL}{TANAKH_HUB_PATH}"))
    steps.append((ref, canonical))
    return [
        {
            "@context": "https://schema.org",
            _LD_TYPE: "BreadcrumbList",
            "itemListElement": [
                {_LD_TYPE: "ListItem", "position": position, "name": name, "item": url}
                for position, (name, url) in enumerate(steps, start=1)
            ],
        },
        {
            "@context": "https://schema.org",
            _LD_TYPE: "Article",
            "headline": ref,
            "name": ref,
            "description": meta["description"],
            "url": canonical,
            "mainEntityOfPage": canonical,
            "inLanguage": ["he", "en"],
            "isPartOf": {_LD_TYPE: "WebSite", "name": SITE_NAME, "url": home},
            "publisher": {_LD_TYPE: "Organization", "name": SITE_NAME, "url": home},
            "isBasedOn": {_LD_TYPE: "WebSite", "name": "Sefaria", "url": "https://www.sefaria.org/"},
        },
    ]


def prayer_meta(raw_slug):
    name = _slug_value(raw_slug).replace("_", " ").strip()
    if not name:
        return home_meta()
    return _meta(
        title=_own_name(name),
        description=_t("prayer_description", name=_own_name(name)),
        canonical_path=prayer_path(name),
    )


def community_meta(raw_slug):
    name = _slug_value(raw_slug).replace("_", " ").strip()
    if not name:
        return home_meta()
    return _meta(
        title=_t("shell.community_customs_title", name=_own_name(name)),  # the label the app gives the view
        description=_t("community_description", name=_own_name(name)),
        canonical_path=community_path(name),
    )


def calendar_meta(day):
    day = _path_value(day)
    if not _DATE_RE.match(day):
        return home_meta()
    return _meta(
        title=_t("calendar_title", day=day),
        description=_t("calendar_description", day=day),
        canonical_path=f"/calendar/{day}",
    )


def query_meta(args):
    """``/`` and its legacy query links: a private key wins, then an old
    ``?text=`` / ``?prayer=`` / ``?community=`` link canonicalizes to its
    path form."""
    if any(args.get(key) for key in PRIVATE_QUERY_KEYS):
        return private_meta("/")
    if args.get("text"):
        return text_meta(ref_to_slug(args["text"]))
    if args.get("prayer"):
        return prayer_meta(args["prayer"])
    if args.get("community"):
        return community_meta(args["community"])
    return home_meta()


def siddur_meta(rite, service=None, section=None):
    """The siddur's rite contents, a service, or one of its sections
    (backend/siddur_data.py; the caller has checked the page exists).
    Transliterated names, as the page's own heading reads."""
    toc = siddur_data.get_toc(rite)
    if toc is None:
        return home_meta()
    rite_name = toc["rite"]["title"]["en"]
    path = siddur_data.siddur_path(rite, service, section)
    if not service:
        return _meta(
            title=_t("siddur_reader.siddur_with_rite", rite=_own_name(rite_name)),
            description=_t("siddur_description", rite=_own_name(rite_name)),
            canonical_path=path,
        )
    found = siddur_data.find(rite, service, section)
    if found is None:
        return home_meta()
    entry, sec = found
    name = _own_name(entry["title"]["en"])
    title = f"{_own_name(sec['title']['en'])} · {name}" if section and sec else name
    if page_language() == i18n.CATALOGS.default:
        # English also carries the Hebrew name and the (English-only) gloss.
        gloss = f", {entry['gloss']}" if entry.get("gloss") else ""
        description = (
            f"{title} ({entry['title']['he']}){gloss}: the {rite_name} siddur on "
            f"{SITE_NAME}, in Hebrew with English where translated."
        )
    else:
        description = _t("service_description", title=title, rite=_own_name(rite_name))
    return _meta(title=title, description=description, canonical_path=path)


def legacy_query_redirect_path(args):
    """The canonical path an old ``?text=``/``?prayer=``/``?community=``
    link on ``/`` should 308 to, or None when none applies.

    Same precedence as query_meta (a private key wins, text beats prayer
    beats community) so the redirect target always matches what the <head>
    canonical tag would already have claimed for this URL.
    """
    if any(args.get(key) for key in PRIVATE_QUERY_KEYS):
        return None
    if args.get("text"):
        return text_path(args["text"])
    if args.get("prayer"):
        return prayer_path(args["prayer"])
    if args.get("community"):
        return community_path(args["community"])
    return None
