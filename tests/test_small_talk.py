"""Small talk gets a short reply in the page's language, with no sources and
no model call (backend/small_talk.py); a real question that only mentions a
greeting word still goes the normal answer path."""

from __future__ import annotations

import pytest

from backend import answer_language, small_talk

GREETINGS = [
    "hello", "Hi there!", "hey sh'elah", "Good morning", "how are you?", "shalom", "Shalom!!",
    "שלום", "שָׁלוֹם", "מה נשמע?", "hola", "¡Hola!", "Buenos días", "привет", "Здравствуйте",
    "bonjour", "Bonjour, ça va ?", "Hallo", "Guten Morgen", "مرحبا", "أهلاً", "السلام عليكم",
    "good shabbos", "shavua tov",
]
THANKS = ["thanks!", "Thank you so much", "toda raba", "תודה רבה", "gracias", "спасибо",
          "merci beaucoup", "Danke schön", "شكرا", "hi, thanks"]
GOODBYES = ["bye", "Goodbye!", "להתראות", "adiós", "до свидания", "au revoir", "tschüss", "مع السلامة"]
QUESTIONS = [
    "what is shalom used for?", "What does shalom mean?", "when do we say shalom aleichem?",
    "shalom aleichem", "שלום עליכם", "why do we say shabbat shalom?", "hilchot shabbat", "shabbat",
    "hi, can I cook on Shabbat?", "thanks, and what about Pesach?", "what does hola mean",
    "ok", "", "   ", "hello " * 20,
]


@pytest.mark.parametrize("message", GREETINGS)
def test_greetings(message):
    assert small_talk.kind(message) == small_talk.GREETING


@pytest.mark.parametrize("message", THANKS)
def test_thanks(message):
    assert small_talk.kind(message) == small_talk.THANKS


@pytest.mark.parametrize("message", GOODBYES)
def test_goodbyes(message):
    assert small_talk.kind(message) == small_talk.GOODBYE


@pytest.mark.parametrize("message", QUESTIONS)
def test_real_questions_are_not_small_talk(message):
    assert small_talk.kind(message) is None
    assert small_talk.result(message, "en") is None


def test_shalom_alone_vs_a_question_about_shalom():
    assert small_talk.reply("shalom", "en").startswith("Hi! How can I help you today?")
    assert small_talk.reply("what is shalom used for?", "en") is None


@pytest.mark.parametrize("code", sorted(answer_language.NAMES))
def test_every_language_has_every_reply(code):
    for kind in (small_talk.GREETING, small_talk.THANKS, small_talk.GOODBYE):
        assert small_talk._REPLIES[code][kind].strip()


def test_reply_follows_the_page_language_not_the_greeting():
    assert small_talk.reply("hello", "es").startswith("¡Hola!")
    assert small_talk.reply("hello", "ru").startswith("Здравствуйте")
    assert small_talk.reply("shalom", "he").startswith("שלום!")
    assert small_talk.reply("hello", "fr-FR").startswith("Bonjour")
    assert small_talk.reply("hello", "pt").startswith("Hi!")


def test_result_has_no_sources_and_is_not_a_fallback():
    result = small_talk.result("hello", "de")

    assert result["answer"].startswith("Hallo!")
    assert result["error"] == small_talk.ERROR_TAG
    assert result["is_fallback"] is False
    assert "sources" not in result and "structured" not in result


# -- the /ask route (asgi.py) -------------------------------------------------


async def test_ask_answers_a_greeting_without_retrieval_or_model(fastapi_client, monkeypatch):
    import asgi as asgi_mod
    from backend import claude

    async def _must_not_run(*a, **k):
        raise AssertionError("retrieval and the model must not run for a greeting")

    monkeypatch.setattr(asgi_mod, "_collect_ask_async_context", _must_not_run)
    monkeypatch.setattr(claude, "ask_ai_async", _must_not_run)

    response = await fastapi_client.post(
        "/ask", json={"question": "hola!", "language": "es"}, headers={"X-Forwarded-For": "192.0.2.161"})

    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == small_talk.reply("hola", "es")
    assert body["sources"] == [] and body["ai_cited_sources"] == []
    assert body["meta"]["fallback"] is False


async def test_ask_sends_a_question_about_shalom_down_the_normal_path(fastapi_client, monkeypatch):
    import asgi as asgi_mod

    reached = []

    async def _collect(*a, **k):
        reached.append(a[0])
        raise RuntimeError("stop here")

    monkeypatch.setattr(asgi_mod, "_collect_ask_async_context", _collect)

    await fastapi_client.post(
        "/ask", json={"question": "what is shalom used for?"}, headers={"X-Forwarded-For": "192.0.2.162"})

    assert reached == ["what is shalom used for?"]
