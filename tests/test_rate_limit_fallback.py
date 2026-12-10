"""In-process fallback bucket: fail-open classes still limit per instance
while the shared store is down, and production without Redis reports once."""

from __future__ import annotations

import pytest

from backend import rate_limit


class _DownStore(rate_limit._RateLimitStore):
    async def incr(self, key, window_seconds):
        raise rate_limit._StoreUnavailable("down", report=False)


@pytest.fixture(autouse=True)
def _fresh_fallback(monkeypatch):
    monkeypatch.setattr(rate_limit, "_fallback_store", rate_limit._InMemoryStore())
    monkeypatch.setattr(rate_limit, "_no_redis_reported", False)


async def test_a_fail_open_class_is_limited_per_instance_when_redis_errors(monkeypatch):
    monkeypatch.setattr(rate_limit, "_store", _DownStore())
    limit = rate_limit._POLICIES["telemetry"].max_requests
    results = [(await rate_limit._check("telemetry", "198.51.100.50", None, "/api/client-errors"))[0]
               for _ in range(limit + 2)]
    assert results[:limit] == [True] * limit
    assert results[limit:] == [False, False]


async def test_fallback_buckets_are_per_ip(monkeypatch):
    monkeypatch.setattr(rate_limit, "_store", _DownStore())
    limit = rate_limit._POLICIES["telemetry"].max_requests
    for _ in range(limit + 1):
        await rate_limit._check("telemetry", "198.51.100.51", None, "/x")
    allowed, _ = await rate_limit._check("telemetry", "198.51.100.52", None, "/x")
    assert allowed is True


async def test_the_llm_class_still_fails_closed(monkeypatch):
    monkeypatch.setattr(rate_limit, "_store", _DownStore())
    allowed, _ = await rate_limit._check("llm", "198.51.100.53", None, "/ask")
    assert allowed is False


async def test_the_fallback_store_is_bounded():
    store = rate_limit._fallback_store
    for i in range(store._MAX_KEYS + 50):
        await store.incr(f"k{i}", 60)
    assert len(store._buckets) <= store._MAX_KEYS


async def test_production_without_redis_is_captured_once(monkeypatch):
    monkeypatch.setattr(rate_limit, "_store", rate_limit._InMemoryStore())
    monkeypatch.setenv("VERCEL_ENV", "production")
    captured = []
    monkeypatch.setattr(rate_limit, "_capture_backend_error",
                        lambda event, error, context=None: captured.append(event))
    for _ in range(3):
        await rate_limit._check("cheap", "198.51.100.54", None, "/x")
    assert captured == ["rate_limit_no_redis_in_production"]


async def test_non_production_without_redis_is_silent(monkeypatch):
    monkeypatch.setattr(rate_limit, "_store", rate_limit._InMemoryStore())
    monkeypatch.setenv("VERCEL_ENV", "preview")
    captured = []
    monkeypatch.setattr(rate_limit, "_capture_backend_error",
                        lambda event, error, context=None: captured.append(event))
    await rate_limit._check("cheap", "198.51.100.55", None, "/x")
    assert captured == []
