"""The mobile bottom tab that opens the daily section is labelled "Zmanim"."""

import re

import pytest

TAB = re.compile(
    r'data-mobile-tab="daily">.*?<span class="mobile-tab-btn__label"([^>]*)>',
    re.S,
)
LABELS = {
    "en": "Zmanim",
    "he": "זמנים",
    "es": "Zmanim",
    "ru": "Зманим",
    "fr": "Zmanim",
    "de": "Zmanim",
    "ar": "الزمانيم",
}


@pytest.mark.parametrize(("lang", "label"), LABELS.items())
def test_daily_tab_reads_zmanim(test_client, lang, label):
    # The page writes English, Hebrew and its ?lang= language; the language
    # switch swaps in the data-<code> text of the label.
    html = test_client.get(f"/?lang={lang}").get_data(as_text=True)
    match = TAB.search(html)
    assert match, "the daily tab is in the page"
    assert f'data-{lang}="{label}"' in match.group(1)


def test_library_drawer_has_a_hidden_continue_reading_section_above_the_contents(test_client):
    html = test_client.get("/").get_data(as_text=True)
    section = html.index('id="continueReading"')
    contents = html.index("Table of Contents")
    assert section < contents
    assert re.search(r'<section id="continueReading"[^>]* hidden>', html)
