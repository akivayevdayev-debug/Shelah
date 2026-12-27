"""The site's interface text, one catalog per language.

``locales/meta.json`` lists the languages (code, own name, direction, which
language fills its gaps, whether it is switched on). Each language has a
folder of JSON files, ``locales/<code>/<namespace>.json``, holding flat
``"key": "text"`` pairs; a string's full key is ``<namespace>.<key>``
("notfound.title"). A namespace per page or area keeps edits to one page
out of every other page's file.

Everything is read once, at import, so a request never touches the disk.

Templates get three helpers (see ``register``):

* ``_('ns.key', name=...)``: the text in the language the page is rendered
  in (English for now; the browser swaps to Hebrew), with ``{name}``
  placeholders filled.
* ``lang_attrs('ns.key')``: the ``data-en="..." data-he="..."`` pair the
  existing client-side switch (static/js/topbar_shared.js) reads, so pages
  moved onto catalogs behave exactly as before. ``aria_attrs`` and
  ``placeholder_attrs`` do the same for an accessible name
  (``data-aria-<code>``) and an input hint (``data-<code>-placeholder``).
* ``locales``: the switched-on languages, for a language menu.
* ``i18n_client_catalog()``: the text the browser scripts look up
  (static/js/i18n.js), written into the page as a JSON data block.
* ``name_attrs('Genesis')``: ``data-<code>`` attributes carrying a proper
  name's own spelling in each language (book, parashah, holiday, prayer).

Names (``locales/<code>/names.json``) are keyed by the English name itself,
so data that arrives in English (Sefaria, Hebcal, the siddur contents) can
be looked up as it is. They are too many to write into every page for every
language, so the browser fetches one language's table when it is shown
(GET /api/i18n/names, ``names_for``); the page carries only
``names_version`` so a deploy that changes a name gets a fresh copy.

Namespaces listed under ``client_namespaces`` in meta.json belong to the
browser scripts; only those are sent. The page writes in English and its own
language; any other language's strings come from GET /api/i18n/catalog/<code>
(``client_strings``) when it is shown, at a URL named by ``catalog_versions``.

A key whose English meaning changes gets a new key, so every other language
is forced to be looked at again; typo fixes keep the key.

A key missing from every language raises outside production, so a gap shows
up in development and tests; in production it logs and renders nothing.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any, Iterable, Mapping

from markupsafe import Markup, escape

logger = logging.getLogger(__name__)

LOCALES_DIR = Path(__file__).resolve().parent.parent / "locales"

_PLACEHOLDER = re.compile(r"\{(\w+)\}")

NAMES_PREFIX = "names."


@dataclass(frozen=True)
class Locale:
    code: str
    name: str
    dir: str
    script: str
    fallback: str | None
    enabled: bool


@dataclass(frozen=True)
class Catalogs:
    default: str
    locales: Mapping[str, Locale]
    strings: Mapping[str, Mapping[str, str]]
    strict: bool = True
    client_namespaces: tuple[str, ...] = ()

    @property
    def enabled(self) -> tuple[str, ...]:
        return tuple(code for code, loc in self.locales.items() if loc.enabled)

    def normalize(self, value: Any) -> str:
        """A switched-on language code for ``value`` ("he-IL" -> "he"),
        else the default."""
        code = str(value or "").strip().lower().replace("_", "-").split("-")[0]
        return code if code in self.enabled else self.default

    def direction(self, code: str) -> str:
        return self.locales[self.normalize(code)].dir

    def chain(self, code: str) -> tuple[str, ...]:
        """The languages to look in, in order: ``code``, its fallbacks, then
        the default."""
        order: list[str] = []
        current: str | None = code if code in self.locales else self.default
        while current and current not in order:
            order.append(current)
            current = self.locales[current].fallback
        if self.default not in order:
            order.append(self.default)
        return tuple(order)

    def lookup(self, code: str, key: str) -> str | None:
        """``key``'s own text in ``code`` only, with no fallback."""
        return self.strings.get(code, {}).get(key)

    def names_for(self, code: str) -> dict[str, str]:
        """``code``'s own spellings of the names (English name -> its
        spelling), no fallback: a name missing here stays in English."""
        return {
            key[len(NAMES_PREFIX):]: text
            for key, text in self.strings.get(code, {}).items()
            if key.startswith(NAMES_PREFIX)
        }

    @property
    def names_version(self) -> str:
        """A short fingerprint of every language's names, for cache busting."""
        digest = hashlib.sha256()
        for code in sorted(self.enabled):
            digest.update(json.dumps(self.names_for(code), sort_keys=True, ensure_ascii=False).encode())
        return digest.hexdigest()[:12]

    def translate(self, code: str, key: str, **values: Any) -> str:
        for lang in self.chain(code):
            text = self.lookup(lang, key)
            if text is not None:
                return _fill(text, values)
        if self.strict:
            raise KeyError(f"no text for {key!r} in any language")
        logger.error("i18n_missing_key", extra={"key": key, "locale": code})
        return ""

    def client_strings(self, code: str) -> dict[str, str]:
        """``code``'s own client-namespace strings (the text static/js/i18n.js
        looks up), no fallback."""
        prefixes = tuple(f"{ns}." for ns in self.client_namespaces)
        if not prefixes:
            return {}
        return {k: v for k, v in self.strings.get(code, {}).items() if k.startswith(prefixes)}

    def page_strings(self, code: str) -> dict[str, str]:
        """``code``'s own strings outside the client namespaces: the page text
        a server-rendered element names by key (``data-k``, ``data-k-aria``,
        ``data-k-ph``) when the page did not write that language in. The
        browser fills the element's ``data-<code>`` attributes from these when
        the language is shown (static/js/i18n.js ``fillPage``)."""
        client = self.client_strings(code)
        return {k: v for k, v in self.strings.get(code, {}).items() if k not in client}

    @cached_property
    def catalog_versions(self) -> dict[str, str]:
        """Language code -> a short fingerprint of its client and page strings.
        It is the ``?v=`` of GET /api/i18n/catalog/<code>, so an edited catalog
        is a new URL and the old one can be cached for good."""
        return {
            code: hashlib.sha256(
                json.dumps([self.client_strings(code), self.page_strings(code)],
                           sort_keys=True, ensure_ascii=False).encode()
            ).hexdigest()[:12]
            for code in self.enabled
        }

    def client_catalog(self, with_strings: bool = True, inline: Iterable[str] | None = None,
                       default_elsewhere: bool = False) -> dict[str, Any]:
        """What static/js/i18n.js needs: the switched-on languages and their
        client-namespace strings. Without strings it is just the language
        list, for pages whose scripts only switch the language (the legal
        pages).

        Strings are written in only for the default language and the codes in
        ``inline`` (a page's own language); every other language is fetched
        by the browser when it is shown (``catalog_versions`` names the URL's
        ``v``). ``inline=None`` writes every language (tests, tooling).
        ``default_elsewhere`` leaves the default language's strings out too:
        the page gets them with static/min/js/shell.js."""
        wanted = None if inline is None else {self.default, *inline}
        if default_elsewhere and wanted is not None:
            wanted.discard(self.default)
        return {
            "default": self.default,
            "strict": self.strict,
            "names_version": self.names_version,
            "catalog_versions": dict(self.catalog_versions) if with_strings else {},
            "locales": [
                {"code": code, "name": self.locales[code].name,
                 "dir": self.locales[code].dir, "fallback": self.locales[code].fallback}
                for code in self.enabled
            ],
            "strings": {
                code: (self.client_strings(code) if with_strings and (wanted is None or code in wanted) else {})
                for code in self.enabled
            },
        }


def _fill(text: str, values: Mapping[str, Any]) -> str:
    if not values:
        return text
    return _PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), m.group(0))), text)


def _is_production() -> bool:
    return (
        os.environ.get("VERCEL") == "1"
        or os.environ.get("FLASK_ENV", "").strip().lower() == "production"
    )


def load(directory: Path = LOCALES_DIR, strict: bool | None = None) -> Catalogs:
    meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
    locales = {
        entry["code"]: Locale(
            code=entry["code"],
            name=entry["name"],
            dir=entry.get("dir", "ltr"),
            script=entry["script"],
            fallback=entry.get("fallback"),
            enabled=bool(entry.get("enabled", True)),
        )
        for entry in meta["locales"]
    }
    strings: dict[str, dict[str, str]] = {}
    for code in locales:
        table: dict[str, str] = {}
        folder = directory / code
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
            namespace = path.stem
            for key, text in json.loads(path.read_text(encoding="utf-8")).items():
                table[f"{namespace}.{key}"] = text
        strings[code] = table
    return Catalogs(
        default=meta.get("default", "en"),
        locales=locales,
        strings=strings,
        strict=(not _is_production()) if strict is None else strict,
        client_namespaces=tuple(meta.get("client_namespaces", ())),
    )


CATALOGS = load()
_LANGUAGE_LIST = CATALOGS.client_catalog(with_strings=False)
_CLIENT_CATALOGS: dict[tuple[str, bool], dict[str, Any]] = {}


def page_client_catalog(code: str, default_elsewhere: bool = False) -> dict[str, Any]:
    """The page block for a page in language ``code``: English and ``code``
    inline, the other languages left to GET /api/i18n/catalog/<code>."""
    key = (CATALOGS.normalize(code), default_elsewhere)
    if key not in _CLIENT_CATALOGS:
        _CLIENT_CATALOGS[key] = CATALOGS.client_catalog(inline=(key[0],), default_elsewhere=default_elsewhere)
    return _CLIENT_CATALOGS[key]


def translate(code: str, key: str, **values: Any) -> str:
    return CATALOGS.translate(code, key, **values)


# The data attribute that names a page text's key, per attribute pattern.
_KEY_ATTRS = {"data-{code}": "data-k", "data-aria-{code}": "data-k-aria", "data-{code}-placeholder": "data-k-ph"}

# Languages every page writes in: English (the default and last fallback) and
# Hebrew (the site's second language, shown at first paint to Israeli
# visitors). The page's own ?lang= language joins them.
ALWAYS_INLINE = ("he",)


def keyed_page() -> str:
    """Called at the top of a template whose scripts load catalogs
    (templates/index.html): from here on this request's texts are written in
    ``inline_codes()`` only, with their keys. Other pages switch language from
    their attributes alone, so they keep every language. Renders nothing."""
    from flask import g, has_request_context

    if has_request_context():
        g.i18n_keyed_page = True
    return ""


def inline_codes() -> tuple[str, ...]:
    """The languages this request's page writes its texts in: every one on a
    page without catalogs; on the app page (``keyed_page``) English, Hebrew and
    the page's own language. Any other switched-on language comes with its
    catalog (GET /api/i18n/catalog/<code>, ``page``), which the browser
    fetches before showing it."""
    from flask import g, has_request_context

    if not (has_request_context() and g.get("i18n_keyed_page")):
        return tuple(CATALOGS.enabled)
    wanted = {CATALOGS.default, *ALWAYS_INLINE, request_lang()}
    return tuple(code for code in CATALOGS.enabled if code in wanted)


def _language_data(key: str, attr: str, values: Mapping[str, Any]) -> Markup:
    """One ``attr``-named data attribute per inlined language with its own
    text for ``key`` (the default language always), and, for a text without
    ``values``, the key itself, from which the browser fills the other
    languages. A text with ``values`` is written in every language, since the
    browser has no values to fill it with. ``attr`` holds ``{code}``."""
    pair = Markup('{}="{}"')
    codes = CATALOGS.enabled if values else inline_codes()
    keyed = not values and len(codes) < len(CATALOGS.enabled)
    parts = [
        pair.format(attr.format(code=code), translate(code, key, **values) if code == CATALOGS.default or text is None else _fill(text, values))
        for code in codes
        if (text := CATALOGS.lookup(code, key)) is not None or code == CATALOGS.default
    ]
    if keyed:
        parts.append(pair.format(_KEY_ATTRS[attr], key))
    return Markup(" ").join(parts)


def lang_attrs(key: str, **values: Any) -> Markup:
    """``data-en="..." data-he="..."`` (one per switched-on language) for
    the client-side language switch. A language's own text only: one with
    no text for ``key`` gets no attribute and the browser shows the language
    that fills its gaps."""
    return _language_data(key, "data-{code}", values)


def aria_attrs(key: str, **values: Any) -> Markup:
    """``data-aria-en="..." data-aria-he="..."``: an accessible name per
    language, which the browser copies into aria-label on a language switch."""
    return _language_data(key, "data-aria-{code}", values)


def placeholder_attrs(key: str, **values: Any) -> Markup:
    """``data-en-placeholder="..." data-he-placeholder="..."``: an input's
    hint per language, copied into placeholder on a language switch."""
    return _language_data(key, "data-{code}-placeholder", values)


def name_attrs(english: str) -> Markup:
    """``data-en="Genesis" data-fr="Genèse" ...``: a proper name's spelling
    in each switched-on language that has one, for the client-side switch.
    A name no catalog knows gets only its English attribute."""
    english = " ".join(str(english or "").split())
    pair = Markup('{}="{}"')
    parts = [pair.format("data-" + CATALOGS.default, english)]
    for code in CATALOGS.enabled:
        if code == CATALOGS.default:
            continue
        text = CATALOGS.lookup(code, NAMES_PREFIX + english)
        if text is not None:
            parts.append(pair.format("data-" + code, text))
    return Markup(" ").join(parts)


# og:locale values (Open Graph wants language_TERRITORY).
OG_LOCALES = {"en": "en_US", "he": "he_IL", "es": "es_ES", "ru": "ru_RU", "fr": "fr_FR", "de": "de_DE", "ar": "ar_AR"}
SITE_ORIGIN = "https://shelah.org"


def request_lang() -> str:
    """The language this request's server-rendered <head> and <html> are in:
    a link's ``?lang=`` naming a switched-on language, else English (the
    visitor's saved choice is browser-side and is applied by the head script)."""
    from flask import has_request_context, request

    if not has_request_context():
        return CATALOGS.default
    return CATALOGS.normalize(request.args.get("lang"))


def html_lang_attrs() -> Markup:
    """``lang="ar" dir="rtl"`` for the <html> tag of this request."""
    code = request_lang()
    return Markup('lang="{}" dir="{}"').format(code, CATALOGS.locales[code].dir)


def html_lang() -> str:
    """The request's language code, for <html lang="...">."""
    return request_lang()


def html_dir() -> str:
    """"rtl" or "ltr" for the request's language, for <html dir="...">."""
    return CATALOGS.locales[request_lang()].dir


def meta_text(key: str, **values: Any) -> Markup:
    """``key`` in the request's language, for <meta> contents."""
    return escape(translate(request_lang(), key, **values))


def locale_head(canonical_path: str | None = None) -> Markup:
    """og:locale (+ alternates) and, for an indexable page, hreflang
    alternates (``?lang=xx``) with an x-default; the canonical is untouched."""
    from flask import has_request_context, request

    current = request_lang()
    rows = [Markup('<meta property="og:locale" content="{}">').format(OG_LOCALES.get(current, current))]
    for code in CATALOGS.enabled:
        if code != current:
            rows.append(Markup('<meta property="og:locale:alternate" content="{}">').format(OG_LOCALES.get(code, code)))
    path = canonical_path
    if path is None and has_request_context():
        path = request.path
    if path:
        for code in CATALOGS.enabled:
            href = SITE_ORIGIN + path if code == CATALOGS.default else f"{SITE_ORIGIN}{path}?lang={code}"
            rows.append(Markup('<link rel="alternate" hreflang="{}" href="{}">').format(code, href))
        rows.append(Markup('<link rel="alternate" hreflang="x-default" href="{}">').format(SITE_ORIGIN + path))
    return Markup("\n    ").join(rows)


def register(app: Any) -> None:
    """Expose the template helpers on a Flask app's Jinja environment."""

    def page_text(key: str, **values: Any) -> Markup:
        # Pages render in English and the browser swaps the language
        # (static/js/topbar_shared.js); a per-request language comes later.
        return escape(translate(CATALOGS.default, key, **values))

    app.jinja_env.globals.update(
        _=page_text,
        lang_attrs=lang_attrs,
        aria_attrs=aria_attrs,
        html_lang=html_lang,
        html_dir=html_dir,
        placeholder_attrs=placeholder_attrs,
        name_attrs=name_attrs,
        html_lang_attrs=html_lang_attrs,
        meta_text=meta_text,
        locale_head=locale_head,
        i18n_client_catalog=lambda with_strings=True, default_elsewhere=False: (
            page_client_catalog(request_lang(), default_elsewhere) if with_strings else _LANGUAGE_LIST),
        i18n_head_languages=lambda: {code: CATALOGS.locales[code].dir for code in CATALOGS.enabled},
        i18n_keyed_page=keyed_page,
        i18n_inline_codes=inline_codes,
        i18n_head_catalogs=lambda: {code: CATALOGS.catalog_versions[code] for code in CATALOGS.enabled if code not in inline_codes()},
        locales=[CATALOGS.locales[code] for code in CATALOGS.enabled],
    )
