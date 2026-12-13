"""
A bare text page for the bulk crawlers that drove the site over Vercel's
free Fast Origin Transfer allowance (December 2026).

A normal ``/text/<ref>`` page is ~140 KB gzipped: the app shell, the
critical CSS, the language catalog and the SSR payload ride along with the
verses. A crawler that only reads text needs none of that. For the user
agents in ``LITE_CRAWLERS`` the route sends this page instead: the same
verses (Hebrew and English, through text_ssr's sanitizer), the same title,
description, canonical and JSON-LD, prev/next links so the crawl can carry
on, and the licence attribution the texts require. It is ~10 KB gzipped.

It is marked ``private, no-store`` so Vercel's CDN never keeps it and a
browser can never be handed the bare page from the edge. A crawler that
hits a page the edge already holds gets the full cached page, which costs
no origin transfer at all.

Search engines (Googlebot, Bingbot, ...) are deliberately not in the list:
they get the same page as visitors.
"""

from html import escape

from flask import render_template_string
from markupsafe import Markup

from backend import page_meta, text_ssr

LITE_CRAWLERS = (
    "ClaudeBot",
    "AhrefsBot",
    "GPTBot",
    "CCBot",
    "Bytespider",
    "PerplexityBot",
    "Amazonbot",
    "meta-externalagent",
)

LITE_CACHE_CONTROL = "private, no-store"


def wants_lite(user_agent):
    """Whether ``user_agent`` is one of the bulk crawlers served the bare page."""
    agent = (user_agent or "").lower()
    return any(name.lower() in agent for name in LITE_CRAWLERS)


def _verse(line, index):
    he = text_ssr._clean_line(line.get("he")) if text_ssr._plain_text(line.get("he")) else ""
    en = text_ssr._clean_line(line.get("en")) if text_ssr._plain_text(line.get("en")) else ""
    label = escape(text_ssr._segment_label(line.get("segment"), index))
    parts = [f"<b>{label}</b>"]
    if he:
        parts.append(f'<span lang="he" dir="rtl">{he}</span>')
    if en:
        parts.append(f"<span>{en}</span>")
    return "<p>" + "<br>".join(parts) + "</p>"


def _link(ref, label):
    if not ref:
        return ""
    return f'<a href="{escape(page_meta.text_path(ref), quote=True)}" rel="{label}">{escape(ref)}</a>'


_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{{ meta.title }}</title>
<meta name="description" content="{{ meta.description }}">
{% if meta.canonical %}<link rel="canonical" href="{{ meta.canonical }}">{% endif %}
{% for block in meta.jsonld or () %}<script type="application/ld+json">{{ block|tojson }}</script>
{% endfor %}</head><body>
<h1>{{ title }}</h1>
{{ verses }}
<nav>{{ prev_link }} {{ next_link }}</nav>
<footer><p>Text versions: {{ versions }}. Sources and licences: <a href="/licenses">shelah.org/licenses</a>.</p></footer>
</body></html>"""


def _versions(payload):
    chosen = payload.get("versions") or {}
    names = [
        str((chosen.get(lang) or {}).get("title") or "").strip()
        for lang in ("he", "en")
    ]
    return ", ".join(name for name in names if name) or "Sefaria"


def page(rendered, meta):
    """The bare page for a successful text_ssr.build result."""
    payload = rendered["payload"]
    lines = payload.get("lines") or []
    verses = Markup("".join(_verse(line, i) for i, line in enumerate(lines)))  # nosec B704 - _clean_line escapes every line
    return render_template_string(
        _PAGE,
        meta=meta,
        title=rendered["title"],
        verses=verses,
        prev_link=Markup(_link(payload.get("prev"), "prev")),  # nosec B704 - _link escapes the ref
        next_link=Markup(_link(payload.get("next"), "next")),  # nosec B704 - _link escapes the ref
        versions=_versions(payload),
    )
