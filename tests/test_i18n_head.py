"""Server-rendered <html lang/dir>, hreflang alternates and og:locale."""
import re

import pytest


@pytest.fixture()
def client():
    import app as app_module

    return app_module.app.test_client()


@pytest.mark.parametrize("path", ["/help", "/about", "/privacy", "/"])
def test_lang_param_sets_html_lang_and_dir(client, path):
    html = client.get(f"{path}?lang=ar").get_data(as_text=True)
    assert re.search(r'<html lang="ar" dir="rtl"', html)
    assert 'og:locale" content="ar_AR"' in html
    assert client.get(path).get_data(as_text=True).count('<html lang="en" dir="ltr"') == 1


def test_static_page_og_follows_language_and_canonical_is_unchanged(client):
    html = client.get("/help?lang=de").get_data(as_text=True)
    assert 'og:title" content="Hilfe' in html
    assert '<link rel="canonical" href="https://shelah.org/help">' in html
    assert '<link rel="alternate" hreflang="fr" href="https://shelah.org/help?lang=fr">' in html
    assert 'hreflang="x-default" href="https://shelah.org/help"' in html


def test_unknown_lang_falls_back_to_english(client):
    html = client.get("/help?lang=xx").get_data(as_text=True)
    assert '<html lang="en" dir="ltr">' in html
