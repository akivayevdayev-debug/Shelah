"""backend/minhag.py: the community setting's values, and the copy of them the
browser keeps in static/js/state.js."""

import re
from pathlib import Path

import pytest

from backend import minhag


def test_normalize_and_resolve():
    assert minhag.normalize_minhag(" Mizrahi ") == "mizrahi"
    assert minhag.normalize_minhag("sefardi") is None
    assert minhag.resolve_minhag("") == "sephardi"
    assert minhag.DEFAULT_MINHAG == "sephardi"


def test_sefaria_custom_uses_sephardi_for_mizrahi():
    # Sefaria's "edot hamizrach" custom returns the default (Ashkenazi)
    # haftarah, so Mizrahi readers ask for the Sephardi one.
    assert minhag.sefaria_custom("sephardi") == "sephardi"
    assert minhag.sefaria_custom("mizrahi") == "sephardi"
    assert minhag.sefaria_custom("ashkenazi") == "ashkenazi"
    assert minhag.sefaria_custom("x") == "sephardi"


def test_browser_copy_matches():
    source = (Path(__file__).resolve().parent.parent / "static" / "js" / "state.js").read_text(encoding="utf-8")
    match = re.search(r"export const MINHAGIM = Object\.freeze\(\[([^\]]*)\]\)", source)
    assert match, "state.js must export MINHAGIM"
    assert tuple(re.findall(r'"([a-z]+)"', match.group(1))) == minhag.MINHAGIM
    assert f'export const DEFAULT_MINHAG = "{minhag.DEFAULT_MINHAG}"' in source


@pytest.mark.parametrize("text, found", [
    ("On Shabbos and Sukkos we read Toras Moshe.", ["Shabbos", "Sukkos", "Toras"]),
    ("The bris is at the Bais Medrash; emes.", ["bris", "Bais", "emes"]),
    ("SHAVUOS", ["SHAVUOS"]),
    ("On Shabbat, Sukkot and Shavuot, Beit, emet, Torat, berit.", []),
    ("brisket, emesis, Baiser, Shabbosdik", []),
    (None, []),
])
def test_ashkenazi_forms_flags_whole_words_only(text, found):
    assert minhag.ashkenazi_forms(text) == found
