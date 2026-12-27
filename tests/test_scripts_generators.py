"""
scripts/generate_sitemap_leaves.py and scripts/generate_learning_schedule.py:
what they commit to the repo, and what they refuse to write. The network and
the clock are replaced on the loaded module, and every path is under tmp_path.
"""

from __future__ import annotations

import gzip
import importlib.util
import json
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── sitemap leaves ───────────────────────────────────────────────────────────

def _cat(name, *children):
    return {"category": name, "contents": list(children)}


def _book(title):
    return {"title": title}


TOC = [
    _cat("Tanakh", _cat("Torah", _book("Genesis"))),
    _cat("Mishnah", _cat("Seder Zeraim", _book("Mishnah Berakhot")), _cat("Commentary", _book("Rambam on Mishnah"))),
    _cat("Talmud", _cat("Bavli", _cat("Seder Moed", _book("Shabbat"))), _cat("Yerushalmi", _cat("Seder Moed", _book("JT")))),
    _cat("Halakhah", _cat("Mishneh Torah", _cat("Sefer Ahavah", _book("Mishneh Torah, Prayer"))), _book("Tur")),
]


@pytest.fixture
def sitemap(tmp_path, monkeypatch):
    module = _load("generate_sitemap_leaves")
    cache = tmp_path / ".sefaria_cache"
    cache.mkdir()
    (cache / "broken.json").write_text("{not json", encoding="utf-8")
    (cache / "other.json").write_text(json.dumps({"data": {"ref": "x"}}), encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "OUT", tmp_path / "leaves.json")
    monkeypatch.setattr(module, "time", SimpleNamespace(sleep=lambda seconds: None))
    urls, schemas = [], {}

    class Session:
        def get(self, url, timeout):
            urls.append(url)
            schema = schemas.get(url.rsplit("/", 1)[1], {"lengths": [9]})
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"schema": schema})

    monkeypatch.setattr(module, "requests", SimpleNamespace(Session=Session))
    write_toc = lambda: (cache / "toc.json").write_text(json.dumps({"data": TOC}), encoding="utf-8")  # noqa: E731
    return SimpleNamespace(module=module, write_toc=write_toc, urls=urls, schemas=schemas)


def test_sitemap_lists_only_the_three_libraries_base_texts(sitemap):
    sitemap.write_toc()
    assert sitemap.module.main() == 0
    assert json.loads(sitemap.module.OUT.read_text(encoding="utf-8")) == {
        "mishnah": [["Mishnah Berakhot", 9]],
        "talmud": [["Shabbat", 9]],
        "rambam": [["Mishneh Torah, Prayer", 9]],
    }
    assert sitemap.urls[-1].endswith("/raw/index/Mishneh_Torah,_Prayer")


def test_sitemap_is_not_rewritten_when_a_work_has_no_section_count(sitemap):
    sitemap.write_toc()
    sitemap.schemas["Shabbat"] = {}
    with pytest.raises(ValueError, match="Shabbat"):
        sitemap.module.main()
    assert not sitemap.module.OUT.exists()


def test_sitemap_needs_a_cached_table_of_contents(sitemap):
    with pytest.raises(SystemExit, match="table of contents"):
        sitemap.module.main()
    assert sitemap.urls == []


# ── learning schedule ────────────────────────────────────────────────────────

@pytest.fixture
def schedule(tmp_path, monkeypatch):
    """Three days, fetched two at a time, from a fake Hebcal."""
    module = _load("generate_learning_schedule")
    leaves = tmp_path / "leaves.json"
    leaves.write_text(json.dumps({"rambam": [["Mishneh Torah, Scroll of Esther and Hanukkah", 4]]}), encoding="utf-8")
    monkeypatch.setattr(module, "LEAVES", leaves)
    monkeypatch.setattr(module, "OUT", tmp_path / "schedule.json.gz")
    monkeypatch.setattr(module, "START", date(2027, 1, 1))
    monkeypatch.setattr(module, "END", date(2027, 1, 3))
    monkeypatch.setattr(module, "CHUNK_DAYS", 2)
    sleeps, urls = [], []
    monkeypatch.setattr(module, "time", SimpleNamespace(sleep=sleeps.append))
    state = SimpleNamespace(module=module, sleeps=sleeps, urls=urls, missing=set(), failures=0)

    def items(url):
        first, last = (date.fromisoformat(d) for d in re.findall(r"(?:start|end)=([\d-]+)", url))
        out = []
        for offset in range((last - first).days + 1):
            day = date.fromordinal(first.toordinal() + offset).isoformat()
            if "&i=on" in url:
                # Israel reads a different chapter of Avot, and the same Yizkor.
                out.append({"category": "pirkeiAvotSummer", "date": day, "title": "Avot 2"})
                out.append({"category": "yizkor", "date": day, "title": "Yizkor"})
                continue
            if day in state.missing:
                continue
            link = "https://www.sefaria.org/Mishneh_Torah%2C_Scroll_of_Esther_and_Hanukkah.1-3?utm_source=h"
            out += [{"category": c, "date": day, "title": "t", "hebrew": "ת"} for c in
                    ("dailyRambam3", "tanakhYomi", "kitzurShulchanAruch", "arukhHaShulchanYomi")]
            out.append({"category": "dailyRambam1", "date": day + "T00:00:00", "title": "Scroll Of Esther And Hanukkah 1",
                        "link": link})
            out.append({"category": "nachyomi", "date": day, "title": "Joshua 1", "link":
                        "https://www.sefaria.org/Joshua.1.2?lang=bi"})
            out.append({"category": "dailyPsalms", "date": day, "title": "Psalms 1", "link":
                        "https://www.sefaria.org/I_Samuel.3"})
            out.append({"category": "seferHaMitzvot", "date": day, "title": "P1", "link":
                        "https://www.chabad.org/a?utm_medium=x&tdate=1"})
            out.append({"category": "pirkeiAvotSummer", "date": day, "title": "Avot 1"})
            out.append({"category": "yizkor", "date": day, "title": "Yizkor"})
            out.append({"category": "holiday", "date": day, "title": "Yom Kippur Katan", "link": link})
            out.append({"category": "holiday", "date": day, "title": "Some other holiday"})
        return out

    def get(url, headers, timeout):
        urls.append(url)
        if state.failures:
            state.failures -= 1
            raise OSError("429")
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"items": items(url)})

    monkeypatch.setattr(module, "httpx", SimpleNamespace(get=get))
    return state


def _written(schedule):
    return json.loads(gzip.decompress(schedule.module.OUT.read_bytes()))


def test_schedule_writes_every_day_with_sefaria_refs(schedule):
    assert schedule.module.main() == 0
    data = _written(schedule)
    assert (data["start"], data["end"]) == ("2027-01-01", "2027-01-03")
    items = data["items"]
    assert list(items["nach"]) == ["2027-01-01", "2027-01-02", "2027-01-03"]
    day = {key: values["2027-01-01"] for key, values in items.items()}
    # Rambam book names take Sefaria's spelling in the title and the ref.
    assert day["rambam1"] == ["Scroll of Esther and Hanukkah 1", "",
                              "Mishneh Torah, Scroll of Esther and Hanukkah 1-3"]
    assert day["nach"][2] == "Joshua 1:2"
    assert day["tehillim"][2] == "I Samuel 3"
    assert day["sefermitzvot"][2] == "https://www.chabad.org/a?tdate=1"
    # Marks carry no text to open, and unknown holidays are left out.
    assert day["ykk"] == ["Yom Kippur Katan", "", ""]
    assert "holiday" not in items
    # The Israel variant is stored only where it differs.
    assert items["avot_il"]["2027-01-01"][0] == "Avot 2"
    assert "yizkor_il" not in items


def test_schedule_rerun_gives_the_same_bytes(schedule):
    schedule.module.main()
    first = schedule.module.OUT.read_bytes()
    schedule.module.main()
    assert schedule.module.OUT.read_bytes() == first


def test_schedule_with_a_hole_in_it_is_not_written(schedule, capsys):
    schedule.missing.add("2027-01-02")
    assert schedule.module.main() == 1
    assert not schedule.module.OUT.exists()
    assert "only 2 of 3 days" in capsys.readouterr().err


def test_schedule_backs_off_and_retries_a_rate_limit(schedule):
    schedule.failures = 2
    assert schedule.module.main() == 0
    assert schedule.sleeps[:2] == [5, 10]


def test_schedule_gives_up_without_writing(schedule):
    schedule.failures = 99
    with pytest.raises(RuntimeError, match="2027-01-01..2027-01-02"):
        schedule.module.main()
    assert len(schedule.urls) == 6
    assert not schedule.module.OUT.exists()
