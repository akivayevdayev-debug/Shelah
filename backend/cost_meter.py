"""
LLM and translation API cost tracking for Sh'elah.

Records token usage and estimated USD cost for every outbound AI call,
then writes to Supabase ai_usage_log table via a fire-and-forget background
thread so it never blocks the request path.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.ip_hash import keyed_hash
from backend.utils.env import env_float, env_int
from backend.logging_setup import (
    _capture_backend_error,
    bind_budget_reservation,
    get_budget_reservation,
    get_client_key,
    get_user_id,
)

try:
    import sentry_sdk
except Exception:  # pragma: no cover
    sentry_sdk = None  # type: ignore[assignment]  # optional SDK

logger = logging.getLogger(__name__)

# ── Price table (USD per 1M tokens) ─────────────────────────────────────────
# Update when Anthropic/Google adjust pricing.
_PRICE_PER_M = {
    # Anthropic Claude 4 family
    "claude-sonnet-4-6":   {"input": 3.00,  "output": 15.00},
    "claude-opus-4-8":     {"input": 15.00, "output": 75.00},
    "claude-haiku-4-5":    {"input": 1.00,  "output": 5.00},
    # Current Claude fallback (backend/claude.py:_CLAUDE_FALLBACK_MODEL),
    # 2026-10-09. Cache reads bill at 0.1x and 5-minute cache writes at 1.25x
    # of the input rate; backend/claude.py folds those into the input-token
    # count it reports, so this flat rate stays correct.
    "claude-haiku-5-5":    {"input": 0.10,  "output": 0.50},
    # Legacy / fallback
    "claude-3-5-sonnet":   {"input": 3.00,  "output": 15.00},
    "claude-3-opus":       {"input": 15.00, "output": 75.00},
    "claude-3-haiku":      {"input": 0.25,  "output": 1.25},
    # Google Gemini — all $0.00 (2026-09-01, Akiva): this project runs on
    # Gemini's free tier, so every Gemini call is genuinely $0 to log, not
    # an unpriced-model gap. Update if the project ever moves off the free
    # tier -- see ai.google.dev/gemini-api/docs/pricing for paid rates.
    "gemini-1.5-flash":    {"input": 0.0, "output": 0.0},
    "gemini-1.5-pro":      {"input": 0.0, "output": 0.0},
    "gemini-2.0-flash":    {"input": 0.0, "output": 0.0},
    # Production primary model (backend/claude.py:_DEFAULT_GEMINI_MODEL).
    "gemini-3.5-flash-lite": {"input": 0.0, "output": 0.0},
    # Translation (per-call flat estimate, not token-based)
    "google-translate":    {"input": 0.0,   "output": 0.02},
    "mymemory":            {"input": 0.0,   "output": 0.0},
}

_UNKNOWN_PRICE = {"input": 0.0, "output": 0.0}

# Tracks which unpriced model names have already produced a warning this
# process, so a hot /ask path doesn't spam one WARNING log line per call.
_WARNED_UNPRICED_MODELS: set[str] = set()


def _warn_unpriced_model_once(model: str) -> None:
    """Surface a price-table gap loudly: the original bug
    was never the $0.0 arithmetic (that's correct behavior for a genuinely
    unknown model) -- it was that the gap was invisible. Fires once per
    process per model name; still returns $0.0, never guesses a price."""
    key = model.lower()
    if key in _WARNED_UNPRICED_MODELS:
        return
    _WARNED_UNPRICED_MODELS.add(key)
    logger.warning(
        "cost_meter: no price entry for model=%r -- cost_usd will be logged "
        "as 0.0 for every call to this model until _PRICE_PER_M is updated.",
        model,
    )
    if sentry_sdk is not None:
        try:
            sentry_sdk.add_breadcrumb(
                category="cost_meter",
                message=f"Unpriced model: {model}",
                level="warning",
            )
        except Exception:
            pass


# Anthropic bills each web search $10 per 1,000 on top of the tokens.
WEB_SEARCH_COST_USD = 0.01


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Return estimated USD cost for a single call."""
    key = (model or "").lower()
    prices = _PRICE_PER_M.get(key)
    if prices is None:
        _warn_unpriced_model_once(model)
        prices = _UNKNOWN_PRICE
    return (input_tokens * prices["input"] + output_tokens * prices["output"]) / 1_000_000


def _insert_usage_row(row: dict[str, Any]) -> None:
    """Synchronous Supabase insert — called via asyncio.to_thread."""
    try:
        from app import _get_supabase_client  # lazy import to avoid circular at module load
        client = _get_supabase_client()
        if client is None:
            return
        client.table("ai_usage_log").insert(row).execute()
    except Exception as exc:
        # Was logger.debug -- invisible at the project's default LOG_LEVEL=
        # INFO, which meant a schema mismatch/revoked key/paused project
        # could silently zero the entire cost ledger with no signal
        # anywhere (same failure shape as the
        # accept_legal()/clerk_id bug). Routed through the
        # project's structured-error funnel instead; the write itself
        # stays non-fatal to the request -- this changes visibility, not
        # control flow.
        _capture_backend_error(
            "cost_meter_insert_failed",
            exc,
            {
                "provider": row.get("provider"),
                "model": row.get("model"),
                "route": row.get("route"),
            },
        )


def _settle_usage_reservation(reservation_id: str, row: dict[str, Any]) -> None:
    """Synchronous Supabase update — called via asyncio.to_thread.

    Replaces a check_and_reserve_user_budget() placeholder row (reservation lifecycle step 2) with the real
    provider/model/token counts/cost from the completed call, clearing
    `reserved` so it reads as a normal settled row from then on — this
    does NOT insert a second row, which would double-count the spend
    the corrected price table now records.

    created_at is deliberately excluded from the update: the row keeps the
    timestamp of when the budget was actually reserved (the day it counted
    against), not when the call happened to finish.
    """
    try:
        from app import _get_supabase_client  # lazy import to avoid circular at module load
        client = _get_supabase_client()
        if client is None:
            return
        settle_row = {k: v for k, v in row.items() if k != "created_at"}
        settle_row["reserved"] = False
        # Only a still-unsettled row: model calls run in copied contexts that
        # each hold this id (a hedge race), and only the first may claim it.
        result = (
            client.table("ai_usage_log")
            .update(settle_row)
            .eq("reservation_id", reservation_id)
            .eq("reserved", True)
            .execute()
        )
        if not (result.data or []):
            # Reservation row already settled by another call of this request,
            # swept by expire_stale_budget_reservations(), or never created --
            # still record the real spend rather than silently dropping it.
            _insert_usage_row(row)
    except Exception as exc:
        _capture_backend_error(
            "cost_meter_settle_reservation_failed",
            exc,
            {
                "reservation_id": reservation_id,
                "model": row.get("model"),
                "route": row.get("route"),
            },
        )
        # Last-resort: still record the real spend as a normal row.
        # _insert_usage_row() catches its own exceptions, so this cannot
        # raise a second time.
        _insert_usage_row(row)


async def record_llm_call(
    *,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    route: str = "",
    request_id: str = "",
    extra: dict[str, Any] | None = None,
    extra_cost_usd: float = 0.0,
) -> None:
    """
    Fire-and-forget background write to ai_usage_log.

    Safe to await anywhere — the Supabase write runs in a thread so it
    never blocks the asyncio event loop.

    If check_user_budget_and_enforce() reserved budget for this request,
this SETTLES that reservation in place with
    the real cost instead of inserting a second row -- and clears the
    reservation so a second billed call in the same request (e.g. a Gemini
    primary call followed by a Claude fallback) inserts a normal additive
    row rather than re-settling.
    """
    cost = estimate_cost_usd(model, input_tokens, output_tokens) + extra_cost_usd
    row: dict[str, Any] = {
        "provider": provider,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": round(cost, 8),
        "route": route,
        "request_id": request_id,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if extra:
        row.update({k: v for k, v in extra.items() if k not in row})
    row.setdefault("user_id", get_user_id())
    row.setdefault("client_key", get_client_key())

    logger.debug(
        "llm_call provider=%s model=%s in=%d out=%d cost=$%.6f",
        provider, model, input_tokens, output_tokens, cost,
    )

    reservation_id = get_budget_reservation()
    try:
        if reservation_id:
            await asyncio.to_thread(_settle_usage_reservation, reservation_id, row)
            bind_budget_reservation("")
        else:
            await asyncio.to_thread(_insert_usage_row, row)
    except Exception as exc:
        logger.debug("cost_meter background write failed: %s", exc)


# A cancelled call's row is written off the request: the canceller (the hedge
# winner, a budget wait_for) must not wait on a database write.
_abandoned_writes = ThreadPoolExecutor(max_workers=2, thread_name_prefix="cost-abandoned")


def record_abandoned_llm_call(*, settle: bool = True, **call: Any) -> None:
    """Record a call that was dispatched and then cancelled or timed out: the
    provider may bill it, but its usage never arrives. ``call`` holds
    record_llm_call()'s arguments, with estimated token counts.
    ``settle=False`` for a call that must leave the request's reservation
    alone (it is not the answer call)."""
    context = contextvars.copy_context()

    def write() -> None:
        if not settle:
            bind_budget_reservation("")
        asyncio.run(record_llm_call(**call))

    try:
        _abandoned_writes.submit(context.run, write)
    except RuntimeError:  # interpreter shutting down
        logger.warning("abandoned AI call not recorded: model=%r", call.get("model"))


# ── Daily budget alert ───────────────────────────────────────────────────────

_DAILY_BUDGET_ENV = "DAILY_BUDGET_USD"


def _daily_budget_usd() -> float:
    """Configured daily spend cap, or 0.0 (disabled) if unset/invalid."""
    raw = (os.environ.get(_DAILY_BUDGET_ENV) or "").strip()
    if not raw:
        return 0.0
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 0.0


_USAGE_FETCH_PAGE_SIZE = 1000
# The extra columns feed the admin cost tiles and the Claude-fallback alert
# from the one read the budget check already makes.
_USAGE_FETCH_COLUMNS = "cost_usd,provider,request_id,route,created_at"
# Safety backstop against a pathological infinite loop (e.g. a broken/mocked
# .range() that keeps returning full pages) — 200 pages * 1000 rows/page is
# far beyond any realistic single-day call volume for this project.
_USAGE_FETCH_MAX_PAGES = 200


def _is_abandoned_reservation(row: dict[str, Any], cutoff: datetime) -> bool:
    """A reservation older than its TTL: its request never dispatched a call
    (or died), so it is not spend. An unreadable date counts."""
    if not isinstance(row, dict) or row.get("provider") != "reservation":
        return False
    when = _row_time(row)
    return when is not None and when < cutoff


def _fetch_today_usage_rows() -> list[dict[str, Any]]:
    """Synchronous Supabase read — called via asyncio.to_thread.

    Paginates via .range() rather than a single unbounded .select(): Supabase/
    PostgREST applies a default max-rows cap per request (commonly 1000), so
    an un-paginated query would silently undercount total spend on any day
    with more calls than that cap — exactly the high-traffic days this
    budget check exists to catch.

    Abandoned reservations are left out, matching what the reserve SQL does
    per caller, so every total built on these rows ignores them.
    """
    try:
        from app import _get_supabase_client  # lazy import to avoid circular at module load
        client = _get_supabase_client()
        if client is None:
            return []
        start_of_day = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")

        rows: list[dict[str, Any]] = []
        offset = 0
        for _ in range(_USAGE_FETCH_MAX_PAGES):
            result = (
                client.table("ai_usage_log")
                .select(_USAGE_FETCH_COLUMNS)
                .gte("created_at", start_of_day)
                .range(offset, offset + _USAGE_FETCH_PAGE_SIZE - 1)
                .execute()
            )
            page = result.data if isinstance(result.data, list) else []
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=_RESERVATION_TTL_MINUTES)
            rows.extend(row for row in page if not _is_abandoned_reservation(row, cutoff))
            if len(page) < _USAGE_FETCH_PAGE_SIZE:
                return rows
            offset += _USAGE_FETCH_PAGE_SIZE

        logger.warning(
            "check_daily_budget usage fetch hit the %d-page safety cap "
            "(%d rows) — daily total may be undercounted",
            _USAGE_FETCH_MAX_PAGES, len(rows),
        )
        return rows
    except Exception as exc:
        logger.debug("check_daily_budget usage fetch skipped: %s", exc)
        return []


async def check_daily_budget_and_alert() -> dict[str, Any]:
    """
    Sum today's (UTC calendar day) ai_usage_log cost and alert through
    _capture_backend_error (structured log + webhook + Sentry) when it
    reaches or exceeds DAILY_BUDGET_USD.

    Opt-in: returns configured=False and does no Supabase read at all when
    DAILY_BUDGET_USD isn't set, so this is a no-op until an operator sets a
    cap. Intended to be invoked once daily by a Vercel Cron job.

    NOTE: this is an after-the-fact ALERT
    (cron-invoked, once/day, never blocks a call) -- the enforcement CEILING
    that phase specifies (checked before every provider call, trips a
    circuit breaker) is is_global_cost_breaker_tripped() below. Both read
    the same _daily_budget_usd()/_fetch_today_usage_rows() primitives
    rather than maintaining two independent daily-total computations (a
    divergent-duplication anti-pattern).
    """
    threshold = _daily_budget_usd()
    if threshold <= 0:
        logger.warning(
            "DAILY_BUDGET_USD is not set -- the daily budget alert cron is a "
            "no-op; /ask has no spend ceiling from this check."
        )
        return {
            "configured": False,
            "total_usd": 0.0,
            "threshold_usd": 0.0,
            "call_count": 0,
            "exceeded": False,
        }

    rows = await asyncio.to_thread(_fetch_today_usage_rows)
    valid_rows = [row for row in rows if isinstance(row, dict)]
    total_usd = sum(float(row.get("cost_usd") or 0.0) for row in valid_rows)
    call_count = len(valid_rows)
    exceeded = total_usd >= threshold
    await maybe_alert_claude_fallback_share(valid_rows)

    if exceeded:
        await asyncio.to_thread(
            _capture_backend_error,
            "daily_ai_budget_exceeded",
            RuntimeError(
                f"Daily AI spend ${total_usd:.4f} has reached the "
                f"${threshold:.4f} DAILY_BUDGET_USD cap ({call_count} calls today)."
            ),
            {
                "total_usd": round(total_usd, 8),
                "threshold_usd": threshold,
                "call_count": call_count,
            },
        )

    return {
        "configured": True,
        "total_usd": round(total_usd, 8),
        "threshold_usd": threshold,
        "call_count": call_count,
        "exceeded": exceeded,
    }


# ── Global cost circuit breaker ─────────────────────────────────────────────
# Checked before every /ask provider call (asgi.py::ask_async), unlike
# check_daily_budget_and_alert() above which only runs once/day via cron.
# A Supabase read on every single call would defeat its own purpose -- it
# would add real latency (and its own cost) to the hot path it's meant to
# protect -- so the computed total is cached for a short TTL in the same
# shared store backend/rate_limit.py already maintains (Redis in production,
# in-process fallback locally), rather than opening a second store or
# re-deriving a fresh total on every request.
_GLOBAL_BREAKER_CACHE_KEY = "cost_breaker:global:tripped_total"
_GLOBAL_BREAKER_CACHE_TTL_SECONDS = 30


# The total is recomputed every time the 30 s cache above expires, so the
# "tripped" alert would otherwise fire twice a minute for the rest of the day.
# One marker per UTC day in the same shared store keeps it to one alert.
# get-then-setex, not SET NX: the store has no NX call, and the worst case of
# the race is a second alert, never a missed one.
_GLOBAL_BREAKER_ALERTED_KEY_PREFIX = "cost_breaker:global:alerted:"
_GLOBAL_BREAKER_ALERTED_TTL_SECONDS = 26 * 60 * 60


async def _first_breaker_alert_today(store) -> bool:
    """True the first time today's tripped breaker is seen (and records it).
    Fails toward alerting: an unreachable store must not silence the page."""
    key = _GLOBAL_BREAKER_ALERTED_KEY_PREFIX + datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        if await store.get(key) is not None:
            return False
        await store.setex(key, _GLOBAL_BREAKER_ALERTED_TTL_SECONDS, "1")
    except Exception as exc:
        logger.debug("cost breaker alert marker skipped: %s", exc)
    return True


async def is_global_cost_breaker_tripped() -> dict[str, Any]:
    """True once today's global AI spend reaches DAILY_BUDGET_USD.

    Opt-in like check_daily_budget_and_alert(): returns configured=False
    (never tripped) when DAILY_BUDGET_USD isn't set. Fails OPEN if the
    Supabase read itself fails or the shared cache is unreachable -- the
    same posture every other Supabase-touching function in this module
    already takes (_fetch_today_usage_rows, _reserve_budget_or_deny,
    expire_stale_budget_reservations), so a transient outage degrades to
    "no global ceiling today" rather than pausing /ask for every user.
    Provider-side (Anthropic/Google) spend caps remain the real backstop
    per docs/RUNBOOKS.md; this is a soft guardrail on top, not the last
    line of defense, so failing open here does not leave spend unbounded.
    """
    threshold = _daily_budget_usd()
    if threshold <= 0:
        logger.warning(
            "DAILY_BUDGET_USD is not set -- the global cost breaker is a "
            "no-op; /ask has no spend ceiling from this check."
        )
        return {"tripped": False, "total_usd": 0.0, "threshold_usd": 0.0, "configured": False}

    # Lazy import to avoid a circular import at module load: backend.rate_limit
    # -> backend.helpers -> backend.utils.search_provider -> backend.claude
    # -> backend.cost_meter (record_llm_call). By the time this async function
    # actually runs, every module in that cycle has finished initializing.
    from backend.rate_limit import get_shared_store

    store = get_shared_store()
    cached = None
    try:
        cached = await store.get(_GLOBAL_BREAKER_CACHE_KEY)
    except Exception as exc:
        logger.debug("cost breaker cache read skipped: %s", exc)

    if cached is not None:
        try:
            cached_total = float(cached)
            return {
                "tripped": cached_total >= threshold,
                "total_usd": round(cached_total, 8),
                "threshold_usd": threshold,
                "configured": True,
            }
        except ValueError:
            pass  # corrupt cache value -- fall through and recompute

    rows = await asyncio.to_thread(_fetch_today_usage_rows)
    valid_rows = [row for row in rows if isinstance(row, dict)]
    total_usd = sum(float(row.get("cost_usd") or 0.0) for row in valid_rows)

    try:
        await store.setex(_GLOBAL_BREAKER_CACHE_KEY, _GLOBAL_BREAKER_CACHE_TTL_SECONDS, str(total_usd))
    except Exception as exc:
        logger.debug("cost breaker cache write skipped: %s", exc)

    await maybe_alert_claude_fallback_share(valid_rows, store)
    tripped = total_usd >= threshold
    if tripped and await _first_breaker_alert_today(store):
        # Off the event loop: the alert posts to Discord and Sentry over
        # blocking HTTP.
        await asyncio.to_thread(
            _capture_backend_error,
            "global_cost_breaker_tripped",
            RuntimeError(
                f"Global AI spend ${total_usd:.4f} has reached the "
                f"${threshold:.4f} DAILY_BUDGET_USD ceiling -- /ask is now paused."
            ),
            {"total_usd": round(total_usd, 8), "threshold_usd": threshold},
        )

    return {"tripped": tripped, "total_usd": round(total_usd, 8), "threshold_usd": threshold, "configured": True}


# ── Guests are paused first ──────────────────────────────────────────────────
# Before the global breaker stops everyone at DAILY_BUDGET_USD, anonymous
# askers are stopped at this fraction of it, so the last of the day's budget
# goes to signed-in readers. Uses the breaker's own cached daily total (no extra
# Supabase read on the hot path).
GUEST_PAUSE_BUDGET_FRACTION = env_float("GUEST_PAUSE_BUDGET_FRACTION", 0.8)


async def guests_paused() -> bool:
    """True once today's AI spend has passed GUEST_PAUSE_BUDGET_FRACTION of
    DAILY_BUDGET_USD. False when no budget is configured; fails open exactly
    as is_global_cost_breaker_tripped() does."""
    try:
        state = await is_global_cost_breaker_tripped()
    except Exception as exc:
        logger.debug("guest pause check skipped: %s", exc)
        return False
    if not state.get("configured"):
        return False
    threshold = float(state.get("threshold_usd") or 0.0)
    if threshold <= 0:
        return False
    return float(state.get("total_usd") or 0.0) >= threshold * GUEST_PAUSE_BUDGET_FRACTION


# ── Admin cost tiles and the Claude-fallback share ──────────────────────────
# Derived from ai_usage_log rows (no schema change). A "paid answer" is one
# /ask request_id that billed at least one call. A request that billed both
# Gemini and Anthropic is a Claude fallback (Gemini answered badly or too
# slowly, Claude took over); an anthropic-only request is Haiku-first routing
# and is not. A Gemini call that failed before billing leaves no row, so such
# a fallback looks Claude-only: the share is a floor, not an exact figure.
# Rows without a request_id (old rows, cron calls) are skipped for shares.
CLAUDE_FALLBACK_ALERT_SHARE = env_float("CLAUDE_FALLBACK_ALERT_SHARE", 0.4)
CLAUDE_FALLBACK_ALERT_MIN_ANSWERS = env_int("CLAUDE_FALLBACK_ALERT_MIN_ANSWERS", 10, minimum=1)
_FALLBACK_ALERT_KEY = "cost_breaker:claude_fallback:alerted"
_FALLBACK_ALERT_TTL_SECONDS = 60 * 60


def _row_time(row: dict[str, Any]) -> datetime | None:
    raw = row.get("created_at")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def claude_fallback_share(rows: list[dict[str, Any]], *, since: datetime | None = None) -> dict[str, Any]:
    """{"answers", "fallbacks", "share"} over the /ask requests in ``rows``
    (optionally only those logged at or after ``since``). share is None when
    there are no answers to measure."""
    providers: dict[str, set[str]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("route") != "/ask":
            continue
        request_id = str(row.get("request_id") or "")
        if not request_id:
            continue
        if since is not None:
            when = _row_time(row)
            if when is None or when < since:
                continue
        providers.setdefault(request_id, set()).add(str(row.get("provider") or ""))
    answers = len(providers)
    fallbacks = sum(1 for p in providers.values() if "anthropic" in p and "gemini" in p)
    return {
        "answers": answers,
        "fallbacks": fallbacks,
        "share": (fallbacks / answers) if answers else None,
    }


async def maybe_alert_claude_fallback_share(rows: list[dict[str, Any]], store=None) -> bool:
    """Post one alert (through the error-bot webhook helper) when more than
    CLAUDE_FALLBACK_ALERT_SHARE of the last hour's answers were Claude
    fallbacks, at most once an hour (a marker in the shared store). Needs
    CLAUDE_FALLBACK_ALERT_MIN_ANSWERS answers in the hour so one slow answer
    cannot page anyone. Never raises. True when an alert was sent."""
    try:
        hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
        stats = claude_fallback_share(rows, since=hour_ago)
        share = stats["share"]
        if share is None or stats["answers"] < CLAUDE_FALLBACK_ALERT_MIN_ANSWERS:
            return False
        if share <= CLAUDE_FALLBACK_ALERT_SHARE:
            return False
        if store is None:
            from backend.rate_limit import get_shared_store

            store = get_shared_store()
        try:
            if await store.get(_FALLBACK_ALERT_KEY) is not None:
                return False
            await store.setex(_FALLBACK_ALERT_KEY, _FALLBACK_ALERT_TTL_SECONDS, "1")
        except Exception as exc:
            logger.debug("claude fallback alert marker skipped: %s", exc)
        await asyncio.to_thread(
            _capture_backend_error,
            "claude_fallback_share_high",
            RuntimeError(
                f"{share:.0%} of the last hour's {stats['answers']} AI answers came from the "
                f"Claude fallback (alert above {CLAUDE_FALLBACK_ALERT_SHARE:.0%}). "
                "Gemini may be failing or slow."
            ),
            {"share": round(share, 3), "answers": stats["answers"], "fallbacks": stats["fallbacks"]},
        )
        return True
    except Exception as exc:
        logger.debug("claude fallback alert skipped: %s", exc)
        return False


def cost_tiles(rows: list[dict[str, Any]], history_answers_today: int | None = None) -> dict[str, Any]:
    """The four admin tiles from today's usage rows. Any figure that cannot be
    worked out is None (the page shows "n/a"):

    * usd_today: sum of cost_usd.
    * usd_per_answer: usd_today over the paid /ask answers.
    * cache_share: share of answers served from the common-answer cache. A
      cache hit bills nothing and so has no usage row, so it is the answers
      stored in ask_history today beyond the paid ones; None without that count.
    * fallback_share: see claude_fallback_share().
    """
    valid = [row for row in rows if isinstance(row, dict)]
    usd = sum(float(row.get("cost_usd") or 0.0) for row in valid)
    fb = claude_fallback_share(valid)
    paid = fb["answers"]
    cache_share = None
    if history_answers_today is not None and history_answers_today > 0:
        cached = max(0, history_answers_today - paid)
        cache_share = cached / history_answers_today
    return {
        "usd_today": round(usd, 4),
        "paid_answers": paid,
        "usd_per_answer": round(usd / paid, 4) if paid else None,
        "cache_share": cache_share,
        "fallback_share": fb["share"],
        "fallback_answers": fb["fallbacks"],
    }


# ── Per-caller budget ceiling (request-path circuit breaker) ────────────────
# Unlike check_daily_budget_and_alert() above (global total, cron-invoked
# once/day, alert-only), this is checked before every AI provider call and
# actually blocks the request — the enforcement mechanism referenced but not
# implemented by that function's docstring.

_PER_USER_DAILY_BUDGET_ENV = "PER_USER_DAILY_BUDGET_USD"
# Ships enabled by default (rather than opt-in like DAILY_BUDGET_USD) so the
# "no ceiling on AI spend" gap is closed out of the box; set to "0" to
# disable, or override via env for a different per-caller cap.
_DEFAULT_PER_USER_DAILY_BUDGET_USD = 2.00


def _per_user_daily_budget_usd() -> float:
    """Configured per-caller daily spend cap (defaults to
    _DEFAULT_PER_USER_DAILY_BUDGET_USD; set the env var to "0" to disable)."""
    raw = (os.environ.get(_PER_USER_DAILY_BUDGET_ENV) or "").strip()
    if not raw:
        return _DEFAULT_PER_USER_DAILY_BUDGET_USD
    try:
        return max(0.0, float(raw))
    except ValueError:
        return _DEFAULT_PER_USER_DAILY_BUDGET_USD


def _fetch_today_usage_cost_for_key(key_column: str, key_value: str) -> float:
    """Synchronous Supabase read — called via asyncio.to_thread.

    Fails open (returns 0.0) on any error, including "column doesn't
    exist" if the ai_usage_log table predates the user_id/client_key
    columns (see scripts/migrate_ai_usage_log_add_user_columns.sql) — a
    misconfigured/un-migrated table degrades to "no cap enforced", not a
    broken /ask endpoint.

    No longer called by check_user_budget_and_enforce() (the atomic
    _reserve_budget_or_deny() RPC below replaced that read-then-decide race) — kept as a plain read helper for
    any future "show my usage today" surface; still exercised directly by
    tests/test_cost_meter.py.
    """
    try:
        from app import _get_supabase_client  # lazy import to avoid circular at module load
        client = _get_supabase_client()
        if client is None or not key_value:
            return 0.0
        start_of_day = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
        result = (
            client.table("ai_usage_log")
            .select("cost_usd")
            .eq(key_column, key_value)
            .gte("created_at", start_of_day)
            .execute()
        )
        rows = result.data if isinstance(result.data, list) else []
        return sum(
            float(row.get("cost_usd") or 0.0)
            for row in rows
            if isinstance(row, dict)
        )
    except Exception as exc:
        logger.debug("per-caller budget check fetch skipped: %s", exc)
        return 0.0


_RESERVATION_TTL_MINUTES = 10  # must match scripts/sql/check_and_reserve_user_budget.sql

# Worst-case single /ask call, used to reserve budget BEFORE dispatch
# (a running-total cap alone lets a caller starting the day at $0 get one
# unbounded call through; only a per-call reservation closes that).
#
# Priced at the pricier dispatchable rate (claude-haiku-5-5; Gemini is free),
# for the worst path: the agentic Claude loop, which re-sends the whole prompt
# on each of its AI_AGENTIC_MAX_ROUNDS (4) rounds.
# Input: one round is about 25K tokens at its largest (the ~14K-char
# CORE_SYSTEM_PROMPT, up to 9K chars of thread history, the dynamic-context
# and question caps, the per-request instructions, plus tool results, padded
# at a conservative ~1.4 chars/token for Hebrew-heavy text), so 4 rounds are
# bounded at 100K tokens.
# Output: a round may spend up to the complex ceiling plus the thinking
# headroom in backend/claude.py (3072 + 1536 = 4608 tokens), so 4 rounds are
# bounded at ~20K. The single-shot path (a 6144-token study ceiling on Gemini
# plus the same on the Claude fallback) sits well inside that.
_MAX_SINGLE_ASK_OUTPUT_TOKENS = 20_000
_MAX_SINGLE_ASK_INPUT_TOKENS = 100_000
# Read from the price table above so a price change cannot leave the
# reservation on the old rate. Must name backend/claude.py:_CLAUDE_FALLBACK_MODEL
# (a test pins that; this module cannot import claude, which imports it).
_RESERVATION_PRICE_MODEL = "claude-haiku-5-5"
_MAX_SINGLE_ASK_INPUT_PRICE_PER_M = _PRICE_PER_M[_RESERVATION_PRICE_MODEL]["input"]
_MAX_SINGLE_ASK_OUTPUT_PRICE_PER_M = _PRICE_PER_M[_RESERVATION_PRICE_MODEL]["output"]


def _max_single_ask_reservation_usd() -> float:
    """Worst-case USD cost of one /ask call — reserved atomically before
    dispatch so a single call can never blow through the per-caller ceiling
    unbounded, regardless of how the running total is doing."""
    return (
        _MAX_SINGLE_ASK_INPUT_TOKENS * _MAX_SINGLE_ASK_INPUT_PRICE_PER_M
        + _MAX_SINGLE_ASK_OUTPUT_TOKENS * _MAX_SINGLE_ASK_OUTPUT_PRICE_PER_M
    ) / 1_000_000


def _reserve_budget_or_deny(
    key_column: str, key_value: str, threshold_usd: float, reservation_usd: float
) -> dict[str, Any]:
    """Synchronous Supabase RPC call — called via asyncio.to_thread.

    Atomic check-and-reserve: the read and the write
    happen in ONE Postgres statement (scripts/sql/
    check_and_reserve_user_budget.sql), so concurrent callers for the same
    key see each other's reservations instead of racing on a stale read —
    unlike the old _fetch_today_usage_cost_for_key(), which only ever read.

    Fails OPEN on transport errors (same posture as the function it
    replaces): a Supabase hiccup, or the migration not yet applied,
    degrades to "uncapped for now", never a 500 on /ask.
    """
    try:
        from app import _get_supabase_client  # lazy import to avoid circular at module load
        client = _get_supabase_client()
        if client is None or not key_value:
            return {"allowed": True, "total_usd": 0.0, "reservation_id": ""}
        result = client.rpc(
            "check_and_reserve_user_budget",
            {
                "p_key_column": key_column,
                "p_key_value": key_value,
                "p_threshold_usd": threshold_usd,
                "p_reservation_usd": reservation_usd,
            },
        ).execute()
        # A set-returning RPC (our SQL function is TABLE(...)) always comes
        # back from PostgREST as a JSON array, even for one row -- never a
        # bare dict. Require that shape AND the "allowed" key explicitly, so
        # an unrecognized/malformed response (e.g. a mocked or misconfigured
        # client that returns some other envelope) falls into the same
        # fail-open branch below instead of having bool(None) silently
        # read as a deny.
        rows = result.data if isinstance(result.data, list) else None
        if not rows or not isinstance(rows[0], dict) or "allowed" not in rows[0]:
            return {"allowed": True, "total_usd": 0.0, "reservation_id": ""}
        row = rows[0]
        return {
            "allowed": bool(row.get("allowed")),
            "total_usd": float(row.get("total_usd") or 0.0),
            "reservation_id": str(row.get("reservation_id") or ""),
        }
    except Exception as exc:
        logger.debug("atomic per-caller budget reserve skipped: %s", exc)
        return {"allowed": True, "total_usd": 0.0, "reservation_id": ""}


async def check_user_budget_and_enforce(user_id: str | None, client_ip: str = "") -> dict[str, Any]:
    """
    Enforce a per-caller daily AI spend ceiling BEFORE dispatching to a
    model, atomically: the check and the budget
    reservation happen in one Postgres statement, closing the check-then-
    act race a plain read had (N concurrent callers near
    the cap could otherwise all read the same pre-spend total and all
    pass). Keys by authenticated user_id when available; falls back to a
    per-IP key for anonymous callers so unauthenticated /ask access still
    has a cost ceiling.

    On success, binds the reservation id into the request's contextvar
    (backend/logging_setup.py::bind_budget_reservation) so record_llm_call()
    can SETTLE it with the real cost once the AI call completes, instead of
    inserting a second ai_usage_log row.

    Returns {"allowed": bool, "total_usd": float, "threshold_usd": float}.
    Fails open (allowed=True) if the reserve call itself errors, so a
    Supabase hiccup degrades to "uncapped for now", not a 500 on /ask.
    """
    threshold = _per_user_daily_budget_usd()
    if threshold <= 0:
        return {"allowed": True, "total_usd": 0.0, "threshold_usd": 0.0}

    if user_id:
        key_column, key_value = "user_id", user_id
    elif client_ip:
        key_column, key_value = "client_key", f"ip:{keyed_hash(client_ip)}"
    else:
        return {"allowed": True, "total_usd": 0.0, "threshold_usd": threshold}

    reservation_usd = _max_single_ask_reservation_usd()
    result = await asyncio.to_thread(
        _reserve_budget_or_deny, key_column, key_value, threshold, reservation_usd,
    )
    if result["allowed"] and result["reservation_id"]:
        bind_budget_reservation(result["reservation_id"])
    return {
        "allowed": result["allowed"],
        "total_usd": round(result["total_usd"], 8),
        "threshold_usd": threshold,
    }


def expire_stale_budget_reservations() -> dict[str, Any]:
    """Delete abandoned budget-reservation rows (reservation
    lifecycle step 3): a process that dies between RESERVE and
    SETTLE (crash, cold-start eviction, request timeout) leaves a
    `reserved=true` row that would otherwise count against that caller's
    budget forever. Deletes rather than settles — no real spend happened,
    so the reserved amount must be released, not recorded.

    Safe to call repeatedly (idempotent). Intended to be invoked from the
    existing retention-enforce cron (backend/routes_privacy.py::
    retention_enforce) rather than a new scheduled job.
    """
    try:
        from app import _get_supabase_client  # lazy import to avoid circular at module load
        client = _get_supabase_client()
        if client is None:
            return {"deleted": 0}
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        result = (
            client.table("ai_usage_log")
            .delete()
            .eq("reserved", True)
            .lt("reservation_expires_at", now_iso)
            .execute()
        )
        deleted = len(result.data or [])
        if deleted:
            logger.warning("expired %d stale AI-spend budget reservation(s)", deleted)
        return {"deleted": deleted}
    except Exception as exc:
        _capture_backend_error("budget_reservation_expiry_failed", exc, {})
        return {"deleted": 0, "error": str(exc)}
