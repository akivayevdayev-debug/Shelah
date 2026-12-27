"""
The decoy layer (backend/decoys.py, backend/decoy_pages.py): off by default;
when on, addresses no page of the site uses lead a probe into static pages, and
nothing about the real site changes.
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import ipaddress
import json
import logging
import re
from pathlib import Path
from urllib.parse import urljoin

import pytest
from starlette.testclient import TestClient
from werkzeug.exceptions import MethodNotAllowed, NotFound

from backend import decoy_pages, decoys, logging_setup, rate_limit
from backend.helpers import SECURITY_RESPONSE_HEADERS
from scripts import vercel_build
from tests.test_vercel_cdn import _cdn_headers

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
SECRET = "unit-test-secret-0123456789abcdef"
BROWSER = {
    "user-agent": "Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 Safari/605.1.15",
    "accept": "text/html", "accept-language": "en-US", "sec-fetch-mode": "navigate",
    "x-forwarded-for": "203.0.113.7",
}
# A script: not a page visit, but it sends what keeps the "scripted" point off.
FETCH = {**BROWSER, "accept": "*/*", "sec-fetch-mode": "cors"}
GOOGLEBOT = {"user-agent": "Mozilla/5.0 (compatible; Googlebot/2.1)", "x-forwarded-for": "198.51.100.3"}
CLAUDEBOT = {"user-agent": "Mozilla/5.0 (compatible; ClaudeBot/1.0)", "x-forwarded-for": "198.51.100.4"}
GIVEAWAYS = re.compile(rb"honey|decoy|trap|tar\s?pit|fake|canary|bait", re.IGNORECASE)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setenv("DECOY_SECRET", SECRET)
    monkeypatch.delenv("DECOYS_ENABLED", raising=False)
    monkeypatch.setattr(rate_limit, "_store", rate_limit._InMemoryStore())
    decoys.reset()
    yield
    decoys.reset()


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("DECOYS_ENABLED", "true")


@pytest.fixture
def client():
    from asgi import fastapi_app
    with TestClient(fastapi_app, follow_redirects=False) as c:
        yield c


@pytest.fixture
def alerts(monkeypatch):
    sent = []
    monkeypatch.setattr(logging_setup, "_capture_backend_error",
                        lambda event, error, context=None: sent.append((event, str(error), context)))
    return sent


def _ticket_of(response) -> str:
    text = response.headers.get("location") or response.text
    return re.search(r'/([A-Za-z0-9_-]{32})"', text)[1]


def _recorded() -> list:
    return asyncio.run(decoys.digest())["hits"]


def _enter(client, path="/old-admin", headers=FETCH, **kwargs):
    return client.get(path, headers=headers, **kwargs)


def _snapshot(response):
    headers = {k: v for k, v in response.headers.items()
               if k not in ("x-request-id", "date", "content-security-policy", "set-cookie")}
    body = re.sub(rb"sha256-[A-Za-z0-9+/=]+", b"", response.content)
    return response.status_code, headers, body


# ── off ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", sorted(decoys.ENTRANCES))
def test_off_every_decoy_path_answers_as_without_the_layer(client, monkeypatch, path):
    off = _snapshot(client.get(path, headers=BROWSER))
    # "Without the layer": the middleware handing everything straight on.
    monkeypatch.setattr(decoys, "match", lambda *a: None)
    monkeypatch.setenv("DECOYS_ENABLED", "true")
    assert _snapshot(client.get(path, headers=BROWSER)) == off
    assert b'action="/' not in off[2]


@pytest.mark.parametrize("value", [None, "false", "0"])
def test_off_by_default_and_without_a_usable_secret(client, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv("DECOYS_ENABLED", value)
    assert _enter(client).status_code == 404
    monkeypatch.setenv("DECOYS_ENABLED", "true")
    monkeypatch.setenv("DECOY_SECRET", "")
    monkeypatch.setenv("FLASK_SECRET_KEY", "short")
    assert _enter(client).status_code == 404
    monkeypatch.setenv("FLASK_SECRET_KEY", SECRET)
    assert _enter(client).status_code == 200


# ── paths ──────────────────────────────────────────────────────────────────

def test_no_decoy_path_is_a_real_route_or_advertised(client):
    import app as flask_app_module
    from asgi import fastapi_app
    from starlette.routing import Match

    for path in decoys.ENTRANCES:
        for candidate in (path, path + "/"):
            for route in fastapi_app.router.routes:
                if getattr(route, "path", "") in ("", "/"):  # the Flask mount
                    continue
                scope = {"type": "http", "path": candidate, "method": "GET", "root_path": "", "headers": []}
                assert route.matches(scope)[0] is Match.NONE, (candidate, route)
            adapter = flask_app_module.app.url_map.bind("shelah.org")
            try:
                endpoint, _ = adapter.match(candidate, method="GET")
            except NotFound:
                continue
            except MethodNotAllowed:
                endpoint = "a route for another method"
            rule = adapter.match(candidate, method="GET", return_rule=True)[0].rule
            assert rule.startswith("/<path:"), (candidate, endpoint)
    advertised = client.get("/robots.txt", headers=BROWSER).text + client.get("/sitemap.xml", headers=BROWSER).text
    for path in decoys.ENTRANCES:
        assert not re.search(re.escape(path) + r"(?![\w-])", advertised), path
    firewall = ("/.env", "/.git", "/wp-admin", "/vendor", "/phpmyadmin")
    assert not any(p == f or p.startswith(f + "/") for p in decoys.ENTRANCES for f in firewall)
    assert not decoys.ENTRANCES & {"/signin", "/signup", "/admin/feedback", "/admin/security",
                                   "/docs", "/openapi.json", "/redoc", "/api/export/chapter"}


@pytest.mark.parametrize("path", ["/api/export/chapter", "/admin/feedback", "/signin", "/admin/security",
                                  "/login/extra", "/LOGIN"])
def test_neighbouring_paths_are_left_alone(on, client, path):
    assert decoys.match(path, "GET") is None


# ── entrances ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", sorted(decoys.ENTRANCES - decoys.JSON_ENTRANCES))
def test_an_entrance_answers_with_the_access_code_page(on, client, path):
    for candidate in (path, path + "/"):
        response = _enter(client, candidate)
        assert response.status_code == 200
        assert re.search(f'action="{re.escape(path)}/[A-Za-z0-9_-]{{32}}"', response.text)
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("path", sorted(decoys.JSON_ENTRANCES))
def test_an_api_shaped_entrance_answers_json_pointing_at_a_page(on, client, path):
    for response in (_enter(client, path), client.post(path, headers=FETCH, content=b"{}")):
        assert response.status_code in (200, 401)
        assert response.headers["content-type"] == "application/json"
        data = response.json()
        assert re.search(f'"{re.escape(path)}/[A-Za-z0-9_-]{{32}}"', json.dumps(data))
        assert not re.search(r"key|token|secret|password", json.dumps(data).replace(_ticket_of(response), ""), re.I)


def test_post_and_head_to_an_entrance(on, client):
    assert b"Access code" in client.post("/wp-login.php", headers=FETCH, content=b"log=a").content
    head = client.head("/old-admin", headers=FETCH)
    assert head.status_code == 200 and not head.content
    assert client.put("/old-admin", headers=FETCH).status_code == 404


def test_every_answer_is_noindex_with_the_site_security_headers(on, client):
    entrance = _enter(client)
    ticket = _ticket_of(entrance)
    responses = [
        entrance,
        _enter(client, "/graphql"),
        client.get(f"/old-admin/{ticket}", headers=FETCH),
        client.post(f"/old-admin/{ticket}", headers=FETCH, content=b"code=1"),
    ]
    for response in responses:
        assert response.headers["x-robots-tag"] == "noindex, nofollow"
        assert response.headers["cache-control"] == "no-store"
        for name, value in SECURITY_RESPONSE_HEADERS.items():
            assert response.headers[name] == value, name
        assert "set-cookie" not in response.headers
        extra = {k for k in response.headers if k.startswith("x-")}
        assert extra <= {"x-robots-tag", "x-request-id", "x-frame-options", "x-content-type-options"}
        head = "\n".join(f"{k}: {v}" for k, v in response.headers.items()).encode()
        body = response.content.replace(ticket.encode(), b"")
        assert not GIVEAWAYS.search(head + body), GIVEAWAYS.search(head + body)


# ── the walk ───────────────────────────────────────────────────────────────

def test_a_walk_goes_from_the_form_into_static_pages(on, client, tmp_path):
    decoy_pages.write(tmp_path)
    ticket = _ticket_of(_enter(client))
    response = client.post(f"/old-admin/{ticket}", headers=FETCH, content=b"code=abc")
    assert response.status_code == 303
    url = response.headers["location"]
    seen = set()
    for step in range(30):
        assert url.startswith("/static/r/") and url not in seen, url
        seen.add(url)
        page = (tmp_path / url.split("/")[-1].split("?")[0]).read_text()
        links = [urljoin(url, link) for link in re.findall(r'href="([^"]+)"', page)]
        url = next(link for link in links[step % len(links):] + links if link not in seen)


def test_forged_altered_and_expired_tickets_get_todays_answer(on, client, monkeypatch):
    good = _ticket_of(_enter(client))
    raw = base64.urlsafe_b64decode(good)
    altered = [base64.urlsafe_b64encode(raw[:i] + bytes([raw[i] ^ 1]) + raw[i + 1:]).decode() for i in (0, 5, 11, 23)]
    bad = [(m, f"/old-admin/{t}", FETCH) for t in (*altered, "A" * 32) for m in ("GET", "HEAD", "POST")]
    now = decoys.time.time()
    for requests, moment in ((bad, now), ([("GET", f"/old-admin/{good}", FETCH), ("POST", f"/old-admin/{good}", FETCH)],
                                          now + decoys.TICKET_SECONDS + 5)):
        monkeypatch.setattr(decoys.time, "time", lambda: moment)
        before = _without_the_layer(monkeypatch, client, requests)
        monkeypatch.setenv("DECOYS_ENABLED", "true")
        assert _send(client, requests) == before
    assert [hit["path"] for hit in _recorded()] == ["/old-admin"]  # the one real entrance


def test_a_ticket_does_not_depend_on_the_address(on, client):
    ticket = _ticket_of(_enter(client))
    moved = {**FETCH, "x-forwarded-for": "198.51.100.200", "user-agent": "curl/8"}
    assert client.get(f"/old-admin/{ticket}", headers=moved).status_code == 200


# ── the real site is untouched ─────────────────────────────────────────────

REAL = ["/", "/about", "/text/Genesis.1", "/robots.txt", "/sitemap.xml", "/api/library/popular",
        "/admin/feedback", "/signin", "/no-such-page", "/x.php", "/static/favicon.svg", "/api/export/chapter"]


@pytest.mark.parametrize("headers", [BROWSER, GOOGLEBOT, CLAUDEBOT], ids=["browser", "googlebot", "claudebot"])
def test_real_pages_are_identical_on_and_off(client, monkeypatch, headers):
    before = [_snapshot(client.get(path, headers=headers)) for path in REAL]
    monkeypatch.setenv("DECOYS_ENABLED", "true")
    assert client.get("/wp-login.php", headers=FETCH).status_code == 200
    rate_limit._store = rate_limit._InMemoryStore()  # the first pass used the crawler's quota
    after = [_snapshot(client.get(path, headers=headers)) for path in REAL]
    for path, a, b in zip(REAL, before, after):
        for volatile in ("retry-after", "content-length", "x-deploy-hash", "expires"):
            a[1].pop(volatile, None), b[1].pop(volatile, None)
        assert a == b, path


def test_other_scanner_paths_still_get_the_tiny_404(on, client):
    for path in ("/x.php", "/wp-config.php", "/.env.production", "/dump.sql"):
        response = client.get(path, headers=BROWSER)
        assert response.status_code == 404 and response.content == b"Not found", path


def test_an_entrance_is_not_counted_against_the_page_quota(on, client, monkeypatch):
    limited = []
    real = rate_limit.RateLimitMiddleware.__call__

    async def spy(self, scope, receive, send):
        limited.append(scope["path"])
        await real(self, scope, receive, send)

    monkeypatch.setattr(rate_limit.RateLimitMiddleware, "__call__", spy)
    assert _enter(client).status_code == 200
    assert "/old-admin" not in limited


# ── nothing real is touched ────────────────────────────────────────────────

def test_no_database_auth_or_file_access_on_the_way(on, client, monkeypatch, alerts):
    import app as flask_app_module
    from backend import auth

    def boom(*args, **kwargs):
        raise AssertionError("decoy code reached something real")

    monkeypatch.setattr(flask_app_module, "_get_supabase_client", boom)
    monkeypatch.setattr(auth, "_verify_clerk_token", boom)
    client.get("/api/async/health")  # loads whatever the first request loads
    ticket = _ticket_of(_enter(client))
    monkeypatch.setattr("builtins.open", boom)
    monkeypatch.setattr(Path, "read_bytes", boom)
    monkeypatch.setattr(Path, "read_text", boom)
    assert _enter(client, "/backup").status_code == 200
    assert client.get(f"/old-admin/{ticket}", headers=FETCH).status_code == 200
    assert client.post(f"/old-admin/{ticket}", headers=FETCH).status_code == 303
    assert _recorded()


def test_a_ticket_opens_nothing_protected(on, client):
    ticket = _ticket_of(_enter(client))
    for headers in ({"authorization": f"Bearer {ticket}"}, {"cookie": f"__session={ticket}"}):
        assert client.get("/api/devtools/security-digest", headers=headers).status_code == 401
        assert client.get("/api/devtools/feedback-digest", headers=headers).status_code == 401


def test_the_submitted_body_is_never_kept_anywhere(on, client, alerts, caplog):
    marker = "MARKER-d41d8cd98f"
    caplog.set_level(logging.DEBUG)
    ticket = _ticket_of(_enter(client, "/backup"))
    client.get(f"/backup/{marker}/users/1/", headers=FETCH)
    for path in (f"/backup/{ticket}", "/wp-login.php", "/graphql"):
        client.post(path, headers=FETCH, content=f"code={marker}&password={marker}".encode())
    client.get(f"/login?password={marker}", headers={**FETCH, "cookie": f"s={marker}",
                                                    "authorization": f"Basic {marker}", "user-agent": f"x password={marker}",
                                                    "accept-language": marker, "sec-ch-ua": marker,
                                                    "sec-fetch-site": marker, "accept": marker})
    stored = json.dumps(asyncio.run(decoys.digest()))
    store = rate_limit.get_shared_store()
    # Left out: the app's own request line, which names the path of every request,
    # real or not, as it did before this layer.
    logged = "\n".join(r.getMessage() + repr(r.__dict__) for r in caplog.records
                       if not r.name.startswith("httpx") and "request_complete" not in str(r.__dict__))
    everything = stored + repr(alerts) + logged + repr(store.__dict__) + repr(decoys._memory.__dict__)
    assert alerts, "this client should have been flagged"
    assert marker not in everything


# ── recording and scoring ──────────────────────────────────────────────────

def test_a_record_keeps_only_shortened_and_allowlisted_values(on, client):
    _enter(client, "/config.json", headers={**FETCH, "user-agent": "a\x1b[31m" + "u" * 999,
                                            "x-forwarded-for": "203.0.113.77", "cookie": "c=1"})
    (hit,) = _recorded()
    assert hit["net"] == "203.0.113.0/24"
    assert "203.0.113.77" not in json.dumps(hit)
    assert re.fullmatch(r"[\w+ -]+ #[0-9a-f]+", hit["ua"]), hit["ua"]
    assert set(hit["headers"]) <= {"accept", "accept-language", "sec-fetch-mode", "sec-fetch-site",
                                   "sec-fetch-dest", "sec-fetch-user", "sec-ch-ua"}
    assert hit["path"] == "/config.json" and hit["method"] == "GET"
    decoys.reset()
    rate_limit._store = rate_limit._InMemoryStore()
    _enter(client, headers={**FETCH, "x-forwarded-for": "2001:db8:1:2:3:4:5:6"})
    assert _recorded()[0]["net"] == "2001:db8:1::/48"


def test_one_hit_never_flags_and_two_paths_do(on, client, alerts):
    bare = {"x-forwarded-for": "203.0.113.9"}  # no browser headers: the most one hit can score
    _enter(client, "/.env.local", headers=bare)
    assert _recorded()[0]["flag"] is False and not alerts
    for _ in range(5):
        _enter(client, "/.env.local", headers=bare)
    assert not alerts, "one path, however often, is not enough"
    _enter(client, "/backup", headers=bare)
    assert _recorded()[0]["flag"] is True
    assert len(alerts) == 1
    for path in ("/export", "/old-admin", "/db-backup"):
        _enter(client, path, headers=bare)
    assert len(alerts) == 1, "at most one alert per client per day"


def test_scores_halve_about_every_hour(on, client, alerts, monkeypatch):
    start = decoys.time.time()
    _enter(client, "/config.json")
    monkeypatch.setattr(decoys.time, "time", lambda: start + 3600)
    _enter(client, "/login")
    assert _recorded()[0]["score"] == pytest.approx(3 / 2 + 1 + 2)


def test_a_form_submission_flags_even_from_another_address(on, client, alerts):
    ticket = _ticket_of(_enter(client, "/backup"))
    assert not alerts
    moved = {**FETCH, "x-forwarded-for": "198.51.100.99"}
    client.post(f"/backup/{ticket}", headers=moved)
    assert len(alerts) == 1
    assert "198.51.100.99" not in repr(alerts)


def test_same_fingerprint_in_one_network_counts_a_little(on, client):
    for host in (1, 2):
        _enter(client, "/login", headers={**FETCH, "x-forwarded-for": f"203.0.113.{host}"})
    assert [hit["score"] for hit in _recorded()] == [2, 1]


def test_recording_stops_at_the_daily_cap_and_the_entrance_still_answers(on, client, monkeypatch):
    monkeypatch.setattr(decoys, "DAILY_CAP", 3)
    assert [_enter(client).status_code for _ in range(8)] == [200] * 8
    assert len(_recorded()) == 3


def test_a_broken_store_never_breaks_the_entrance(on, client, monkeypatch):
    class Broken(rate_limit._InMemoryStore):
        remote = True
        async def _guarded(self, command):
            raise rate_limit._StoreUnavailable("down")
        async def get(self, key):
            raise rate_limit._StoreUnavailable("down")
        async def incr(self, *args):
            raise rate_limit._StoreUnavailable("down")

    monkeypatch.setattr(rate_limit, "_store", Broken())
    ticket = _ticket_of(_enter(client))
    assert client.get(f"/old-admin/{ticket}", headers=FETCH).status_code == 200
    assert len(decoys._memory.log) == 1


class _FakeRedis(rate_limit._InMemoryStore):
    """A remote store that counts commands and runs this module's two scripts."""
    remote = True

    def __init__(self):
        super().__init__()
        self.commands, self.kv, self.log = [], {}, {}

    async def _guarded(self, command):
        return await command(self)

    async def eval(self, script, numkeys, *args):
        self.commands.append("EVAL")
        keys, argv = args[:numkeys], args[numkeys:]
        if script == decoys.READ_SCRIPT:
            self.kv[keys[0]] = n = self.kv.get(keys[0], 0) + 1
            return [n] if n > int(argv[0]) else [n, *(self.kv.get(k, "") for k in keys[1:])]
        assert script == decoys.WRITE_SCRIPT
        for key, value in zip(keys[:3], argv[:3]):
            self.kv[key] = value
        self.log[argv[3]] = float(argv[9])
        if str(argv[7]) == "1" and keys[4] not in self.kv:
            self.kv[keys[4]] = 1
            return 1
        return 0

    async def zrevrange(self, key, start, stop):
        self.commands.append("ZREVRANGE")
        return sorted(self.log, key=self.log.get, reverse=True)[start:stop + 1]

    async def get(self, key):
        self.commands.append("GET")
        return self.kv.get(key)

    async def setex(self, key, ttl, value):
        self.commands.append("SETEX")
        self.kv[key] = value


def test_shared_store_commands_stay_within_budget(on, client, alerts, monkeypatch):
    store = _FakeRedis()
    monkeypatch.setattr(rate_limit, "_store", store)
    counts = []
    def used():
        counts.append(len(store.commands))
        store.commands.clear()
    ticket = _ticket_of(_enter(client, "/backup"))
    used()
    _enter(client, "/export")
    used()
    client.post(f"/backup/{ticket}", headers=FETCH)
    used()
    client.get("/about", headers=BROWSER)
    used()
    assert counts == [3, 2, 2, 0]  # the first one also reads the switch
    assert len(alerts) == 1
    assert len(asyncio.run(decoys.digest())["hits"]) == 3


def test_past_the_shared_cap_a_flood_costs_nothing(on, client, monkeypatch):
    store = _FakeRedis()
    monkeypatch.setattr(rate_limit, "_store", store)
    monkeypatch.setattr(decoys, "DAILY_CAP", 2)
    for _ in range(3):
        _enter(client)
    store.commands.clear()
    for _ in range(10):
        assert _enter(client).status_code == 200
    assert store.commands == []


# ── switch and admin page ──────────────────────────────────────────────────

def test_the_switch_closes_the_entrances_at_once(on, client):
    assert _enter(client).status_code == 200
    asyncio.run(decoys.set_open(False))
    assert _enter(client).status_code == 404
    asyncio.run(decoys.set_open(True))
    assert _enter(client).status_code == 200


def test_another_instance_sees_the_switch_within_a_minute(on, client, monkeypatch):
    start = decoys.time.time()
    assert _enter(client).status_code == 200
    asyncio.run(rate_limit.get_shared_store().setex(decoys.CLOSED_KEY, 1000, "1"))
    assert _enter(client).status_code == 200
    monkeypatch.setattr(decoys.time, "time", lambda: start + 61)
    assert _enter(client).status_code == 404


def test_the_switch_never_overrides_the_env_flag(client):
    asyncio.run(decoys.set_open(True))
    assert _enter(client).status_code == 404


def test_the_admin_page_is_a_shell_without_data(on, client):
    _enter(client, "/backup")
    response = client.get("/admin/security", headers=BROWSER)
    assert response.status_code == 200
    assert response.headers["x-robots-tag"] == "noindex, nofollow"
    assert "no-store" in response.headers["cache-control"]
    assert '<meta name="robots" content="noindex, nofollow">' in response.text
    assert "203.0.113" not in response.text
    assert "innerHTML" not in response.text
    assert "until the next deploy" in response.text


@pytest.fixture
def admin(monkeypatch):
    from backend import auth
    monkeypatch.setattr(auth, "_verify_clerk_token", lambda token: {"sub": token})
    monkeypatch.setenv("ADMIN_USER_IDS", "boss")
    return {"authorization": "Bearer boss"}


def test_the_admin_api_needs_an_admin(on, client, admin):
    for method, url in (("get", "/api/devtools/security-digest"), ("post", "/api/devtools/security-switch")):
        assert getattr(client, method)(url).status_code == 401
        assert getattr(client, method)(url, headers={"authorization": "Bearer someone"}).status_code == 403


def test_the_admin_api_shows_hits_and_works_the_switch(on, client, admin, alerts):
    ticket = _ticket_of(_enter(client, "/backup"))
    client.post(f"/backup/{ticket}", headers=FETCH)
    data = client.get("/api/devtools/security-digest", headers=admin).json()
    assert data["enabled"] is True and data["open"] is True
    assert data["today"] == 2 and len(data["hits"]) == 2
    assert len(data["flagged"]) == 1 and data["flagged"][0]["net"] == "203.0.113.0/24"
    closed = client.post("/api/devtools/security-switch", headers=admin, json={"open": False})
    assert closed.json() == {"open": False}
    assert _enter(client).status_code == 404
    bad = client.post("/api/devtools/security-switch", headers=admin, json={"open": "no"})
    assert bad.status_code == 400


# ── build and hosting ──────────────────────────────────────────────────────

def _built(folder):
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


def test_the_build_adds_only_static_r_and_only_when_on(tmp_path, monkeypatch):
    monkeypatch.setattr(vercel_build, "_sitemap_files", lambda: {})
    vercel_build.main(tmp_path / "off")
    assert not (tmp_path / "off" / "static" / "r").exists()
    monkeypatch.setenv("DECOYS_ENABLED", "true")
    vercel_build.main(tmp_path / "on")
    added = _built(tmp_path / "on") - _built(tmp_path / "off")
    assert added == {f"static/r/{k}-{v}.html" for k in decoy_pages.KINDS for v in range(10)}
    assert not _built(tmp_path / "off") - _built(tmp_path / "on")


def test_vercel_json_knows_nothing_of_the_layer():
    text = json.dumps(CONFIG)
    assert "rewrites" not in CONFIG and "/static/r" not in text and "noindex" not in text
    for base in decoys.ENTRANCES - {"/login"}:
        assert base[1:] not in text.replace("\\", ""), base


def test_the_static_rules_give_the_pages_the_security_headers():
    sent = _cdn_headers("/static/r/users-1.html", {"n": "582913"})
    for name, value in SECURITY_RESPONSE_HEADERS.items():
        assert sent[name] == value, name
    assert sent["Cache-Control"] == "public, max-age=300, stale-while-revalidate=3600"


def test_pages_are_compact_dense_and_contain_only_invented_data(on, tmp_path):
    decoy_pages.write(tmp_path)
    (tmp_path / "login.html").write_bytes(decoy_pages.login_page("/login/" + "a" * 8))
    for path in tmp_path.iterdir():
        body = path.read_bytes()
        text = body.decode()
        assert '<meta name="robots" content="noindex, nofollow">' in text
        assert not GIVEAWAYS.search(body), (path.name, GIVEAWAYS.search(body))
        assert len(gzip.compress(body, 6)) < 5000, path.name
        if path.name.split("-")[0] in decoy_pages.LIST_KINDS:
            assert 12_000 < len(body) < 24_000, (path.name, len(body))
        for host in re.findall(r"@([\w.-]+)", text):
            assert re.fullmatch(r"example\.(com|net|org)|[\w.-]*\.invalid|mail\.invalid", host), host
        for address in re.findall(r"\b\d+\.\d+\.\d+\.\d+\b", text):
            assert any(ipaddress.ip_address(address) in ipaddress.ip_network(n)
                       for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24"))
        for phone in re.findall(r"\+1[ \d-]+", text):
            assert re.search(r"555-01\d\d", phone)
        visible = re.sub(r"<[^>]+>", " ", text)
        assert not re.search(r"\b[A-Za-z0-9+/_-]{24,}\b", visible), path.name
        assert not re.search(r'type="password"|<script|<img|http://|https://', text)


# ── the owner's acceptance requirements ────────────────────────────────────

VISITORS = {
    "navigate": {"user-agent": "Mozilla/5.0", "sec-fetch-mode": "navigate", "x-forwarded-for": "203.0.113.8"},
    "older_browser": {"user-agent": "Mozilla/5.0", "accept": "text/html,*/*", "accept-language": "he",
                      "x-forwarded-for": "203.0.113.8"},
    "googlebot": GOOGLEBOT,
    "claudebot": CLAUDEBOT,
}


def _stable(response):
    status, headers, body = _snapshot(response)
    for volatile in ("retry-after", "expires", "x-deploy-hash", "content-length"):
        headers.pop(volatile, None)
    return status, headers, body


def _send(client, requests):
    rate_limit._store = rate_limit._InMemoryStore()
    return [_stable(client.request(m, p, headers=h)) for m, p, h in requests]


def _without_the_layer(monkeypatch, client, requests):
    """The same requests with the middleware handing everything straight on."""
    with monkeypatch.context() as patch:
        patch.setattr(decoys, "match", lambda *a: None)
        patch.setenv("DECOYS_ENABLED", "false")
        return _send(client, requests)


@pytest.mark.parametrize("headers", VISITORS.values(), ids=VISITORS)
def test_a_real_visitor_on_any_decoy_address_gets_todays_answer(client, monkeypatch, headers):
    ticket = decoys.mint_ticket("0" * 12)[0]
    requests = [(m, p + tail, headers) for p in sorted(decoys.ENTRANCES) for tail in ("", "/")
                for m in ("GET", "HEAD", "POST")]
    requests += [(m, f"{p}/{ticket}", headers) for p in ("/old-admin", "/.env.local", "/graphql")
                 for m in ("GET", "HEAD", "POST")]
    before = _without_the_layer(monkeypatch, client, requests)
    monkeypatch.setenv("DECOYS_ENABLED", "true")
    for request, a, b in zip(requests, before, _send(client, requests)):
        assert a == b, request[:2]
    assert _recorded() == []


def test_off_every_path_is_byte_for_byte_as_before(client, monkeypatch):
    ticket = decoys.mint_ticket("0" * 12)[0]
    paths = [*sorted(decoys.ENTRANCES), *REAL]
    for base in ("/old-admin", "/.env.local", "/admin"):
        paths += [f"{base}/{ticket}", f"{base}/{ticket}/users/1/", f"{base}/{ticket}/login/1/", f"{base}/{ticket}/login/1/verify/1/"]
    requests = [(m, p, FETCH) for p in paths for m in ("GET", "POST")]
    before = _without_the_layer(monkeypatch, client, requests)
    for request, a, b in zip(requests, before, _send(client, requests)):
        assert a == b, request[:2]


def test_off_the_operator_addresses_answer_like_any_missing_address(client):
    def answer(method, path):
        ((status, headers, body),) = _send(client, [(method, path, FETCH)])
        return status, headers

    for method, real, missing in (("GET", "/admin/security", "/admin/nothing-h"),
                                  ("GET", "/api/devtools/security-digest", "/api/devtools/nothing-here")):
        assert answer(method, real)[0] == 404
        assert answer(method, real) == answer(method, missing), real


# Driving the middleware itself: what it answers, and what it hands on.

def _scope(path, method="GET", headers=None):
    return {"type": "http", "path": path, "method": method, "query_string": b"", "client": ("203.0.113.1", 1),
            "headers": [(k.lower().encode("latin-1"), v.encode("latin-1", "replace"))
                        for k, v in (headers or FETCH).items()]}


async def _never(*args):
    await asyncio.Event().wait()


async def _drive(middleware, scope):
    sent = []

    async def send(message):
        sent.append(message)

    await asyncio.wait_for(middleware(scope, _never, send), 5)
    return sent


def test_crafted_requests_never_reach_anything_real(on, monkeypatch, alerts):
    from backend import auth

    def boom(*args, **kwargs):
        raise AssertionError("reached something real")

    monkeypatch.setattr(auth, "_verify_clerk_token", boom)
    monkeypatch.setattr(auth, "extract_user_id_from_bearer_value", boom)
    handed_on = []

    async def real_app(scope, receive, send):
        handed_on.append(scope)

    middleware = decoys.DecoyMiddleware(real_app)
    good = decoys.mint_ticket("0" * 12)[0]
    nasty = {**FETCH, "authorization": "Bearer " + "x" * 9000, "cookie": "__session=" + "y" * 9000,
             "user-agent": "z" * 100_000, "x-forwarded-for": "1.2.3.4\r\nSet-Cookie: a=b",
             "accept": "a" * 100_000, "host": "evil.invalid"}
    handled = [f"/old-admin/{good}", "/wp-login.php", "/.env.local", "/graphql"]
    crafted = [
        f"/old-admin/{good}/../../api/devtools/feedback-digest", f"/old-admin/{good}/users/1/../../admin/feedback",
        f"/old-admin/{good}/users/1/%2e%2e/", "/old-admin/%2e%2e/users/1/", f"/old-admin/{good}\r\n/users/1/",
        f"/old-admin/{good}/users/1/\n", "/wp-login.php\r\nLocation: //evil", "/.env.local/../app.py",
        f"/old-admin/{good}/users/\u0661/", "/api/export/chapter", "//wp-login.php",
        f"/old-admin/{good}/users/1/", f"/old-admin/{'A' * 32}", f"/old-admin/{good}\n",
    ]

    async def run():
        for path in handled:
            for method in ("GET", "POST", "HEAD"):
                sent = await _drive(middleware, _scope(path, method, nasty))
                assert sent[0]["status"] in (200, 303, 401)
                for name, value in sent[0]["headers"]:
                    assert b"\r" not in value and b"\n" not in value and name != b"set-cookie"
        assert handed_on == []
        for path in crafted:
            for method in ("GET", "POST", "DELETE", "PROPFIND", "A" * 500):
                scope = _scope(path, method, nasty)
                copy = dict(scope)
                assert await _drive(middleware, scope) == []
                assert handed_on.pop() == copy
        for method in ("PUT", "DELETE", "PROPFIND", "OPTIONS"):
            await _drive(middleware, _scope("/wp-login.php", method, nasty))
            assert handed_on.pop()["path"] == "/wp-login.php"

    asyncio.run(run())


def test_a_body_that_never_arrives_cannot_hold_an_answer(on):
    from asgi import fastapi_app
    good = decoys.mint_ticket("0" * 12)[0]

    async def run():
        for path in ("/wp-login.php", "/graphql", f"/backup/{good}"):
            headers = {**FETCH, "content-length": "200000", "content-type": "text/plain"}
            scope = {**_scope(path, "POST", headers), "raw_path": path.encode(), "scheme": "https",
                     "server": ("shelah.org", 443), "root_path": "", "http_version": "1.1"}
            sent = await _drive(fastapi_app, scope)
            body = b"".join(m.get("body", b"") for m in sent)
            assert sent[0]["status"] in (200, 303, 401) and len(body) < 1000
            assert not sent[-1].get("more_body")

    asyncio.run(run())


def test_every_answer_is_complete_and_bounded(on):
    source = Path(decoys.__file__).read_text(encoding="utf-8")
    assert not re.search(r"sleep\(|more_body|StreamingResponse|await receive", source)
    assert max(len(decoy_pages.render(k, v)) for k in decoy_pages.KINDS for v in range(10)) < 24_000
    assert len(decoy_pages.login_page("/x" * 40)) < 1000


def test_a_slow_store_cannot_hold_the_function(on, monkeypatch):
    class Slow(_FakeRedis):
        async def eval(self, *args):
            await asyncio.sleep(30)

    store = Slow()
    monkeypatch.setattr(rate_limit, "_store", store)
    monkeypatch.setattr(decoys, "_RECORD_SECONDS", 0.05)

    async def run():
        middleware = decoys.DecoyMiddleware(None)
        started = asyncio.get_running_loop().time()
        for _ in range(50):
            assert (await _drive(middleware, _scope("/wp-login.php")))[0]["status"] == 200
        return asyncio.get_running_loop().time() - started

    assert asyncio.run(run()) < 1  # one time limit, then this instance stops asking
    assert len(decoys._memory.log) == 49


@pytest.mark.parametrize("instances", [1, 20], ids=["one_instance", "twenty_instances"])
def test_a_hundred_thousand_hits_stay_bounded(on, monkeypatch, alerts, instances):
    store = _FakeRedis()
    monkeypatch.setattr(rate_limit, "_store", store)
    good = decoys.mint_ticket("0" * 12)[0]

    async def send(message):
        pass

    async def run():
        middleware = decoys.DecoyMiddleware(None)
        entrance = _scope("/wp-login.php")
        form = _scope(f"/backup/{good}", "POST")
        for n in range(50_000):
            if n % (50_000 // instances) == 0:
                decoys.reset()
            await middleware(entrance, _never, send)
            await middleware(form, _never, send)

    asyncio.run(run())
    totals = {name: store.commands.count(name) for name in sorted(set(store.commands))}
    print("\n100k hits,", instances, "instance(s):", totals, "alerts", len(alerts), "records", len(store.log))
    assert set(totals) == {"EVAL", "GET"}
    assert len(store.log) <= decoys.DAILY_CAP
    assert totals["EVAL"] <= 2 * decoys.DAILY_CAP + instances
    assert totals["GET"] <= instances
    assert len(alerts) <= 20


def test_the_record_is_capped_in_count_size_and_age(on, client):
    script = decoys.WRITE_SCRIPT
    assert "ZREMRANGEBYSCORE" in script and "ZREMRANGEBYRANK" in script and "'EXPIRE', KEYS[4]" in script
    assert decoys._LOG_KEEP == 1000 and decoys._LOG_SECONDS == 30 * 86400
    assert decoys._memory.log.maxlen == 1000
    _enter(client, "/.env.local", headers={**FETCH, "user-agent": "x" * 50_000, "accept": "y" * 50_000})
    assert len(decoys._memory.log[0]) < 700


@pytest.mark.parametrize("secret", [
    "password=hunter2x", "token=abc123def", "key=zzz999", "Bearer eyJhbGciOi", "Basic dXNlcjpwdw==",
    "https://bob:s3cretpw@host", "Q7vXr2LmNp9TzKc4WbHy8JdF3sGa6UeR",
])
def test_credentials_in_headers_are_never_stored_alerted_or_shown(on, client, alerts, secret):
    headers = {**FETCH, "user-agent": f"curl/8 {secret}", "accept": secret, "accept-language": secret,
               "sec-ch-ua": secret, "sec-fetch-site": secret, "sec-fetch-dest": secret, "sec-fetch-user": secret}
    for path in ("/.env.local", "/config.json", "/actuator/env"):
        _enter(client, path, headers=headers)
    everything = json.dumps(asyncio.run(decoys.digest())) + repr(alerts)
    value = re.sub(r"^\w+=", "", secret.split()[-1])
    assert alerts and value and secret not in everything and value not in everything


def test_no_tell_in_addresses_or_file_names(on, client, tmp_path):
    decoy_pages.write(tmp_path)
    ticket = _ticket_of(_enter(client))
    names = [p.name for p in tmp_path.iterdir()] + ["/static/r/"]
    names += [url for p in tmp_path.iterdir() for url in re.findall(r'(?:href|action)="([^"]+)"', p.read_text())]
    names += [_enter(client, "/graphql").text.replace(ticket, "")]
    for name in names:
        assert not GIVEAWAYS.search(name.encode()), name


def test_junk_tickets_and_corrupt_state_read_as_nothing():
    assert decoys.read_ticket("abc") is None  # bad base64 padding
    assert decoys.read_ticket("é" * 32) is None
    assert decoys._load("{broken") == {} and decoys._load("[1]") == {}
    assert decoys._agent_label("") == "none"


def test_a_store_that_dies_between_read_and_write_is_recorded_locally(on, client, monkeypatch):
    class ReadOnly(_FakeRedis):
        async def eval(self, script, numkeys, *args):
            if script == decoys.WRITE_SCRIPT:
                raise rate_limit._StoreUnavailable("down")
            return await super().eval(script, numkeys, *args)

        async def zrevrange(self, key, start, stop):
            raise rate_limit._StoreUnavailable("down")

    monkeypatch.setattr(rate_limit, "_store", ReadOnly())
    _enter(client)
    hits = _recorded()  # the admin page also falls back to this instance's log
    assert [hit["path"] for hit in hits] == ["/old-admin"]


def test_local_memory_of_clients_is_bounded(on, client, monkeypatch):
    monkeypatch.setattr(decoys, "_LOG_KEEP", 1)
    for n in range(4):
        _enter(client, headers={**FETCH, "x-forwarded-for": f"198.51.{n}.9"})
    assert len(decoys._memory.states) == 3


@pytest.mark.parametrize("failure", [RuntimeError("boom"), TimeoutError()])
def test_recording_never_raises(monkeypatch, failure):
    logged = []
    monkeypatch.setattr(decoys.logger, "warning", lambda message, *a, **k: logged.append(message))
    async def broken(*args):
        raise failure

    monkeypatch.setattr(decoys, "_record", broken)
    asyncio.run(decoys._record_quietly({}, "entrance", "/old-admin", "n"))
    if isinstance(failure, TimeoutError):
        assert decoys._memory.slow_until > 0  # then records locally for a while
    else:
        assert logged == ["probe_record_failed"]
