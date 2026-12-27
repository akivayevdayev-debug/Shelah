"""Per-bot caps (backend/crawler_policy.py, enforced in rate_limit)."""

import asyncio

import pytest

from backend import crawler_lite, crawler_policy, rate_limit


@pytest.fixture(autouse=True)
def _fresh_store(monkeypatch):
    monkeypatch.setattr(rate_limit, "_store", rate_limit._InMemoryStore())


def _run(agent, path="/text/Genesis.1"):
    return asyncio.run(rate_limit._check_crawler(agent, path))


@pytest.mark.parametrize("agent, tier", [
    ("Mozilla/5.0 (compatible; Claude-User/1.0; +Claude-User@anthropic.com)", "ai_user"),
    ("Mozilla/5.0 (compatible; ChatGPT-User/1.0)", "ai_user"),
    ("Mozilla/5.0 (compatible; ClaudeBot/1.0; +claudebot@anthropic.com)", "ai_crawler"),
    ("Mozilla/5.0 (compatible; AhrefsBot/7.0)", "ai_crawler"),
    ("Mozilla/5.0 (compatible; Googlebot/2.1)", "search"),
    ("Mozilla/5.0 (compatible; bingbot/2.0)", "search"),
    ("Mozilla/5.0 (compatible; FooCrawler/3.1)", "other_bot"),
])
def test_tiers(agent, tier):
    assert crawler_policy.classify(agent).tier.name == tier


@pytest.mark.parametrize("agent", ["Mozilla/5.0 (Macintosh) AppleWebKit Safari/605", "", None])
def test_browsers_are_not_bots(agent):
    assert crawler_policy.classify(agent) is None


def test_search_engines_keep_the_full_page_and_others_get_the_bare_one():
    assert not crawler_lite.wants_lite("Googlebot/2.1")
    assert crawler_lite.wants_lite("Claude-User/1.0")
    assert crawler_lite.wants_lite("FooCrawler/3.1")


def test_a_bulk_crawler_is_stopped_after_its_hourly_cap():
    agent = "ClaudeBot/1.0"
    results = [_run(agent) for _ in range(crawler_policy.AI_CRAWLER.per_hour + 1)]
    assert all(ok for ok, _ in results[:-1])
    ok, retry = results[-1]
    assert not ok and 0 < retry <= 3600


def test_a_person_asking_claude_gets_far_more_than_the_crawler():
    agent = "Claude-User/1.0"
    assert all(_run(agent)[0] for _ in range(crawler_policy.AI_CRAWLER.per_hour + 5))


def test_the_count_is_per_bot_not_shared():
    for _ in range(crawler_policy.AI_CRAWLER.per_hour):
        _run("ClaudeBot/1.0")
    assert _run("GPTBot/1.0")[0]


def test_robots_txt_is_never_capped():
    for _ in range(crawler_policy.AI_CRAWLER.per_hour + 2):
        assert _run("ClaudeBot/1.0", "/robots.txt")[0]


def test_browsers_are_never_capped_here():
    assert all(_run("Mozilla/5.0 Chrome/131")[0] for _ in range(50))


def test_the_middleware_answers_429_with_retry_after():
    from starlette.testclient import TestClient

    from asgi import fastapi_app

    client = TestClient(fastapi_app)
    agent = {"User-Agent": "ClaudeBot/1.0"}
    codes = [client.get("/about", headers=agent).status_code for _ in range(crawler_policy.AI_CRAWLER.per_hour)]
    assert set(codes) == {200}
    blocked = client.get("/about", headers=agent)
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0
    assert blocked.headers["Cache-Control"] == "no-store"
    assert client.get("/robots.txt", headers=agent).status_code == 200
    assert client.get("/about", headers={"User-Agent": "Mozilla/5.0 Chrome/131"}).status_code == 200


def test_static_files_are_kept_at_the_edge(test_client):
    response = test_client.get("/static/style.css")
    assert response.status_code == 200
    assert response.headers["Vercel-CDN-Cache-Control"] == "public, max-age=31536000"


def test_a_missing_static_file_is_a_few_bytes_and_not_kept(test_client):
    response = test_client.get("/static/no-such-file.css")
    assert response.status_code == 404
    assert response.data == b"Not found"
    assert "Vercel-CDN-Cache-Control" not in response.headers


def test_a_missing_page_still_gets_the_html_404(test_client):
    response = test_client.get("/no-such-page")
    assert response.status_code == 404
    assert b"<html" in response.data.lower()


@pytest.mark.parametrize("path", ["/sitemap.xml", "/robots.txt", "/manifest.webmanifest"])
def test_crawl_files_are_kept_at_the_edge(test_client, path):
    response = test_client.get(path)
    assert response.status_code == 200
    assert "Vercel-CDN-Cache-Control" in response.headers


def test_a_faked_googlebot_elsewhere_does_not_block_the_real_one():
    agent = "Mozilla/5.0 (compatible; Googlebot/2.1)"

    def run(ip):
        return asyncio.run(rate_limit._check_crawler(agent, "/text/Genesis.1", ip))[0]

    for _ in range(crawler_policy.SEARCH.per_hour):
        assert run("203.0.113.9")
    assert not run("203.0.113.200")  # same /16
    assert run("66.249.66.1")
    for i in range(crawler_policy.SEARCH.per_hour):
        run(f"2001:db8:{i:x}::1")
    assert not run("2001:db8:ffff::2")  # same /32
    assert run("2001:4860::1")


def test_ai_crawler_caps_stay_per_family_across_networks():
    for i in range(crawler_policy.AI_CRAWLER.per_hour):
        assert asyncio.run(rate_limit._check_crawler("ClaudeBot/1.0", "/x", f"10.{i}.0.1"))[0]
    assert not asyncio.run(rate_limit._check_crawler("ClaudeBot/1.0", "/x", "192.0.2.1"))[0]
