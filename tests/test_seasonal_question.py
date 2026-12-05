"""The seasonal "question to start with": which occasion a date picks (holiday
or fast within the week, else the coming Shabbat's parashah), its text in each
language, and GET /api/suggestions/seasonal."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

import backend.seasonal_question as sq
from backend import i18n
from backend.cache_policy import CACHE_TIER_DATED, classify_cache_tier

LOCALES = Path(__file__).resolve().parent.parent / "locales"


def test_a_holiday_within_the_week_wins_over_the_parashah():
    # Chanukah 5787 starts the evening of 4 Dec 2026 (pyluach's first day: 5 Dec).
    found = sq.occasion(date(2026, 12, 1))
    assert (found["kind"], found["key"], found["date"]) == ("holiday", "chanukah", "2026-12-05")


def test_a_holiday_in_progress_is_today():
    assert sq.occasion(date(2026, 12, 8))["date"] == "2026-12-08"


def test_fasts_are_holidays_too():
    assert sq.occasion(date(2026, 12, 15))["key"] == "fast_tevet"  # 10 Tevet: 20 Dec 2026


def test_a_quiet_week_asks_about_the_coming_shabbat_parashah():
    found = sq.occasion(date(2026, 11, 23))  # Monday; Shabbat 28 Nov reads Vayishlach
    assert found == {"kind": "parasha", "key": "parasha", "indices": [7], "date": "2026-11-28"}


def test_on_shabbat_itself_it_is_today_s_portion():
    found = sq.occasion(date(2026, 11, 21))  # Vayetze; no holiday within the week
    assert (found["date"], found["indices"]) == ("2026-11-21", [6])


def test_a_joined_portion_reads_as_one_name():
    # Find a Shabbat with two portions read together and no holiday nearby.
    day = date(2027, 1, 1)
    for _ in range(400):
        found = sq.occasion(day)
        if found and found["kind"] == "parasha" and len(found["indices"]) == 2:
            break
        day += timedelta(days=7)
    else:
        pytest.fail("no joined portion found in a year")
    first, second = (sq.PARASHOT[i][0] for i in found["indices"])
    assert sq.parasha_name(found["indices"], "en") == f"{first}-{second}"


def test_israel_and_the_diaspora_can_differ():
    # The 8th day of Pesach 5787 is a festival only outside Israel, so the
    # following Shabbat's portion can differ for a while after it.
    seen = set()
    day = date(2027, 4, 24)
    for _ in range(12):
        seen.add((
            json.dumps(sq.occasion(day, israel=False)),
            json.dumps(sq.occasion(day, israel=True)),
        ))
        day += timedelta(days=7)
    assert any(a != b for a, b in seen)


def test_every_pyluach_holiday_we_name_has_text_in_every_language():
    keys = set(sq.HOLIDAY_KEYS.values()) | {"parasha"}
    for folder in LOCALES.iterdir():
        if not folder.is_dir():
            continue
        catalog = json.loads((folder / "seasonal.json").read_text(encoding="utf-8"))
        assert set(catalog) == keys, folder.name
        assert "{name}" in catalog["parasha"], folder.name
        assert all(0 < len(text) <= 110 for text in catalog.values()), folder.name


def test_the_parashah_is_named_in_the_reader_s_spelling():
    assert sq.parasha_name([8], "en") == "Vayeshev"
    assert sq.parasha_name([8], "he") == "וישב"
    assert len(sq.PARASHOT) == 54


def test_question_text_in_english_and_hebrew():
    en = sq.question(date(2026, 12, 1), "en")
    assert en == {
        "question": "How do we light Chanukah candles, and which blessings do we say?",
        "kind": "holiday", "key": "chanukah", "date": "2026-12-05",
    }
    he = sq.question(date(2026, 11, 23), "he")
    assert he["question"] == i18n.translate("he", "seasonal.parasha", name="וישלח")


# ── GET /api/suggestions/seasonal ────────────────────────────────────────────

def test_the_route_is_public_and_follows_the_reader_s_date(test_client):
    today = datetime.now(timezone.utc).date()
    response = test_client.get(f"/api/suggestions/seasonal?date={today.isoformat()}&lang=he&il=1")
    assert response.status_code == 200
    body = response.get_json()
    assert (body["day"], body["lang"], body["il"]) == (today.isoformat(), "he", True)
    assert body["item"] == sq.question(today, "he", True)


def test_a_far_off_or_broken_date_falls_back_to_the_server_s_day(test_client):
    today = datetime.now(timezone.utc).date().isoformat()
    for raw in ("1999-01-01", "not-a-date", ""):
        body = test_client.get(f"/api/suggestions/seasonal?date={raw}&lang=xx").get_json()
        assert body["day"] == today
        assert body["lang"] == "en"


def test_the_route_is_cached_for_the_hour():
    assert classify_cache_tier("GET", "/api/suggestions/seasonal") == CACHE_TIER_DATED
