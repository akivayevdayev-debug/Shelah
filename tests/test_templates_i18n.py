"""Per-language head texts, glossary translations and prayer notes (templates agent work)."""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LANGS = ("he", "es", "ru", "fr", "de", "ar")


def test_every_glossary_term_has_a_definition_in_every_other_language():
    entries = json.loads((ROOT / "static/data/glossary.json").read_text(encoding="utf-8"))
    translations = json.loads((ROOT / "static/data/glossary_i18n.json").read_text(encoding="utf-8"))
    assert {e["term_en"] for e in entries} == set(translations)
    for term, by_lang in translations.items():
        assert set(by_lang) == set(LANGS), term
        assert all(text.strip() for text in by_lang.values()), term


def test_glossary_page_carries_each_definition_per_language(test_client):
    html = test_client.get("/glossary").get_data(as_text=True)
    assert 'data-fr="Le volume d&#39;une olive' in html
    assert 'data-he="נפח של זית' in html


@pytest.mark.parametrize("path", ["/about", "/help", "/glossary", "/tanakh", "/parasha", "/parasha/shemot", "/terms", "/privacy", "/nope"])
def test_static_pages_title_and_description_follow_the_language_switch(test_client, path):
    html = test_client.get(path).get_data(as_text=True)
    assert "<title data-en=" in html and ' data-fr="' in html and ' data-ar="' in html
    assert 'name="description"' in html and "data-aria-fr=" in html


def test_topbar_theme_and_profile_labels_are_translated_on_static_pages(test_client):
    html = test_client.get("/about").get_data(as_text=True)
    assert 'id="themeLabelDark"' in html and 'data-fr="Passer en mode sombre"' in html
    assert 'data-aria-ar="الانتقال إلى الرئيسية"' in html


def test_prayer_preview_note_is_written_in_the_requested_language(test_client, monkeypatch):
    import backend.sefaria_library as sefaria

    monkeypatch.setattr(sefaria, "get_text", lambda ref: {"he": ["שלום"], "en": [], "lines": [{"he": "שלום", "en": ""}]})
    body = test_client.get("/api/prayer/Weekday Shacharit?lang=fr").get_json()
    assert "hébreu" in body["content"]["en"]
    assert "Preview available in Hebrew" in test_client.get("/api/prayer/Weekday Shacharit").get_json()["content"]["en"]


def test_glossary_terms_have_a_native_script_form_in_russian_and_arabic():
    entries = json.loads((ROOT / "static/data/glossary.json").read_text(encoding="utf-8"))
    scripts = json.loads((ROOT / "static/data/glossary_terms_i18n.json").read_text(encoding="utf-8"))
    assert set(scripts) == {e["term_en"] for e in entries}
    for term, by_lang in scripts.items():
        assert set(by_lang) == {"ru", "ar"}, term


def test_glossary_page_shows_the_term_in_russian_and_arabic_script(test_client):
    html = test_client.get("/glossary").get_data(as_text=True)
    assert 'data-ru="Галаха (Halacha)"' in html
    assert 'data-ar="الهالاخاه (Halacha)"' in html
