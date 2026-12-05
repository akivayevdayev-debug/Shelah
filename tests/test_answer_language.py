"""The AI answer follows the page's language (backend/answer_language.py):
the request value is normalized, the prompt names the language and asks for
the answer in it, the rendered answer gets that language's headings, and the
chat panel knows each language's Sources label."""

import json
import re
from pathlib import Path

import pytest

from backend import answer_language, claude

ROOT = Path(__file__).resolve().parent.parent
OTHER_LANGUAGES = ("es", "ru", "fr", "de", "ar")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("es", "es"), (" RU ", "ru"), ("fr-FR", "fr"), ("de_AT", "de"), ("ar", "ar"),
        ("he", "he"), ("en", "en"), ("pt", "en"), ("", "en"), (None, "en"), (7, "en"),
    ],
)
def test_normalize(value, expected):
    assert answer_language.normalize(value) == expected


def test_name_is_the_english_name_and_unknown_is_english():
    assert answer_language.name("es") == "Spanish"
    assert answer_language.name("ar") == "Arabic"
    assert answer_language.name("xx") == "English"


def test_every_enabled_site_language_is_an_answer_language():
    meta = json.loads((ROOT / "locales" / "meta.json").read_text(encoding="utf-8"))
    enabled = {locale["code"] for locale in meta["locales"] if locale.get("enabled")}
    assert enabled == set(answer_language.NAMES)


def _language_section(prompt: str) -> str:
    start = prompt.index("3. Answer language requested:")
    return prompt[start:prompt.index("\n4. ", start)]


@pytest.mark.parametrize("code", OTHER_LANGUAGES)
def test_prompt_asks_for_the_answer_in_the_site_language(code):
    language = answer_language.name(code)
    section = _language_section(claude.build_prompt("Can I cook on Shabbat?", [], None, answer_language=code))

    assert section.startswith(f"3. Answer language requested: {language}.")
    assert f"entirely in natural {language}" in section
    # Source references still stay in their English Sefaria form, so they link
    # and become chips.
    assert "keep each `sources` reference in its English Sefaria form" in section


@pytest.mark.parametrize(("code", "language"), [("en", "English"), ("he", "Hebrew"), ("pt", "English")])
def test_english_and_hebrew_prompts_have_no_other_language_bullet(code, language):
    section = _language_section(claude.build_prompt("Can I cook on Shabbat?", [], None, answer_language=code))

    assert section.startswith(f"3. Answer language requested: {language}.\n    - If Hebrew is requested")
    assert "entirely in natural" not in section


def test_rendered_answer_uses_the_language_headings():
    structured = {
        "ruling": "Está prohibido.[1]",
        "summary": "No se cocina en Shabat.",
        "practical_steps": ["Cocine antes de Shabat."],
        "sources": ["Shabbat 73b — las labores"],
        "is_prohibited": True,
    }
    text = claude.render_structured_markdown(structured, answer_language="es")

    assert "## Respuesta directa" in text
    assert "## Qué hacer" in text
    assert "**Fuentes**" in text
    assert "Shabbat 73b — las labores" in text


def test_unknown_language_renders_english_headings():
    text = claude.render_structured_markdown(
        {"ruling": "Forbidden.", "practical_steps": ["Cook before."], "summary": "No."}, answer_language="pt")

    assert "## Direct Answer" in text


def test_every_answer_language_has_headings_with_the_same_keys():
    keys = set(claude._MARKDOWN_LABELS["en"])
    assert set(claude._MARKDOWN_LABELS) == set(answer_language.NAMES)
    for labels in claude._MARKDOWN_LABELS.values():
        assert set(labels) == keys


def test_chat_panel_knows_every_sources_label():
    js = (ROOT / "static" / "js" / "citation-markers.js").read_text(encoding="utf-8")
    known = set(re.findall(r'"([^"]+)"', re.search(r"const SOURCES_LABELS = new Set\(\[(.*?)\]\)", js).group(1)))
    for labels in claude._MARKDOWN_LABELS.values():
        label = re.sub(r"[*_:]", "", labels["sources_label"]).strip().lower()
        assert label in known, label


def test_condensed_history_drops_the_language_scaffolding():
    """An earlier Spanish answer goes back to the model without its headings
    or its Sources list, as English and Hebrew answers do."""
    rendered = claude.render_structured_markdown(
        {
            "ruling": "Está prohibido.",
            "summary": "Resumen breve.",
            "practical_steps": ["Cocine antes."],
            "sources": ["Shabbat 73b — las labores"],
        },
        answer_language="es",
    )
    text, cited = claude._condense_assistant_answer(rendered)

    assert "Respuesta directa" not in text
    assert "Qué hacer" not in text
    assert "Fuentes" not in text
    assert "Está prohibido." in text
    assert cited and cited[0].startswith("Shabbat 73b")
