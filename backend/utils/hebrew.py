"""Shared Hebrew script detection."""

from __future__ import annotations

import re

# Hebrew letters alef..tav only (no niqqud, cantillation or presentation forms).
HEBREW_RE = re.compile("[א-ת]")
# The whole Hebrew Unicode block U+0590..U+05FF (letters, points, cantillation, punctuation).
HEBREW_BLOCK_RE = re.compile("[֐-׿]")


def contains_hebrew(text) -> bool:
    """True when ``text`` holds at least one Hebrew letter (alef..tav)."""
    return bool(HEBREW_RE.search(str(text or "")))


def is_hebrew(text) -> bool:
    """Alias of :func:`contains_hebrew`: any Hebrew letter counts."""
    return contains_hebrew(text)
