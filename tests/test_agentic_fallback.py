"""Turning the AI tools on never costs a reader their answer
(backend/ask_pipeline.py run_agentic_ask_with_fallback)."""
from __future__ import annotations

import asyncio

import pytest

from backend import ask_pipeline


def _run(fallback_result=None, agentic=None, **kwargs):
    calls = []

    async def fallback(**kw):
        calls.append(kw)
        return fallback_result or {"answer": "plain"}

    async def go():
        return await ask_pipeline.run_agentic_ask_with_fallback(fallback, question="Q", **kwargs)

    return asyncio.run(go()), calls


@pytest.fixture
def agentic(monkeypatch):
    def use(result=None, raises=None, sleeps=0.0):
        async def fake(**kwargs):
            if sleeps:
                await asyncio.sleep(sleeps)
            if raises:
                raise raises
            return result
        monkeypatch.setattr(ask_pipeline, "run_agentic_ask", fake)
    return use


def test_a_good_tool_answer_is_kept(agentic):
    agentic({"answer": "with tools", "rounds_used": 2})
    result, calls = _run()
    assert result["answer"] == "with tools"
    assert calls == []


def test_a_blocked_question_stays_blocked(agentic):
    agentic({"answer": "", "error": "security_blocked_input"})
    result, calls = _run()
    assert result["error"] == "security_blocked_input"
    assert calls == []


@pytest.mark.parametrize("bad", [
    {"answer": "x", "error": "provider unavailable"},
    {"answer": "   "},
    None,
])
def test_a_failed_or_empty_tool_answer_goes_to_the_plain_path(agentic, bad):
    agentic(bad)
    result, calls = _run(web_search=False)
    assert result == {"answer": "plain"}
    assert calls == [{"question": "Q", "web_search": False}]


def test_an_exception_goes_to_the_plain_path(agentic):
    agentic(raises=RuntimeError("boom"))
    result, calls = _run()
    assert result == {"answer": "plain"} and len(calls) == 1


def test_a_slow_tool_loop_goes_to_the_plain_path(agentic, monkeypatch):
    monkeypatch.setattr(ask_pipeline, "AI_AGENTIC_BUDGET_SECONDS", 0.05)
    agentic({"answer": "too late"}, sleeps=1.0)
    result, calls = _run()
    assert result == {"answer": "plain"} and len(calls) == 1
