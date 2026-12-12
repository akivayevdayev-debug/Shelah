"""Guest per-IP daily ceiling, the budget pause (guests first), the admin cost
tiles and the Claude-fallback alert. No AI call is made anywhere here."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import backend.auth as auth_module
from backend import cost_meter, guest_cap, rate_limit


@pytest.fixture
def store(monkeypatch):
    fresh = rate_limit._InMemoryStore()
    monkeypatch.setattr(rate_limit, "_store", fresh)
    return fresh


class TestIpDailyCeiling:
    async def test_default_is_thirty(self):
        assert guest_cap.GUEST_DAILY_QUESTIONS_PER_IP == 30

    async def test_the_51st_question_of_a_day_is_refused(self, store, monkeypatch):
        monkeypatch.setattr(guest_cap, "GUEST_DAILY_QUESTIONS_PER_IP", 3)
        now = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
        results = [await guest_cap.ip_daily_ceiling_reached("203.0.113.9", now=now) for _ in range(4)]
        assert results == [False, False, False, True]

    async def test_another_ip_and_the_next_utc_day_start_fresh(self, store, monkeypatch):
        monkeypatch.setattr(guest_cap, "GUEST_DAILY_QUESTIONS_PER_IP", 1)
        day = datetime(2026, 12, 1, 23, 59, tzinfo=timezone.utc)
        assert not await guest_cap.ip_daily_ceiling_reached("203.0.113.9", now=day)
        assert await guest_cap.ip_daily_ceiling_reached("203.0.113.9", now=day)
        assert not await guest_cap.ip_daily_ceiling_reached("203.0.113.10", now=day)
        assert not await guest_cap.ip_daily_ceiling_reached("203.0.113.9", now=day + timedelta(minutes=2))

    async def test_no_ip_is_not_counted(self, store):
        assert not await guest_cap.ip_daily_ceiling_reached("")

    async def test_a_broken_store_falls_back_to_the_local_counter(self, monkeypatch):
        class Broken:
            async def incr(self, key, window):
                raise RuntimeError("redis down")

        monkeypatch.setattr(rate_limit, "_store", Broken())
        monkeypatch.setattr(rate_limit, "_fallback_store", rate_limit._InMemoryStore())
        monkeypatch.setattr(guest_cap, "GUEST_DAILY_QUESTIONS_PER_IP", 1)
        assert not await guest_cap.ip_daily_ceiling_reached("198.51.100.1")
        assert await guest_cap.ip_daily_ceiling_reached("198.51.100.1")

    async def test_refusal_has_the_existing_guest_cap_shape(self, store, monkeypatch):
        monkeypatch.setattr(guest_cap, "GUEST_DAILY_QUESTIONS_PER_IP", 1)
        async def not_paused():
            return False
        monkeypatch.setattr(cost_meter, "guests_paused", not_paused)
        assert await guest_cap.ceiling_refusal("192.0.2.5") is None
        detail = await guest_cap.ceiling_refusal("192.0.2.5")
        assert detail["code"] == guest_cap.CAP_CODE == "guest_cap_reached"
        assert detail["reason"] == "daily"
        assert detail["cause"] == "ip_daily"
        assert set(detail) >= {"error", "code", "reason", "usage"}


class TestGuestsPausedFirst:
    @pytest.fixture
    def breaker(self, monkeypatch):
        state = {"configured": True, "threshold_usd": 10.0, "total_usd": 0.0, "tripped": False}

        async def fake():
            return dict(state)

        monkeypatch.setattr(cost_meter, "is_global_cost_breaker_tripped", fake)
        return state

    async def test_below_80_percent_guests_are_served(self, breaker):
        breaker["total_usd"] = 7.9
        assert await cost_meter.guests_paused() is False

    async def test_past_80_percent_guests_are_paused_but_the_breaker_is_not_tripped(self, breaker):
        breaker["total_usd"] = 8.0
        assert await cost_meter.guests_paused() is True
        assert breaker["tripped"] is False  # signed-in readers are still served

    async def test_no_budget_configured_never_pauses(self, breaker):
        breaker.update(configured=False, total_usd=999.0)
        assert await cost_meter.guests_paused() is False

    async def test_a_failing_check_fails_open(self, monkeypatch):
        async def boom():
            raise RuntimeError("supabase down")

        monkeypatch.setattr(cost_meter, "is_global_cost_breaker_tripped", boom)
        assert await cost_meter.guests_paused() is False

    async def test_ceiling_refusal_reports_the_pause_first(self, breaker, store):
        breaker["total_usd"] = 9.0
        detail = await guest_cap.ceiling_refusal("192.0.2.77")
        assert detail["cause"] == "budget_pause"
        assert detail["reason"] == "daily"


def _row(request_id, provider, cost=0.01, when=None, route="/ask"):
    when = when or datetime.now(timezone.utc)
    return {"request_id": request_id, "provider": provider, "cost_usd": cost, "route": route,
            "created_at": when.strftime("%Y-%m-%dT%H:%M:%SZ")}


class TestCostTiles:
    def test_tiles_from_rows(self):
        rows = [_row("a", "gemini", 0.02), _row("b", "gemini", 0.02), _row("b", "anthropic", 0.04),
                _row("c", "anthropic", 0.04)]
        tiles = cost_meter.cost_tiles(rows, history_answers_today=8)
        assert tiles["usd_today"] == 0.12
        assert tiles["paid_answers"] == 3
        assert tiles["usd_per_answer"] == 0.04
        assert tiles["fallback_share"] == pytest.approx(1 / 3)
        assert tiles["cache_share"] == pytest.approx(5 / 8)

    def test_unknowns_are_none_not_zero(self):
        tiles = cost_meter.cost_tiles([], history_answers_today=None)
        assert tiles["usd_per_answer"] is None
        assert tiles["fallback_share"] is None
        assert tiles["cache_share"] is None
        assert tiles["usd_today"] == 0

    def test_old_rows_without_request_id_are_skipped_for_shares(self):
        rows = [{"cost_usd": 0.5}, _row("", "gemini")]
        tiles = cost_meter.cost_tiles(rows)
        assert tiles["paid_answers"] == 0
        assert tiles["usd_today"] == 0.51

    def test_non_ask_routes_are_not_answers(self):
        assert cost_meter.claude_fallback_share([_row("x", "anthropic", route="/api/bookmarks/semantic")])["answers"] == 0


class TestClaudeFallbackAlert:
    def _hot_rows(self, n=10):
        rows = []
        for i in range(n):
            rows += [_row(f"r{i}", "gemini"), _row(f"r{i}", "anthropic")]
        return rows

    @pytest.fixture
    def sent(self, monkeypatch):
        calls = []
        monkeypatch.setattr(cost_meter, "_capture_backend_error",
                            lambda event, err, ctx=None: calls.append((event, ctx)))
        return calls

    async def test_alerts_once_an_hour_above_40_percent(self, store, sent):
        rows = self._hot_rows()
        assert await cost_meter.maybe_alert_claude_fallback_share(rows, store) is True
        assert await cost_meter.maybe_alert_claude_fallback_share(rows, store) is False
        assert [event for event, _ in sent] == ["claude_fallback_share_high"]

    async def test_quiet_below_the_threshold_or_with_too_few_answers(self, store, sent):
        mixed = self._hot_rows(3) + [_row(f"g{i}", "gemini") for i in range(10)]  # 3 of 13
        assert await cost_meter.maybe_alert_claude_fallback_share(mixed, store) is False
        assert await cost_meter.maybe_alert_claude_fallback_share(self._hot_rows(2), store) is False
        assert sent == []

    async def test_only_the_last_hour_counts(self, store, sent):
        old = datetime.now(timezone.utc) - timedelta(hours=3)
        rows = []
        for i in range(12):
            rows += [_row(f"o{i}", "gemini", when=old), _row(f"o{i}", "anthropic", when=old)]
        assert await cost_meter.maybe_alert_claude_fallback_share(rows, store) is False

    async def test_the_daily_check_triggers_it(self, store, sent, monkeypatch):
        monkeypatch.setenv("DAILY_BUDGET_USD", "1000")
        monkeypatch.setattr(cost_meter, "_fetch_today_usage_rows", lambda: self._hot_rows())
        await cost_meter.check_daily_budget_and_alert()
        assert any(event == "claude_fallback_share_high" for event, _ in sent)


class TestAiCostsRoute:
    @pytest.fixture
    def authed(self, monkeypatch):
        monkeypatch.setenv("ADMIN_USER_IDS", "user_costs")
        monkeypatch.setattr(auth_module, "_verify_clerk_token", lambda token: {"sub": "user_costs", "sid": "s"})

    HEADERS = {"Authorization": "Bearer a.b.c"}

    def test_requires_auth(self, test_client):
        assert test_client.get("/api/devtools/ai-costs").status_code in (401, 403)

    def test_returns_tiles_and_prompt_rates(self, test_client, authed, monkeypatch):
        import backend.routes_devtools as rd

        ratings = [
            {"verdict": "helpful", "history_id": "h1"}, {"verdict": "helpful", "history_id": "h2"},
            {"verdict": "not_helpful", "history_id": "h3"}, {"verdict": "helpful", "history_id": None},
            {"verdict": "helpful", "history_id": "h4"},
        ]
        history = [
            {"id": "h1", "prompt_version": "v22"}, {"id": "h2", "prompt_version": "v22"},
            {"id": "h3", "prompt_version": "v21"}, {"id": "h4", "prompt_version": None},
        ]

        class Result:
            def __init__(self, data, count=None):
                self.data, self.count = data, count

        class Query:
            def __init__(self, table):
                self.table = table
                self.is_count = False

            def select(self, *a, **k):
                self.is_count = bool(k.get("count"))
                return self

            def __getattr__(self, name):
                return lambda *a, **k: self

            def execute(self):
                if self.is_count:
                    return Result([], count=6)
                return Result(ratings if self.table == rd.SUPABASE_ANSWER_FEEDBACK_TABLE else history)

        class Client:
            def table(self, name):
                return Query(name)

        monkeypatch.setattr(rd, "_get_supabase_client", lambda: Client())
        monkeypatch.setattr(cost_meter, "_fetch_today_usage_rows",
                            lambda: [_row("a", "gemini", 0.1), _row("b", "gemini", 0.1), _row("b", "anthropic", 0.1)])
        body = test_client.get("/api/devtools/ai-costs", headers=self.HEADERS).get_json()
        assert body["tiles"]["usd_today"] == 0.3
        assert body["tiles"]["cache_share"] == pytest.approx(4 / 6)
        assert body["tiles"]["fallback_share"] == pytest.approx(0.5)
        rates = {v["prompt_version"]: v for v in body["prompt_versions"]}
        assert rates["v22"]["helpful_rate"] == 1.0 and rates["v22"]["rated"] == 2
        assert rates["v21"]["helpful_rate"] == 0.0
        assert body["unattributed_ratings"] == 2

    def test_no_database_is_a_503(self, test_client, authed, monkeypatch):
        import backend.routes_devtools as rd

        monkeypatch.setattr(rd, "_get_supabase_client", lambda: None)
        assert test_client.get("/api/devtools/ai-costs", headers=self.HEADERS).status_code == 503
