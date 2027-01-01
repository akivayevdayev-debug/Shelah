"""
Tests for backend/cache_policy.py.

Covers both the pure classification function and its two call sites:
app.py's Flask after_request hook (WSGI-mounted routes) and asgi.py's
request_id_middleware (native FastAPI routes, which previously shipped
with NO Cache-Control header at all -- see the regression test at the
bottom of this file).
"""

from __future__ import annotations

import re

import pytest

import app as flask_app_module
from backend import cache_policy


# ─── classify_cache_tier: pure unit tests ───────────────────────────────────

@pytest.mark.parametrize("path", [
    "/api/library/leaf-refs",
    "/api/library/popular",
    "/api/texts-index",
    "/api/text/Genesis.1.1",
    "/api/prayer/shema",
    "/api/siddur/full/shacharit",
    "/api/library/category/Torah",
])
def test_classify_cache_tier_immutable_paths(path):
    assert cache_policy.classify_cache_tier("GET", path) == cache_policy.CACHE_TIER_IMMUTABLE


@pytest.mark.parametrize("path", [
    "/api/zmanim",
    "/api/zmanim/month",
    "/api/holidays",
])
def test_classify_cache_tier_dated_paths(path):
    assert cache_policy.classify_cache_tier("GET", path) == cache_policy.CACHE_TIER_DATED


@pytest.mark.parametrize("path", ["/api/parasha", "/api/daily-study"])
def test_current_answers_are_cached_at_the_edge_but_never_served_expired(path):
    """Their URLs carry no date, so stale-while-revalidate would show last
    week's parasha, or yesterday's study page, for up to a day."""
    policy = cache_policy.classify_cache_tier("GET", path)
    assert "s-maxage=3600" in policy
    assert "stale-while-revalidate" not in policy


@pytest.mark.parametrize("path", [
    "/api/communities/list",
    "/api/communities",
    "/api/prayers/list",
    "/api/word/meaning",
    "/api/library/search",
    "/api/search/suggest",
    "/api/geocode",
    "/api/community/ashkenazi",
    "/api/community/ashkenazi/timeline",
])
def test_classify_cache_tier_corpus_paths(path):
    assert cache_policy.classify_cache_tier("GET", path) == cache_policy.CACHE_TIER_CORPUS


@pytest.mark.parametrize("path", [
    "/api/feedback",
    "/api/client-errors",
    "/ask",
    "/set_location",
])
def test_classify_cache_tier_private_paths(path):
    assert cache_policy.classify_cache_tier("GET", path) == cache_policy.CACHE_TIER_PRIVATE


def test_classify_cache_tier_unmatched_path_is_untouched():
    # Not /api/*, /ask, or /set_location -- caller's own static/HTML branch
    # decides, so this module must not opine.
    assert cache_policy.classify_cache_tier("GET", "/") is None
    assert cache_policy.classify_cache_tier("GET", "/service-worker.js") is None


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_classify_cache_tier_non_get_never_promoted_even_on_a_cacheable_path(method):
    # A write endpoint is never cacheable by definition, regardless of path.
    assert cache_policy.classify_cache_tier(method, "/api/library/index") == cache_policy.CACHE_TIER_PRIVATE


def test_classify_cache_tier_unknown_api_path_defaults_private():
    assert cache_policy.classify_cache_tier("GET", "/api/some-new-route") == cache_policy.CACHE_TIER_PRIVATE


# ─── app.py's Flask after_request hook ──────────────────────────────────────

def test_flask_response_gets_immutable_cache_header(test_client):
    resp = test_client.get("/api/texts-index")
    assert resp.headers.get("Cache-Control") == cache_policy.CACHE_TIER_IMMUTABLE


def test_flask_response_gets_private_cache_header_for_ask(test_client):
    resp = test_client.post("/ask", json={"question": "test"})
    assert resp.headers.get("Cache-Control") == cache_policy.CACHE_TIER_PRIVATE


# ─── Vary: Cookie must not defeat CDN caching ───────────────────────────────

def test_static_asset_carries_no_vary_cookie_header(test_client):
    """Regression test: a static-asset request never reads
    or writes Flask's session, so it must not be marked "accessed" and must
    not get `Vary: Cookie` stamped on it -- that header becomes part of
    Vercel's edge-cache key and silently defeats CDN caching for every
    response that carries it, which is exactly what shipped from
    app.py's old unconditional `apply_session_cookie_policy()` before_request
    hook (removed by this fix)."""
    resp = test_client.get("/static/css/tokens.css")
    assert resp.status_code == 200
    assert "cookie" not in (resp.headers.get("Vary") or "").lower()


def test_anonymous_index_request_carries_no_vary_cookie_header(test_client):
    """Same regression as above for the index page: an anonymous request
    that never calls get_engine()/set_location() must not touch the
    session, so it must not get Vary: Cookie either."""
    resp = test_client.get("/")
    assert resp.status_code == 200
    assert "cookie" not in (resp.headers.get("Vary") or "").lower()


def test_set_location_request_still_gets_vary_cookie_header(test_client):
    """A route that genuinely writes to the session must still mark it
    accessed -- this response IS request-specific (it depends on the
    caller's own cookie) and is already forced to the private cache tier
    (see test_classify_cache_tier_private_paths above), so Vary: Cookie
    here is correct, not a regression."""
    resp = test_client.post(
        "/set_location",
        json={"lat": 40.7, "lon": -74.0},
        headers={"Origin": "http://localhost"},
    )
    assert resp.status_code == 200
    assert "cookie" in (resp.headers.get("Vary") or "").lower()


def test_daily_study_carries_no_vary_cookie_header(test_client):
    """Regression test: /api/daily-study is CACHE_TIER_DATED
    (public, CDN-cacheable) but used to call get_engine(), which touches
    Flask's session even though get_daily_learning() never uses lat/lon --
    a narrower recurrence of the same defect on a route the first
    verification pass didn't probe. Fixed by calling sefaria.get_daily_study()
    directly instead of going through get_engine()."""
    resp = test_client.get("/api/daily-study")
    assert resp.status_code == 200
    assert "cookie" not in (resp.headers.get("Vary") or "").lower()


def test_flask_g_force_private_overrides_table():
    """A route that sets g.cache_tier_force_private = True must win over
    whatever classify_cache_tier() would otherwise return for that path,
    even if the path itself is in a public tier -- this is the escape
    hatch backend/routes_calendar.py uses for the session-fallback branches
    of /api/zmanim, /api/zmanim/month, and /api/holidays. Exercised via a
    request context + direct hook call rather than registering a scratch
    route, so it doesn't leave a stray endpoint on the shared app object."""
    from flask import Response, g

    with flask_app_module.app.test_request_context("/api/zmanim"):
        g.cache_tier_force_private = True
        response = flask_app_module.apply_response_cache_policy(Response())

    assert response.headers.get("Cache-Control") == cache_policy.CACHE_TIER_PRIVATE


def test_flask_response_carries_deploy_hash_header_when_configured(test_client, monkeypatch):
    monkeypatch.setattr(flask_app_module, "SENTRY_RELEASE", "abc123deadbeef")
    resp = test_client.get("/api/texts-index")
    assert resp.headers.get("X-Deploy-Hash") == "abc123deadbeef"


def test_flask_private_response_never_carries_deploy_hash_header(test_client, monkeypatch):
    monkeypatch.setattr(flask_app_module, "SENTRY_RELEASE", "abc123deadbeef")
    resp = test_client.post("/ask", json={"question": "test"})
    assert "X-Deploy-Hash" not in resp.headers


# ─── asgi.py's request_id_middleware (native FastAPI routes) ───────────────

async def test_native_route_previously_had_no_cache_control_now_gets_private(fastapi_client):
    """Regression test: before backend/cache_policy.py existed, native
    FastAPI routes (matched before the WSGIMiddleware Flask mount) never
    passed through app.py's after_request hook and shipped with NO
    Cache-Control header whatsoever. /api/async/health is one such route
    and isn't in any public tier, so it must now get an explicit
    private/no-store rather than staying unset."""
    resp = await fastapi_client.get("/api/async/health")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == cache_policy.CACHE_TIER_PRIVATE


# ─── Siddur v2 + error responses (Prayers audit R7) ─────────────────────────

@pytest.mark.parametrize("path, tier", [
    ("/api/siddur/v2/service/edot-hamizrach/shacharit", cache_policy.CACHE_TIER_IMMUTABLE),
    ("/api/siddur/v2/day", cache_policy.CACHE_TIER_IMMUTABLE),
    ("/api/siddur/v2/toc/edot-hamizrach", cache_policy.CACHE_TIER_CORPUS),
])
def test_classify_cache_tier_siddur_v2(path, tier):
    assert cache_policy.classify_cache_tier("GET", path) == tier


@pytest.mark.parametrize("status", [400, 404, 429, 500, 502, 503])
@pytest.mark.parametrize("path", ["/api/text/Genesis.1.1", "/api/siddur/full/shacharit", "/api/zmanim", "/api/prayers/list"])
def test_error_responses_are_never_publicly_cached(path, status):
    assert cache_policy.classify_cache_tier("GET", path, status) == cache_policy.CACHE_TIER_PRIVATE


@pytest.mark.parametrize("status", [200, 204, 301, 304, 308])
def test_success_and_redirect_statuses_keep_their_tier(status):
    assert cache_policy.classify_cache_tier("GET", "/api/text/Genesis.1.1", status) == cache_policy.CACHE_TIER_IMMUTABLE


def test_status_defaults_to_success_for_existing_callers():
    assert cache_policy.classify_cache_tier("GET", "/api/text/Genesis.1.1") == cache_policy.CACHE_TIER_IMMUTABLE


def test_a_404_through_the_flask_hook_is_private(test_client):
    response = test_client.get("/api/siddur/v2/service/edot-hamizrach/not-a-service")
    assert response.status_code == 404
    assert response.headers["Cache-Control"] == cache_policy.CACHE_TIER_PRIVATE


# ─── Content-hashed /static URLs are immutable ──────────────────────────────

def test_static_asset_with_a_content_hash_is_cached_for_a_year_immutable(test_client):
    from backend import module_versions

    url = module_versions.asset_url("css/tokens.css")
    assert "?v=" in url
    resp = test_client.get(url)
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "public, max-age=31536000, immutable"


def test_hashed_module_urls_from_the_import_map_are_immutable_too(test_client):
    from backend import module_versions

    resp = test_client.get(module_versions.module_url("main.js"))
    assert resp.status_code == 200
    assert "immutable" in resp.headers["Cache-Control"]


@pytest.mark.parametrize("query", ["", "?v=20261003-t4", "?v=0123456789", "?v=0123456789ab&x=1"])
def test_static_asset_without_a_content_hash_keeps_the_short_ttl(test_client, query):
    """A hand-written version proves nothing about the bytes -- it is only as
    good as someone remembering to bump it -- so it never gets the long TTL."""
    resp = test_client.get(f"/static/css/tokens.css{query}")
    assert resp.status_code == 200
    cache_control = resp.headers["Cache-Control"]
    if query == "?v=0123456789ab&x=1":
        # `v` is still a hash here; extra params do not change what it names.
        assert "immutable" in cache_control
    else:
        assert "immutable" not in cache_control
        assert "max-age=300" in cache_control


def test_a_missing_hashed_static_file_is_not_cached_immutable(test_client):
    resp = test_client.get("/static/css/nope.css?v=0123456789ab")
    assert resp.status_code == 404
    assert "immutable" not in (resp.headers.get("Cache-Control") or "")


def test_html_pages_and_the_service_worker_are_never_immutable(test_client):
    for path in ("/", "/terms", "/service-worker.js"):
        assert "immutable" not in test_client.get(path).headers.get("Cache-Control", ""), path


def test_fonts_are_cached_for_a_month_without_a_hash(test_client):
    """A font is requested by a fixed URL from a stylesheet, so it cannot carry
    a content hash; a changed font ships under a new file name."""
    resp = test_client.get("/static/fonts/SILEOT.woff2")
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "public, max-age=2592000"


def test_a_missing_font_is_not_cached_for_a_month(test_client):
    resp = test_client.get("/static/fonts/nope.woff2")
    assert resp.status_code == 404
    assert "2592000" not in (resp.headers.get("Cache-Control") or "")


# ── HTML pages at Vercel's edge ──────────────────────────────────────────────

@pytest.mark.parametrize("path", ["/", "/tanakh", "/parasha", "/parasha/shemot", "/about"])
def test_a_page_is_kept_long_at_the_edge(test_client, path):
    from app import HTML_EDGE_CACHE_CONTROL

    assert test_client.get(path).headers.get("Vercel-CDN-Cache-Control") == HTML_EDGE_CACHE_CONTROL


def test_browsers_keep_the_five_minute_page_cache(test_client):
    assert test_client.get("/").headers["Cache-Control"] == "public, max-age=300, must-revalidate"


def test_a_missing_page_is_kept_only_briefly_at_the_edge(test_client):
    """Long enough to absorb a crawler repeating a dead URL, short enough that
    a text which failed to load is not "missing" for long after it returns."""
    response = test_client.get("/no-such-page-anywhere")
    assert response.status_code == 404
    assert response.headers["Vercel-CDN-Cache-Control"] == "public, max-age=300"


# ── Scanner probes ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", [
    "/wp-login.php", "/wp-admin/install", "/blog/wp-includes/wlwmanifest.xml", "/xmlrpc.php",
    "/.env", "/.git/config", "/app/.env.bak", "/backup.sql", "/site.zip", "/config.ini", "/index.PHP",
])
def test_a_scanner_probe_gets_a_tiny_404_kept_for_a_day(test_client, path):
    response = test_client.get(path)
    assert response.status_code == 404
    assert response.get_data() == b"Not found"
    assert response.mimetype == "text/plain"
    assert response.headers["Vercel-CDN-Cache-Control"] == "public, max-age=86400"
    assert response.headers["Cache-Control"] == "public, max-age=86400"


@pytest.mark.parametrize("path", ["/.well-known/security.txt", "/no-such-page", "/text.old-things"])
def test_an_ordinary_missing_address_still_gets_the_404_page(test_client, path):
    response = test_client.get(path)
    assert (response.status_code, response.mimetype) == (404, "text/html")


def test_an_api_404_is_never_treated_as_a_probe(test_client):
    response = test_client.get("/api/nope.php")
    assert response.headers["Cache-Control"] == cache_policy.CACHE_TIER_PRIVATE
    assert "Vercel-CDN-Cache-Control" not in response.headers


_PROBE_SAMPLES = {"int": "1", "path": "Genesis.1.1", "string": "Ashkenazi", "default": "Ashkenazi"}


def test_no_route_of_either_app_looks_like_a_probe():
    """Every rule, with plausible values in its variables, plus real refs and
    names: none of them may match the scanner pattern."""
    import asgi

    rules = [str(rule) for rule in flask_app_module.app.url_map.iter_rules()]
    rules += [getattr(route, "path", "") for route in asgi.fastapi_app.routes]
    paths = [re.sub(r"<(?:(\w+):)?\w+>", lambda m: _PROBE_SAMPLES[m.group(1) or "default"], rule) for rule in rules]
    paths += [
        "/text/Genesis.1.1", "/text/Shulchan_Arukh,_Orach_Chayim.1", "/api/text/I_Samuel.1",
        "/prayer/Modeh%20Ani", "/community/Ashkenazi", "/siddur/edot-hamizrach/shacharit", "/sitemap-1.xml",
    ]
    assert paths
    for path in paths:
        assert not flask_app_module.is_scanner_path(path), path


# ── The library tree ────────────────────────────────────────────────────────

def test_the_library_tree_is_kept_for_a_week_at_the_edge_and_an_hour_in_the_browser():
    assert cache_policy.classify_cache_tier("GET", "/api/library/index") == (
        "public, max-age=3600, s-maxage=604800, stale-while-revalidate=604800")


def test_an_api_answer_gets_no_page_edge_header(test_client):
    assert "Vercel-CDN-Cache-Control" not in test_client.get("/api/texts-index").headers
