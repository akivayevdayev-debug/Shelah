"""
Four "questions to start with" for a signed-in reader, new each day and drawn
from what they have asked before.

Built to cost almost nothing:

* The model sees only the reader's recent question lines (a conversation's
  title is its first question, cut at 80 characters, and one-shot asks are the
  question itself): at most ``MAX_INPUT_QUESTIONS`` of them, each cut to
  ``_MAX_INPUT_CHARS``. With the short system prompt that is about 300 input
  tokens; the reply is capped at ``_MAX_OUTPUT_TOKENS``.
* Claude Haiku, low effort, thinking off: the same small call
  backend/question_plan.py makes before an answer.
* One call per reader per UTC day per language at most. The result is kept in
  the shared Redis cache (and in this instance's memory) until midnight UTC,
  and the browser keeps it for the day too, so it asks once a day. An empty or
  failed reply is kept for ten minutes, then may be asked again.
* A reader with nothing asked yet costs nothing: no model call, an empty list,
  and the page keeps its built-in suggestions.

Fails closed to an empty list (the built-in suggestions stay) on any error,
a missing key, Claude being down, or the global cost breaker being tripped.
Blocking: call from a worker thread (a sync Flask view is one).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from backend.health_check import health

logger = logging.getLogger(__name__)

COUNT = 4
MAX_INPUT_QUESTIONS = 8
_MAX_INPUT_CHARS = 80
_MAX_QUESTION_CHARS = 110
_MAX_OUTPUT_TOKENS = 220
_TIMEOUT_SECONDS = 8.0
_MEMORY_MAX = 2048
# An empty reply or a failed call is remembered this long, so it is not asked
# again on every page load.
_EMPTY_TTL_SECONDS = 600

_LANGUAGE_NAMES = {
    "en": "English", "he": "Hebrew", "es": "Spanish", "ru": "Russian",
    "fr": "French", "de": "German", "ar": "Arabic",
}

_SYSTEM = (
    "You suggest questions a reader of Jewish texts might ask next. You get the reader's recent "
    "questions, one per line. Write {n} new, short questions (under 90 characters each) in {lang} "
    "that follow from their interests: a related law, a source behind it, a commentator's view, a "
    "neighbouring topic. Never repeat or merely reword a question they asked. Plain questions only, "
    "no numbering. Reply with a JSON array of strings only."
)

_memory: dict[str, tuple[float, list[str]]] = {}
_memory_lock = threading.Lock()
# One lock per reader/language/day being filled right now.
_filling: dict[str, threading.Lock] = {}


def today_utc(now: Optional[datetime] = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")


def seconds_until_midnight_utc(now: Optional[datetime] = None) -> int:
    now = now or datetime.now(timezone.utc)
    return max(60, 86400 - (now.hour * 3600 + now.minute * 60 + now.second))


def normalize_language(lang: Any) -> str:
    code = str(lang or "").strip().lower()[:2]
    return code if code in _LANGUAGE_NAMES else "en"


def cache_key(user_id: str, lang: str, day: str) -> str:
    owner = hashlib.sha256(str(user_id).encode("utf-8")).hexdigest()[:24]
    return f"daily-suggest:v1:{owner}:{lang}:{day}"


def recent_questions(lines: Iterable[Any], limit: int = MAX_INPUT_QUESTIONS) -> list[str]:
    """The reader's questions, newest first: whitespace collapsed, cut short,
    case-insensitive duplicates dropped."""
    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        text = " ".join(str(line or "").split()).rstrip("…").strip()
        if len(text) < 4:
            continue
        text = text[:_MAX_INPUT_CHARS]
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= limit:
            break
    return out


def parse(raw: Any, asked: Iterable[str] = ()) -> list[str]:
    """The model's reply as up to ``COUNT`` clean questions. Anything that is
    not a JSON array of strings gives an empty list; a question the reader
    already asked is dropped."""
    text = str(raw or "").strip()
    match = re.search(r"\[.*\]", text, re.S)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    asked_keys = {" ".join(str(q).lower().split()) for q in asked}
    out: list[str] = []
    for item in data:
        if not isinstance(item, str):
            continue
        question = re.sub(r"^\s*(?:\d+[.)]|[-*•])\s*", "", " ".join(item.split()))
        if not question or len(question) > _MAX_QUESTION_CHARS or "<" in question or ">" in question:
            continue
        key = question.lower()
        if key in asked_keys or any(key == q.lower() for q in out):
            continue
        out.append(question)
        if len(out) >= COUNT:
            break
    return out


def _ask_model(questions: list[str], lang: str) -> list[str]:
    from backend import claude

    client = claude._get_client()
    if client is None:
        return []
    model = claude._CLAUDE_FALLBACK_MODEL
    request = dict(
        model=model,
        max_tokens=_MAX_OUTPUT_TOKENS,
        system=_SYSTEM.format(n=COUNT, lang=_LANGUAGE_NAMES[lang]),
        messages=[{"role": "user", "content": "\n".join(questions)}],
        timeout=_TIMEOUT_SECONDS,
        **claude._anthropic_request_options(model, "low", thinking=False),
    )
    # No SDK retry: the page's built-in suggestions are the fallback.
    client = client.with_options(max_retries=0) if hasattr(client, "with_options") else client
    try:
        response = client.messages.create(**request)
    except Exception as exc:
        claude.record_abandoned_anthropic_call(exc, request, route="/api/suggestions/daily")
        raise
    _record_cost(model, response)
    text = "".join(getattr(block, "text", "") for block in getattr(response, "content", None) or [])
    return parse(text, questions)


def _record_cost(model: str, response: Any) -> None:
    from backend import claude
    from backend.cost_meter import record_llm_call

    tokens_in, tokens_out = claude._anthropic_usage_tokens(getattr(response, "usage", None))
    try:
        asyncio.run(record_llm_call(
            provider="anthropic", model=model, input_tokens=tokens_in, output_tokens=tokens_out,
            route="/api/suggestions/daily"))
    except Exception as exc:  # noqa: BLE001 - the suggestions stand without their cost row
        logger.debug("daily_suggestions: cost not recorded: %s", type(exc).__name__)


def _breaker_tripped() -> bool:
    from backend.cost_meter import is_global_cost_breaker_tripped

    try:
        return bool(asyncio.run(is_global_cost_breaker_tripped()).get("tripped"))
    except Exception:  # noqa: BLE001 - unknown means do not spend
        return True


def _memory_get(key: str) -> Optional[list[str]]:
    with _memory_lock:
        hit = _memory.get(key)
        if hit and hit[0] > time.time():
            return list(hit[1])
        _memory.pop(key, None)
    return None


def _memory_set(key: str, items: list[str], ttl: int) -> None:
    with _memory_lock:
        if len(_memory) >= _MEMORY_MAX:
            _memory.pop(next(iter(_memory)))
        _memory[key] = (time.time() + ttl, list(items))


def for_reader(user_id: str, lang: str, load_questions) -> list[str]:
    """Today's suggestions for ``user_id`` in ``lang``. ``load_questions()``
    returns the reader's recent question lines, newest first; it is only
    called on a cache miss. Never raises."""
    from backend.cache import redis_cache_get

    lang = normalize_language(lang)
    key = cache_key(user_id, lang, today_utc())
    cached = _memory_get(key)
    if cached is None:
        shared = redis_cache_get(key)
        if isinstance(shared, list):
            cached = [q for q in shared if isinstance(q, str)][:COUNT]
    if cached is not None:
        return cached

    with _memory_lock:
        lock = _filling.setdefault(key, threading.Lock())
    try:
        with lock:
            cached = _memory_get(key)  # filled while this call waited
            return cached if cached is not None else _fill(key, lang, load_questions)
    finally:
        with _memory_lock:
            if _filling.get(key) is lock:
                del _filling[key]


def _fill(key: str, lang: str, load_questions) -> list[str]:
    from backend.cache import redis_cache_set

    ttl = seconds_until_midnight_utc()
    try:
        questions = recent_questions(load_questions() or [])
    except Exception as exc:  # noqa: BLE001 - no history, no suggestions
        logger.warning("daily_suggestions: history not loaded: %s", type(exc).__name__)
        return []
    if not questions:
        # Remembered, so a reader with no history is not looked up again today.
        _memory_set(key, [], min(ttl, 3600))
        return []
    if not health.is_up("claude") or _breaker_tripped():
        return []
    try:
        items = _ask_model(questions, lang)
    except Exception as exc:  # noqa: BLE001 - fail closed to the built-in suggestions
        logger.warning("daily_suggestions: model call failed: %s", type(exc).__name__)
        # This instance only: a passing fault must not blank other instances.
        _memory_set(key, [], min(ttl, _EMPTY_TTL_SECONDS))
        return []
    if not items:
        ttl = min(ttl, _EMPTY_TTL_SECONDS)
    _memory_set(key, items, ttl)
    redis_cache_set(key, items, ttl)
    return items
