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
