"""
Unified rate-limit middleware for Sh'elah.

Prior state: Flask-Limiter (app.py) and a second,
independently-maintained in-process limiter (asgi.py, /ask only) enforced
two policies that happened to agree but had nothing keeping them in sync --
two stores, two key functions, two 429 body shapes. That is the "live,
divergent duplication" failure mode this project treats as its most
dangerous anti-pattern, and it had been re-created in the
security layer. This module replaces both with one policy table, one
store, one key function, one 429 body shape, installed once as ASGI
middleware on ``asgi.fastapi_app``.

Starlette's middleware stack wraps ``app.router`` -- which handles dispatch
to ``Mount()``-ed sub-apps too -- so middleware registered here sees 100% of
traffic exactly once, including every Flask route reached through
``asgi.py``'s ``WSGIMiddleware`` mount, before any route handler (FastAPI
or Flask) runs. This module must not import ``app`` (backend/* must not
depend on the Flask app module).
"""

from __future__ import annotations

import asyncio
import collections
import hashlib
import logging
import os
import re
import threading
import time
from dataclasses import dataclass

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse

from backend import crawler_policy
from backend.auth import extract_user_id_from_bearer_value
from backend.helpers import _resolve_client_ip
from backend.ip_hash import keyed_hash, network_prefix
from backend.utils.env import env_bool
from backend.logging_setup import _capture_backend_error, log_mitigation

logger = logging.getLogger(__name__)


# ─── Policy table ──────────────────────────────────────────────────────────
# Every route falls into exactly one class; anything that matches no known
# prefix falls into "cheap" -- the same generous-default bucket the removed
# Flask-Limiter RATE_LIMIT_DEFAULT used to cover, so
# removing Flask-Limiter does not reopen D4.
#
# Anonymous/authenticated differentiation beyond a plain key swap, and
# Clerk-sub keying for classes other than llm, were deliberately NOT built
# in the first version of the limiter -- that is the "identity & polish"
# layer, implemented below via
# _Policy.authenticated_max_requests/daily_max_requests for the llm class
# specifically ("a yeshiva, day school, or shul behind one CGNAT egress"
# needs a higher signed-in allowance, not just a different bucket key).

@dataclass(frozen=True)
class _Policy:
    window_seconds: int
    max_requests: int
    # Posture when the shared store is unreachable:
    # fail OPEN for read-only/library-ish traffic (a reader should not be
    # blocked because Redis blipped), fail CLOSED for the one class that
    # spends real USD per call (an unmetered /ask during a store outage is
    # a budget hole, not a degraded feature). This asymmetry is the whole
    # point and must not be "simplified" later.
    fail_open: bool
    # Identity-aware quotas.
    # None means "same as max_requests" / "no daily cap" -- only the llm
    # class sets these today; every other class keeps one flat per-minute
    # bucket regardless of auth state.
    authenticated_max_requests: int | None = None
    daily_max_requests: int | None = None


_POLICIES: dict[str, _Policy] = {
    "llm": _Policy(
        window_seconds=60, max_requests=20, fail_open=False,
        # Signed-in users get a higher per-minute allowance (2x anonymous)
        # plus an explicit daily quota -- anonymous traffic keeps the
        # tighter IP bucket with no daily cap of its own (it's already the
        # tighter of the two, and Turnstile -- see backend/turnstile.py --
        # is the anonymous-specific escalation past a request volume, not
        # a second numeric ceiling here).
        authenticated_max_requests=40,
        daily_max_requests=200,
    ),
    "heavy": _Policy(window_seconds=60, max_requests=10, fail_open=True),
    "fanout": _Policy(window_seconds=60, max_requests=30, fail_open=True),
    # The reader's commentary sidebar preloads two small cached requests for
    # the verse being read (backend/sidebar_bundle.py), plus the next verse's
    # while the reader lingers -- a rate the 30/min "fanout" bucket, shared
    # with the reader's own chunk loads, would starve. Each is one cached
    # upstream fan-out per ref, so a higher ceiling costs Sefaria nothing.
    "sidebar": _Policy(window_seconds=60, max_requests=90, fail_open=True),
    "feedback": _Policy(window_seconds=60, max_requests=10, fail_open=True),
    "telemetry": _Policy(window_seconds=60, max_requests=10, fail_open=True),
    "cheap": _Policy(window_seconds=60, max_requests=120, fail_open=True),
    # Privacy-sensitive routes that used to fall through to "cheap" (a 2026-
    # 09-02 audit flagged this as under-protected, since "cheap" is also the
    # bucket read-only library lookups share): account-data actions a
    # legitimate caller invokes rarely, so a low ceiling costs nothing real
    # while capping abuse -- and, for "account", keyed by Clerk user id (see
    # _build_key) so one NATed IP can't cap every other user behind it.
    "account": _Policy(window_seconds=60, max_requests=5, fail_open=True),
    # /api/webhooks/clerk stays IP-keyed (no per-caller identity to key on --
    # it's Clerk calling us, not an end user); Svix signature verification
    # is the real gate on this cascade-delete trigger, but a materially
    # tighter ceiling than "cheap" is still worth it as defense-in-depth.
    "webhook": _Policy(window_seconds=60, max_requests=15, fail_open=True),
}

_DAILY_WINDOW_SECONDS = 86400

# (path_prefix, class) -- first prefix match wins; exact-or-startswith.
_ROUTE_CLASSES: list[tuple[str, str]] = [
    ("/ask", "llm"),
    ("/api/export/chapter", "heavy"),
    ("/api/siddur/full/", "heavy"),
    ("/api/calendar/feed.ics", "heavy"),
    ("/api/library/search", "fanout"),
    ("/api/search/verses", "fanout"),
    ("/api/sidebar/", "sidebar"),
    ("/api/text/", "fanout"),
    ("/api/word/meaning", "fanout"),
    ("/api/geocode", "fanout"),
    ("/api/feedback", "feedback"),
    ("/api/client-errors", "telemetry"),
    ("/api/devtools/segment-report", "telemetry"),
    ("/api/user/delete-account", "account"),
    ("/api/user/data-export", "account"),
    ("/api/webhooks/clerk", "webhook"),
    # Conversation CRUD (list/get/create/rename/pin/delete, plus client-
    # supplied messages) makes no model call -- "cheap" is the deliberate
    # choice, not a fall-through. Its model-calling /ask child is carved
    # out ahead of this entry by _ROUTE_PATTERNS below.
    ("/api/conversations", "cheap"),
    # Public shared-answer reads (backend/routes_answer_share.py): no auth,
    # one DB read each -- per-IP "fanout" keeps token guessing slow.
    ("/api/public/answer", "fanout"),
    # The siddur v2 API (backend/routes_siddur.py) serves checked-in files
    # and a pure date computation -- no upstream call, nothing to fan out.
    ("/api/siddur/v2/", "cheap"),
]

# (compiled pattern, class) -- checked BEFORE _ROUTE_CLASSES, for routes
# whose class-deciding segment sits after a path parameter and so can't be
# expressed as a prefix. /api/conversations/<id>/ask runs the same AI
# synthesis as /ask (backend/routes_conversations.py's ask_in_conversation)
# and so gets the same fail-closed, per-account "llm" budget -- without this
# it fell through to "cheap" (120/min, fail-open), an unmetered model route.
_ROUTE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^/api/conversations/[^/]+/ask/?$"), "llm"),
]


# Paths the limiter never consults the store for. /static/* is plain asset
# serving (CSS/JS/icons); a single page load fetches dozens of them, which
# would both eat the "cheap" bucket that read-only API calls share and put
# a store round trip in front of every asset.
_EXEMPT_PREFIXES: tuple[str, ...] = ("/static/",)


def is_exempt(path: str) -> bool:
    return path.startswith(_EXEMPT_PREFIXES)


def classify_route(path: str) -> str:
    for pattern, cls in _ROUTE_PATTERNS:
        if pattern.match(path):
            return cls
    for prefix, cls in _ROUTE_CLASSES:
        if path == prefix or path.startswith(prefix):
            return cls
    return "cheap"


# ─── Store abstraction ──────────────────────────────────────────────────────

class _StoreUnavailable(Exception):
    """Raised by a store's incr() when the backend could not be reached.

    ``report`` says whether this failure is worth an error log / Sentry
    capture. It is False for failures the circuit breaker below has already
    reported once for the current outage -- a short-circuited call, or a
    call that was already in flight when the breaker opened -- so a Redis
    outage produces one report per cooldown window, not one per request.
    """

    def __init__(self, message: str = "", *, report: bool = True) -> None:
        super().__init__(message)
        self.report = report


class _CircuitOpen(_StoreUnavailable):
    """Raised without touching the backend while the circuit breaker is open."""

    def __init__(self) -> None:
        super().__init__("rate-limit store circuit open", report=False)


# How long the breaker skips the store after a failure before letting one
# half-open probe through. Redis connect/read timeouts are 2s each (see
# the Redis client _RedisStore builds), so without this every request
# during an outage stalled ~2s before failing open.
_BREAKER_COOLDOWN_SECONDS = 20.0


class _CircuitBreaker:
    """Closed -> (failure) -> open for _BREAKER_COOLDOWN_SECONDS -> one
    half-open probe -> closed on success / re-open on failure.

    Guarded by a threading.Lock, not an asyncio.Lock: the store is a
    process-wide singleton reached from more than one thread and event
    loop, and every critical section is a few attribute reads/writes, so it
    never blocks the event loop meaningfully.
    """

    def __init__(self, cooldown_seconds: float = _BREAKER_COOLDOWN_SECONDS) -> None:
        self._cooldown_seconds = cooldown_seconds
        self._lock = threading.Lock()
        self._opened_at: float | None = None
        self._probe_in_flight = False

    def acquire(self) -> bool:
        """Admit a call or raise _CircuitOpen. Returns True when the admitted
        call is the half-open probe."""
        with self._lock:
            if self._opened_at is None:
                return False
            if self._probe_in_flight or time.monotonic() - self._opened_at < self._cooldown_seconds:
                raise _CircuitOpen()
            self._probe_in_flight = True
            return True

    def record_success(self, is_probe: bool) -> None:
        with self._lock:
            self._opened_at = None
            if is_probe:
                self._probe_in_flight = False

    def record_failure(self, is_probe: bool) -> bool:
        """Open (or re-open) the breaker. Returns True when this failure is
        the one that opened it -- i.e. the one worth reporting."""
        with self._lock:
            if is_probe:
                self._probe_in_flight = False
            elif self._opened_at is not None:
                # Already open: a call admitted before the trip, failing late.
                return False
            self._opened_at = time.monotonic()
            return True

    def release_probe(self, is_probe: bool) -> None:
        """A call ended with neither result (e.g. cancelled): free the probe
        slot so the breaker cannot wedge open forever."""
        if is_probe:
            with self._lock:
                self._probe_in_flight = False


class _RateLimitStore:
    # True when every command is a metered round trip to a shared server:
    # keys then carry their window number and _allow() counts locally first.
    remote = False

    def window_key(self, key: str, window_seconds: int) -> str:
        """``key`` for the current fixed window. A counter whose EXPIRE was
        lost is then simply never read again instead of blocking forever."""
        if not self.remote:
            return key  # the in-process store slides its own window
        return f"{key}:{int(time.time()) // window_seconds}"

    async def incr(self, key: str, window_seconds: int, amount: int = 1) -> int:
        raise NotImplementedError

    async def get(self, key: str) -> str | None:
        raise NotImplementedError

    async def setex(self, key: str, ttl_seconds: int, value: str) -> None:
        raise NotImplementedError


class _InMemoryStore(_RateLimitStore):
    """Sliding-window store ported from asgi.py's pre-unification in-process
    limiter. Per-process only -- kept solely as
    the local-dev/test fallback when RATE_LIMIT_REDIS_URL is unset. Never
    the intended production store; see _build_store()'s startup warning.

    OrderedDict gives O(1) LRU eviction via move_to_end -- evicts the
    least-recently-used key instead of the oldest-inserted one, preventing
    an attacker cycling through many keys from flushing active callers'
    counters.
    """

    _MAX_KEYS = 2048

    def __init__(self) -> None:
        self._buckets: collections.OrderedDict[str, collections.deque] = collections.OrderedDict()
        # Separate from _buckets (sliding-window counters) -- this is a plain
        # value+expiry store for get()/setex() callers (e.g. the cost
        # breaker's cached total), which have nothing to do with request
        # counting and would corrupt the deque-based incr() logic if shared.
        self._values: dict[str, tuple[str, float]] = {}

    async def incr(self, key: str, window_seconds: int, amount: int = 1) -> int:
        now = time.monotonic()
        if key not in self._buckets:
            if len(self._buckets) >= self._MAX_KEYS:
                self._buckets.popitem(last=False)
            self._buckets[key] = collections.deque()
        else:
            self._buckets.move_to_end(key)

        timestamps = self._buckets[key]
        cutoff = now - window_seconds
        while timestamps and timestamps[0] < cutoff:
            timestamps.popleft()
        timestamps.extend([now] * amount)
        return len(timestamps)

    async def get(self, key: str) -> str | None:
        entry = self._values.get(key)
        if entry is None:
            return None
        value, expires_at = entry
        if time.monotonic() >= expires_at:
            del self._values[key]
            return None
        return value

    async def setex(self, key: str, ttl_seconds: int, value: str) -> None:
        if len(self._values) >= self._MAX_KEYS:
            self._values.pop(next(iter(self._values)))
        self._values[key] = (value, time.monotonic() + ttl_seconds)


class _RedisStore(_RateLimitStore):
    """Fixed-window counter over Upstash Redis (or any rediss://-reachable
    Redis), matching the fixed-window algorithm Vercel's own edge WAF uses
 so the two layers behave consistently. INCR is
    atomic; EXPIRE is only set on the increment that creates the key (count
    == 1), so a steady stream of requests can't keep pushing the window
    forward -- classic "INCR then conditionally EXPIRE" fixed-window
    pattern, chosen over EXPIRE...NX for broad Redis/Upstash compatibility.

    Loop-safety: this store is a module-level singleton (``_store`` below,
    built once at import time -- see ``get_shared_store()``), but a
    ``redis.asyncio`` client's connection pool binds its asyncio primitives
    (locks/futures/transports) to whichever event loop is running the first
    time a command actually executes. The process runs more than one loop:
    the ASGI app's own, pytest-asyncio's fresh loop per test, a warm Vercel
    Fluid Compute instance reused across invocations, and -- concurrently
    with the ASGI loop -- every ``asyncio.run()`` on backend/claude.py's
    loop-bridge threads (e.g. backend/cost_gates.py's call into
    cost_meter.is_global_cost_breaker_tripped, which reads this store).
    ``_client_for_current_loop()`` therefore keeps one client PER LOOP
    rather than a single client re-bound on every loop change: a single
    slot would be torn down and rebuilt each time the bridge and the ASGI
    loop alternated (dropping the ASGI loop's pooled connections), and a
    bridge thread could swap it out from under a coroutine on the ASGI
    loop mid-request ("... attached to a different loop"). Entries whose
    loop has since closed are dropped on the next miss; their clients are
    not explicitly closed -- the transport belongs to a closed loop, so
    closing it here could itself raise -- and are left for GC.
    """

    remote = True

    def __init__(self, url: str) -> None:
        self._url = url
        # Built eagerly so a malformed URL still raises synchronously out of
        # __init__ (matching _build_store()'s try/except, which must never
        # let a bad URL crash app boot) -- but not yet bound to any event
        # loop: the first loop to use the store adopts it.
        self._client = self._build_client()
        self._loop_clients: dict[asyncio.AbstractEventLoop, object] = {}
        self._loop_clients_lock = threading.Lock()
        self._breaker = _CircuitBreaker()

    def _build_client(self):
        import redis.asyncio as redis_asyncio  # local import: optional until configured

        return redis_asyncio.Redis.from_url(
            self._url,
            decode_responses=True,
            socket_timeout=2.0,
            socket_connect_timeout=2.0,
        )

    def _client_for_current_loop(self):
        """Return the async Redis client owned by the currently-running
        event loop, building one on that loop's first use. Test doubles
        built via ``_RateLimitStore.__new__(_RedisStore)`` (see
        tests/test_rate_limit.py) skip __init__ and assign ``_client``
        directly with no ``_url`` -- for those, there is nothing to build,
        so the assigned fake client is returned unchanged."""
        if getattr(self, "_url", None) is None:
            return self._client

        loop = asyncio.get_running_loop()
        # Locked: the ASGI loop and loop-bridge threads can both miss at once.
        with self._loop_clients_lock:
            client = self._loop_clients.get(loop)
            if client is None:
                for stale_loop in [lp for lp in self._loop_clients if lp.is_closed()]:
                    del self._loop_clients[stale_loop]
                client = self._client if self._client is not None else self._build_client()
                self._client = None
                self._loop_clients[loop] = client
        return client

    async def _guarded(self, command):
        """Run ``command(client)`` behind the circuit breaker: while it is
        open, raise _CircuitOpen immediately instead of waiting out another
        connect timeout. Covers every caller of the shared store -- the
        limiter, backend/turnstile.py, and backend/cost_meter.py's breaker."""
        is_probe = self._breaker.acquire()
        try:
            result = await command(self._client_for_current_loop())
        except Exception as exc:  # redis.exceptions.* + connection/timeout errors
            opened = self._breaker.record_failure(is_probe)
            raise _StoreUnavailable(str(exc), report=opened) from exc
        except BaseException:  # cancellation -- no verdict on the store
            self._breaker.release_probe(is_probe)
            raise
        self._breaker.record_success(is_probe)
        return result

    async def incr(self, key: str, window_seconds: int, amount: int = 1) -> int:
        async def command(client):
            if amount == 1:
                count = int(await client.incr(key))
            else:
                count = int(await client.incrby(key, amount))
            if count == amount:  # this call created the key
                await client.expire(key, window_seconds)
            return count

        return await self._guarded(command)

    async def get(self, key: str) -> str | None:
        return await self._guarded(lambda client: client.get(key))

    async def setex(self, key: str, ttl_seconds: int, value: str) -> None:
        await self._guarded(lambda client: client.setex(key, ttl_seconds, value))


RATE_LIMIT_REDIS_URL = (os.environ.get("RATE_LIMIT_REDIS_URL") or "").strip()
# Preserves the pre-unification kill switch's name and contract (used by
# tests/conftest.py and ci.yml) -- was previously scoped to Flask-Limiter's
# own `enabled` kwarg only, so it silently protected nothing on the ASGI
# /ask path it was meant to cover. Now a single switch for the one limiter.
RATELIMIT_ENABLED = env_bool("RATELIMIT_ENABLED", True)


def _build_store() -> _RateLimitStore:
    if RATE_LIMIT_REDIS_URL:
        try:
            return _RedisStore(RATE_LIMIT_REDIS_URL)
        except Exception as exc:
            logger.critical(
                "RATE_LIMIT_REDIS_URL is set but invalid (%s: %s) -- rate limiting "
                "is falling back to an in-process store. This does NOT enforce a "
                "real limit across Vercel Fluid's multiple concurrent instances. A "
                "malformed store must never crash app boot -- check the value in "
                "the Vercel dashboard (expected: rediss://default:<password>@<host>:<port>).",
                type(exc).__name__, exc,
                exc_info=True,
            )
            return _InMemoryStore()
    logger.warning(
        "RATE_LIMIT_REDIS_URL is not set -- rate limiting is falling back to "
        "an in-process store. Fine for local dev, but this does NOT enforce "
        "a real limit across Vercel Fluid's "
        "multiple concurrent instances. Do not deploy to production "
        "without RATE_LIMIT_REDIS_URL set."
    )
    return _InMemoryStore()


_store: _RateLimitStore = _build_store()


def get_shared_store() -> _RateLimitStore:
    """Expose the module-level store for reuse outside the rate limiter
    itself -- e.g. backend/cost_meter.py's
    global cost breaker caches its measurement here instead of opening a
    second Redis connection or inventing a second store abstraction."""
    return _store


def _build_key(route_class: str, client_ip: str, user_id: str | None) -> str:
    if route_class in ("llm", "account") and user_id:
        # Identity-aware for classes where an authenticated caller should
        # get a per-account bucket instead of sharing a NATed IP's bucket
        # with every other user behind it: "llm" shipped this pre-
        # unification (asgi.py's old /ask-only limiter); "account" (the
        # delete-account/data-export routes) was added per a 2026-09-02
        # audit. "webhook" (/api/webhooks/clerk) deliberately stays IP-keyed
        # -- see _ROUTE_CLASSES -- there is no caller identity to key on,
        # it's Clerk calling us, not an end user.
        return f"rl:{route_class}:user:{keyed_hash(user_id)}"
    return f"rl:{route_class}:ip:{keyed_hash(client_ip)}"


def _hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:16]


# Per-instance counters used while the shared store is unreachable: the
# fail-open classes still get a limit (per serverless instance, bounded by
# _InMemoryStore._MAX_KEYS with LRU eviction) instead of none at all.
_fallback_store = _InMemoryStore()

_no_redis_reported = False
_no_redis_lock = threading.Lock()


def _is_production() -> bool:
    return (os.environ.get("VERCEL_ENV") or "").strip().lower() == "production"


def _report_missing_redis_once() -> None:
    """Production running on the in-process store limits per instance only:
    log and capture that once per process, not per request."""
    global _no_redis_reported
    if not isinstance(_store, _InMemoryStore) or not _is_production():
        return
    with _no_redis_lock:
        if _no_redis_reported:
            return
        _no_redis_reported = True
    message = (
        "rate limiting runs on the in-process store in production "
        "(RATE_LIMIT_REDIS_URL missing or invalid): limits apply per instance only"
    )
    logger.error(message)
    try:
        _capture_backend_error("rate_limit_no_redis_in_production", RuntimeError(message), {})
    except Exception:  # reporting must never break a request
        logger.debug("could not capture the missing-Redis report", exc_info=True)


async def _fallback_allows(key: str, window_seconds: int, limit: int) -> bool:
    return await _fallback_store.incr(key, window_seconds) <= limit


# ─── Local-first counting ──────────────────────────────────────────────────
# Upstash bills every command (500K a month), so a shared store is consulted
# as little as the limit allows. Each instance admits the first limit//4
# requests of a key's window on its own, then reports them in batches. With N
# instances the worst case admitted in one window is
#     limit + (N - 1) * (limit // 4)      (1.5x the limit for N = 3)
# because no instance ever holds more than limit//4 admitted, unreported
# requests. Limits of _DIRECT_LIMIT or less, and the fail-closed class, are
# counted in the store on every request. A key found over its limit is
# remembered for the rest of its window and costs nothing more.

_DIRECT_LIMIT = 15
_MAX_LOCAL_KEYS = 8192  # LRU bound: an IP-rotating flood cannot grow memory


class _Window:
    __slots__ = ("local", "claimed", "acked", "known", "blocked")

    def __init__(self) -> None:
        self.local = 0     # requests seen by this instance
        self.claimed = 0   # of those, sent (or being sent) to the store
        self.acked = 0     # of those, confirmed by the store
        self.known = 0     # the store's count as last returned
        self.blocked = False


class _LocalWindows:
    """Per-instance view of the shared counters. threading.Lock, never held
    across an await: several event loops and threads reach the store."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.table: collections.OrderedDict[str, _Window] = collections.OrderedDict()

    def get(self, key: str) -> _Window:
        """Caller holds ``lock``."""
        window = self.table.get(key)
        if window is None:
            if len(self.table) >= _MAX_LOCAL_KEYS:
                self.table.popitem(last=False)
            window = self.table[key] = _Window()
        else:
            self.table.move_to_end(key)
        return window


async def _allow(store: _RateLimitStore, key: str, window_seconds: int, limit: int,
                 *, exact: bool = False) -> bool:
    """Count one request against ``key`` and say whether it is within
    ``limit``. Raises _StoreUnavailable when the store had to be asked and
    could not answer."""
    if not store.remote:
        return await store.incr(key, window_seconds) <= limit

    key = store.window_key(key, window_seconds)
    windows = store.__dict__.get("_windows") or store.__dict__.setdefault("_windows", _LocalWindows())
    direct = exact or limit <= _DIRECT_LIMIT
    with windows.lock:
        window = windows.get(key)
        if window.blocked:
            return False
        send, over = 1, False
        if not direct:
            window.local += 1
            free = limit // 4
            unconfirmed = window.local - window.acked
            over = window.known + unconfirmed > limit
            if not over and unconfirmed <= free and (
                    window.local <= free or window.local - window.claimed < max(1, free // 2)):
                return True
            send = window.local - window.claimed
            window.claimed = window.local
            # Set before the await so a concurrent flood sends nothing more.
            window.blocked = over

    try:
        if send == 1:
            count = await store.incr(key, window_seconds)
        else:
            count = await store.incr(key, window_seconds, send)
    except _StoreUnavailable:
        with windows.lock:
            window.claimed -= 0 if direct else send
        raise

    with windows.lock:
        if not direct:
            window.acked += send
            window.known = max(window.known, count)
        if count > limit:
            window.blocked = True
    return count <= limit and not over


def _retry_after(store: _RateLimitStore, window_seconds: int) -> int:
    if not store.remote:
        return window_seconds
    return window_seconds - int(time.time()) % window_seconds


async def _check_crawler(user_agent: str | None, path: str, client_ip: str = "") -> tuple[bool, int]:
    """Per-bot-family hourly and daily caps (backend/crawler_policy.py).
    Returns (allowed, retry_after_seconds). Browsers, /robots.txt and a down
    store are always allowed through to the ordinary per-IP check."""
    match = crawler_policy.classify(user_agent)
    if match is None or path in crawler_policy.UNCAPPED_PATHS:
        return True, 0
    family = match.family.lower()
    if match.tier is crawler_policy.SEARCH:
        # Anyone can claim to be Googlebot: a search cap is per network, so
        # an impostor elsewhere uses up only its own.
        family = f"{family}:{keyed_hash(network_prefix(client_ip), 16)}"
    now = int(time.time())
    try:
        for window, limit in ((3600, match.tier.per_hour), (_DAILY_WINDOW_SECONDS, match.tier.per_day)):
            key = f"crawler:{match.tier.name}:{family}:{window}"
            if not _store.remote:
                key = f"{key}:{now // window}"
            if not await _allow(_store, key, window, limit):
                log_mitigation("middleware", f"crawler_{match.tier.name}", _hash_key(key), path)
                return False, window - now % window
    except _StoreUnavailable:
        pass
    return True, 0


async def _check(route_class: str, client_ip: str, user_id: str | None, path: str) -> tuple[bool, int]:
    """Returns (allowed, retry_after_seconds)."""
    policy = _POLICIES[route_class]
    authenticated = bool(user_id)
    key = _build_key(route_class, client_ip, user_id)
    per_minute_limit = (
        policy.authenticated_max_requests
        if authenticated and policy.authenticated_max_requests is not None
        else policy.max_requests
    )

    _report_missing_redis_once()
    store = _store
    exact = not policy.fail_open
    try:
        if not await _allow(store, key, policy.window_seconds, per_minute_limit, exact=exact):
            log_mitigation("middleware", route_class, _hash_key(key), path)
            return False, _retry_after(store, policy.window_seconds)

        if authenticated and policy.daily_max_requests is not None:
            # On a shared store the window number makes this a UTC-day count.
            daily_key = f"{key}:daily"
            if not await _allow(store, daily_key, _DAILY_WINDOW_SECONDS,
                                policy.daily_max_requests, exact=exact):
                log_mitigation("middleware", route_class, _hash_key(daily_key), path)
                return False, _retry_after(store, _DAILY_WINDOW_SECONDS)

        return True, policy.window_seconds
    except _StoreUnavailable as exc:
        # Applies the class's posture either way; only the failure that
        # opened the store's circuit breaker is logged/captured, once per
        # cooldown window rather than once per request.
        # A fail-open class is not unlimited while Redis is down: this
        # instance's own counter still applies.
        allowed = policy.fail_open
        if policy.fail_open:
            allowed = await _fallback_allows(key, policy.window_seconds, per_minute_limit)
        if not exc.report:
            return allowed, policy.window_seconds
        key_hash = _hash_key(key)
        logger.error(
            "rate_limit_store_unavailable class=%s key_hash=%s fail_open=%s",
            route_class, key_hash, policy.fail_open,
        )
        await asyncio.to_thread(
            _capture_backend_error,
            "rate_limit_store_unavailable",
            exc,
            {"class": route_class, "key_hash": key_hash, "fail_open": str(policy.fail_open)},
        )
        return allowed, policy.window_seconds


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Installed on asgi.fastapi_app (see asgi.py) -- the single point of
    rate-limit enforcement for both native FastAPI routes and every Flask
    route reached through the WSGIMiddleware mount underneath.
    """

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not RATELIMIT_ENABLED or is_exempt(path):
            return await call_next(request)

        client_ip = _resolve_client_ip(
            request.headers,
            remote_addr=(request.client.host if request.client else None),
        )
        crawler_ok, crawler_retry = await _check_crawler(
            request.headers.get("user-agent"), path, client_ip)
        if not crawler_ok:
            return PlainTextResponse(
                "Crawl limit reached. See /robots.txt.",
                status_code=429,
                headers={"Retry-After": str(crawler_retry), "Cache-Control": "no-store"},
            )

        route_class = classify_route(path)
        user_id = None
        if route_class in ("llm", "account"):
            # Off the event loop: a cold or unknown-kid JWKS lookup is a
            # blocking HTTP fetch (audit F5).
            user_id = await asyncio.to_thread(
                extract_user_id_from_bearer_value, request.headers.get("authorization"))

        allowed, retry_after = await _check(route_class, client_ip, user_id, path)
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={
                    "error": "Rate limit exceeded. Please wait before sending another request.",
                    "code": "rate_limited",
                },
                headers={"Retry-After": str(retry_after)},
            )

        return await call_next(request)
