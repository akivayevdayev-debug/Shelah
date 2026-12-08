"""
Prayers blueprint for Sh'elah.

Prayer-book listing, previews, and full siddur text routes extracted verbatim
from ``app.py`` (Stage 2 blueprint split). Prayer content is fetched live from
Sefaria refs listed in ``SIDDUR_SECTION_MAP``. Logic is unchanged; only the
route decorator target moved from ``@app.route`` to ``@routes_prayers.route``
and shared helpers/constants are imported from ``app``.
"""

from concurrent.futures import ThreadPoolExecutor
from html import escape as _escape_html
from typing import Any
from urllib.parse import unquote

from flask import Blueprint, jsonify, request

from app import SIDDUR_SECTION_MAP, _get_prayer_refs
from backend import i18n
from backend.logging_setup import submit_with_context

routes_prayers = Blueprint("prayers", __name__)

# Bounded worker pool for fetching per-ref siddur text from Sefaria in
# parallel. Kept deliberately small (not unbounded) because Sefaria applies
# its own upstream rate limiting / Cloudflare blocking (see
# backend/sefaria_library.py's ``_sefaria_block_status``) -- firing 80
# requests at once would be more likely to trip that than to help.
_SIDDUR_TEXT_FETCH_WORKERS = 6


@routes_prayers.route("/api/prayers/list")
def get_prayers_list():
    """Returns all prayer books from Sefaria Liturgy plus legacy quick services.

    The Sefaria index the checked-in siddur is built from is left out: the
    /siddur reader already serves it, typed and sectioned, so listing the
    raw book too would put the same siddur in the menu twice."""
    from backend import siddur_data
    from backend.sefaria_library import get_liturgy_books

    items = []
    toc = siddur_data.get_toc(siddur_data.DEFAULT_RITE) or {}
    seen = {toc["source"]["index"]} if toc.get("source") else set()

    for name in SIDDUR_SECTION_MAP.keys():
        items.append({"name": name, "title": name, "source": "legacy-service"})
        seen.add(name)

    for book in get_liturgy_books(max_items=200):
        title = book.get("title")
        if title and title not in seen:
            items.append({"name": title, "title": title,
                         "source": "sefaria-liturgy"})
            seen.add(title)

    return jsonify(items)


@routes_prayers.route("/api/prayer/<name>")
def get_prayer(name):
    """Returns prayer-book preview content in English and Hebrew."""
    from backend.sefaria_library import get_text

    resolved_name = (unquote(name or "") or "").strip()
    refs = _get_prayer_refs(resolved_name)
    if not refs:
        return jsonify({"error": f"Prayer '{resolved_name}' not found"}), 404

    preview = None
    for ref in refs[:12]:
        data = get_text(ref)
        if "error" not in data and (data.get("he") or data.get("en")):
            preview = data
            break

    if not preview:
        return jsonify({"error": f"Could not load prayer '{resolved_name}' from Sefaria"}), 404

    en_preview = "\n".join([line.get("en", "") for line in preview.get(
        "lines", []) if line.get("en")][:8]).strip()
    he_preview = "\n".join([line.get("he", "") for line in preview.get(
        "lines", []) if line.get("he")][:8]).strip()
    # A client that shows another interface language passes ?lang=; the note
    # that stands in for a missing English text is written in it, with the
    # prayer's own name.
    language = i18n.CATALOGS.normalize(request.args.get("lang"))
    if not en_preview:
        shown_name = i18n.CATALOGS.lookup(language, i18n.NAMES_PREFIX + resolved_name) or resolved_name
        en_preview = i18n.translate(language, "page_meta.prayer_preview_in_hebrew", name=shown_name)
    if not he_preview:
        he_preview = f"תצוגה מקדימה זמינה באנגלית עבור {resolved_name}."

    prayer_data = {
        "en": en_preview,
        "he": he_preview,
    }

    return jsonify({
        "name": resolved_name,
        "title": resolved_name,
        "content": prayer_data,
        "languages": ["en", "he"]
    })


def _fetch_ref_texts_parallel(refs, get_text):
    """Fetch every ref's text in parallel (bounded pool) instead of one at a
    time -- on a cold cache, up to 80 sequential Sefaria round-trips could
    take up to a full minute. Results are mapped back by index so ordering
    matches the original ref order regardless of completion order."""
    results: list[Any] = [None] * len(refs)
    worker_count = min(_SIDDUR_TEXT_FETCH_WORKERS, len(refs))
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        future_to_index = {
            submit_with_context(executor, get_text, ref): idx
            for idx, ref in enumerate(refs)
        }
        for future in future_to_index:
            idx = future_to_index[future]
            try:
                results[idx] = future.result()
            except Exception:
                # Preserve the same per-ref tolerance as the original
                # sequential loop: one ref failing must not fail the batch.
                results[idx] = {"error": "fetch failed"}
    return results


def _combine_prayer_lines(refs, results, language="en"):
    """Concatenate each successfully fetched ref's lines under a section header.

    ``language``: the interface language the client shows; a section's English
    header takes that language's own spelling when the names catalog has one."""
    combined_lines = []
    for ref, data in zip(refs, results):
        data = data or {}
        if "error" not in data and (data.get("he") or data.get("en")):
            section_title = ref.split(", ")[-1] if ", " in ref else ref
            if language != i18n.CATALOGS.default:
                section_title = i18n.CATALOGS.lookup(language, i18n.NAMES_PREFIX + section_title) or section_title
            he_title = data.get("heTitle", section_title)
            # he_title/section_title come from Sefaria's own index metadata,
            # not user input, but are still interpolated into HTML the
            # client renders via innerHTML -- escape defensively so a title
            # containing "<"/">"/quotes can never break out of the <strong>.
            combined_lines.append({
                "he": f"<strong class='text-navy'>{_escape_html(he_title)}</strong>",
                "en": f"<strong class='text-navy'>{_escape_html(section_title)}</strong>",
                "type": "header"
            })
            combined_lines.extend(data.get("lines", []))
    return combined_lines


@routes_prayers.route("/api/siddur/section-refs/<path:prayer_name>", methods=["GET"])
def get_siddur_section_refs(prayer_name):
    """Lightweight ref list for a legacy prayer-service name.

    Kept for old bookmarks and API consumers; the in-app siddur now reads
    /api/siddur/v2 and nothing in the client calls this. Returns the same
    refs /api/siddur/full/<name> would, without fetching every ref's text
    from Sefaria first just to read back .sources.
    """
    resolved_name = (unquote(prayer_name or "") or "").strip()
    refs = _get_prayer_refs(resolved_name)
    if not refs:
        return jsonify({"error": f"No Sefaria mapping for '{resolved_name}'"}), 404

    return jsonify({"prayer": resolved_name, "sources": refs})


@routes_prayers.route("/api/siddur/full/<path:prayer_name>")
def get_siddur_full(prayer_name):
    """Fetch full prayer text from Sefaria for any supported prayer service/book."""
    from backend.sefaria_library import get_text

    resolved_name = (unquote(prayer_name or "") or "").strip()
    refs = _get_prayer_refs(resolved_name)
    if not refs:
        return jsonify({"error": f"No Sefaria mapping for '{resolved_name}'"}), 404

    # The reader's community picks each text's version (backend/text_trust.py);
    # submit_with_context carries it into the worker threads.
    from backend import text_trust
    token = text_trust.use_community(request.args.get("minhag"))
    try:
        results = _fetch_ref_texts_parallel(refs, get_text)
    finally:
        text_trust.reset_community(token)
    combined_lines = _combine_prayer_lines(refs, results, i18n.CATALOGS.normalize(request.args.get("lang")))

    if not combined_lines:
        return jsonify({"error": "Could not fetch prayer text from Sefaria"}), 404

    return jsonify({
        "prayer": resolved_name,
        "lines": combined_lines,
        "sources": refs
    })
