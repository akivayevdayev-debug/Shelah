"""
GET /api/suggestions/daily and backend/daily_suggestions.py: a signed-in
reader's "questions to start with", drawn from their own recent questions,
one small model call per reader per language per UTC day at most.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import backend.auth as auth_module
import backend.daily_suggestions as ds
import backend.routes_suggestions as routes_module

OWNER = "user_owner"
AUTH_HEADERS = {"Authorization": "Bearer faketoken.faketoken.faketoken"}


# --- pure helpers -------------------------------------------------------------

def test_recent_questions_dedupes_trims_and_caps():
    lines = ["  Why  do we light  candles? ", "why do we light candles?", "", "ok", None, "x" * 200]
    lines += [f"Question number {i}" for i in range(20)]
    out = ds.recent_questions(lines)
    assert out[0] == "Why do we light candles?"
    assert out[1] == "x" * 80
    assert len(out) == ds.MAX_INPUT_QUESTIONS


def test_recent_questions_drops_the_title_ellipsis():
    assert ds.recent_questions(["Can one dishwasher be used for meat…"]) == ["Can one dishwasher be used for meat"]


@pytest.mark.parametrize("raw", ["", "not json", "{\"a\": 1}", "[1, 2]", "[\"unterminated"])
def test_parse_rejects_anything_but_a_list_of_strings(raw):
    assert ds.parse(raw) == []


def test_parse_cleans_numbers_markup_repeats_and_asked_questions():
    raw = 'Sure: ["1. What is eruv?", "What is eruv?", "<b>x</b>?", "Why light candles?", "' + "y" * 200 + '", "A?", "B?", "C?", "D?"]'
    assert ds.parse(raw, asked=["why light candles?"]) == ["What is eruv?", "A?", "B?", "C?"]


def test_language_and_day_helpers():
    assert ds.normalize_language("he-IL") == "he"
    assert ds.normalize_language("xx") == "en"
    noon = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    assert ds.today_utc(noon) == "2026-12-01"
    assert ds.seconds_until_midnight_utc(noon) == 12 * 3600
    assert ds.cache_key("u1", "en", "2026-12-01") != ds.cache_key("u2", "en", "2026-12-01")
    assert "u1" not in ds.cache_key("u1", "en", "2026-12-01")


# --- for_reader: caching and spend ---------------------------------------------

@pytest.fixture
def model(monkeypatch):
    """No Redis, Claude up, breaker open; records model calls."""
    calls = []
    store = {}
    monkeypatch.setattr(ds, "_memory", {})
    monkeypatch.setattr("backend.cache.redis_cache_get", lambda key: store.get(key))
    monkeypatch.setattr("backend.cache.redis_cache_set", lambda key, value, ttl: store.__setitem__(key, value))
    monkeypatch.setattr(ds.health, "is_up", lambda name: True)
    monkeypatch.setattr(ds, "_breaker_tripped", lambda: False)

    def ask(questions, lang):
        calls.append((questions, lang))
        return ["What is a kezayit?", "Who wrote the Mishnah Berurah?"]

    monkeypatch.setattr(ds, "_ask_model", ask)
    return SimpleNamespace(calls=calls, store=store)


def test_one_model_call_per_reader_per_day(model):
    load = lambda: ["How much matzah must one eat?"]  # noqa: E731
    first = ds.for_reader("u1", "en", load)
    second = ds.for_reader("u1", "en", load)
    assert first == second == ["What is a kezayit?", "Who wrote the Mishnah Berurah?"]
    assert len(model.calls) == 1
    assert model.calls[0] == (["How much matzah must one eat?"], "en")


def test_the_shared_cache_serves_a_cold_instance(model, monkeypatch):
    ds.for_reader("u1", "en", lambda: ["How much matzah must one eat?"])
    monkeypatch.setattr(ds, "_memory", {})
    ds.for_reader("u1", "en", lambda: pytest.fail("history read on a cache hit"))
    assert len(model.calls) == 1


def test_another_language_is_its_own_set(model):
    ds.for_reader("u1", "en", lambda: ["Q one here"])
    ds.for_reader("u1", "he", lambda: ["Q one here"])
    assert [lang for _, lang in model.calls] == ["en", "he"]


def test_no_history_costs_no_model_call(model):
    assert ds.for_reader("u1", "en", lambda: []) == []
    assert ds.for_reader("u1", "en", lambda: pytest.fail("looked up again")) == []
    assert model.calls == []


@pytest.mark.parametrize("down", ["claude", "breaker"])
def test_no_spend_when_claude_is_down_or_the_breaker_tripped(model, monkeypatch, down):
    if down == "claude":
        monkeypatch.setattr(ds.health, "is_up", lambda name: False)
    else:
        monkeypatch.setattr(ds, "_breaker_tripped", lambda: True)
    assert ds.for_reader("u1", "en", lambda: ["Q one here"]) == []
    assert model.calls == []


def test_failures_fall_back_to_an_empty_list(model, monkeypatch):
    def boom(*_):
        raise RuntimeError("x")

    assert ds.for_reader("u1", "en", boom) == []
    monkeypatch.setattr(ds, "_ask_model", boom)
    assert ds.for_reader("u2", "en", lambda: ["Q one here"]) == []
    assert model.store == {}


def test_ask_model_sends_only_the_questions_and_caps_output(monkeypatch):
    sent = {}

    class Messages:
        def create(self, **kwargs):
            sent.update(kwargs)
            return SimpleNamespace(content=[SimpleNamespace(text='["What is a kezayit?"]')], usage=None)

    from backend import claude
    monkeypatch.setattr(claude, "_get_client", lambda: SimpleNamespace(messages=Messages()))
    monkeypatch.setattr(ds, "_record_cost", lambda *a: None)
    assert ds._ask_model(["How much matzah?"], "he") == ["What is a kezayit?"]
    assert sent["messages"] == [{"role": "user", "content": "How much matzah?"}]
    assert sent["max_tokens"] == ds._MAX_OUTPUT_TOKENS
    assert sent["model"] == claude._CLAUDE_FALLBACK_MODEL
    assert "Hebrew" in sent["system"]


def test_ask_model_without_a_client_is_empty(monkeypatch):
    from backend import claude
    monkeypatch.setattr(claude, "_get_client", lambda: None)
    assert ds._ask_model(["Q"], "en") == []


# --- the route ------------------------------------------------------------------

class _Query:
    def __init__(self, rows):
        self.rows = rows

    def select(self, *_):
        return self

    def eq(self, *_):
        return self

    def is_(self, *_):
        return self

    def order(self, *_, **__):
        return self

    def limit(self, *_):
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows)


class _Db:
    def table(self, name):
        if "conversation" in name:
            return _Query([{"title": "Thread question", "updated_at": "2026-11-30T10:00:00Z"}])
        return _Query([{"question": "Newer ask", "created_at": "2026-11-30T12:00:00Z"}])


def test_the_route_needs_a_signed_in_reader(test_client):
    assert test_client.get("/api/suggestions/daily").status_code == 401


def test_the_route_reads_question_lines_newest_first(test_client, monkeypatch):
    seen = {}
    monkeypatch.setattr(auth_module, "_verify_clerk_token", lambda token: {"sub": OWNER, "sid": "s"})
    monkeypatch.setattr(routes_module, "_client", lambda: _Db())

    def for_reader(user_id, lang, load):
        seen.update(user_id=user_id, lang=lang, lines=load())
        return ["What is a kezayit?"]

    monkeypatch.setattr(ds, "for_reader", for_reader)
    response = test_client.get("/api/suggestions/daily?lang=he", headers=AUTH_HEADERS)
    assert response.status_code == 200
    assert response.get_json()["items"] == ["What is a kezayit?"]
    assert response.headers["Cache-Control"] == "private, no-store"
    assert seen == {"user_id": OWNER, "lang": "he", "lines": ["Newer ask", "Thread question"]}


def test_the_route_without_a_database_suggests_nothing(test_client, monkeypatch):
    monkeypatch.setattr(auth_module, "_verify_clerk_token", lambda token: {"sub": OWNER, "sid": "s"})
    monkeypatch.setattr(routes_module, "_client", lambda: None)
    monkeypatch.setattr(ds, "_memory", {})
    monkeypatch.setattr("backend.cache.redis_cache_get", lambda key: None)
    response = test_client.get("/api/suggestions/daily", headers=AUTH_HEADERS)
    assert response.status_code == 200
    assert response.get_json()["items"] == []


# --- spend guards and the route's edges -------------------------------------------

def test_an_unknown_breaker_state_means_do_not_spend(monkeypatch):
    async def unreadable():
        raise RuntimeError("store down")

    monkeypatch.setattr("backend.cost_meter.is_global_cost_breaker_tripped", unreadable)
    assert ds._breaker_tripped() is True


@pytest.mark.parametrize("tripped", [True, False])
def test_the_breaker_state_is_passed_through(monkeypatch, tripped):
    async def state():
        return {"tripped": tripped}

    monkeypatch.setattr("backend.cost_meter.is_global_cost_breaker_tripped", state)
    assert ds._breaker_tripped() is tripped


def test_the_call_is_costed_to_the_suggestions_route(monkeypatch):
    rows = []

    async def record(**row):
        rows.append(row)

    monkeypatch.setattr("backend.cost_meter.record_llm_call", record)
    ds._record_cost("m", SimpleNamespace(usage=SimpleNamespace(input_tokens=30, output_tokens=7)))
    assert (rows[0]["route"], rows[0]["input_tokens"], rows[0]["output_tokens"]) == ("/api/suggestions/daily", 30, 7)


def test_a_cost_row_that_fails_does_not_lose_the_suggestions(monkeypatch):
    async def record(**row):
        raise RuntimeError("supabase down")

    monkeypatch.setattr("backend.cost_meter.record_llm_call", record)
    ds._record_cost("m", SimpleNamespace(usage=None))


def test_a_failed_model_call_is_still_recorded_as_possibly_billed(monkeypatch):
    from backend import claude

    def create(**request):
        raise TimeoutError("slow")

    abandoned = []
    monkeypatch.setattr(claude, "_get_client", lambda: SimpleNamespace(messages=SimpleNamespace(create=create)))
    monkeypatch.setattr(claude, "record_abandoned_anthropic_call",
                        lambda exc, request, **kw: abandoned.append((type(exc), kw["route"])))
    with pytest.raises(TimeoutError):
        ds._ask_model(["Q"], "en")
    assert abandoned == [(TimeoutError, "/api/suggestions/daily")]


def test_the_in_process_cache_is_bounded_and_expires(monkeypatch):
    monkeypatch.setattr(ds, "_memory", {})
    monkeypatch.setattr(ds, "_MEMORY_MAX", 2)
    for key in ("a", "b", "c"):
        ds._memory_set(key, [key], 60)
    assert ds._memory_get("a") is None and ds._memory_get("c") == ["c"]
    ds._memory_set("c", ["c"], -1)
    assert ds._memory_get("c") is None


@pytest.mark.parametrize("strict,expected", [(False, "service"), (True, None)])
def test_strict_rls_never_falls_back_to_the_service_key(monkeypatch, strict, expected):
    import app as app_module

    monkeypatch.setattr(app_module, "_get_user_scoped_supabase_client", lambda: None)
    monkeypatch.setattr(app_module, "_get_supabase_client", lambda: "service")
    monkeypatch.setattr(app_module, "STRICT_SUPABASE_RLS", strict)
    assert routes_module._client() == expected


def test_a_token_with_no_subject_is_401(test_client, monkeypatch):
    monkeypatch.setattr(auth_module, "_verify_clerk_token", lambda token: {"sub": " "})
    monkeypatch.setattr(ds, "for_reader", lambda *a: pytest.fail("spent for nobody"))
    assert test_client.get("/api/suggestions/daily", headers=AUTH_HEADERS).status_code == 401


def test_an_unexpected_error_gives_the_built_in_suggestions(test_client, monkeypatch):
    seen = []

    def boom(*args):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(auth_module, "_verify_clerk_token", lambda token: {"sub": OWNER, "sid": "s"})
    monkeypatch.setattr(ds, "for_reader", boom)
    monkeypatch.setattr(routes_module, "_capture_backend_error", lambda event, err, ctx: seen.append((event, ctx)))
    response = test_client.get("/api/suggestions/daily", headers=AUTH_HEADERS)
    assert response.status_code == 200 and response.get_json()["items"] == []
    assert seen[0][0] == "daily_suggestions_failed" and OWNER not in str(seen[0][1])
