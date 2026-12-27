"""ASGI entrypoint for incremental async migration.

This module keeps the existing Flask app intact while exposing an async `/ask`
endpoint implemented with FastAPI + httpx-enabled AI/search calls.
All other routes are served by the mounted Flask WSGI app.
"""

from __future__ import annotations

import asyncio
from collections import deque
import logging
import time
from typing import Annotated, Any

from a2wsgi import WSGIMiddleware
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES as GZIP_DEFAULT_EXCLUDED
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

import app as flask_app_module
from backend import answer_language as _answer_language
from backend import small_talk
from backend.compression import CompressionMiddleware
from backend import ask_pipeline, ask_progress, claude, common_answers, guest_cap, question_plan, reading_context, search, text_trust, web_lookup
from backend.ask_payloads import (
    build_ai_answer_payload,
    build_source_fallback_payload,
    is_usable_primary_source,
    source_fallback_answer,
)
from backend.auth import CLERK_ENFORCE_AUTH, extract_user_id_from_bearer_value
from backend.device_identity import (
    bind_device, current_history_owner, release_device, request_is_secure, set_device_cookie,
)
from backend.utils.search_provider import get_halakhic_sources
from backend import sefaria as _backend_sefaria
from backend import source_search as _source_search
from backend.data_service import ShelahEngine
from backend.rag import _build_ask_tool_context, _retrieve_community_knowledge, _compose_answer_with_prefixes
from backend.rag import _knowledge_rows_to_customs, RAG_TOP_KNOWLEDGE_ROWS, RAG_MEMORY_ROWS
from backend.rag import _fetch_user_memory_summaries, _store_user_memory_summary, _store_ask_history
from backend.ai_notes import record_ai_note
from backend.helpers import _sanitize_answer_mode, _compact_ai_sources, extract_ai_cited, _resolve_client_ip
from backend.helpers import SECURITY_RESPONSE_HEADERS
from backend.helpers import _canonicalize_community_name
from backend.cache_policy import classify_cache_tier
from backend.cost_meter import check_user_budget_and_enforce, is_global_cost_breaker_tripped
from backend.rate_limit import RateLimitMiddleware
from backend.decoys import DecoyMiddleware
from backend import turnstile as _turnstile
from backend.cost_gates import client_key_for
from backend import preload, startup_timing
# INIT-ORDERING (load-bearing, do not regress): this import
# is what triggers backend/logging_setup.py's module-level sentry_sdk.init()
# call (or confirms it already ran via an earlier import in this file, e.g.
# `import app as flask_app_module` above, which itself imports
# backend.logging_setup). Sentry requires init() to run before the app
# object is constructed — that's true here today, but only because this
# import happens to sit ~140 lines above `fastapi_app = FastAPI(...)`
# further down this file, not because anything enforces the ordering. If a
# future reshuffle moves FastAPI(...) construction earlier, or defers this
# import later, Sentry silently stops instrumenting the app — no exception,
# no log line. Keep this import (or an equivalent early import of
# backend.logging_setup) ahead of the FastAPI(...) call below.
from backend.logging_setup import _capture_backend_error, bind_client_key, bind_request_id, bind_user_id, get_logger, hash_user_id, log_mitigation

logger = logging.getLogger(__name__)


def _get_client_ip(request: Request) -> str:
    """Extract client IP from trusted Vercel proxy headers (never
    CF-Connecting-IP -- this deployment has no Cloudflare in front of
    it, so that header is attacker-controlled)."""
    remote_addr = request.client.host if request.client else None
    return _resolve_client_ip(request.headers, remote_addr=remote_addr)


class AskRequest(BaseModel):
    question: str = Field(default="")
    mode: str | None = None
    community: str | None = None
    language: str | None = None
    # Cloudflare Turnstile token (backend/
    # turnstile.py). Only read/required once an anonymous caller has
    # crossed TURNSTILE_ANON_HOURLY_THRESHOLD and TURNSTILE_ENABLED=true;
    # ignored otherwise, so existing callers never need to send it.
    turnstile_token: str | None = None
    # A signed-out visitor's follow-up: the ids of the earlier answers of this
    # conversation (ask_history rows). Only rows the visitor's device owns are
    # used (backend/guest_cap.py); signed-in callers follow up in a
    # conversation instead and this is ignored for them.
    history_ids: list[str] | None = Field(default=None, max_length=32)
    # The reader's "Web search" setting (backend/web_lookup.py): False keeps the
    # AI from looking anything up on the web; absent means the default, on.
    web_search: bool | None = None
    # The passage open in the reader when the question was asked
    # (backend/reading_context.py): only the reference travels; the text is
    # loaded from the library here. Absent or malformed means no page context.
    reading_ref: str | None = Field(default=None, max_length=200)


def _select_source_line_text(line: dict[str, Any], use_hebrew: bool) -> str:
    """Pick one source line's He or En text per answer_language, falling
    back to the other language. Split out of _flatten_sources_for_ai
    (SonarCloud python:S3776)."""
    if use_hebrew:
        raw = line.get("he") or line.get("en")
    else:
        raw = line.get("en") or line.get("he") or ""
    return str(raw).strip()


def _flatten_one_source_for_ai(src: dict[str, Any], use_hebrew: bool) -> dict[str, str] | None:
    """Build one {"ref", "text"} entry for a primary source, or None to skip
    an entry with neither ref nor text. Split out of _flatten_sources_for_ai
    (SonarCloud python:S3776)."""
    lines_raw = src.get("lines")
    lines = lines_raw if isinstance(lines_raw, list) else []
    line_texts = [
        _select_source_line_text(line, use_hebrew)
        for line in lines
        if isinstance(line, dict)
    ]
    text = " ".join(line for line in line_texts if line)
    ref = str(src.get("ref") or "").strip()
    if not ref and not text:
        return None
    return {"ref": ref, "text": text}


def _flatten_sources_for_ai(primary_sources: list[dict[str, Any]], answer_language: str = "en") -> list[dict[str, str]]:
    use_hebrew = str(answer_language or "").strip().lower() == "he"
    flattened = []
    for src in primary_sources:
        if not isinstance(src, dict):
            continue
        entry = _flatten_one_source_for_ai(src, use_hebrew)
        if entry is not None:
            flattened.append(entry)
    return flattened


def _safe_json_payload(value: Any, default: Any) -> Any:
    return value if isinstance(value, type(default)) else default


async def _collect_primary_sources(
    question: str, context: tuple = (),
) -> tuple[list[str], list[dict[str, Any]]]:
    """``context``: a follow-up's earlier questions, newest first, so a short
    "and for a woman?" is searched with the topic it follows from."""
    primary_refs = await asyncio.to_thread(
        _backend_sefaria.find_refs_for_question,
        *((question, context) if context else (question,)),
    )
    refs = primary_refs if isinstance(primary_refs, list) else []
    # Sefaria's own search (the question's words, and the refs and phrases a
    # small model expects the answer in) runs while the keyword table's refs
    # load; what it finds joins them, and all of them are then ordered by how
    # well their own text matches (backend/source_search.py).
    search_task = asyncio.create_task(asyncio.to_thread(_source_search.find_sources, question, refs))
    if refs:
        ask_progress.detail(
            ask_progress.STAGE_SOURCES, ask_progress.DETAIL_REFS, refs=refs, count=len(refs))

    async def _load_one(ref: str) -> dict[str, Any] | None:
        engine = ShelahEngine()
        try:
            source = await asyncio.to_thread(engine.get_library_text, ref)
            return source if is_usable_primary_source(source) else None
        except Exception as exc:
            logger.debug("Source load failed for ref=%r: %s", ref, exc)
            return None

    results = await asyncio.gather(*[_load_one(ref) for ref in refs])
    try:
        found = await search_task
    except Exception as exc:
        logger.debug("Source search failed: %s", exc)
        found = {}
    extra_refs = list(found.get("refs") or [])
    if extra_refs:
        ask_progress.detail(
            ask_progress.STAGE_SOURCES, ask_progress.DETAIL_REFS,
            refs=extra_refs, count=len(extra_refs))
        results += await asyncio.gather(*[_load_one(ref) for ref in extra_refs])
    loaded = [s for s in results if s is not None]
    ranked = _source_search.rank_sources(
        question, loaded, optional_refs=extra_refs,
        extra_terms=found.get("terms") or (), phrases=found.get("phrases") or (),
        vouched_refs=found.get("vouched") or (), matched_refs=found.get("matched") or (),
    )
    # A Zohar, Midrash or Mishnah Berurah match keeps a place (source_search.WIDER_SLOTS).
    primary_sources = _source_search.cap_sources(ranked, found.get("wider") or (), _backend_sefaria.MAX_REFS)
    return refs + extra_refs, primary_sources


async def _build_tool_context() -> dict[str, Any]:
    def _build() -> dict[str, Any]:
        engine = ShelahEngine()
        return _build_ask_tool_context(engine)

    try:
        payload = await asyncio.to_thread(_build)
        return payload if isinstance(payload, dict) else {"route": "/ask", "async": True}
    except Exception as exc:
        logger.debug("Tool context build failed: %s", exc)
        return {"route": "/ask", "async": True}


# No /docs, /redoc or /openapi.json: they would publish every route and
# request shape to anyone, and nothing here uses them.
fastapi_app = FastAPI(title="Shelah ASGI", version="1.0.0", docs_url=None, redoc_url=None, openapi_url=None)

# Body cap, ASGI side: app.py's MAX_CONTENT_LENGTH only protects requests that
# reach Werkzeug/Flask through the WSGIMiddleware mount below, not the native
# routes. request_id_middleware refuses a declared Content-Length over it;
# BodyCapMiddleware counts the bytes of a body that declares none.
_MAX_ASGI_BODY_BYTES = 256 * 1024


class BodyCapMiddleware:
    """413 for an over-cap body with no usable Content-Length (chunked).

    Such a body is read here, up to the cap, before the app runs (so nothing
    acts on a truncated one) and its chunks are then handed on unchanged.
    Requests with a Content-Length (the server enforces that framing) and all
    responses pass straight through."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not self._length_unknown(scope):
            await self.app(scope, receive, send)
            return

        messages: deque = deque()
        total = 0
        while True:
            message = await receive()
            messages.append(message)
            total += len(message.get("body", b""))
            if total > _MAX_ASGI_BODY_BYTES:
                response = JSONResponse(status_code=413, content={"error": "Request body too large."})
                await response(scope, receive, send)
                return
            if message["type"] != "http.request" or not message.get("more_body", False):
                break

        async def replay():
            return messages.popleft() if messages else await receive()

        await self.app(scope, replay, send)

    @staticmethod
    def _length_unknown(scope) -> bool:
        headers = dict(scope.get("headers") or [])
        if b"transfer-encoding" in headers:
            return True
        return scope.get("method") not in ("GET", "HEAD", "OPTIONS") and b"content-length" not in headers


# Added first, so it runs innermost: a rate-limited request is refused unread.
fastapi_app.add_middleware(BodyCapMiddleware)

# The single rate-limit enforcement point for
# both native FastAPI routes and every Flask route reached through the
# WSGIMiddleware mount below (see backend/rate_limit.py's module docstring
# for why one Starlette middleware registration covers both). Registered
# before request_id_middleware's own `add_middleware` call below so that
# middleware ends up OUTERMOST (Starlette's add_middleware prepends) --
# request_id_middleware still runs first, so a 429 from this middleware is
# logged with a request_id like every other response, while rate limiting
# still fully precedes route dispatch (FastAPI or Flask) either way.
fastapi_app.add_middleware(RateLimitMiddleware)

# Added after the limiter, so it runs ahead of it: the decoy addresses
# (backend/decoys.py, off by default) use nobody's page quota.
fastapi_app.add_middleware(DecoyMiddleware)

# Compress at the origin. Vercel bills "Fast Origin Transfer" on the bytes a
# function sends to its CDN, and those went out uncompressed: a /text/ page
# left the function at ~580 KB and was only shrunk to ~140 KB by the edge, so
# every cache miss (a crawler walking the 8,000-page sitemap) cost the full
# size. Level 5 keeps most of level 9's ratio at a fraction of the CPU (the
# function's CPU allowance is nearly used up too). Streams stay
# uncompressed so their lines still arrive one by one: SSE is excluded by
# default, and the /ask NDJSON stream is added here.
fastapi_app.add_middleware(
    CompressionMiddleware,
    minimum_size=1024,
    compresslevel=5,
    exclude_content_types=(*GZIP_DEFAULT_EXCLUDED, "application/x-ndjson"),
)

_request_logger = get_logger("shelah.request.asgi")

@fastapi_app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    """Bind a request_id (contextvars) for every request through this ASGI app.

    asyncio.create_task()/asyncio.to_thread() copy the current context at
    creation time, so binding here — before ask_async() spawns its
    gather()'d tasks — is enough for the id to reach every task/thread that
    request spins up. The WSGI-mounted Flask app underneath gets its own
    independent bind_request_id() call (app.py's before_request); to keep
    both layers reporting the *same* id for a single client request, an
    id generated here is written back into the ASGI header list so Flask's
    header-based lookup finds it too.
    """
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > _MAX_ASGI_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={"error": "Request body too large."},
                )
        except ValueError:
            pass

    incoming = request.headers.get("x-request-id")
    request_id = bind_request_id(incoming)

    # Missing or rejected (malformed): hand the generated id to the mounted
    # Flask app too, so both layers log the same one.
    if request_id != incoming:
        raw_headers = [
            (k, v) for k, v in (request.scope.get("headers") or [])
            if k.lower() != b"x-request-id"
        ]
        raw_headers.append((b"x-request-id", request_id.encode("latin-1")))
        request.scope["headers"] = raw_headers

    startup_timing.report_once(_request_logger)
    start = time.monotonic()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        preload.start_once()
        # Security headers (audit P2): this middleware wraps every request
        # through fastapi_app, including native routes like /ask that never
        # reach the WSGIMiddleware-mounted Flask app below and therefore
        # never see app.py's @app.after_request. setdefault-style (skip if
        # already present) so a WSGI-routed response that already carries
        # these from Flask's own after_request is left untouched.
        for header_name, header_value in SECURITY_RESPONSE_HEADERS.items():
            if header_name not in response.headers:
                response.headers[header_name] = header_value
        # Native routes (POST /ask, GET /api/async/health)
        # never reach app.py's Flask after_request hook, so without this they
        # shipped with NO Cache-Control header at all. setdefault-style, same
        # as the security headers above -- a WSGI-routed response that
        # already set its own Cache-Control via Flask's hook is untouched.
        if "cache-control" not in response.headers:
            cache_control = classify_cache_tier(request.method, request.url.path, response.status_code)
            if cache_control is not None:
                response.headers["Cache-Control"] = cache_control
        response.headers["X-Request-Id"] = request_id
        return response
    finally:
        _request_logger.info(
            "request_complete",
            extra={
                "http_method": request.method,
                "http_path": request.url.path,
                "http_status": status_code,
                "duration_ms": round((time.monotonic() - start) * 1000, 2),
            },
        )


@fastapi_app.get("/api/async/health")
async def async_health() -> dict[str, Any]:
    return {
        "ok": True,
        "runtime": "fastapi",
        "flask_mounted": True,
        "ts": int(time.time()),
    }


def _ask_async_prayer_result(question, mode, canonical_lens):
    """Stage 0 of ask_async(): prayer-keyword early return, or None if
    `question` isn't a prayer question. Split out to keep this pipeline
    stage's branching out of that route's own complexity count
    (SonarCloud python:S3776).
    """
    if not any(prayer in question for prayer in ["Shacharit", "Mincha", "Maariv", "Kiddush", "Havdalah"]):
        return None

    flask_app_module.DEVTOOLS_STATS["answers_total"] += 1
    return {
        "answer": (
            "Prayer Service Guide\n\n"
            f"{question}\n\n"
            "You can browse full liturgy books and services from the prayer sections. "
            "For practical application, compare local community custom with your rabbi's guidance."
        ),
        "confidence": 0.85,
        "sources": [
            {
                "ref": "Sefaria Liturgy",
                "title": "Sefaria Prayer Books",
                "lines": [{"en": f"Prayer Service: {question}", "he": ""}],
            }
        ],
        "customs": [],
        "meta": {
            "mode": mode,
            "community_lens": canonical_lens,
            "source_count": 1,
            "custom_count": 0,
            "generated_at": int(time.time()),
            "fallback": False,
            "async": True,
        },
    }


# Per-stage ceilings (seconds) for the /ask retrieval fan-out. asyncio.gather
# waits for its slowest member and every httpx call in backend/search.py
# defaults to 10s (Halachipedia makes two sequential ones), so a single slow
# secondary source used to hold the whole answer for up to ~20s. A stage that
# misses its ceiling contributes nothing and the answer proceeds without it --
# the same shape as the sync route's per-future timeouts in app.py.
_ASK_CONTEXT_TIMEOUT_SECONDS = {
    "primary": 15.0,
    "halachipedia": 6.0,
    "wiki": 3.0,
    "knowledge": 5.0,
    "memory": 3.0,
    "tool_context": 3.0,
    "reading_ref": 6.0,
}


async def _within(stage: str, awaitable, default):
    """Await one retrieval stage under its _ASK_CONTEXT_TIMEOUT_SECONDS
    ceiling, returning `default` if it runs out of time. Only the timeout is
    absorbed; any other failure propagates exactly as it did before."""
    started = time.monotonic()
    try:
        return await asyncio.wait_for(awaitable, _ASK_CONTEXT_TIMEOUT_SECONDS[stage])
    except asyncio.TimeoutError:
        logger.warning(
            "ask context stage %r exceeded %.1fs; answering without it",
            stage, _ASK_CONTEXT_TIMEOUT_SECONDS[stage])
        return default
    finally:
        # How long each lookup took, so a slow first word can be traced to
        # its stage (logged at debug-free INFO, one short line per lookup).
        logger.info("ask_context_stage", extra={
            "stage": stage, "stage_ms": round((time.monotonic() - started) * 1000)})


def _report_used_context(halachipedia_list, wiki_list, has_customs) -> None:
    """The live-progress steps for the lookups the answer really uses, with
    links to the pages read (backend/ask_progress.used_context)."""
    pages = [search.context_page(item, "halachipedia") for item in halachipedia_list]
    pages += [search.context_page(item, "wikipedia") for item in wiki_list]
    ask_progress.used_context(pages, has_customs)


async def _collect_ask_async_context(
    question, canonical_lens, user_id, answer_language, bearer_token=None,
    retrieval_context=(),
):
    """Stage 1 of ask_async(): parallel source/knowledge/tool-context
    collection. Returns a context dict consumed by the strict-guard and
    AI-synthesis stages below. Split out of ask_async() (SonarCloud
    python:S3776) -- see _ask_async_prayer_result.

    bearer_token is the raw Authorization header value, threaded down to
    _fetch_user_memory_summaries()'s Supabase-client construction: this
    route runs entirely inside FastAPI/Starlette with no Flask request
    context ever pushed, so that chain cannot fall back to reading Flask's
    global `request` proxy the way Flask-side callers do.
    """
    # The live-progress stream (backend/ask_progress.py; a no-op with none
    # bound) shows the source search while it runs. The lookups that may find
    # nothing are reported after the gather, and only when their findings go
    # into the answer (_report_used_context).
    # Earlier questions go in only when a guest follow-up has some, so every
    # other call is exactly what it was before they existed.
    primary_args = (question, retrieval_context) if retrieval_context else (question,)
    primary_task = asyncio.create_task(ask_progress.track(
        ask_progress.STAGE_SOURCES,
        _within("primary", _collect_primary_sources(*primary_args), ([], [])),
        found=lambda result: bool(result and result[1])))
    halachipedia_task = asyncio.create_task(
        _within("halachipedia", search.async_search_halachipedia(question), None))
    wiki_task = asyncio.create_task(
        _within("wiki", search.async_search_wikipedia(question), None))
    knowledge_task = asyncio.create_task(
        _within("knowledge", asyncio.to_thread(
            _retrieve_community_knowledge,
            question,
            canonical_lens,
            RAG_TOP_KNOWLEDGE_ROWS,
        ), []))
    memory_task = asyncio.create_task(
        _within("memory", asyncio.to_thread(
            _fetch_user_memory_summaries,
            user_id,
            RAG_MEMORY_ROWS,
            bearer_token,
        ), []))
    # Reported (with its topic) only when the question is about a time; every
    # answer still gets the date and zmanim, the step is just not announced.
    tool_context_task = asyncio.create_task(ask_progress.track_times(
        question,
        _within("tool_context", _build_tool_context(), {"route": "/ask", "async": True})))

    (_, primary_sources), halachipedia_info, wiki_info, knowledge_rows, user_memory_summaries, tool_context = await asyncio.gather(
        primary_task,
        halachipedia_task,
        wiki_task,
        knowledge_task,
        memory_task,
        tool_context_task,
    )

    primary_sources = _safe_json_payload(primary_sources, [])
    knowledge_rows = _safe_json_payload(knowledge_rows, [])
    user_memory_summaries = _safe_json_payload(user_memory_summaries, [])

    halachipedia_list = [halachipedia_info] if isinstance(
        halachipedia_info, dict) else []
    wiki_list = [wiki_info] if isinstance(wiki_info, dict) else []

    customs_info = _knowledge_rows_to_customs(
        knowledge_rows)
    flat_sources_for_ai = _flatten_sources_for_ai(
        primary_sources, answer_language=answer_language)

    has_primary_sources = bool(flat_sources_for_ai)
    has_customs = bool(knowledge_rows)
    has_whitelisted_external = bool(halachipedia_list)
    use_tertiary_web_context = (
        not has_primary_sources and not has_customs and not has_whitelisted_external
    )
    wiki_context_for_ai = wiki_list if use_tertiary_web_context else []
    _report_used_context(halachipedia_list, wiki_context_for_ai, has_customs)

    return {
        "primary_sources": primary_sources,
        "knowledge_rows": knowledge_rows,
        "user_memory_summaries": user_memory_summaries,
        "halachipedia_list": halachipedia_list,
        "wiki_list": wiki_list,
        "customs_info": customs_info,
        "flat_sources_for_ai": flat_sources_for_ai,
        "has_primary_sources": has_primary_sources,
        "has_customs": has_customs,
        "has_whitelisted_external": has_whitelisted_external,
        "use_tertiary_web_context": use_tertiary_web_context,
        "wiki_context_for_ai": wiki_context_for_ai,
        "tool_context": tool_context,
    }


def _ask_async_strict_block(mode, canonical_lens, ctx):
    """Stage 2 of ask_async(): strict-mode guard, or None if the request
    isn't blocked. Split out of ask_async() (SonarCloud python:S3776) --
    see _ask_async_prayer_result.
    """
    if mode != "strict" or ctx["flat_sources_for_ai"]:
        return None

    flask_app_module.DEVTOOLS_STATS["answers_total"] += 1
    flask_app_module.DEVTOOLS_STATS["strict_blocks"] += 1
    flask_app_module.DEVTOOLS_STATS["fallback_answers"] += 1
    display_sources = _compact_ai_sources(ctx["primary_sources"])
    return {
        "answer": (
            "Strict Sources Mode could not complete this request because no primary Sefaria sources "
            "were matched with sufficient confidence. Please refine the question with a text reference."
        ),
        "confidence": 0.2,
        "wiki": ctx["wiki_list"] + ctx["halachipedia_list"],
        "customs": ctx["customs_info"],
        "sources": display_sources,
        "ai_cited_sources": [],
        "history_id": None,
        "meta": {
            "mode": mode,
            "community_lens": canonical_lens,
            "source_count": 0,
            "custom_count": len(ctx["customs_info"]),
            "generated_at": int(time.time()),
            "fallback": True,
            "strict_blocked": True,
            "safety_class": "ok",
            "async": True,
        },
    }


def _ask_async_breaker_paused_payload(mode, canonical_lens, answer_language, ctx):
    """Stage 2.5 of ask_async(): global cost-breaker guard, or None if the breaker isn't tripped. Mirrors
    _ask_async_strict_block's payload shape -- same DEVTOOLS_STATS bump,
    same source list -- since this is also a no-LLM-call fallback response,
    just triggered by spend rather than source confidence.
    """
    flask_app_module.DEVTOOLS_STATS["answers_total"] += 1
    flask_app_module.DEVTOOLS_STATS["fallback_answers"] += 1
    display_sources = _compact_ai_sources(ctx["primary_sources"])
    return {
        "answer": (
            "AI answers are paused for today -- the full Torah library below is unaffected. "
            "Please try again after midnight UTC, or browse the sources directly."
        ),
        "confidence": 0.0,
        "wiki": ctx["wiki_list"] + ctx["halachipedia_list"],
        "customs": ctx["customs_info"],
        "sources": display_sources,
        "ai_cited_sources": [],
        "history_id": None,
        "meta": {
            "mode": mode,
            "language": answer_language,
            "community_lens": canonical_lens,
            "source_count": len(ctx["primary_sources"]),
            "custom_count": len(ctx["customs_info"]),
            "generated_at": int(time.time()),
            "fallback": True,
            "breaker_tripped": True,
            "safety_class": "ok",
            "async": True,
        },
    }


async def _security_blocked_ask_async_payload(
    result, mode, canonical_lens, answer_language, user_id, question_was_sanitized, question, ctx,
    fallback=True,
):
    """The "security_blocked" branch of ask_async()'s AI-synthesis stage.
    The transport-parity suite checks it returns the same top-level and meta
    keys as the success, strict-block and fallback paths.

    Before this branch existed, ask_async() had no security_blocked handling
    at all: a "security_blocked" result_error was allowed to fall through
    into the success-shaped formatting below, which (a) rendered a safety-
    referral/domain-block message through render_structured_markdown as if
    it were a real halachic answer, (b) reported meta.structured=True for
    what is actually a non-answer, and (c) called _store_user_memory_summary
    on the blocked text, feeding it back into future prompts as if it were a
    genuine past answer. Wrong on a route this safety-critical.

    A small-talk reply (backend/small_talk.py) goes out the same way, for the
    same reasons, with ``fallback=False``: it is a non-answer, not a fallback.
    """
    structured_payload = result.get("structured")
    if not isinstance(structured_payload, dict):
        structured_payload = None
    safety_class = (structured_payload or {}).get("safety_class", "ok")

    blocked_answer = str(result.get("answer") or "").strip()
    if not blocked_answer:
        blocked_answer = "Request blocked by security policy. Please submit a direct halakhic question."

    flask_app_module.DEVTOOLS_STATS["answers_total"] += 1
    if fallback:
        flask_app_module.DEVTOOLS_STATS["fallback_answers"] += 1

    # Defensibility logging. Deliberately does NOT call
    # _store_user_memory_summary (see the docstring).
    history_id = await asyncio.to_thread(
        _store_ask_history,
        user_id,
        question,
        blocked_answer,
        sources=[],
        ai_cited_sources=[],
        community=canonical_lens,
        mode=mode,
        language=answer_language,
        safety_class=safety_class,
        prompt_version=claude.PROMPT_VERSION,
    )

    return {
        "answer": blocked_answer,
        "confidence": result.get("confidence", 0),
        "wiki": [],
        "customs": [],
        "sources": [],
        "ai_cited_sources": [],
        "history_id": history_id,
        "meta": {
            "mode": mode,
            "community_lens": canonical_lens,
            "source_count": 0,
            "custom_count": 0,
            "knowledge_count": len(ctx["knowledge_rows"]),
            "memory_count": len(ctx["user_memory_summaries"]),
            "identity_aware": bool(user_id),
            "generated_at": int(time.time()),
            "fallback": fallback,
            "structured": False,
            "is_prohibited": bool((structured_payload or {}).get("is_prohibited", False)),
            "input_sanitized": question_was_sanitized,
            "security": result.get("security") or {},
            "safety_class": safety_class,
            "rabbinic_disclaimer": (structured_payload or {}).get(
                "rabbinic_disclaimer") or claude.RABBI_FINAL_RULING_FOOTER,
            "async": True,
        },
    }


async def _dispatch_ask_async_ai_synthesis_call(question, mode, canonical_lens, answer_language, ctx):
    """Build the tool_context and await the AI-synthesis call (agentic
    tool-use loop or the plain claude.ask_ai_async() call, per
    AI_AGENTIC_TOOLS) within AI_TOTAL_BUDGET_SECONDS. Split out of
    _run_ask_async_ai_synthesis() (SonarCloud python:S3776) -- mirrors
    app.py's _dispatch_ask_ai_synthesis_call, but this path is already async
    so no thread-pool/asyncio.run() indirection is needed (contrast app.py's
    sync call site, which submits to _THREAD_POOL).

    AI_AGENTIC_TOOLS (env-default off) swaps in the
    agentic tool-use loop. Off (the default), this branch is never taken and
    behavior is byte-for-byte the pre-existing claude.ask_ai_async() call.
    """
    tool_context = ctx["tool_context"]
    tool_context = tool_context if isinstance(tool_context, dict) else {
        "route": "/ask", "async": True}
    tool_context["async"] = True

    call_kwargs = {
        "question": question,
        "sefaria_sources": ctx["flat_sources_for_ai"],
        "customs": ctx["customs_info"],
        "user_memories": ctx["user_memory_summaries"],
        "wiki": ctx["wiki_context_for_ai"],
        "halachipedia": ctx["halachipedia_list"],
        "mode": mode,
        "community_lens": canonical_lens,
        "answer_language": answer_language,
        "tool_context": tool_context,
    }
    if ctx.get("conversation_history"):
        call_kwargs["conversation_history"] = ctx["conversation_history"]

    # The reader's "Web search" setting, only when they sent one.
    web_kwargs = {"web_search": ctx["web_search"]} if ctx.get("web_search") is not None else {}
    ai_synthesis_coro = (
        ask_pipeline.run_agentic_ask_with_fallback(claude.ask_ai_async, **call_kwargs, **web_kwargs)
        if claude.AI_AGENTIC_TOOLS
        else claude.ask_ai_async(**call_kwargs, **web_kwargs)
    )
    ask_progress.begin(ask_progress.STAGE_THINKING)
    return await asyncio.wait_for(
        ai_synthesis_coro,
        timeout=claude.AI_TOTAL_BUDGET_SECONDS,
    )


def _validate_ask_async_ai_result(result):
    """Raise on any non-security-blocked AI error; return the (possibly
    empty) error string so the caller can still branch on the security-
    blocked case without recomputing it. Split out of
    _run_ask_async_ai_synthesis() (SonarCloud python:S3776)."""
    result_error = str(result.get("error") or "")
    if result_error and not result_error.startswith("security_blocked"):
        raise RuntimeError(result_error or "AI request failed")
    return result_error


def _extract_ask_async_raw_ai_answer(result, answer_language):
    """Resolve the (structured_payload, raw_ai_answer) pair for a
    non-error AI result, raising if there's no usable text either way.
    Split out of _run_ask_async_ai_synthesis() (SonarCloud python:S3776)
    -- mirrors app.py's _extract_raw_ai_answer."""
    structured_payload = result.get("structured")
    if not isinstance(structured_payload, dict):
        structured_payload = None

    if structured_payload:
        raw_ai_answer = claude.render_structured_markdown(
            structured_payload,
            answer_language=answer_language,
            is_simple=bool(result.get("is_simple", False)),
        )
    else:
        raw_ai_answer = str(result.get("answer") or "").strip()

    if not raw_ai_answer:
        raise RuntimeError("AI response was empty")

    return structured_payload, raw_ai_answer


def _resolve_ask_async_web_warning_flag(result, ctx):
    """See the matching comment in app.py's
    _resolve_ask_web_warning_flag for the full rationale. Split out of
    _run_ask_async_ai_synthesis() (SonarCloud python:S3776)."""
    if "used_web_search" in result:
        return bool(result.get("used_web_search"))
    return ctx["use_tertiary_web_context"] and bool(ctx["wiki_context_for_ai"])


def _compose_validated_ask_async_answer(raw_ai_answer, needs_web_warning):
    """Apply the disclaimer/web-warning prefixes and raise if that leaves
    nothing to show. Split out of _run_ask_async_ai_synthesis() (SonarCloud
    python:S3776) -- mirrors app.py's _compose_validated_ask_answer.

    The "educational information, not a halachic ruling" disclaimer is
    shown persistently in the UI banner (renderDisclaimerBanner in
    templates/index.html) -- it must not also be baked into the answer
    text itself, or it renders twice.
    """
    normalized_answer = _compose_answer_with_prefixes(
        raw_ai_answer, include_web_warning=needs_web_warning)
    if not str(normalized_answer or "").strip():
        raise RuntimeError("AI response normalized to empty content")
    return normalized_answer


_AI_NOTE_TIMEOUT_SECONDS = 3.0


async def _leave_ai_note(question, **fields):
    """Write the AI's one-line note for an answer (backend/ai_notes.py) from a
    thread, bounded so a slow database can never hold the response. Never
    raises: the note is a courtesy, the answer does not depend on it."""
    try:
        await asyncio.wait_for(
            asyncio.to_thread(record_ai_note, question, **fields),
            timeout=_AI_NOTE_TIMEOUT_SECONDS,
        )
    except Exception:  # noqa: BLE001 - includes asyncio.TimeoutError
        pass


async def _run_ask_async_ai_synthesis(
    question, mode, canonical_lens, answer_language, user_id, question_was_sanitized, ctx,
):
    """Stage 3 of ask_async(): AI synthesis. Raises on any failure -- the
    caller catches and runs _run_ask_async_fallback(). Split out of
    ask_async() (SonarCloud python:S3776) -- see _ask_async_prayer_result.
    """
    result = await _dispatch_ask_async_ai_synthesis_call(
        question, mode, canonical_lens, answer_language, ctx)

    # Same shaping step conversation follow-ups run: it
    # re-checks a model-set is_prohibited flag against the ruling text, so a
    # permitted ruling never renders as "Halachic Status: Prohibited".
    # Security-blocked results pass through it untouched.
    result = flask_app_module._coerce_ai_answer_shape(
        result, question, mode, answer_language=answer_language)

    result_error = _validate_ask_async_ai_result(result)

    if result_error.startswith("security_blocked"):
        return await _security_blocked_ask_async_payload(
            result, mode, canonical_lens, answer_language, user_id,
            question_was_sanitized, question, ctx,
        )

    structured_payload, raw_ai_answer = _extract_ask_async_raw_ai_answer(
        result, answer_language)

    needs_web_warning = _resolve_ask_async_web_warning_flag(result, ctx)

    normalized_answer = _compose_validated_ask_async_answer(
        raw_ai_answer, needs_web_warning)

    result["answer"] = normalized_answer
    await asyncio.to_thread(
        _store_user_memory_summary,
        user_id,
        question,
        normalized_answer,
    )

    flask_app_module.DEVTOOLS_STATS["answers_total"] += 1
    display_sources = _compact_ai_sources(ctx["primary_sources"])

    ai_cited = extract_ai_cited(structured_payload)

    safety_class = (structured_payload or {}).get("safety_class", "ok")

    history_id = await asyncio.to_thread(
        _store_ask_history,
        user_id,
        question,
        normalized_answer,
        sources=display_sources,
        ai_cited_sources=ai_cited,
        web_sources=web_lookup.cited_pages(ai_cited, (result.get("web_lookup") or {}).get("sources")),
        community=canonical_lens,
        mode=mode,
        language=answer_language,
        safety_class=safety_class,
        prompt_version=claude.PROMPT_VERSION,
    )

    await _leave_ai_note(
        question,
        history_id=history_id,
        result=result,
        structured=structured_payload,
        mode=mode,
        language=answer_language,
        community=canonical_lens,
        source_count=len(ctx["primary_sources"]),
    )

    return build_ai_answer_payload(
        result=result,
        answer=normalized_answer,
        sources=display_sources,
        ai_cited=ai_cited,
        structured_payload=structured_payload,
        ctx=ctx,
        mode=mode,
        answer_language=answer_language,
        canonical_lens=canonical_lens,
        user_id=user_id,
        question_was_sanitized=question_was_sanitized,
        extra_meta={"async": True},
        history_id=history_id,
    )


# The fallback runs after a failed model call that may already have used
# claude.AI_TOTAL_BUDGET_SECONDS (45 s) on top of the context stage, so its own
# source search gets a fixed ceiling that keeps the whole request inside
# vercel.json's 90 s maxDuration. asgi.py sets no model-deadline contextvar to
# take a remaining budget from (backend/claude.py _remaining_model_budget).
_FALLBACK_SOURCES_TIMEOUT_SECONDS = 15.0


async def _bounded_fallback_sources(question, ctx):
    """get_halakhic_sources() within _FALLBACK_SOURCES_TIMEOUT_SECONDS; past
    that, the sources the context stage already collected. The worker thread
    is not cancelled (it cannot be), only no longer waited on."""
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(get_halakhic_sources, question),
            timeout=_FALLBACK_SOURCES_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        logger.warning("ask fallback source search timed out; using context sources")
        sources = list(ctx.get("primary_sources") or [])
        return {
            "sources": sources,
            "source_count": len(sources),
            "status": "fallback",
            "fallback_level": "context_sources",
        }


async def _run_ask_async_fallback(
    question, mode, canonical_lens, answer_language, user_id, ai_error, ctx,
):
    """Stage 4 of ask_async(): halakhic-source-discovery fallback, run when
    _run_ask_async_ai_synthesis() raises. Split out of ask_async()
    (SonarCloud python:S3776) -- see _ask_async_prayer_result.
    """
    await asyncio.to_thread(
        _capture_backend_error,
        "ask_ai_synthesis_failed_async",
        ai_error,
        {
            "question": question,
            "mode": mode,
            "community_lens": canonical_lens,
            "user_id_hash": hash_user_id(user_id) if user_id else "",
        },
    )

    fallback_payload = await _bounded_fallback_sources(question, ctx)
    fallback_warning = str(
        fallback_payload.get("warning") or "").strip()

    fallback_answer = _compose_answer_with_prefixes(
        source_fallback_answer(answer_language),
        include_web_warning=bool(fallback_warning),
    )

    await asyncio.to_thread(
        _store_user_memory_summary,
        user_id,
        question,
        fallback_answer,
    )

    flask_app_module.DEVTOOLS_STATS["answers_total"] += 1
    flask_app_module.DEVTOOLS_STATS["fallback_answers"] += 1
    fallback_sources = _compact_ai_sources(
        fallback_payload.get("sources", []))

    await _leave_ai_note(
        question,
        mode=mode,
        language=answer_language,
        community=canonical_lens,
        source_count=len(fallback_sources),
        fallback=True,
    )

    return build_source_fallback_payload(
        answer=fallback_answer,
        sources=fallback_sources,
        discovery=fallback_payload,
        warning=fallback_warning,
        ai_error=ai_error,
        ctx=ctx,
        mode=mode,
        answer_language=answer_language,
        canonical_lens=canonical_lens,
        user_id=user_id,
        extra_meta={"async": True},
    )


def _resolve_ask_async_question(payload):
    """Sanitize the incoming question, raising 400 if nothing usable is
    left. Split out of ask_async() (SonarCloud python:S3776)."""
    question = claude.sanitize_user_query(payload.question)
    question_was_sanitized = question != str(payload.question or "").strip()
    if not question:
        raise HTTPException(
            status_code=400, detail="No valid question provided")
    return question, question_was_sanitized


def _enforce_ask_async_auth_required(user_id):
    """Raise 401 if Clerk auth enforcement is on and the caller has no
    identity. Split out of ask_async() (SonarCloud python:S3776)."""
    if CLERK_ENFORCE_AUTH and not user_id:
        raise HTTPException(
            status_code=401, detail="Authentication required")


async def _enforce_ask_async_turnstile_gate(user_id, client_ip, turnstile_token):
    """Turnstile gate (backend/turnstile.py):
    anonymous only -- a signed-in caller already has a per-account daily
    quota (backend/rate_limit.py's llm-class authenticated tier) and Clerk
    signup itself is a much stronger identity signal than a captcha would
    add on top. True no-op when TURNSTILE_ENABLED is unset (checked inside
    enforce_anonymous_ask_gate). Split out of ask_async() (SonarCloud
    python:S3776)."""
    if not user_id:
        turnstile_ok = await _turnstile.enforce_anonymous_ask_gate(
            client_ip, turnstile_token,
        )
        if not turnstile_ok:
            log_mitigation(
                "middleware", "llm", _turnstile.hash_ip(client_ip), "/ask",
            )
            raise HTTPException(
                status_code=403,
                detail={
                    "error": "Verification required before continuing.",
                    "code": "turnstile_required",
                },
            )


async def _enforce_ask_async_guest_cap(user_id, question, history_ids):
    """Guest conversation limits (backend/guest_cap.py): signed-out callers
    only. Loads the device's earlier answers in this conversation and raises
    403 ``guest_cap_reached`` (the shape turnstile_required uses) once the
    conversation or the day is used up. Returns the loaded thread, which also
    carries the history the model is given, or None when there is nothing to
    measure (signed in, no device, no database)."""
    if user_id:
        return None
    thread = await asyncio.to_thread(
        guest_cap.load_thread, current_history_owner(), history_ids, question)
    if thread is None:
        return None
    reason = guest_cap.refusal_reason(thread)
    if reason:
        raise HTTPException(
            status_code=403, detail=guest_cap.refusal_payload(thread, reason))
    return thread


def _attach_guest_usage(guest, result):
    """The guest's counters, as ``meta.guest``, on a copy of ``result`` (the
    answer cache hands out shared payloads, so the original is left alone). In
    ``meta`` and not at the top level because the Flask and ASGI ``/ask`` must
    return the same top-level keys (tests/test_ask.py, TestAskTransportKeySetParity);
    ``meta`` is where a transport-specific field belongs. An answer that was not
    stored is not counted, which is how the next request will find it too."""
    if guest is None or not isinstance(result, dict):
        return result
    stored = bool(result.get("history_id"))
    meta = result.get("meta")
    meta = dict(meta) if isinstance(meta, dict) else {}
    meta["guest"] = guest_cap.usage_payload(guest, result.get("answer"), stored=stored)
    return {**result, "meta": meta}


async def _enforce_ask_async_ceilings(user_id, client_ip):
    """Question-count limits: guests stop at the per-IP daily ceiling or while
    the global budget is past 80%, accounts at their daily question count."""
    if not user_id:
        detail = await guest_cap.ceiling_refusal(client_ip)
        if detail:
            raise HTTPException(status_code=403, detail=detail)
    elif await guest_cap.user_daily_ceiling_reached(user_id):
        raise HTTPException(
            status_code=402,
            detail=(
                f"Daily AI question limit reached for this account ({guest_cap.USER_DAILY_QUESTIONS} a day). "
                "Please try again after midnight UTC."
            ),
        )


async def _enforce_ask_async_budget(user_id, client_ip):
    """Reserve this question's worst-case cost, or raise 402 once the caller's
    daily AI usage budget is exhausted. Call only right before paid work (the
    context stage's search planner is the first paid call): a free reply must
    not reserve money."""
    budget = await check_user_budget_and_enforce(user_id, client_ip)
    if not budget["allowed"]:
        raise HTTPException(
            status_code=402,
            detail=(
                "Daily AI usage limit reached for this account "
                f"(${budget['total_usd']:.2f} of ${budget['threshold_usd']:.2f}). "
                "Please try again after midnight UTC."
            ),
        )


def _resolve_ask_async_request_params(payload):
    """Resolve (mode, canonical_lens, answer_language) from the request
    payload. Split out of ask_async() (SonarCloud python:S3776)."""
    mode = _sanitize_answer_mode(payload.mode)
    community_lens = str(payload.community or "All").strip() or "All"
    answer_language = _answer_language.normalize(payload.language)
    canonical_lens = (
        "All"
        if community_lens.lower() == "all"
        else (_canonicalize_community_name(community_lens) or community_lens)
    )
    return mode, canonical_lens, answer_language


async def _resolve_ask_async_breaker_response(
    ask_cache_key, mode, canonical_lens, answer_language, ctx, *, paused=False,
):
    """If the global cost breaker is tripped, return a (marked-stale)
    cached payload or the breaker-paused payload; otherwise None so the
    caller proceeds to real AI synthesis. ``paused``: it was already tripped
    when this question started, so nothing was reserved for it. Split out of
    ask_async() (SonarCloud python:S3776)."""
    if not paused and not (await is_global_cost_breaker_tripped())["tripped"]:
        return None

    cached_payload = flask_app_module._get_cached_ask_payload(ask_cache_key)
    if cached_payload is not None:
        cached_meta = cached_payload.get("meta")
        if isinstance(cached_meta, dict):
            cached_meta["cached"] = True
            cached_meta["generated_at"] = int(time.time())
        return cached_payload

    return _ask_async_breaker_paused_payload(mode, canonical_lens, answer_language, ctx)


async def _run_ask_async_synthesis_or_fallback(
    question, mode, canonical_lens, answer_language, user_id, question_was_sanitized, ctx, ask_cache_key,
):
    """Run AI synthesis, falling back to the halakhic-source-discovery
    fallback on any failure, and cache successful results. Split out of
    ask_async() (SonarCloud python:S3776)."""
    try:
        result = await _run_ask_async_ai_synthesis(
            question, mode, canonical_lens, answer_language, user_id,
            question_was_sanitized, ctx,
        )
        flask_app_module._set_cached_ask_payload(ask_cache_key, result)
        return result
    except Exception as ai_error:
        return await _run_ask_async_fallback(
            question, mode, canonical_lens, answer_language, user_id,
            ai_error, ctx,
        )


# Seconds of silence on a progress stream before a keep-alive line is sent, so
# an idle-timeout proxy in front of a long model call doesn't cut the stream.
_ASK_STREAM_KEEPALIVE_SECONDS = 10.0

# Strong references to in-flight streamed answers. A client that leaves
# mid-stream cancels the response generator but not the answer itself (the
# same as the plain JSON path, where the handler always runs to completion),
# so the task must not be garbage collected while it still has history and
# cost accounting to write.
_ASK_STREAM_TASKS: set[asyncio.Task] = set()


async def _ask_stream_events(first_event, queue, started=None):
    """NDJSON body for a streamed answer: `first_event`, then whatever the
    run publishes, ending at its terminal result/error event. A quiet queue
    yields keep-alive lines instead of going silent.

    The request_complete line for a stream is written when the headers go
    out (status 200, a few ms), so this logs its own ask_stream_complete
    line when the body ends: the real duration and how the stream ended
    ("result", "error" with its status, or "disconnected")."""
    event = first_event
    outcome: dict[str, Any] = {"terminal": "disconnected"}
    # Where an answer's time goes, from the stream itself: when each step
    # finished and when the first words of the answer went out (ms since the
    # request began), logged with ask_stream_complete.
    marks: dict[str, float] = {}
    try:
        while True:
            if started is not None:
                _mark_ask_event(marks, event, started)
            yield ask_progress.encode_event(event)
            if event["type"] in ("result", "error"):
                outcome = {"terminal": event["type"], "stream_status": event.get("status", 200)}
                return
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), _ASK_STREAM_KEEPALIVE_SECONDS)
                    break
                except asyncio.TimeoutError:
                    yield ask_progress.encode_event({"type": "ping"})
    finally:
        if started is not None:
            outcome["duration_ms"] = round((time.monotonic() - started) * 1000, 2)
            outcome.update(marks)
        _request_logger.info("ask_stream_complete", extra=outcome)


def _mark_ask_event(marks: dict[str, float], event: dict, started: float) -> None:
    """The first time each stage ended (``stage_<name>_ms``) and the first
    non-empty answer text (``first_words_ms``)."""
    kind = event.get("type")
    if kind == "draft" and event.get("text") and "first_words_ms" not in marks:
        marks["first_words_ms"] = round((time.monotonic() - started) * 1000)
    elif kind == "stage" and event.get("state") in ("done", "none"):
        marks.setdefault(f"stage_{event.get('stage')}_ms", round((time.monotonic() - started) * 1000))


async def _ask_async_progress_response(request, payload, authorization):
    """/ask for a client that sent `Accept: application/x-ndjson`: the same
    answer, preceded by one line per pipeline step so the UI can show what is
    happening ("Searching the sources", "Thinking it through", ...).

    The HTTP status is still the real one. The response is only committed to
    streaming once the first step is reported, and steps are only reported
    after every pre-flight check (validation, auth, Turnstile, budget) has
    passed, so a refusal raises its ordinary 400/401/402/403 here, and an
    answer that never streamed anything (the prayer shortcut) comes back as
    plain JSON. After that point a failure is an in-stream `error` event.
    """
    started = time.monotonic()
    queue: asyncio.Queue = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def send(event):
        # Steps report from worker threads too (asyncio.to_thread).
        loop.call_soon_threadsafe(queue.put_nowait, event)

    async def run():
        token = ask_progress.bind(send)
        terminal_sent = False
        try:
            result = await _ask_async_impl(request, payload, authorization)
            terminal_sent = True
            send({"type": "result", "payload": result})
        except HTTPException as exc:
            terminal_sent = True
            send({"type": "error", "status": exc.status_code, "detail": exc.detail})
        finally:
            ask_progress.unbind(token)
            if not terminal_sent:
                # Cancelled, or something the impl's own handler did not turn
                # into an HTTPException: never leave the reader waiting.
                send({"type": "error", "status": 500,
                      "detail": "An internal error occurred while processing your request."})

    task = asyncio.create_task(run())
    _ASK_STREAM_TASKS.add(task)
    task.add_done_callback(_ASK_STREAM_TASKS.discard)

    first = await queue.get()
    if first["type"] == "error":
        raise HTTPException(status_code=first["status"], detail=first["detail"])
    if first["type"] == "result":
        return first["payload"]
    return StreamingResponse(
        _ask_stream_events(first, queue, started),
        media_type=ask_progress.NDJSON_MIMETYPE,
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )


@fastapi_app.post(
    "/ask",
    response_model=None,
    responses={
        429: {"description": "Rate limit exceeded. Please wait before sending another request."},
        400: {"description": "No valid question provided"},
        401: {"description": "Authentication required"},
        402: {"description": "Daily AI usage limit reached for this account."},
        403: {"description": "Turnstile verification required before continuing (anonymous callers)."},
        500: {"description": "An internal error occurred while processing your request"},
    },
)
async def ask_async(
    request: Request,
    payload: AskRequest,
    response: Response,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any] | StreamingResponse:
    # A signed-out visitor has the answer saved under their device, so its
    # /answer/<id> link opens in this browser (backend/device_identity.py).
    # The first such answer sets the cookie. "Signed out" means no VERIFIED
    # account: a junk or expired bearer is a guest too, otherwise it would
    # skip the guest conversation cap, which counts per device.
    signed_in = bool((authorization or "").strip()) and bool(
        await asyncio.to_thread(extract_user_id_from_bearer_value, authorization))
    binding = None if signed_in else bind_device(request.cookies)
    try:
        if ask_progress.wants_stream(request.headers.get("accept")):
            result = await _ask_async_progress_response(request, payload, authorization)
        else:
            result = await _ask_async_impl(request, payload, authorization)
    finally:
        release_device(binding)
    secure = request_is_secure(request.url.scheme, request.headers.get("x-forwarded-proto"))
    set_device_cookie(result if isinstance(result, StreamingResponse) else response, binding, secure=secure)
    return result


def _ask_async_cache_key(question, answer_language, mode, canonical_lens, user_id, guest, web_search) -> str:
    """The /ask answer-cache key: question, language, mode, lens and caller,
    plus the guest thread for a follow-up and the web-search choice."""
    key = "|".join([
        question.lower(), answer_language, mode, canonical_lens.lower(), user_id or "anon",
    ])
    if guest is not None and guest.rows:
        # A follow-up's answer depends on the turns before it.
        key += f"|thread:{guest.cache_scope}"
    if web_search is False:
        # Same split as app.py: an answer written with a web lookup is not
        # served to a reader who switched Web search off.
        key += "|noweb"
    return key


def _common_answer_scope(answer_language, mode, canonical_lens, web_search) -> str:
    return common_answers.scope(
        answer_language, mode, canonical_lens, web_search,
        common_answers.version(claude.PROMPT_VERSION, claude.AI_ANSWER_PROVIDER))


async def _serve_common_answer(question, scope_id, asker, user_id):
    """Another reader's answer to this same question (backend/common_answers.py),
    stored in this reader's history, or None."""
    stored = await asyncio.to_thread(
        common_answers.lookup, question, scope_id, common_answers.KIND_ASK, asker)
    if not isinstance(stored, dict):
        return None
    meta = stored.get("meta") or {}
    history_id = await asyncio.to_thread(
        _store_ask_history,
        user_id,
        question,
        stored.get("answer", ""),
        sources=stored.get("sources") or [],
        ai_cited_sources=stored.get("ai_cited_sources") or [],
        web_sources=meta.get("web_sources") or [],
        community=meta.get("community_lens"),
        mode=meta.get("mode"),
        language=meta.get("language"),
        safety_class=meta.get("safety_class", "ok"),
        prompt_version=claude.PROMPT_VERSION,
    )
    return common_answers.ask_to_serve(stored, history_id, user_id)


async def _remember_common_answer(question, scope_id, asker, result) -> None:
    if common_answers.ask_worth_keeping(result):
        await asyncio.to_thread(
            common_answers.remember, question, scope_id, common_answers.KIND_ASK,
            asker, common_answers.ask_to_store(result))


async def _ask_async_impl(
    request: Request,
    payload: AskRequest,
    authorization: str | None,
) -> dict[str, Any]:
    # Bound in the outer except's error report even if an exception hits
    # before these are ever assigned a real value (avoids
    # the "if 'x' in locals()" idiom, which would break once the assignment
    # sites below move into helper functions with their own local scopes).
    question = mode = canonical_lens = ""

    # Rate limiting now runs centrally in
    # backend.rate_limit.RateLimitMiddleware, registered on fastapi_app
    # above -- it rejects with 429 before this handler is ever invoked, so
    # there is no in-route check left here (this route used
    # to carry its own independent limiter; that duplication is removed).
    client_ip = _get_client_ip(request)
    user_id = await asyncio.to_thread(extract_user_id_from_bearer_value, authorization)

    question, question_was_sanitized = _resolve_ask_async_question(payload)
    _enforce_ask_async_auth_required(user_id)

    bind_user_id(user_id or "")
    bind_client_key(client_key_for(user_id, client_ip))

    await _enforce_ask_async_turnstile_gate(user_id, client_ip, payload.turnstile_token)
    guest = await _enforce_ask_async_guest_cap(user_id, question, payload.history_ids)
    await _enforce_ask_async_ceilings(user_id, client_ip)

    mode, canonical_lens, answer_language = _resolve_ask_async_request_params(payload)
    # The texts the AI quotes use this community's versions (backend/text_trust.py).
    # Set on this request's own task context, so it ends with the request.
    text_trust.use_community(text_trust.minhag_for_lens(canonical_lens))
    ask_cache_key = _ask_async_cache_key(
        question, answer_language, mode, canonical_lens, user_id, guest, payload.web_search)
    reading_ref = reading_context.clean_ref(payload.reading_ref)
    if reading_ref:
        # "What does this mean?" on one page is not the same question elsewhere.
        ask_cache_key = f"{ask_cache_key}|read:{reading_ref}"

    try:
        prayer_result = _ask_async_prayer_result(question, mode, canonical_lens)
        if prayer_result is not None:
            return _attach_guest_usage(guest, prayer_result)

        # "Hello", "shalom", "thanks": a short reply in the page's language,
        # with no source search, sources or model call (backend/small_talk.py).
        greeting = small_talk.result(question, answer_language)
        if greeting is not None:
            return _attach_guest_usage(guest, await _security_blocked_ask_async_payload(
                greeting, mode, canonical_lens, answer_language, user_id,
                question_was_sanitized, question,
                {"knowledge_rows": [], "user_memory_summaries": []}, fallback=False,
            ))

        off_topic_result = claude.off_topic_block_result(
            question, answer_language,
            in_thread=bool(reading_ref) or (guest is not None and bool(guest.rows)))
        if off_topic_result is not None:
            return _attach_guest_usage(guest, await _security_blocked_ask_async_payload(
                off_topic_result, mode, canonical_lens, answer_language, user_id,
                question_was_sanitized, question,
                {"knowledge_rows": [], "user_memory_summaries": []},
            ))

        # A first question another reader already asked is answered at once.
        common_scope = asker = None
        if not (guest is not None and guest.rows) and not question_was_sanitized and not reading_ref:
            common_scope = _common_answer_scope(answer_language, mode, canonical_lens, payload.web_search)
            asker = common_answers.asker_id(user_id, client_ip)
            common = await _serve_common_answer(question, common_scope, asker, user_id)
            if common is not None:
                return _attach_guest_usage(guest, common)

        # A paused day spends nothing: no search planner, and no reservation,
        # which would itself count toward the total that keeps the pause on.
        paused = (await is_global_cost_breaker_tripped())["tripped"]
        question_plan.set_paused(paused)
        if not paused:
            await _enforce_ask_async_budget(user_id, client_ip)
        ctx = await _collect_ask_async_context(
            question, canonical_lens, user_id, answer_language, bearer_token=authorization,
            retrieval_context=guest.retrieval_context if guest is not None else (),
        )
        if guest is not None and guest.rows:
            ctx["conversation_history"] = guest.history
        ctx["web_search"] = payload.web_search
        if reading_ref:
            # The passage and its best-known commentators, side by side.
            reading_engine = ShelahEngine()
            reading_source, reading_commentaries = await asyncio.gather(
                _within("reading_ref", asyncio.to_thread(
                    reading_context.load_source, reading_ref, reading_engine), None),
                _within("reading_ref", asyncio.to_thread(
                    reading_context.load_commentaries, reading_ref, reading_engine), []),
            )
            reading_context.apply(ctx, reading_ref, reading_source, answer_language,
                                  question=question, commentaries=reading_commentaries)

        strict_result = _ask_async_strict_block(mode, canonical_lens, ctx)
        if strict_result is not None:
            return _attach_guest_usage(guest, strict_result)

        breaker_response = await _resolve_ask_async_breaker_response(
            ask_cache_key, mode, canonical_lens, answer_language, ctx, paused=paused)
        if breaker_response is not None:
            return _attach_guest_usage(guest, breaker_response)

        result = await _run_ask_async_synthesis_or_fallback(
            question, mode, canonical_lens, answer_language, user_id,
            question_was_sanitized, ctx, ask_cache_key,
        )
        if common_scope is not None:
            await _remember_common_answer(question, common_scope, asker, result)
        return _attach_guest_usage(guest, result)

    except HTTPException:
        raise
    except Exception as e:
        await asyncio.to_thread(
            _capture_backend_error,
            "ask_route_critical_error_async",
            e,
            {
                "question": question,
                "mode": mode,
                "community_lens": canonical_lens,
            },
        )
        raise HTTPException(
            status_code=500, detail="An internal error occurred while processing your request.")


# Mount existing Flask app so all legacy routes continue to work.
#
# a2wsgi, not starlette.middleware.wsgi (which fastapi.middleware.wsgi
# re-exports and which is deprecated upstream). Two properties matter here and
# are pinned by tests/test_wsgi_mount.py:
#   * each request runs in a copy of the caller's contextvars context, so
#     per-request state (backend/cost_gates.py's attribution) can't leak
#     between requests that happen to reuse a worker thread;
#   * ``workers`` is the Flask side's concurrency ceiling. a2wsgi defaults to
#     10; the Starlette middleware this replaced ran Flask views through
#     anyio's default thread limiter, which is 40.
WSGI_WORKERS = 40
fastapi_app.mount("/", WSGIMiddleware(flask_app_module.app, workers=WSGI_WORKERS))  # type: ignore[arg-type]  # a2wsgi types are stricter than Flask/Starlette; pinned by tests/test_wsgi_mount.py

# Export canonical ASGI application.
app = fastapi_app
