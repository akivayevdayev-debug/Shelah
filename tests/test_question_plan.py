"""backend/question_plan.py: the small model's search plan is checked and cleaned
before anything is searched for, and any failure means no plan."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

from backend import question_plan


def _reply(**fields):
    return json.dumps({"refs": [], "hebrew": [], "english": [], **fields})


def test_a_reply_that_is_not_json_is_no_plan():
    assert question_plan.parse("Numbers 13:32") is None


def test_a_json_list_is_no_plan():
    assert question_plan.parse("[]") is None


def test_a_sefaria_ref_is_kept():
    assert question_plan.parse(_reply(refs=["Numbers 13:32"]))["refs"] == ["Numbers 13:32"]


def test_a_talmud_ref_loses_its_collection_name():
    assert question_plan.parse(_reply(refs=["Talmud Bavli, Bava Batra 14b"]))["refs"] == ["Bava Batra 14b"]


def test_a_ref_with_no_chapter_is_dropped():
    assert question_plan.parse(_reply(refs=["the book of Numbers"]))["refs"] == []


def test_refs_are_capped():
    refs = [f"Genesis {n}:1" for n in range(1, 10)]
    assert len(question_plan.parse(_reply(refs=refs))["refs"]) == question_plan.MAX_REFS


def test_hebrew_phrases_lose_their_vowel_points():
    assert question_plan.parse(_reply(hebrew=["אֶרֶץ אֹכֶלֶת"]))["hebrew"] == ["ארץ אכלת"]


def test_a_hebrew_phrase_with_no_hebrew_is_dropped():
    assert question_plan.parse(_reply(hebrew=["eretz ochelet"]))["hebrew"] == []


def test_an_english_phrase_in_hebrew_letters_is_dropped():
    assert question_plan.parse(_reply(english=["ארץ"]))["english"] == []


def test_repeated_phrases_are_kept_once():
    assert question_plan.parse(_reply(english=["great man", "great man"]))["english"] == ["great man"]


def test_no_plan_while_claude_is_down(monkeypatch):
    monkeypatch.setattr(question_plan.health, "is_up", lambda service: False)
    monkeypatch.setattr(question_plan, "_ask_model", lambda q: {"refs": ["Numbers 13:32"]})
    assert question_plan.plan("where does it say the land ate the people") is None


def test_no_plan_for_an_empty_question(monkeypatch):
    monkeypatch.setattr(question_plan, "_ask_model", lambda q: {"refs": ["Numbers 13:32"]})
    assert question_plan.plan("  ") is None


def test_a_failed_call_is_no_plan(monkeypatch):
    def broken(question):
        raise RuntimeError("anthropic down")

    monkeypatch.setattr(question_plan.health, "is_up", lambda service: True)
    monkeypatch.setattr(question_plan, "_ask_model", broken)
    assert question_plan.plan("where does it say the land ate the people") is None


def test_the_model_plan_is_returned(monkeypatch):
    plan = {"refs": ["Numbers 13:32"], "hebrew": [], "english": []}
    monkeypatch.setattr(question_plan.health, "is_up", lambda service: True)
    monkeypatch.setattr(question_plan, "_ask_model", lambda q: plan)
    assert question_plan.plan("where does it say the land ate the people") == plan


def test_the_call_cost_is_recorded(monkeypatch):
    from types import SimpleNamespace

    from backend import claude, cost_meter

    rows = []

    async def record(**row):
        rows.append(row)

    reply = SimpleNamespace(content=[SimpleNamespace(text=_reply(refs=["Numbers 13:32"]))],
                            usage=SimpleNamespace(input_tokens=40, output_tokens=12))
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: reply))
    monkeypatch.undo()  # the conftest stub of _ask_model: this test runs the real one, on a fake client
    monkeypatch.setattr(claude, "_get_client", lambda: client)
    monkeypatch.setattr(cost_meter, "record_llm_call", record)
    writer = ThreadPoolExecutor(max_workers=1)
    monkeypatch.setattr(question_plan, "_cost_executor", writer)
    question_plan._ask_model("where does it say the land ate the people")
    writer.shutdown(wait=True)
    assert rows[0]["output_tokens"] == 12


def test_the_plan_does_not_wait_for_the_cost_row(monkeypatch):
    from types import SimpleNamespace

    from backend import claude

    reply = SimpleNamespace(content=[SimpleNamespace(text=_reply(refs=["Numbers 13:32"]))],
                            usage=SimpleNamespace(input_tokens=40, output_tokens=12))
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: reply))
    released = threading.Event()
    monkeypatch.undo()
    monkeypatch.setattr(claude, "_get_client", lambda: client)
    monkeypatch.setattr(question_plan, "_record_cost", lambda model, response: released.wait(5))
    try:
        assert question_plan._ask_model("where does it say the land ate the people")["refs"] == ["Numbers 13:32"]
    finally:
        released.set()


def test_a_question_asked_again_reuses_its_plan(monkeypatch):
    calls = []
    monkeypatch.setattr(question_plan.health, "is_up", lambda service: True)
    monkeypatch.setattr(question_plan, "_ask_model", lambda q: calls.append(q) or {"refs": [], "hebrew": [], "english": []})
    question_plan.plan("What blessing for a rainbow?")
    question_plan.plan("what blessing  for a RAINBOW?")
    assert len(calls) == 1


def test_no_plan_is_not_remembered(monkeypatch):
    calls = []
    monkeypatch.setattr(question_plan.health, "is_up", lambda service: True)
    monkeypatch.setattr(question_plan, "_ask_model", lambda q: calls.append(q))
    question_plan.plan("What blessing for a rainbow?")
    question_plan.plan("What blessing for a rainbow?")
    assert len(calls) == 2


def test_a_ref_led_by_a_book_number_is_kept():
    plan = question_plan.parse('{"refs": ["1 Samuel 1:11"], "hebrew": [], "english": []}')
    assert plan["refs"] == ["1 Samuel 1:11"]


def test_a_ref_led_by_a_roman_book_number_is_kept():
    plan = question_plan.parse('{"refs": ["II Kings 2:11"], "hebrew": [], "english": []}')
    assert plan["refs"] == ["II Kings 2:11"]


def test_a_field_that_is_not_a_list_is_empty():
    assert question_plan.parse(_reply(refs="Numbers 13:32"))["refs"] == []


def test_without_a_client_there_is_no_model_plan(monkeypatch):
    from backend import claude

    monkeypatch.undo()
    monkeypatch.setattr(claude, "_get_client", lambda: None)
    assert question_plan._ask_model("q") is None


def test_a_call_that_times_out_is_recorded_without_settling_the_answer_budget(monkeypatch):
    from types import SimpleNamespace

    import pytest

    from backend import claude

    def create(**request):
        raise TimeoutError("slow")

    abandoned = []
    monkeypatch.undo()
    monkeypatch.setattr(claude, "_get_client", lambda: SimpleNamespace(messages=SimpleNamespace(create=create)))
    monkeypatch.setattr(claude, "record_abandoned_anthropic_call",
                        lambda exc, request, **kw: abandoned.append(kw))
    with pytest.raises(TimeoutError):
        question_plan._ask_model("q")
    assert abandoned == [{"settle": False}]


def test_a_cost_row_that_fails_is_swallowed(monkeypatch):
    from types import SimpleNamespace

    from backend import cost_meter

    async def record(**row):
        raise RuntimeError("supabase down")

    monkeypatch.setattr(cost_meter, "record_llm_call", record)
    ThreadPoolExecutor(max_workers=1).submit(
        question_plan._record_cost, "m", SimpleNamespace(usage=None)).result(timeout=1)


def test_a_slow_plan_is_given_up_on_and_the_cache_stays_bounded(monkeypatch):
    released = threading.Event()
    monkeypatch.setattr(question_plan.health, "is_up", lambda service: True)
    monkeypatch.setattr(question_plan, "PLAN_WAIT_SECONDS", 0.01)
    monkeypatch.setattr(question_plan, "_ask_model", lambda q: released.wait(2))
    try:
        assert question_plan.plan("a slow question") is None
    finally:
        released.set()
    monkeypatch.setattr(question_plan, "PLAN_WAIT_SECONDS", 2)
    monkeypatch.setattr(question_plan, "_plans", {})
    monkeypatch.setattr(question_plan, "_PLAN_CACHE_MAX", 1)
    monkeypatch.setattr(question_plan, "_ask_model", lambda q: {"refs": [], "hebrew": [], "english": [q]})
    question_plan.plan("first")
    question_plan.plan("second")
    assert list(question_plan._plans) == ["second"]
