"""get_daily_study() reads Sefaria's /api/calendars. Recorded-shape data only,
never the network: the title strings below are the ones Sefaria sends."""

import pytest

from backend import sefaria


def _item(title, display, ref, he=""):
    return {"title": {"en": title, "he": ""}, "displayValue": {"en": display, "he": he}, "ref": ref}


CALENDAR = {
    "calendar_items": [
        _item("Parashat Hashavua", "Vayeshev", "Genesis 37:1-40:23"),
        _item("Daf Yomi", "Berakhot 5", "Berakhot 5", "ברכות ה"),
        _item("Daily Mishnah", "Pesachim 3:1-2", "Mishnah Pesachim 3:1-2", "פסחים ג"),
        _item("Daily Rambam (3 Chapters)", "Sanhedrin 1-3", "Mishneh Torah, Sanhedrin and the Penalties Within Their Jurisdiction 1-3"),
        _item("Daily Rambam", "Sanhedrin 1", "Mishneh Torah, Sanhedrin and the Penalties Within Their Jurisdiction 1", "סנהדרין א"),
        _item("Yerushalmi Yomi", "Berakhot 1", "Jerusalem Talmud Berakhot 1"),
    ]
}


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


@pytest.fixture
def study(monkeypatch):
    cache = {}
    monkeypatch.setattr(sefaria._DAILY_STUDY_CACHE, "get", lambda key: cache.get(key))
    monkeypatch.setattr(sefaria._DAILY_STUDY_CACHE, "set", lambda key, value: cache.__setitem__(key, value))

    def run(payload):
        monkeypatch.setattr(sefaria._HTTP, "get", lambda *a, **k: _Response(payload))
        cache.clear()
        return sefaria.get_daily_study()

    return run


def test_daily_mishnah_fills_the_mishnah_row(study):
    info = study(CALENDAR)
    assert info["mishnah_yomi"]["ref"] == "Mishnah Pesachim 3:1-2"
    assert info["mishnah_yomi"]["title"] == "Pesachim 3:1-2"


def test_one_chapter_rambam_is_not_overwritten_by_the_three_chapter_one(study):
    info = study(CALENDAR)
    assert info["rambam"]["title"] == "Sanhedrin 1"
    assert info["rambam"]["title_he"] == "סנהדרין א"
    assert info["rambam_3"]["title"] == "Sanhedrin 1-3"


def test_order_in_the_feed_does_not_matter(study):
    reversed_feed = {"calendar_items": list(reversed(CALENDAR["calendar_items"]))}
    info = study(reversed_feed)
    assert info["rambam"]["title"] == "Sanhedrin 1"
    assert info["rambam_3"]["title"] == "Sanhedrin 1-3"


def test_daf_yomi_ignores_other_schedules(study):
    info = study(CALENDAR)
    assert info["daf_yomi"]["ref"] == "Berakhot 5"


def test_missing_schedules_stay_none(study):
    info = study({"calendar_items": [_item("Daf Yomi", "Berakhot 5", "Berakhot 5")]})
    assert info["rambam"] is None and info["rambam_3"] is None and info["mishnah_yomi"] is None


def test_old_mishnah_yomi_title_still_matches():
    assert sefaria._daily_study_key("Mishnah Yomi") == "mishnah_yomi"
    assert sefaria._daily_study_key("  Daily   Rambam ") == "rambam"
    assert sefaria._daily_study_key("Something else") is None
