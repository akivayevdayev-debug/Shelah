"""GET /api/i18n/catalog/<code> and the page's inlined catalogs: English plus
the page's own language inline, every other language fetched when shown."""

import json
import re

import pytest

from backend import i18n


@pytest.fixture
def client():
    import app as flask_app

    return flask_app.app.test_client()


def _page_catalog(html):
    block = re.search(r'<script type="application/json" id="i18n-catalog">(.*?)</script>', html, re.S)
    assert block, "no catalog block"
    return json.loads(block.group(1))


def _filled(catalog):
    return sorted(code for code, table in catalog["strings"].items() if table)


def test_the_route_serves_the_languages_client_strings_under_its_hash(client):
    version = i18n.CATALOGS.catalog_versions["he"]
    response = client.get(f"/api/i18n/catalog/he?v={version}")
    assert response.status_code == 200
    body = response.get_json()
    assert body["lang"] == "he"
    assert body["version"] == version
    assert body["strings"] == i18n.CATALOGS.client_strings("he")
    assert body["strings"]
    assert "s-maxage=86400" in response.headers["Cache-Control"]


def test_the_hash_follows_the_text():
    versions = i18n.CATALOGS.catalog_versions
    assert len(set(versions.values())) == len(versions)
    assert all(re.fullmatch(r"[0-9a-f]{12}", v) for v in versions.values())


def test_an_unknown_language_is_a_404_and_is_not_cached(client):
    response = client.get("/api/i18n/catalog/xx")
    assert response.status_code == 404
    assert "no-store" in response.headers["Cache-Control"]


def test_the_home_page_inlines_english_only_by_default(client, monkeypatch):
    # English comes with static/min/js/shell.js (tests/test_min_assets.py); it is
    # written into the page only when that build is stale.
    monkeypatch.setenv("SHELAH_INLINE_PAGE_DATA", "1")
    catalog = _page_catalog(client.get("/").get_data(as_text=True))
    assert _filled(catalog) == ["en"]
    assert catalog["catalog_versions"] == i18n.CATALOGS.catalog_versions


def test_the_home_page_inlines_english_and_its_own_language(client, monkeypatch):
    monkeypatch.setenv("SHELAH_INLINE_PAGE_DATA", "1")
    catalog = _page_catalog(client.get("/?lang=he").get_data(as_text=True))
    assert _filled(catalog) == ["en", "he"]
    assert catalog["strings"]["he"] == i18n.CATALOGS.client_strings("he")


def test_the_page_stays_far_smaller_than_every_language_inlined(client):
    inlined = len(client.get("/").get_data())
    everything = len(json.dumps(i18n.CATALOGS.client_catalog()["strings"], ensure_ascii=False).encode())
    assert everything - len(json.dumps(_page_catalog(client.get("/").get_data(as_text=True))["strings"],
                                       ensure_ascii=False).encode()) > 100_000
    assert inlined > 0


def test_the_legal_pages_still_carry_only_the_language_list():
    assert not any(i18n._LANGUAGE_LIST["strings"].values())


@pytest.mark.parametrize("asked,served", [("he", "he"), ("en", "en"), ("xx", "en"), ("", "en")])
def test_the_names_route_serves_one_languages_table(client, asked, served):
    body = client.get(f"/api/i18n/names?lang={asked}").get_json()
    assert body["lang"] == served and body["version"] == i18n.CATALOGS.names_version
    assert body["names"] == ({} if served == "en" else i18n.CATALOGS.names_for(served))
    assert bool(body["names"]) is (served == "he")
