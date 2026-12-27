"""
Who can spend AI budget, and what counts toward the site-wide total.

A free request (greeting, common answer, off-topic refusal) must not reserve
money, an abandoned reservation must stop counting after its TTL, and a
dispatched call that is cancelled must still be recorded. No provider is
ever contacted.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import app as flask_app_module
import asgi
import backend.rate_limit as rate_limit
from backend import cost_meter, question_plan


def _stamp(minutes_ago: float = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Result:
    def __init__(self, data):
        self.data = data


class _Ledger:
    """ai_usage_log in memory: the reserve RPC and the day's read."""

    def __init__(self, rows=()):
        self.rows = list(rows)

    def rpc(self, name, params):
        row = {
            "provider": "reservation", "cost_usd": params["p_reservation_usd"],
            "created_at": _stamp(), "request_id": "", "route": "budget-reservation",
        }
        self.rows.append(row)
        query = MagicMock()
        query.execute.return_value = _Result(
            [{"allowed": True, "total_usd": 0.0, "reservation_id": f"res-{len(self.rows)}"}])
        return query

    def table(self, name):
        if name != "ai_usage_log":
            return MagicMock()
        query = MagicMock()
        query.select.return_value.gte.return_value.range.return_value.execute.side_effect = (
            lambda: _Result(list(self.rows)))
        return query


@pytest.fixture
def ledger(monkeypatch):
    fake = _Ledger()
    monkeypatch.setattr(flask_app_module, "_get_supabase_client", lambda: fake)
    monkeypatch.setenv("DAILY_BUDGET_USD", "1.0")
    monkeypatch.setattr(rate_limit, "RATELIMIT_ENABLED", False)
    monkeypatch.setattr(rate_limit, "_store", rate_limit._InMemoryStore())
    return fake


async def _site_total(monkeypatch):
    # A fresh store, so the breaker's 30 s cached total is not reused.
    monkeypatch.setattr(rate_limit, "_store", rate_limit._InMemoryStore())
    return (await cost_meter.is_global_cost_breaker_tripped())["total_usd"]


async def test_greetings_reserve_nothing_and_a_new_guest_is_still_served(
    fastapi_client, ledger, monkeypatch,
):
    served = []

    async def _context(*args, **kwargs):
        return {"flat_sources_for_ai": [], "customs_info": [], "primary_sources": [],
                "wiki_list": [], "halachipedia_list": []}

    async def _answer(*args, **kwargs):
        served.append(args[0])
        return {"answer": "ok", "history_id": None, "meta": {}}

    monkeypatch.setattr(asgi, "_collect_ask_async_context", _context)
    monkeypatch.setattr(asgi, "_run_ask_async_synthesis_or_fallback", _answer)

    for n in range(300):
        response = await fastapi_client.post(
            "/ask", json={"question": "hello"},
            headers={"X-Forwarded-For": f"10.{n // 250}.{n % 250}.7"})
        assert response.status_code == 200, response.text

    assert ledger.rows == []
    assert await _site_total(monkeypatch) == 0.0

    response = await fastapi_client.post(
        "/ask", json={"question": "What is the law of muktzeh on Shabbat? [spend-test]"},
        headers={"X-Forwarded-For": "203.0.113.200"})
    assert response.status_code == 200, response.text
    assert response.json()["answer"] == "ok"
    assert len(served) == 1
    assert len(ledger.rows) == 1  # the one paid question reserved


async def test_a_paused_day_reserves_nothing_and_never_asks_the_planner(
    fastapi_client, ledger, monkeypatch,
):
    # Reserving here would add to the very total that keeps the pause on.
    ledger.rows = [{"provider": "anthropic", "cost_usd": 1.5, "created_at": _stamp(60)}]
    plans = []
    planner = MagicMock(return_value={"refs": []})

    async def _context(question, *args, **kwargs):
        plans.append(await asyncio.to_thread(question_plan.plan, question))
        return {"flat_sources_for_ai": [], "customs_info": [], "primary_sources": [],
                "wiki_list": [], "halachipedia_list": []}

    async def _never(*args, **kwargs):
        raise AssertionError("a paused day must not reach the answer model")

    monkeypatch.setattr(asgi, "_collect_ask_async_context", _context)
    monkeypatch.setattr(asgi, "_run_ask_async_synthesis_or_fallback", _never)
    monkeypatch.setattr(question_plan.health, "is_up", lambda _name: True)
    monkeypatch.setattr(question_plan, "_ask_model", planner)
    # Signed in, so the guest 80% stage does not answer first.
    monkeypatch.setattr(asgi, "extract_user_id_from_bearer_value", lambda _value: "user_paused")

    response = await fastapi_client.post(
        "/ask", json={"question": "What is the law of muktzeh on Shabbat? [paused-test]"})
    assert response.status_code == 200, response.text
    assert plans == [None]
    planner.assert_not_called()
    assert len(ledger.rows) == 1


@pytest.mark.parametrize(("minutes_ago", "created_at", "counted"), [
    (1, None, True),     # live: parallel requests still see it
    (11, None, False),   # abandoned: past the TTL the SQL function uses
    (0, "not-a-date", True),
    (0, "", True),
])
async def test_only_expired_reservations_drop_out_of_the_site_total(
    ledger, monkeypatch, minutes_ago, created_at, counted,
):
    ledger.rows = [{
        "provider": "reservation", "cost_usd": 0.02,
        "created_at": _stamp(minutes_ago) if created_at is None else created_at,
    }]
    assert await _site_total(monkeypatch) == pytest.approx(0.02 if counted else 0.0)


async def test_a_settled_row_older_than_the_ttl_still_counts(ledger, monkeypatch):
    ledger.rows = [{"provider": "anthropic", "cost_usd": 0.5, "created_at": _stamp(600)}]
    assert await _site_total(monkeypatch) == pytest.approx(0.5)


async def test_the_daily_alert_ignores_abandoned_reservations(ledger, monkeypatch):
    ledger.rows = [{"provider": "reservation", "cost_usd": 5.0, "created_at": _stamp(30)}]
    result = await cost_meter.check_daily_budget_and_alert()
    assert result["total_usd"] == 0.0
    assert result["exceeded"] is False


# ── dispatched calls that never report usage ──────────────────────────────

class _AnthropicClient:
    def __init__(self, error):
        async def create(**_):
            raise error

        self.messages = MagicMock(create=create)


@pytest.mark.parametrize(("error", "recorded"), [
    (asyncio.CancelledError(), 1),  # hedge loser, or the request's budget
    (asyncio.TimeoutError(), 1),
    (ValueError("bad request"), 0),
])
async def test_an_abandoned_model_call_is_still_recorded(monkeypatch, error, recorded):
    from backend import claude

    calls = []
    monkeypatch.setattr(cost_meter, "record_abandoned_llm_call", lambda **kw: calls.append(kw))
    monkeypatch.setattr(claude, "_get_async_client", lambda: _AnthropicClient(error))
    try:  # a cancellation propagates; other errors come back as a failed answer
        await claude._call_anthropic_httpx_model("claude-haiku-4-5-20251001", "system", "question")
    except asyncio.CancelledError:
        assert isinstance(error, asyncio.CancelledError)
    assert len(calls) == recorded
    if recorded:
        assert calls[0]["input_tokens"] > 0
        assert calls[0]["output_tokens"] > 0


# ── bookmark summaries ───────────────────────────────────────────────────

@pytest.mark.parametrize("why", ["over the daily count", "site breaker tripped"])
def test_a_limited_bookmark_is_saved_without_a_summary(monkeypatch, why):
    from backend import claude, guest_cap, routes_user

    monkeypatch.setattr(rate_limit, "_store", rate_limit._InMemoryStore())
    calls = []
    monkeypatch.setattr(claude, "summarize_with_gemini",
                        lambda *a, **k: calls.append(1) or {"summary": "s", "error": ""})
    monkeypatch.setattr(guest_cap, "BOOKMARK_DAILY_SUMMARIES", 2)

    async def breaker():
        return {"tripped": why == "site breaker tripped"}

    monkeypatch.setattr(routes_user, "is_global_cost_breaker_tripped", breaker)
    table = MagicMock()
    table.insert.return_value.execute.return_value = _Result([])
    with flask_app_module.app.test_request_context():
        for _ in range(3):
            response = routes_user._semantic_bookmark_create_response(
                table, "user_a", {"ref": "Genesis 1:1", "segment_text": "In the beginning"}, "Genesis 1:1")
    body = response.get_json()
    assert body["ok"] is True
    assert body["summary_generated"] is False
    assert body["summary_error"] == "summary_limit_reached"
    assert len(calls) == (2 if why == "over the daily count" else 0)
    assert table.insert.call_count == 3


# ── suggested questions ──────────────────────────────────────────────────

def test_an_empty_reply_and_parallel_misses_cost_one_model_call(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from backend import daily_suggestions as ds

    calls = []
    release = __import__("threading").Event()

    def ask(*_):
        calls.append(1)
        release.wait(2)
        return []

    monkeypatch.setattr(ds, "_memory", {})
    monkeypatch.setattr("backend.cache.redis_cache_get", lambda key: None)
    monkeypatch.setattr("backend.cache.redis_cache_set", lambda *a: None)
    monkeypatch.setattr(ds.health, "is_up", lambda name: True)
    monkeypatch.setattr(ds, "_breaker_tripped", lambda: False)
    monkeypatch.setattr(ds, "_ask_model", ask)

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(ds.for_reader, "u1", "en", lambda: ["A question here"]) for _ in range(5)]
        release.set()
        assert [f.result() for f in futures] == [[]] * 5
    assert ds.for_reader("u1", "en", lambda: ["A question here"]) == []
    assert len(calls) == 1
    assert ds._filling == {}


# ── request body cap ─────────────────────────────────────────────────────

def _chunks(total: int):
    async def body():
        yield b'{"question":"hello","pad":"'
        for _ in range(total // 1024):
            yield b"x" * 1024
        yield b'"}'

    return body()


async def test_a_chunked_body_is_capped_by_the_bytes_read(fastapi_client, ledger):
    headers = {"Content-Type": "application/json"}
    over = await fastapi_client.post("/ask", content=_chunks(300 * 1024), headers=headers)
    assert over.status_code == 413
    assert over.json() == {"error": "Request body too large."}
    mounted = await fastapi_client.post("/api/feedback", content=_chunks(300 * 1024), headers=headers)
    assert mounted.status_code == 413
    under = await fastapi_client.post("/ask", content=_chunks(10 * 1024), headers=headers)
    assert under.status_code == 200, under.text
