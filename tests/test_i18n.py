"""The interface-text catalogs (locales/) and their template helpers."""

import json
import re
import unicodedata
from pathlib import Path

import pytest

from backend import i18n

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_KEY = re.compile(r"""(?:\b_|lang_attrs|aria_attrs|placeholder_attrs)\(\s*['"]([\w.]+)['"]""")
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _template_keys():
    keys = set()
    for path in (ROOT / "templates").rglob("*.html"):
        if " 2." in path.name:
            continue
        keys.update(TEMPLATE_KEY.findall(path.read_text(encoding="utf-8")))
    return keys


@pytest.fixture
def three_languages(tmp_path):
    """en, he and a switched-off ru that falls back to English."""
    (tmp_path / "meta.json").write_text(json.dumps({
        "default": "en",
        "locales": [
            {"code": "en", "name": "English", "dir": "ltr", "script": "Latin", "fallback": None},
            {"code": "he", "name": "עברית", "dir": "rtl", "script": "Hebrew", "fallback": "en"},
            {"code": "ru", "name": "Русский", "dir": "ltr", "script": "Cyrillic", "fallback": "en",
             "enabled": False},
        ],
    }), encoding="utf-8")
    for code, strings in {
        "en": {"hello": "Hello, {name}", "only_en": "English only"},
        "he": {"hello": "שלום, {name}"},
        "ru": {"hello": "Привет, {name}"},
    }.items():
        (tmp_path / code).mkdir()
        (tmp_path / code / "page.json").write_text(json.dumps(strings), encoding="utf-8")
    return tmp_path


@pytest.fixture
def strict_catalogs(three_languages):
    return i18n.load(three_languages, strict=True)


@pytest.fixture
def production_catalogs(three_languages):
    return i18n.load(three_languages, strict=False)


def _share_in_script(text, script):
    """The share of ``text``'s letters that belong to ``script``, ignoring
    placeholders and the names kept in every language."""
    text = PLACEHOLDER.sub("", text)
    for name in KEPT_NAMES:
        text = text.replace(name, "")
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return 1.0
    return sum(script.upper() in unicodedata.name(ch, "") for ch in letters) / len(letters)


META = json.loads((ROOT / "locales" / "meta.json").read_text(encoding="utf-8"))
# Written the same in every language (locales/meta.json), so they don't count
# against the script check. Longest first, so "Google Fonts" goes before "Google".
KEPT_NAMES = sorted(META["keep_names"], key=len, reverse=True)
SCRIPT_EXEMPT = set(META["script_exempt"])


def test_every_english_string_has_a_hebrew_one():
    strings = i18n.CATALOGS.strings
    assert sorted(set(strings["en"]) - set(strings["he"])) == []


def test_no_hebrew_string_lacks_an_english_source():
    strings = i18n.CATALOGS.strings
    assert sorted(set(strings["he"]) - set(strings["en"])) == []


def test_every_key_a_template_uses_is_in_the_english_catalog():
    assert sorted(_template_keys() - set(i18n.CATALOGS.strings["en"])) == []


def test_translations_keep_the_english_placeholders():
    strings = i18n.CATALOGS.strings
    mismatched = [
        key for key, text in strings["he"].items()
        if set(PLACEHOLDER.findall(text)) != set(PLACEHOLDER.findall(strings["en"].get(key, "")))
    ]
    assert mismatched == []


def test_no_string_is_empty():
    empty = [
        f"{code}:{key}" for code, table in i18n.CATALOGS.strings.items()
        for key, text in table.items() if not text.strip()
    ]
    assert empty == []


def test_every_string_is_written_in_its_languages_script():
    wrong = [
        f"{code}:{key}" for code, table in i18n.CATALOGS.strings.items()
        for key, text in table.items()
        if key not in SCRIPT_EXEMPT
        and _share_in_script(text, i18n.CATALOGS.locales[code].script) < 0.5
    ]
    assert wrong == []


def test_the_script_check_catches_untranslated_hebrew():
    assert _share_in_script("Page Not Found", "Hebrew") < 0.5


def test_a_regional_code_maps_to_its_language():
    assert i18n.CATALOGS.normalize("he-IL") == "he"


def test_an_unknown_language_maps_to_english():
    assert i18n.CATALOGS.normalize("xx") == "en"


def test_hebrew_reads_right_to_left():
    assert i18n.CATALOGS.direction("he") == "rtl"


def test_placeholders_are_filled(strict_catalogs):
    assert strict_catalogs.translate("he", "page.hello", name="דוד") == "שלום, דוד"


def test_a_missing_string_falls_back_to_english(strict_catalogs):
    assert strict_catalogs.translate("he", "page.only_en") == "English only"


def test_an_unknown_key_raises_outside_production(strict_catalogs):
    with pytest.raises(KeyError):
        strict_catalogs.translate("en", "page.nope")


def test_an_unknown_key_renders_nothing_in_production(production_catalogs):
    assert production_catalogs.translate("en", "page.nope") == ""


def test_a_switched_off_language_is_not_offered(strict_catalogs):
    assert strict_catalogs.enabled == ("en", "he")


def test_a_switched_off_language_normalizes_to_the_default(strict_catalogs):
    assert strict_catalogs.normalize("ru") == "en"


def test_lang_attrs_escapes_the_text():
    assert "Sh&#39;elah" in str(i18n.lang_attrs("common.back_to_shelah"))


def test_the_404_page_carries_its_hebrew_text_for_the_switch():
    import app as flask_app

    body = flask_app.app.test_client().get("/__no_such_page__").get_data(as_text=True)
    assert 'data-he="העמוד לא נמצא"' in body


# ── Browser scripts (static/js/i18n.js) ──────────────────────────────────────

JS_DIR = ROOT / "static" / "js"
# A key in a script: t('ns.key'), deps.t("ns.key"), translate('ns.key'), or a
# key stored in a table ("siddur_day.mashiv_haruach") and looked up later.
JS_KEY = re.compile(r"""['"]([a-z_]+\.[a-z0-9_]+)['"]""")
JS_STRING = r"""(?:'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`)"""
# The old style: t('English', 'Hebrew') or tr('English', 'Hebrew'), two
# literals and no key.
TWO_LANGUAGE_CALL = re.compile(
    r"(?<![\w$])(?:(?:deps|window)\.)?(?:t|tr|translate)\(\s*" + JS_STRING + r"\s*,\s*" + JS_STRING
)


def _scripts():
    return [p for p in sorted(JS_DIR.glob("*.js")) if " 2." not in p.name]


def _client_prefixes():
    return tuple(f"{ns}." for ns in META["client_namespaces"])


def test_every_key_a_script_uses_is_in_a_client_namespace():
    prefixes = _client_prefixes()
    english = i18n.CATALOGS.strings["en"]
    used = {
        key for path in _scripts()
        for key in JS_KEY.findall(path.read_text(encoding="utf-8"))
        if key.startswith(prefixes)
    }
    missing = sorted(k for k in used if k not in english and f"{k}.other" not in english)
    assert missing == []


def test_no_script_passes_english_and_hebrew_text_to_t():
    found = [
        f"{path.name}:{path.read_text(encoding='utf-8').count(chr(10), 0, m.start()) + 1}"
        for path in _scripts()
        for m in TWO_LANGUAGE_CALL.finditer(path.read_text(encoding="utf-8"))
    ]
    assert found == []


def test_the_page_catalog_holds_only_client_namespaces():
    keys = {k for table in i18n.CATALOGS.client_catalog()["strings"].values() for k in table}
    assert sorted(k for k in keys if not k.startswith(_client_prefixes())) == []


def test_every_client_namespace_has_a_catalog_file():
    assert sorted(ns for ns in META["client_namespaces"] if not (ROOT / "locales" / "en" / f"{ns}.json").exists()) == []


def test_the_home_page_carries_the_catalog_for_the_scripts():
    import app as flask_app

    body = flask_app.app.test_client().get("/").get_data(as_text=True)
    assert '<script type="application/json" id="i18n-catalog">' in body


_MENU_SOURCE = (
    '{% from "components/language_menu.html" import language_menu with context %}'
    "{{ language_menu() }}"
)


def _render_language_control(codes):
    import app as flask_app

    locales = [i18n.CATALOGS.locales[code] for code in codes]
    with flask_app.app.test_request_context("/"):
        template = flask_app.app.jinja_env.from_string(_MENU_SOURCE)
        return template.render(locales=locales, asset_url=lambda name: f"/static/{name}")


def test_two_languages_get_the_language_menu():
    html = _render_language_control(["en", "he"])
    assert html.count('role="menuitemradio"') == 2
    assert 'id="mobileLangToggle"' not in html


def test_one_language_renders_no_language_control():
    assert "langMenuBtn" not in _render_language_control(["en"])


def test_each_language_carries_its_name_in_the_page_language():
    html = _render_language_control(["en", "he"])
    assert 'data-en="Hebrew"' in html
    assert 'data-he="אנגלית"' in html


def test_three_languages_list_each_one_in_the_menu():
    html = _render_language_control(["en", "he", "es"])
    assert html.count('role="menuitemradio"') == 3


def test_language_menu_writes_each_language_in_its_own_direction():
    assert 'lang="he" dir="rtl"' in _render_language_control(["en", "he", "ar"])


def test_language_menu_loads_its_script_only_when_shown():
    assert "language-menu.js" in _render_language_control(["en", "he", "es"])


@pytest.fixture
def russian_on(three_languages, monkeypatch):
    """The three-language catalogs with Russian switched on, as the site's own."""
    meta = json.loads((three_languages / "meta.json").read_text(encoding="utf-8"))
    meta["locales"][2]["enabled"] = True
    (three_languages / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    catalogs = i18n.load(three_languages, strict=True)
    monkeypatch.setattr(i18n, "CATALOGS", catalogs)
    return catalogs


def test_lang_attrs_writes_a_third_language_text(russian_on):
    assert 'data-ru="Привет, Ada"' in i18n.lang_attrs("page.hello", name="Ada")


def test_lang_attrs_leaves_out_a_language_without_its_own_text(russian_on):
    assert "data-he" not in i18n.lang_attrs("page.only_en")


def test_aria_attrs_writes_a_third_language_label(russian_on):
    assert 'data-aria-ru="Привет, Ada"' in i18n.aria_attrs("page.hello", name="Ada")


def test_aria_attrs_leaves_out_a_language_without_its_own_text(russian_on):
    assert "data-aria-he" not in i18n.aria_attrs("page.only_en")


def test_placeholder_attrs_writes_a_third_language_hint(russian_on):
    assert 'data-ru-placeholder="Привет, Ada"' in i18n.placeholder_attrs("page.hello", name="Ada")


def test_the_language_list_carries_no_interface_text(strict_catalogs):
    assert strict_catalogs.client_catalog(with_strings=False)["strings"] == {"en": {}, "he": {}}


def test_legal_pages_carry_the_language_list():
    import app as flask_app

    body = flask_app.app.test_client().get("/about").get_data(as_text=True)
    assert 'id="i18n-catalog"' in body


# ── Languages beyond English and Hebrew ──────────────────────────────────────

@pytest.mark.parametrize("code", [c for c in i18n.CATALOGS.enabled if c not in ("en", "he")])
def test_each_switched_on_language_passes_the_catalog_check(code):
    from scripts.check_locale import check
    assert check(code) == []


def test_check_locale_reports_each_fault_and_exits_1(tmp_path, monkeypatch, capsys):
    from scripts import check_locale

    def write(name, data):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    write("meta.json", {"locales": [{"code": "he", "script": "Hebrew"}], "keep_names": ["Sefaria"],
                        "script_exempt": ["shell.brand"]})
    write("en/shell.json", {"hi": "Hi {name}", "gone": "Gone", "blank": "B", "latin": "L", "brand": "B",
                            "kept": "On {name}", "number": "7"})
    write("en/privacy.json", {"body": "Legal"})
    write("en/terms.json", {"body": "Legal"})
    write("en/menu.json", {"a": "A"})
    write("he/shell.json", {"hi": "שלום", "blank": " ", "latin": "Latin still", "brand": "Shelah",
                            "kept": "ב-Sefaria {name}", "number": "7", "extra": "עוד"})
    monkeypatch.setattr(check_locale, "LOCALES", tmp_path)
    monkeypatch.setattr("sys.argv", ["check_locale.py", "he"])

    assert check_locale.main() == 1
    assert check_locale.check("he") == [
        "menu: file missing",  # missing legal files are allowed, this one is not
        "shell.gone: missing",
        "shell.extra: not in English",
        "shell.blank: empty",
        "shell.hi: placeholders differ",
        "shell.latin: mostly not Hebrew: 'Latin still'",
    ]
    assert "he: 6 problem(s)" in capsys.readouterr().out


def test_check_locale_passes_a_catalog_that_is_complete(monkeypatch, capsys):
    from scripts import check_locale

    monkeypatch.setattr("sys.argv", ["check_locale.py", "he"])
    monkeypatch.setattr(check_locale, "check", lambda code: [])
    assert check_locale.main() == 0
    assert "he: 0 problem(s)" in capsys.readouterr().out
