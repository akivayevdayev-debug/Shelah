"""The daily parasha: its data, its pages and the home page's share of it."""

import re

import pytest

from backend import i18n, parasha_daily, routes_calendar

DAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "shabbat"]


def test_every_entry_has_seven_full_days():
    entries = parasha_daily.entries()
    assert len({e["slug"] for e in entries}) == len(entries) > 50
    for entry in entries:
        assert [d["day"] for d in entry["days"]] == DAYS, entry["slug"]
        for day in entry["days"]:
            assert all(day[key] for key in ("ref", "he", "en", "message", "body", "takeaway")), (entry["slug"], day["day"])


@pytest.mark.parametrize("ref, slugs", [
    ("Exodus 1:1-6:1", ["shemot"]),
    ("Exodus 35:1-40:38", ["vayakhel", "pekudei"]),
    ("Genesis 47:28-50:26", []),  # Vayechi has no entry here
    ("Isaiah 40:1-26", []),
    ("", []),
    (None, []),
])
def test_the_week_is_matched_by_its_reading(ref, slugs):
    assert [e["slug"] for e in parasha_daily.for_reading(ref)] == slugs


def test_neighbours_stop_at_both_ends_of_the_torah():
    entries = parasha_daily.entries()
    assert parasha_daily.neighbours(entries[0]["slug"]) == (None, entries[1])
    assert parasha_daily.neighbours(entries[-1]["slug"]) == (entries[-2], None)


def test_rich_text_escapes_everything_but_bold_and_italic():
    assert parasha_daily.rich("**Rashi** *on* <b>x</b>") == "<strong>Rashi</strong> <em>on</em> &lt;b&gt;x&lt;/b&gt;"


def test_a_missing_or_broken_data_file_leaves_the_site_without_entries(monkeypatch, tmp_path):
    broken = tmp_path / "x.json"
    parasha_daily.entries.cache_clear()
    try:
        monkeypatch.setattr(parasha_daily, "_DATA", broken)
        assert parasha_daily.entries() == ()
        parasha_daily.entries.cache_clear()
        broken.write_text("{not json", encoding="utf-8")
        assert parasha_daily.entries() == ()
    finally:
        parasha_daily.entries.cache_clear()


def test_the_hub_links_every_parasha(test_client):
    html = test_client.get("/parasha").get_data(as_text=True)
    linked = set(re.findall(r'href="/parasha/([a-z-]+)"', html))
    assert linked == {e["slug"] for e in parasha_daily.entries()}


def test_a_parasha_page_shows_its_seven_days(test_client):
    html = test_client.get("/parasha/shemot").get_data(as_text=True)
    assert re.findall(r'<h2 id="([a-z]+)"', html)[:7] == DAYS
    assert '<link rel="canonical" href="https://shelah.org/parasha/shemot"' in html
    for day in parasha_daily.find("shemot")["days"]:
        assert day["he"] in html


def test_day_names_exist_in_every_language():
    for code in i18n.CATALOGS.enabled:
        for day in DAYS:
            assert i18n.CATALOGS.lookup(code, f"parasha.{day}"), (code, day)
            assert i18n.CATALOGS.lookup(code, f"parasha.aliyah_{day}"), (code, day)


def test_an_unknown_parasha_is_a_404(test_client):
    assert test_client.get("/parasha/nope").status_code == 404


@pytest.mark.parametrize("ref, paths", [
    ("Exodus 1:1-6:1", ["/parasha/shemot"]),
    ("Genesis 47:28-50:26", []),
])
def test_the_weekly_endpoint_carries_the_daily_verses(test_client, monkeypatch, ref, paths):
    monkeypatch.setattr(routes_calendar, "_parasha_from_sefaria_calendar", lambda data: {"title": "x", "ref": ref})
    monkeypatch.setattr("backend.sefaria_library._cached_get", lambda *a, **k: {})
    daily = test_client.get("/api/parasha").get_json()["daily"]
    assert [d["path"] for d in daily] == paths
    assert all([day["day"] for day in d["days"]] == DAYS for d in daily)
