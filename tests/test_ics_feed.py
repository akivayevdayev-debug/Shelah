"""The customisable calendar feed: backend/ics_feed.py, backend/jewish_days.py
and GET /api/calendar/feed.ics (backend/routes_calendar.py)."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from backend import ics_feed, jewish_days

TODAY = date(2027, 3, 1)
NY = {"lat": "40.7128", "lon": "-74.006", "tz": "America/New_York"}
VECTORS = json.loads((Path(__file__).parent / "data" / "calendar_feed_vectors.json").read_text(encoding="utf-8"))


def feed(args: dict, today: date = TODAY) -> str:
    return ics_feed.render_ics(ics_feed.parse_options(args), today)


# ── a strict local reader of RFC 5545 text ──────────────────────────────────

def parse_ics(text: str):
    """Unfolds and validates the structure; returns the VEVENTs as dicts of
    property name -> list of (params, value), with VALARMs under "ALARMS"."""
    assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")
    physical = text[:-2].split("\r\n")
    for line in physical:
        assert len(line.encode("utf-8")) <= 75, line
    logical: list[str] = []
    for line in physical:
        if line.startswith(" "):
            logical[-1] += line[1:]
        else:
            logical.append(line)
    stack: list[str] = []
    events: list[dict] = []
    zones: list[str] = []
    current = None
    alarm = None
    header: dict[str, str] = {}
    for line in logical:
        name, _, value = line.partition(":")
        prop, *params = name.split(";")
        if prop == "BEGIN":
            stack.append(value)
            if value == "VEVENT":
                current = {"ALARMS": []}
            elif value == "VALARM":
                alarm = {}
        elif prop == "END":
            assert stack.pop() == value
            if value == "VEVENT":
                events.append(current)
                current = None
            elif value == "VALARM":
                current["ALARMS"].append(alarm)
                alarm = None
        elif alarm is not None:
            alarm[prop] = value
        elif current is not None:
            current.setdefault(prop, []).append((dict(p.split("=", 1) for p in params), value))
        elif prop == "TZID" and stack[-1] == "VTIMEZONE":
            zones.append(value)
        elif len(stack) == 1:
            header[prop] = value
    assert not stack
    assert logical[0] == "BEGIN:VCALENDAR" and logical[-1] == "END:VCALENDAR"
    return header, zones, events


def events_named(events, fragment):
    return [e for e in events if fragment in e["SUMMARY"][0][1]]


# ── options ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("vector", VECTORS, ids=[v["name"] for v in VECTORS])
def test_shared_vectors_encode_and_parse_back(vector):
    options = ics_feed.options_from_state(vector["state"])
    assert ics_feed.encode_options(options) == vector["query"]
    pairs = dict(part.split("=", 1) for part in vector["query"].split("&"))
    pairs = {k: v.replace("%2B", "+") for k, v in pairs.items()}
    assert ics_feed.parse_options(pairs) == options


def test_unknown_key_is_refused():
    with pytest.raises(ics_feed.FeedOptionError, match="unknown option"):
        ics_feed.parse_options({"x": "1"})


@pytest.mark.parametrize("args", [
    {"lat": "91", "lon": "0", "c": "18"}, {"lat": "nan", "lon": "0"}, {"lat": "40"},
    {**NY, "c": "0"}, {**NY, "c": "91"}, {**NY, "hm": "121"}, {**NY, "r": "121"}, {"h": "MM"}, {"h": "X"},
    {"s": "Z"}, {"z": "zz"}, {**NY, "z": "sr,sr"}, {"lg": "xx"}, {"wb": "61"}, {"wf": "29"}, {"wf": "457"},
    {"il": "yes"}, {"tz": "Nowhere/Land", "lat": "1", "lon": "1"}, {"tz": "../etc", "lat": "1", "lon": "1"},
    {"c": "18"}, {"z": "sr"}, {"hm": "t"}, {**NY, "zr": "1", "h": "M"}, {"p": "x" * 300},
])
def test_bad_values_are_refused(args):
    with pytest.raises(ics_feed.FeedOptionError):
        ics_feed.parse_options(args)


def test_no_content_keys_gives_the_defaults():
    options = ics_feed.parse_options(NY)
    assert options.holidays == "MNRFS" and options.parasha and options.candles == 18 and options.havdalah == "t"
    assert ics_feed.parse_options({}).candles is None  # no place, no timed items


def test_jerusalem_default_candle_minutes():
    assert ics_feed.parse_options({"lat": "31.78", "lon": "35.22", "c": "d"}).candles == 40
    assert ics_feed.parse_options({"lat": "40.7", "lon": "-74", "c": "d"}).candles == 18


def test_canonical_encoding_is_order_independent():
    a = ics_feed.parse_options({"h": "SM", "p": "1", "o": "1"})
    b = ics_feed.parse_options({"o": "1", "p": "1", "h": "MS"})
    assert ics_feed.encode_options(a) == ics_feed.encode_options(b) == "h=MS&p=1&o=1"


# ── text rules ──────────────────────────────────────────────────────────────

def test_fold_line_never_splits_a_character_and_stays_in_75_octets():
    line = "SUMMARY:" + "שלום, " * 40
    folded = ics_feed.fold_line(line)
    parts = folded.split("\r\n")
    assert all(len(p.encode()) <= 75 for p in parts) and len(parts) > 1
    assert "".join([parts[0], *[p[1:] for p in parts[1:]]]) == line


def test_escape_text():
    text = "a,b;c" + chr(92) + "d" + chr(10) + "e"
    assert ics_feed.escape_text(text) == "a" + chr(92) + ",b" + chr(92) + ";c" + chr(92) * 2 + "d" + chr(92) + "ne"


# ── the feed ────────────────────────────────────────────────────────────────

def test_feed_is_valid_and_carries_the_headers():
    header, zones, events = parse_ics(feed({**NY, "h": "MNORFS", "c": "18", "hm": "t", "p": "1", "z": "sr,ss"}))
    assert header["VERSION"] == "2.0" and header["METHOD"] == "PUBLISH" and header["X-PUBLISHED-TTL"] == "P1D"
    assert header["X-WR-CALNAME"] and header["X-WR-TIMEZONE"] == "America/New_York"
    assert zones == ["America/New_York"]
    uids = [e["UID"][0][1] for e in events]
    assert len(uids) == len(set(uids))
    for event in events:
        assert event["DTSTAMP"][0][1] == "20270301T000000Z"
        if "TZID" in event["DTSTART"][0][0]:
            assert event["DTSTART"][0][0]["TZID"] == "America/New_York"
    text = feed({"h": "M"})
    assert "REFRESH-INTERVAL;VALUE=DURATION:P1D" in text


def test_uids_are_stable_across_generations_and_days():
    args = {**NY, "h": "MNORFS", "c": "18", "hm": "t", "p": "1", "d": "1", "o": "1", "s": "DM", "z": "sr,tz"}
    first = [e["UID"][0][1] for e in parse_ics(feed(args))[2]]
    again = [e["UID"][0][1] for e in parse_ics(feed(args))[2]]
    assert first == again
    later = {e["UID"][0][1] for e in parse_ics(feed(args, TODAY + timedelta(days=1)))[2]}
    overlap = set(first) & later
    assert len(overlap) > len(first) * 0.9  # a rolling window keeps the same ids


def test_uids_ignore_language_and_candle_minutes_so_updates_replace():
    base = {**NY, "h": "M", "c": "18", "p": "1"}
    other = {**NY, "h": "M", "c": "25", "p": "1", "lg": "fr"}
    assert [e["UID"][0][1] for e in parse_ics(feed(base))[2]] == [e["UID"][0][1] for e in parse_ics(feed(other))[2]]


def test_window_bounds():
    _, _, events = parse_ics(feed({"d": "1", "wb": "5", "wf": "30"}))
    days = sorted(e["DTSTART"][0][1] for e in events)
    assert days[0] == "20270224" and days[-1] == "20270331" and len(days) == 36
    _, _, default = parse_ics(feed({"d": "1"}))
    assert len(default) == 30 + 456 + 1


@pytest.mark.parametrize("letter, expected, absent", [
    ("M", "Pesach I", "Purim"),
    ("N", "Purim", "Pesach I"),
    ("O", "Yom HaZikaron", "Purim"),
    ("R", "Rosh Chodesh", "Purim"),
    ("F", "Fast of Esther", "Purim"),
    ("S", "Shabbat Zachor", "Purim"),
])
def test_each_holiday_family_appears_alone(letter, expected, absent):
    _, _, events = parse_ics(feed({"h": letter, "wf": "180"}))
    titles = " | ".join(e["SUMMARY"][0][1] for e in events)
    assert expected in titles
    if absent != "Purim" or letter != "N":
        assert not any(t == absent or t.startswith(absent + " ") for t in titles.split(" | "))


def test_diaspora_and_israel_festival_days_differ():
    diaspora = " ".join(e["SUMMARY"][0][1] for e in parse_ics(feed({"h": "M", "wf": "120"}))[2])
    israel = " ".join(e["SUMMARY"][0][1] for e in parse_ics(feed({"h": "M", "il": "1", "wf": "120"}))[2])
    assert "Pesach II" in diaspora and "Pesach VIII" in diaspora
    assert "Pesach II" not in israel and "Pesach VIII" not in israel


def test_each_option_family_appears_and_disappears():
    def titles(args):
        return " | ".join(e["SUMMARY"][0][1] for e in parse_ics(feed(args))[2])

    assert "Parashat" in titles({"p": "1", "wf": "30"}) and "Parashat" not in titles({"d": "1", "wf": "30"})
    assert "Omer: day" in titles({"o": "1", "wf": "60"}) and "Omer" not in titles({"d": "1", "wf": "60"})
    assert "Daf Yomi" in titles({"s": "D", "wf": "30"}) and "Mishnah" not in titles({"s": "D", "wf": "30"})
    assert "Mishnah" in titles({"s": "M", "wf": "30"})
    assert "Candle lighting" in titles({**NY, "c": "18", "wf": "30"}) and "Havdalah" not in titles({**NY, "c": "18", "wf": "30"})
    assert "Havdalah" in titles({**NY, "hm": "50", "wf": "30"}) and "Candle" not in titles({**NY, "hm": "50", "wf": "30"})
    assert "Sunrise" in titles({**NY, "z": "sr", "wf": "30"}) and "Sunset" not in titles({**NY, "z": "sr", "wf": "30"})


def test_candle_lighting_and_havdalah_times():
    _, _, events = parse_ics(feed({**NY, "c": "20", "hm": "t", "wb": "0", "wf": "30"}))
    candles = {e["DTSTART"][0][1][:8]: e for e in events_named(events, "Candle")}
    assert "20270305" in candles and "20270312" in candles  # Fridays
    assert not any(day for day in candles if datetime.strptime(day, "%Y%m%d").weekday() != 4)
    havdalah = {e["DTSTART"][0][1][:8] for e in events_named(events, "Havdalah")}
    assert "20270306" in havdalah  # Saturday night
    # Shabbat in New York in early March: lighting is late afternoon, havdalah early evening.
    assert "T17" in candles["20270305"]["DTSTART"][0][1] or "T16" in candles["20270305"]["DTSTART"][0][1]


def test_second_night_of_a_festival_is_lit_after_nightfall():
    _, _, events = parse_ics(feed({**NY, "c": "18", "wb": "0", "wf": "60"}, date(2027, 4, 15)))
    by_day = {e["DTSTART"][0][1][:8]: e for e in events_named(events, "Candle")}
    first_night, second_night = by_day["20270421"], by_day["20270422"]
    assert second_night["DESCRIPTION"][0][1].startswith("Light after nightfall")
    assert "DESCRIPTION" not in first_night
    assert second_night["DTSTART"][0][1] > first_night["DTSTART"][0][1][:8].replace("20270421", "20270422") + "T18"


def test_reminders_become_valarms():
    _, _, events = parse_ics(feed({**NY, "c": "18", "hm": "t", "z": "sr", "r": "10", "wf": "30"}))
    for event in events_named(events, "Candle") + events_named(events, "Havdalah"):
        assert event["ALARMS"] == [{"ACTION": "DISPLAY", "DESCRIPTION": event["SUMMARY"][0][1], "TRIGGER": "-PT10M"}]
    assert all(not e["ALARMS"] for e in events_named(events, "Sunrise"))
    _, _, with_zmanim = parse_ics(feed({**NY, "z": "sr", "r": "0", "zr": "1", "wf": "30"}))
    assert all(e["ALARMS"][0]["TRIGGER"] == "PT0S" for e in with_zmanim)
    _, _, none = parse_ics(feed({**NY, "c": "18", "wf": "30"}))
    assert all(not e["ALARMS"] for e in none)


def test_all_day_zmanim_carry_the_time_and_an_absolute_alarm():
    _, _, events = parse_ics(feed({**NY, "z": "sr", "zf": "a", "r": "5", "zr": "1", "wb": "0", "wf": "30"}))
    first = events[0]
    assert "VALUE" in first["DTSTART"][0][0] and re.search(r"Sunrise: \d{1,2}:\d{2} [AP]M", first["SUMMARY"][0][1])
    assert re.fullmatch(r"\d{8}T\d{6}Z", first["ALARMS"][0]["TRIGGER"])


def test_times_follow_the_zone_across_the_dst_change():
    """New York moves its clocks on 2027-03-14: a 18-minute-before-sunset lighting
    is 17:xx EST on 03-12 and 18:xx EDT on 03-19, and the VTIMEZONE says why."""
    text = feed({**NY, "c": "18", "wb": "0", "wf": "30"}, date(2027, 3, 10))
    _, _, events = parse_ics(text)
    by_day = {e["DTSTART"][0][1][:8]: e["DTSTART"][0][1] for e in events_named(events, "Candle")}
    zone = ZoneInfo("America/New_York")
    from zmanim.zmanim_calendar import ZmanimCalendar

    for day, stamp in by_day.items():
        d = datetime.strptime(day, "%Y%m%d").date()
        sunset = ZmanimCalendar(geo_location=ics_feed._fast_location("x", 40.7128, -74.006, "America/New_York"), date=d).sunset().astimezone(zone)
        expected = (sunset - timedelta(minutes=18)).replace(second=0, microsecond=0, tzinfo=None)
        assert stamp.split("T")[1] == expected.strftime("%H%M%S")
    assert by_day["20270312"].split("T")[1] < "180000" <= by_day["20270319"].split("T")[1]
    assert "DTSTART:20270314T020000\r\nTZOFFSETFROM:-0500\r\nTZOFFSETTO:-0400\r\nTZNAME:EDT" in text


def test_vtimezone_for_a_zone_without_dst_has_one_observance():
    text = feed({"lat": "31.778", "lon": "35.2354", "tz": "Asia/Kolkata", "c": "18", "wb": "0", "wf": "30"})
    block = text.split("BEGIN:VTIMEZONE")[1].split("END:VTIMEZONE")[0]
    assert block.count("BEGIN:") == 1 and "TZOFFSETTO:+0530" in block


def test_every_language_titles_the_feed():
    args = {**NY, "h": "MNORFS", "c": "18", "hm": "t", "p": "1", "d": "1", "o": "1", "s": "DM", "z": "al,mi,sr,sg,sb,tg,tb,ch,mg,pl,ss,tz,mn", "wf": "400"}
    english = {e["SUMMARY"][0][1] for e in parse_ics(feed(args))[2]}
    for lang in ics_feed.LANGUAGES[1:]:
        _, _, events = parse_ics(feed({**args, "lg": lang}))
        titles = {e["SUMMARY"][0][1] for e in events}
        assert titles and not any("feed_" in t for t in titles), lang
        assert len(titles - english) > 100, lang


def test_every_name_the_feed_can_emit_is_translated():
    names = set()
    for il in (False, True):
        for year in range(5786, 5790):
            for items in jewish_days._year(year, il).by_day.values():
                names |= {item.name for item in items}
    from backend.parasha import _portions

    names |= {p[3] for p in _portions()} | set(jewish_days.TRACTATE_NAMES.values()) | {"Shabbat Shirah", "Rosh Chodesh"}
    for lang in ics_feed.LANGUAGES:
        catalog = ics_feed._catalog(lang)
        missing = {n for n in names if f"names.{n}" not in catalog and f"zmanim.feed_name_{ics_feed._slug(n)}" not in catalog}
        assert not missing, (lang, sorted(missing))


# ── jewish_days ─────────────────────────────────────────────────────────────

def test_daf_yomi_anchor_dates():
    assert jewish_days.daf_yomi(date(2020, 1, 5)).ref == "Berakhot 2a"      # cycle 14 begins
    assert jewish_days.daf_yomi(date(2012, 8, 3)).ref == "Berakhot 2a"      # cycle 13
    assert jewish_days.daf_yomi(date(2020, 1, 4)).label == "73"            # Niddah, the last page
    assert sum(last - jewish_days._DAF_FIRST_PAGE.get(k, 2) + 1 for k, last in jewish_days.DafYomiBavli.Units.items()) == 2711


def test_mishnah_yomit_cycle():
    assert jewish_days.mishnah_yomit(date(1947, 5, 20)).ref == "Mishnah Berakhot 1:1-2"
    assert jewish_days.mishnah_yomit(date(1947, 5, 20) + timedelta(days=jewish_days.MISHNAH_CYCLE_DAYS)).ref == "Mishnah Berakhot 1:1-2"
    assert sum(sum(c.values()) for c in jewish_days.MishnaYomis.Units.values()) == 2 * jewish_days.MISHNAH_CYCLE_DAYS


def test_known_dates_2027():
    def on(d, il=False):
        return {h.key for h in jewish_days.holidays_on(d, il)}

    assert "pesach-1" in on(date(2027, 4, 22)) and "erev-pesach" in on(date(2027, 4, 21))
    assert "rosh-hashana-1" in on(date(2027, 10, 2)) and "yom-kippur" in on(date(2027, 10, 11))
    assert "purim" in on(date(2027, 3, 23)) and "fast-esther" in on(date(2027, 3, 22))
    assert "shabbat" not in "".join(on(date(2027, 4, 22)))
    assert jewish_days.omer_day(date(2027, 4, 24)) == 2 and jewish_days.omer_day(date(2027, 6, 10)) == 49 and jewish_days.omer_day(date(2027, 6, 11)) is None
    assert jewish_days.is_yom_tov(date(2027, 4, 23), False) and not jewish_days.is_yom_tov(date(2027, 4, 23), True)


# ── the route ───────────────────────────────────────────────────────────────

def test_route_serves_a_subscription_and_a_download(test_client):
    url = "/api/calendar/feed.ics?h=M&p=1&wb=0&wf=30"
    response = test_client.get(url)
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "text/calendar; charset=utf-8"
    assert "Content-Disposition" not in response.headers
    assert response.headers["ETag"].startswith('"')
    parse_ics(response.get_data(as_text=True))
    download = test_client.get(url + "&download=1")
    assert download.headers["Content-Disposition"] == 'attachment; filename="shelah-calendar.ics"'
    assert download.get_data() == response.get_data()


def test_route_answers_if_none_match_with_304(test_client):
    url = "/api/calendar/feed.ics?h=M&wb=0&wf=30"
    etag = test_client.get(url).headers["ETag"]
    again = test_client.get(url, headers={"If-None-Match": etag})
    assert again.status_code == 304 and not again.get_data()


@pytest.mark.parametrize("query", ["bogus=1", "h=M&h=N", "download=2", "lat=1", "c=18", "wf=9999"])
def test_route_refuses_bad_queries(test_client, query):
    response = test_client.get("/api/calendar/feed.ics?" + query)
    assert response.status_code == 400 and "error" in response.get_json()


def test_the_handler_asks_for_a_day_long_shared_cache():
    """The Cache-Control the handler itself sets (the app's cache policy table
    still needs an entry for this path before it survives to the wire)."""
    from backend import routes_calendar

    assert "s-maxage=86400" in routes_calendar._FEED_CACHE_CONTROL and routes_calendar._FEED_CACHE_CONTROL.startswith("public")


# ── fast times and Chanukah candle lighting ────────────────────────────────

def _local_sun(day: date, tz: str = "America/New_York"):
    from zmanim.zmanim_calendar import ZmanimCalendar

    zone = ZoneInfo(tz)
    calendar = ZmanimCalendar(geo_location=ics_feed._fast_location("x", 40.7128, -74.006, tz), date=day)
    return calendar, zone


def _hhmm(stamp: str) -> str:
    return stamp.split("T")[1][:4]


def test_new_keys_parse_and_need_a_place():
    options = ics_feed.parse_options({**NY, "fs": "1", "hc": "1"})
    assert options.fast_times and options.chanukah and options.candles is None
    for key in ("fs", "hc"):
        with pytest.raises(ics_feed.FeedOptionError):
            ics_feed.parse_options({key: "1"})
        with pytest.raises(ics_feed.FeedOptionError):
            ics_feed.parse_options({**NY, key: "2"})


def test_fast_times_appear_only_when_asked_and_cover_every_fast():
    args = {**NY, "h": "M", "wb": "0", "wf": "456"}
    assert not events_named(parse_ics(feed(args, date(2027, 7, 1)))[2], "fast begins")
    _, _, events = parse_ics(feed({**args, "fs": "1"}, date(2027, 7, 1)))
    begins = [e["SUMMARY"][0][1] for e in events_named(events, "fast begins")]
    ends = [e["SUMMARY"][0][1] for e in events_named(events, "fast ends")]
    assert len(begins) == len(ends) >= 6
    joined = " | ".join(begins)
    for expected in ("Tisha BAv", "Yom Kippur", "Fast of Gedalya", "Asara B'Tevet", "Fast of Esther"):
        assert expected in joined, expected
    assert not any("Tisha" in e["SUMMARY"][0][1] for e in parse_ics(feed({**args, "h": "N"}, date(2027, 7, 1)))[2])


def test_minor_fast_runs_from_dawn_to_nightfall_across_the_dst_change():
    """Fast of Esther 2028-03-09 is three days before New York's clocks move (03-12):
    the times are EST, and the VTIMEZONE carries the move to EDT."""
    text = feed({**NY, "fs": "1", "wb": "0", "wf": "30"}, date(2028, 3, 5))
    _, _, events = parse_ics(text)
    begin, = events_named(events, "Fast of Esther: fast begins")
    end, = events_named(events, "Fast of Esther: fast ends")
    calendar, zone = _local_sun(date(2028, 3, 9))
    dawn = calendar.alos({"degrees": 16.1}).astimezone(zone)
    night = calendar.tzais({"degrees": 8.5}).astimezone(zone)
    assert begin["DTSTART"][0][1] == dawn.strftime("%Y%m%dT%H%M00")
    assert _hhmm(end["DTSTART"][0][1]) >= night.strftime("%H%M") and _hhmm(end["DTSTART"][0][1]) <= (night + timedelta(minutes=1)).strftime("%H%M")
    assert begin["DTSTART"][0][0]["TZID"] == "America/New_York"
    assert "DTSTART:20280312T020000\r\nTZOFFSETFROM:-0500\r\nTZOFFSETTO:-0400" in text


def test_tisha_bav_and_yom_kippur_begin_at_the_previous_sunset():
    _, _, events = parse_ics(feed({**NY, "fs": "1", "wb": "0", "wf": "456"}, date(2027, 7, 1)))
    for title, day in (("Yom Kippur: fast begins", date(2027, 10, 11)), ("Tisha BAv: fast begins", date(2027, 8, 12))):
        event = events_named(events, title)[0]
        calendar, zone = _local_sun(day - timedelta(days=1))
        sunset = calendar.sunset().astimezone(zone)
        assert event["DTSTART"][0][1] == sunset.strftime("%Y%m%dT%H%M00")


def test_chanukah_lights_each_night_with_friday_and_motzaei_shabbat_rules():
    args = {**NY, "hc": "1", "c": "18", "hm": "t", "wb": "0", "wf": "40"}
    _, _, events = parse_ics(feed(args, date(2027, 12, 10)))
    lights = events_named(events, "Chanukah: light")
    titles = [e["SUMMARY"][0][1] for e in lights]
    assert titles == ["Chanukah: light 1 candle"] + [f"Chanukah: light {n} candles" for n in range(2, 9)]
    days = [e["DTSTART"][0][1][:8] for e in lights]
    assert days[0] == "20271224" and days[-1] == "20271231"
    by_day = {e["DTSTART"][0][1][:8]: e for e in events}
    friday = [e for e in lights if e["DTSTART"][0][1].startswith("20271224")][0]
    candles = events_named(events, "Candle lighting")
    shabbat_candles = [e for e in candles if e["DTSTART"][0][1].startswith("20271224")][0]
    assert friday["DTSTART"][0][1] < shabbat_candles["DTSTART"][0][1]
    motzaei = [e for e in lights if e["DTSTART"][0][1].startswith("20271225")][0]
    havdalah = [e for e in events_named(events, "Havdalah") if e["DTSTART"][0][1].startswith("20271225")][0]
    assert motzaei["DTSTART"][0][1] > havdalah["DTSTART"][0][1]
    midweek = [e for e in lights if e["DTSTART"][0][1].startswith("20271227")][0]
    calendar, zone = _local_sun(date(2027, 12, 27))
    night = calendar.tzais({"degrees": 8.5}).astimezone(zone)
    assert _hhmm(midweek["DTSTART"][0][1]) in (night.strftime("%H%M"), (night + timedelta(minutes=1)).strftime("%H%M"))
    assert not events_named(parse_ics(feed({**args, "hc": "0"} if False else {k: v for k, v in args.items() if k != "hc"}, date(2027, 12, 10)))[2], "Chanukah: light")
    assert by_day  # sanity


def test_erev_holiday_items_already_come_with_the_major_holidays():
    _, _, events = parse_ics(feed({"h": "M", "wb": "0", "wf": "456"}, date(2027, 3, 1)))
    assert events_named(events, "Erev Pesach") and events_named(events, "Erev Shavuot")


def test_new_titles_are_translated():
    args = {**NY, "fs": "1", "hc": "1", "wb": "0", "wf": "456"}
    english = {e["SUMMARY"][0][1] for e in parse_ics(feed(args, date(2027, 12, 1)))[2]}
    for lang in ics_feed.LANGUAGES[1:]:
        titles = {e["SUMMARY"][0][1] for e in parse_ics(feed({**args, "lg": lang}, date(2027, 12, 1)))[2]}
        assert not any("feed_" in t for t in titles), lang
        assert not (titles & english), lang


# ── Hebcal's published learning tables and calendar marks ───────────────────

def test_learning_table_has_a_year_left():
    """data/learning_schedule.json.gz covers a window of years. Regenerate it
    (scripts/generate_learning_schedule.py, after moving START/END on) before
    this fails: a year out, so the feed's 15 months ahead stay covered."""
    _, end = jewish_days.learning_window()
    assert end - date.today() > timedelta(days=365), f"learning tables end {end}: regenerate them"


def test_every_learning_kind_and_mark_has_entries():
    start, end = jewish_days.learning_window()
    assert start <= date(2026, 12, 12) <= end
    for kind in jewish_days.LEARNING_KINDS:
        days = [start + timedelta(days=n) for n in range(0, (end - start).days, 1)]
        assert any(jewish_days.learning(kind, d) for d in days[:400]), kind
    for kind in jewish_days.MARK_KINDS:
        assert any(jewish_days.calendar_marks(kind, start + timedelta(days=n)) for n in range(400)), kind


def test_daily_rambam_matches_the_published_cycle():
    day = date(2026, 12, 12)
    three, one = jewish_days.daily_rambam(day, 3), jewish_days.daily_rambam(day, 1)
    assert (three.title_name, three.label) == ("The Sanhedrin and the Penalties within Their Jurisdiction", "1-3")
    assert three.ref == "Mishneh Torah, The Sanhedrin and the Penalties within Their Jurisdiction 1-3"
    assert (one.title_name, one.label) == ("Oaths", "1")


def test_outside_the_window_there_is_no_learning():
    assert jewish_days.learning("rambam3", date(1990, 1, 1)) is None
    assert jewish_days.calendar_marks("molad", date(1990, 1, 1)) is None


def test_new_letters_round_trip():
    options = ics_feed.parse_options({"h": "YKM", "s": "VLD"})
    assert ics_feed.encode_options(options) == "h=MKY&s=DLV"
    with pytest.raises(ics_feed.FeedOptionError):
        ics_feed.parse_options({"s": "DZ"})


def _summaries(args: dict, today: date, kind: str) -> list[str]:
    events = ics_feed.build_events(ics_feed.parse_options({"wb": "0", "wf": "60", **args}), today)
    return [e.summary for e in events if e.uid.startswith(f"{kind}-")]


def test_learning_titles_in_english_and_hebrew():
    today = date(2026, 3, 10)
    assert _summaries({"s": "N"}, today, "nach")[0] == "Nach Yomi: Judges 3"
    assert _summaries({"s": "N", "lg": "he"}, today, "nach")[0].startswith("נ״ך יומי: ")
    # The schedule that is the book itself is not named twice.
    avot = _summaries({"s": "V"}, date(2026, 4, 10), "avot")
    assert avot and avot[0] == "Pirkei Avot 1"


def test_sefer_hamitzvot_links_to_its_own_site():
    events = ics_feed.build_events(ics_feed.parse_options({"s": "S", "wb": "0", "wf": "30"}), date(2026, 3, 10))
    study = [e for e in events if e.uid.startswith("sefermitzvot-")]
    assert study and study[0].url.startswith("https://www.chabad.org/") and "utm_" not in study[0].url


def test_calendar_mark_titles():
    today = date(2026, 4, 1)
    assert _summaries({"h": "L"}, today, "molad")[0] == "Molad Iyyar: Friday 05:18 and 14 chalakim"
    assert _summaries({"h": "B"}, today, "mevarchim")[0] == "Shabbat Mevarchim Iyyar"
    assert _summaries({"h": "B", "lg": "he"}, today, "mevarchim")[0] == "שבת מברכים אייר"
    assert _summaries({"h": "K"}, date(2026, 5, 1), "ykk")[0] == "Yom Kippur Katan"


def test_yizkor_follows_israel_or_the_diaspora():
    outside = ics_feed.build_events(ics_feed.parse_options({"h": "Y", "wb": "0", "wf": "30"}), date(2026, 4, 1))
    israel = ics_feed.build_events(ics_feed.parse_options({"h": "Y", "il": "1", "wb": "0", "wf": "30"}), date(2026, 4, 1))
    assert [e.day for e in outside] == [date(2026, 4, 9)]
    assert [e.day for e in israel] == [date(2026, 4, 8)]
