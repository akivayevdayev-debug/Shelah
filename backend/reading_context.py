"""What the reader has open when they ask: the AI sees that passage.

The page sends only a reference (``Deuteronomy 5:17``, ``Berakhot 2a``, the
verse the reader tapped or the chapter on screen). The text itself is loaded
here from the library, never taken from the request, and goes in first among
the sources, with a line in the request context saying the reader is looking
at it, so "this pasuk", "here" or "what does this mean?" resolve to it.

Both /ask paths use it: the ASGI route (asgi.py) and a signed-in
conversation (backend/routes_conversations.py).
"""
from __future__ import annotations

import re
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


def _flat_text(source: dict[str, Any], use_hebrew: bool) -> str:
    parts = []
    for line in source.get("lines") or []:
        if not isinstance(line, dict):
            continue
        first, second = ("he", "en") if use_hebrew else ("en", "he")
        text = str(line.get(first) or line.get(second) or "").strip()
        if text:
            parts.append(text)
    text = " ".join(parts)
    return text if len(text) <= MAX_PASSAGE_CHARS else text[:MAX_PASSAGE_CHARS].rsplit(" ", 1)[0] + " …"


def apply(ctx: dict[str, Any], ref: str, source: Optional[dict[str, Any]], answer_language: str) -> None:
    """Put the open passage into an /ask context dict, in place."""
    shown = str((source or {}).get("ref") or ref)
    note = (f"{shown} is open in the Sh'elah reader right now. When the question says "
            "\"this\", \"here\", \"this verse/pasuk/line/mishnah/daf\" or asks what it means, "
            "it is about this passage; answer about it and cite it.")
    tool_context = ctx.get("tool_context")
    if not isinstance(tool_context, dict):
        tool_context = {}
        ctx["tool_context"] = tool_context
    tool_context[CONTEXT_KEY] = note
    if source is None:
        return
    use_hebrew = str(answer_language or "").strip().lower() == "he"
    entry = {"ref": shown, "text": _flat_text(source, use_hebrew)}
    flat = [s for s in (ctx.get("flat_sources_for_ai") or [])
            if not (isinstance(s, dict) and s.get("ref") == shown)]
    ctx["flat_sources_for_ai"] = [entry, *flat]
    primary = [s for s in (ctx.get("primary_sources") or [])
               if not (isinstance(s, dict) and s.get("ref") == shown)]
    ctx["primary_sources"] = [source, *primary]
    ctx["has_primary_sources"] = True
    # A passage is a primary source: no tertiary web context instead of it.
    if ctx.get("use_tertiary_web_context"):
        ctx["use_tertiary_web_context"] = False
        ctx["wiki_context_for_ai"] = []
