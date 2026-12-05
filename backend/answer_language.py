"""
The language an AI answer is written in.

The site runs in the languages of locales/meta.json, and an answer follows the
page's language: the client sends it as `language` on `/ask` and on
`POST /api/conversations/<id>/ask`. English and Hebrew have their own wording
throughout the answer pipeline (refusals, fallbacks, the source text the model
reads); every other supported language gets the model's answer in that
language, its own answer headings, and English for those fixed texts.

Kept free of heavy imports: asgi.py and the Flask routes read it on every ask.
"""

from __future__ import annotations

from typing import Any

DEFAULT = "en"

# The code and the English name the prompt uses for it. Same set as the
# enabled locales in locales/meta.json (tests/test_answer_language.py checks).
NAMES: dict[str, str] = {
    "en": "English",
    "he": "Hebrew",
    "es": "Spanish",
    "ru": "Russian",
    "fr": "French",
    "de": "German",
    "ar": "Arabic",
}


def normalize(value: Any) -> str:
    """A supported answer-language code for a request's `language` value:
    case and a region tag ("es-ES", "pt_BR") are ignored, anything unknown
    or missing is English."""
    code = str(value or "").strip().lower().replace("_", "-").split("-", 1)[0]
    return code if code in NAMES else DEFAULT


def name(code: Any) -> str:
    """The English name of an answer language ("Spanish"), for the prompt."""
    return NAMES[normalize(code)]

