"""What the reader has open when they ask: the AI sees that passage.

The page sends only a reference (``Deuteronomy 5:17``, ``Berakhot 2a``, the
verse the reader tapped or the chapter on screen). The text itself is loaded
here from the library, never taken from the request, and goes in first among
the sources, with a line in the request context saying the reader is looking
at it, so "this pasuk", "here" or "what does this mean?" resolve to it.

With a single verse (or line of Mishnah or Gemara) open, the first lines of
the best-known commentators on it go in too (Rashi, Ramban, Ibn Ezra ...), so
"what do the commentators say?" has their words to work from.

Words the reader highlighted travel inside the question as a quote,
``❝words❞ question`` (the panel shows them as a quote above the question,
and a saved conversation keeps them). When those words are found in the
loaded passage, the request context also names them; words that are not in
the passage stay only in the question, as the reader's own text.

Both /ask paths use it: the ASGI route (asgi.py) and a signed-in
conversation (backend/routes_conversations.py).
"""
from __future__ import annotations

import concurrent.futures
import re
import unicodedata
from typing import Any, Optional

# Letters of any script (Latin, Hebrew), digits, and the punctuation a library
# reference uses: "Shulchan Arukh, Orach Chayim 1:1", "Bereshit Rabbah 1:1",
# "Mishnah Berakhot 1:1-3", "Rashi on Genesis 1:1:1". Nothing that could carry
# an instruction (no quotes, brackets, newlines) and nothing long.
_REF_RE = re.compile(r"^[\w֐-׿][\w֐-׿ .,:'׳’()-]{0,118}$")
MAX_REF_CHARS = 120
# How much of the passage goes in: a chapter can be long, the rest of the
# prompt (sources, instructions) must still fit.
MAX_PASSAGE_CHARS = 2400
CONTEXT_KEY = "reader_is_viewing"
# Commentators on a single verse: at most this many, each cut to this much,
# fetched together and given this long before the answer goes on without them.
MAX_COMMENTARIES = 3
MAX_COMMENTARY_CHARS = 700
COMMENTARY_WAIT_SECONDS = 3.5
# Most-read first; the first ones the links name are used.
PREFERRED_COMMENTATORS = (
    "Rashi", "Ramban", "Ibn Ezra", "Sforno", "Rashbam", "Or HaChaim", "Radak",
    "Bartenura", "Tosafot", "Rambam", "Tosafot Yom Tov", "Mishnah Berurah",
)
# The quote a question opens with (static/js: READER_QUOTE_OPEN/CLOSE).
QUOTE_OPEN = "\u275d"
QUOTE_CLOSE = "\u275e"
MAX_QUOTE_CHARS = 400
_QUOTE_RE = re.compile("^" + QUOTE_OPEN + "([^" + QUOTE_CLOSE + "]{1,%d})" % MAX_QUOTE_CHARS + QUOTE_CLOSE)
_TAG_RE = re.compile(r"<[^>]{0,200}>")


def clean_ref(raw: Any) -> Optional[str]:
    """The reference if it looks like one, else None (silently: an odd value
    only means the question is answered without page context)."""
    if not isinstance(raw, str) or any(ch in raw for ch in "\r\n\t\x00"):
        return None
    ref = " ".join(raw.split())
    if not ref or len(ref) > MAX_REF_CHARS or not _REF_RE.match(ref):
        return None
    return ref


def load_source(ref: str, engine: Any) -> Optional[dict[str, Any]]:
    """The passage from the library (blocking: call it in a thread), or None
    when it cannot be loaded."""
    try:
        source = engine.get_library_text(ref)
    except Exception:  # pragma: no cover - network/library failure
        return None
    if not isinstance(source, dict) or source.get("unavailable"):
        return None
    lines = source.get("lines")
    if not isinstance(lines, list) or not any(
            isinstance(line, dict) and (line.get("he") or line.get("en")) for line in lines):
        return None
    source.setdefault("ref", ref)
    return source


def _is_single_line(ref: str) -> bool:
    """A verse, a mishnah or a line of a daf ("Genesis 1:1", "Berakhot 2a:3"),
    not a chapter or a range: only those get commentators."""
    return ":" in ref and "-" not in ref.rsplit(":", 1)[-1]


def _commentary_refs(ref: str) -> list[tuple[str, str]]:
    """(commentary ref, commentator name) for the best-known commentators the
    library links to this line, most-read first."""
    from backend import sefaria_library
    try:
        grouped = sefaria_library.get_linked_texts(ref) or {}
    except Exception:  # pragma: no cover - network/library failure
        return []
    found: dict[str, tuple[str, str]] = {}
    for entries in grouped.values() if isinstance(grouped, dict) else []:
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            name = str((entry.get("collectiveTitle") or {}).get("en") or "").strip()
            link_ref = str(entry.get("ref") or "").strip()
            if name in PREFERRED_COMMENTATORS and link_ref and name not in found:
                found[name] = (link_ref, name)
    return [found[name] for name in PREFERRED_COMMENTATORS if name in found][:MAX_COMMENTARIES]


def load_commentaries(ref: str, engine: Any) -> list[dict[str, Any]]:
    """The opening lines of up to MAX_COMMENTARIES commentators on a single
    line (blocking: call it in a thread). Whatever has not arrived within
    COMMENTARY_WAIT_SECONDS is left out."""
    if not _is_single_line(ref):
        return []
    picks = _commentary_refs(ref)
    if not picks:
        return []
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(picks))
    try:
        futures = {pool.submit(engine.get_library_text, c_ref): (c_ref, name) for c_ref, name in picks}
        done, _ = concurrent.futures.wait(futures, timeout=COMMENTARY_WAIT_SECONDS)
        loaded = {}
        for future in done:
            c_ref, name = futures[future]
            try:
                source = future.result()
            except Exception:  # pragma: no cover - network/library failure
                continue
            if isinstance(source, dict) and not source.get("unavailable") and source.get("lines"):
                source.setdefault("ref", c_ref)
                loaded[c_ref] = {"ref": c_ref, "name": name, "source": source}
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return [loaded[c_ref] for c_ref, _ in picks if c_ref in loaded]


def split_quote(question: Any) -> tuple[str, str]:
    """(highlighted words, the rest of the question) for a question that opens
    with ❝words❞, else ("", question)."""
    text = str(question or "")
    match = _QUOTE_RE.match(text)
    if not match:
        return "", text
    return " ".join(match.group(1).split()), text[match.end():].strip()


def _comparable(text: str) -> str:
    """Text reduced for "is this in the passage": no markup, vowel points,
    cantillation or punctuation; one space; case-folded."""
    text = _TAG_RE.sub(" ", str(text or "")).replace("\u05be", " ")
    text = "".join(ch for ch in unicodedata.normalize("NFD", text)
                   if not unicodedata.combining(ch) and not unicodedata.category(ch).startswith("P"))
    return " ".join(text.split()).casefold()


def quote_in_source(quote: str, source: Optional[dict[str, Any]]) -> bool:
    """Whether the highlighted words are in the loaded passage (either language)."""
    wanted = _comparable(quote)
    if not wanted or not isinstance(source, dict):
        return False
    for line in source.get("lines") or []:
        if not isinstance(line, dict):
            continue
        for key in ("he", "en"):
            if wanted in _comparable(line.get(key) or ""):
                return True
    whole = " ".join(_comparable((line or {}).get(key) or "")
                     for line in source.get("lines") or [] if isinstance(line, dict)
                     for key in ("he", "en"))
    return wanted in whole


def _flat_text(source: dict[str, Any], use_hebrew: bool, limit: int = MAX_PASSAGE_CHARS) -> str:
    parts = []
    for line in source.get("lines") or []:
        if not isinstance(line, dict):
            continue
        first, second = ("he", "en") if use_hebrew else ("en", "he")
        text = str(line.get(first) or line.get(second) or "").strip()
        if text:
            parts.append(text)
    text = _TAG_RE.sub("", " ".join(parts))
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


def apply(ctx: dict[str, Any], ref: str, source: Optional[dict[str, Any]], answer_language: str,
          *, question: str = "", commentaries: Optional[list[dict[str, Any]]] = None) -> None:
    """Put the open passage (and its commentators, and the words the reader
    highlighted in it) into an /ask context dict, in place."""
    shown = str((source or {}).get("ref") or ref)
    note = (f"{shown} is open in the Sh'elah reader right now. When the question says "
            "\"this\", \"here\", \"this verse/pasuk/line/mishnah/daf\" or asks what it means, "
            "it is about this passage; answer about it and cite it.")
    quote, _rest = split_quote(question)
    # Only words that are in the library's text are named here: this line is
    # instructions-side context, the reader's own words stay in the question.
    if quote and quote_in_source(quote, source):
        note += (f" The reader highlighted these words in it and the question is about them: "
                 f"\"{quote[:MAX_QUOTE_CHARS]}\".")
    named = [c for c in (commentaries or []) if isinstance(c, dict) and c.get("source")]
    if named:
        note += (" The opening words of " + ", ".join(str(c.get("name")) for c in named)
                 + " on it are among the sources; use them when asked what the commentators say.")
    tool_context = ctx.get("tool_context")
    if not isinstance(tool_context, dict):
        tool_context = {}
        ctx["tool_context"] = tool_context
    tool_context[CONTEXT_KEY] = note
    # The Flask conversation path builds its tool context at call time
    # (app._dispatch_ask_ai_synthesis_call) and reads the note from here.
    ctx[CONTEXT_KEY] = note
    if source is None:
        return
    use_hebrew = str(answer_language or "").strip().lower() == "he"
    entry = {"ref": shown, "text": _flat_text(source, use_hebrew)}
    # asgi.py names the flattened list flat_sources_for_ai, app.py
    # flat_sources_for_claude (and wiki_context_for_ai / _for_claude).
    flat_key = "flat_sources_for_claude" if "flat_sources_for_claude" in ctx else "flat_sources_for_ai"
    wiki_key = "wiki_context_for_claude" if flat_key == "flat_sources_for_claude" else "wiki_context_for_ai"
    flat = [s for s in (ctx.get(flat_key) or [])
            if not (isinstance(s, dict) and s.get("ref") == shown)]
    extra_entries = [{"ref": c["ref"], "text": _flat_text(c["source"], use_hebrew, MAX_COMMENTARY_CHARS)}
                     for c in named]
    extra_refs = {shown, *(c["ref"] for c in named)}
    ctx[flat_key] = [entry, *extra_entries, *(s for s in flat if not (isinstance(s, dict) and s.get("ref") in extra_refs))]
    primary = [s for s in (ctx.get("primary_sources") or [])
               if not (isinstance(s, dict) and s.get("ref") in extra_refs)]
    ctx["primary_sources"] = [source, *(c["source"] for c in named), *primary]
    ctx["has_primary_sources"] = True
    # A passage is a primary source: no tertiary web context instead of it.
    if ctx.get("use_tertiary_web_context"):
        ctx["use_tertiary_web_context"] = False
        ctx[wiki_key] = []
