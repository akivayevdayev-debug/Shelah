"""siddur_meta falls back to the home <head> instead of raising when the
rite or service is unknown (the route 404s these first; this is the guard)."""

from backend import page_meta


def test_siddur_meta_unknown_rite_is_home_meta(test_client):
    with test_client.application.test_request_context("/siddur/nope"):
        assert page_meta.siddur_meta("no-such-rite") == page_meta.home_meta()


def test_siddur_meta_unknown_service_is_home_meta(test_client):
    from backend import siddur_data

    with test_client.application.test_request_context("/siddur"):
        rite = siddur_data.DEFAULT_RITE
        assert page_meta.siddur_meta(rite, "no-such-service") == page_meta.home_meta()


def test_a_translated_siddur_page_is_described_in_that_language(test_client):
    from backend import i18n, siddur_data

    rite = siddur_data.DEFAULT_RITE
    _, service = next(siddur_data.iter_services(rite))
    with test_client.application.test_request_context("/siddur?lang=he"):
        meta = page_meta.siddur_meta(rite, service["slug"])
    with test_client.application.test_request_context("/siddur"):
        english = page_meta.siddur_meta(rite, service["slug"])
    assert "siddur on" in english["description"]
    assert meta["description"] != english["description"] and i18n.translate(
        "he", "page_meta.site_name") in meta["title"]


def test_book_names_follow_the_page_language(test_client):
    from backend import i18n

    book = i18n.CATALOGS.lookup("fr", i18n.NAMES_PREFIX + "Genesis")
    assert book and book != "Genesis"
    with test_client.application.test_request_context("/?lang=fr"):
        assert page_meta._own_ref("Genesis 2:4") == f"{book} 2:4"
        assert page_meta._own_ref("Genesis") == book
        assert page_meta._own_ref("No Such Book 3") == "No Such Book 3"
        assert page_meta._own_ref("No Such Book") == "No Such Book"
    assert page_meta._own_ref("Genesis 2") == "Genesis 2"  # no request (the sitemap) is English
