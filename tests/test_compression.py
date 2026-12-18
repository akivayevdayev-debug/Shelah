"""backend/compression.py: Brotli when accepted, gzip otherwise."""
import asyncio

import brotli
import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse, StreamingResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from backend.compression import CompressionMiddleware, accepts_brotli

BODY = "shalom " * 2000


def _app():
    async def page(_):
        return PlainTextResponse(BODY)

    async def small(_):
        return PlainTextResponse("tiny")

    async def stream(_):
        async def gen():
            for i in range(3):
                yield f"line {i} " * 300 + "\n"
                await asyncio.sleep(0)
        return StreamingResponse(gen(), media_type="text/plain")

    async def ndjson(_):
        return PlainTextResponse('{"a":1}\n' * 500, media_type="application/x-ndjson")

    app = Starlette(routes=[Route("/", page), Route("/small", small), Route("/stream", stream),
                            Route("/nd", ndjson)])
    app.add_middleware(CompressionMiddleware, minimum_size=1024, compresslevel=5,
                       exclude_content_types=("application/x-ndjson",))
    return TestClient(app)


@pytest.mark.parametrize("header,expected", [
    ("gzip, deflate, br", True), ("br;q=0.8, gzip", True), ("BR", True),
    ("gzip", False), ("br;q=0", False), ("", False), ("brotli", False),
])
def test_accepts_brotli(header, expected):
    assert accepts_brotli(header) is expected


def test_brotli_when_accepted():
    r = _app().get("/", headers={"Accept-Encoding": "gzip, br"})
    assert r.headers["content-encoding"] == "br"
    assert "Accept-Encoding" in r.headers["vary"]
    assert r.text == BODY


def test_gzip_when_brotli_not_accepted():
    r = _app().get("/", headers={"Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip"
    assert r.text == BODY


def test_small_and_excluded_responses_are_left_alone():
    c = _app()
    assert "content-encoding" not in c.get("/small", headers={"Accept-Encoding": "br"}).headers
    assert "content-encoding" not in c.get("/nd", headers={"Accept-Encoding": "br"}).headers


def test_streamed_brotli_decodes_to_the_whole_body():
    with _app().stream("GET", "/stream", headers={"Accept-Encoding": "br"}) as r:
        assert r.headers["content-encoding"] == "br"
        raw = b"".join(r.iter_raw())
    text = brotli.decompress(raw).decode()
    assert text.count("\n") == 3 and text.startswith("line 0")


def test_the_app_serves_pages_with_brotli():
    from asgi import app
    r = TestClient(app).get("/about", headers={"Accept-Encoding": "br", "User-Agent": "Mozilla/5.0"})
    assert r.status_code == 200
    assert r.headers["content-encoding"] == "br"


def test_the_ask_stream_logs_where_the_time_went():
    import time as _time
    from asgi import _mark_ask_event
    marks = {}
    started = _time.monotonic() - 1.5
    _mark_ask_event(marks, {"type": "stage", "stage": "sources", "state": "done"}, started)
    _mark_ask_event(marks, {"type": "draft", "text": ""}, started)
    _mark_ask_event(marks, {"type": "draft", "text": "The"}, started)
    _mark_ask_event(marks, {"type": "draft", "text": "The answer"}, started)
    assert set(marks) == {"stage_sources_ms", "first_words_ms"}
    assert 1400 <= marks["first_words_ms"] <= 3000
