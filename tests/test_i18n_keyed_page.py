"""The app page writes its texts in English, Hebrew and its own language only,
each with its key; other languages come with the catalog
(backend/i18n.py inline_codes / _language_data, routes_i18n.get_catalog)."""
import re

import pytest

from app import app as flask_app
from backend import i18n

OTHER = [c for c in i18n.CATALOGS.enabled if c not in ("en", "he")]


@pytest.fixture()
def client():
    return flask_app.test_client()


def _count(html, attr):
    return len(re.findall(r'\s%s="' % attr, html))


@pytest.mark.skipif(not OTHER, reason="needs a third switched-on language")
def test_the_app_page_writes_english_and_hebrew_with_keys(client):
    html = client.get("/").get_data(as_text=True)
    assert 'data-i18n-inline="en he"' in html
    assert _count(html, "data-k") > 100
    keyed = re.findall(r'<[^>]*\sdata-k="[^"]+"[^>]*>', html)
    assert all('data-en="' in tag for tag in keyed)
    for code in OTHER:
        assert "data-k" not in "".join(t for t in keyed if f'data-{code}="' in t)


@pytest.mark.skipif(not OTHER, reason="needs a third switched-on language")
def test_a_lang_link_also_writes_its_own_language(client):
    code = OTHER[0]
    html = client.get(f"/?lang={code}").get_data(as_text=True)
    assert f'data-i18n-inline="en he {code}"' in html or f'data-i18n-inline="{code} en he"' in html \
        or set(re.search(r'data-i18n-inline="([^"]*)"', html).group(1).split()) == {"en", "he", code}
    assert _count(html, f"data-{code}") > 100


@pytest.mark.skipif(not OTHER, reason="needs a third switched-on language")
def test_the_head_preloads_a_saved_language_the_page_did_not_write(client):
    html = client.get("/").get_data(as_text=True)
    head = html[: html.index("</head>")]
    assert "/api/i18n/catalog/" in head
    for code in OTHER:
        assert f'"{code}": "{i18n.CATALOGS.catalog_versions[code]}"' in head


@pytest.mark.skipif(not OTHER, reason="needs a third switched-on language")
def test_pages_without_catalogs_keep_every_language(client):
    html = client.get("/about").get_data(as_text=True)
    assert "data-k=" not in html
    assert _count(html, f"data-{OTHER[0]}") > 0


def test_the_catalog_carries_the_page_texts(client):
    for code in OTHER:
        body = client.get(f"/api/i18n/catalog/{code}?v=x").get_json()
        assert body["page"] == i18n.CATALOGS.page_strings(code)
        assert not set(body["page"]) & set(body["strings"])


def test_a_text_with_values_keeps_every_language():
    with flask_app.test_request_context("/"):
        i18n.keyed_page()
        key = next(k for k, v in i18n.CATALOGS.strings["en"].items() if "{" in v)
        values = {name: "X" for name in re.findall(r"\{(\w+)\}", i18n.CATALOGS.strings["en"][key])}
        markup = str(i18n.lang_attrs(key, **values))
    assert "data-k=" not in markup
    assert 'data-en="' in markup
