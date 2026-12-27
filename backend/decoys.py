"""
Decoy addresses for scanners (off unless DECOYS_ENABLED; docs/SECURITY.md).

A scripted request for an address the site does not use but probes ask for
(ENTRANCES) is answered here, ahead of the rate limiter, with an access-code
page (or JSON) naming a ticketed address. Submitting that form leads into
static pages the CDN serves without running the function
(backend/decoy_pages.py). Only the entrance and the ticketed address reach
this module.

A person is left alone: a browser page visit or a named crawler gets, on every
one of these addresses, exactly what it got before this module existed.

It records and, past a threshold, sends one alert. It never blocks anyone, reads
a request body, sets a cookie or grants anything: a ticket only says "this
address came from an entrance".
"""

from __future__ import annotations

import asyncio
import base64
import collections
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import struct
import threading
import time
from typing import cast

from starlette.datastructures import Headers

from backend import crawler_policy, decoy_pages, logging_setup, rate_limit
from backend.helpers import SECURITY_RESPONSE_HEADERS, _resolve_client_ip
from backend.ip_hash import keyed_hash
from backend.utils.env import env_bool

logger = logging.getLogger(__name__)

# Addresses that answer with a believable JSON body, and the status they use.
_JSON_STATUS = {"/graphql": 401, "/api/export": 401, "/api/v1/users": 401,
                "/config.json": 200, "/actuator/env": 200}
JSON_ENTRANCES = frozenset(_JSON_STATUS)
_GENERIC = frozenset({"/login", "/admin", "/administrator"})
# Exact paths (an optional trailing slash aside). Every one is checked against
# both route tables by tests/test_decoys.py.
ENTRANCES = JSON_ENTRANCES | _GENERIC | frozenset({
    "/old-admin", "/backup", "/backups", "/export", "/wp-login.php",
    "/.env.local", "/db-backup", "/server-status",
})

_TICKETED = re.compile(
    "(" + "|".join(re.escape(p) for p in sorted(ENTRANCES)) + r")/([A-Za-z0-9_-]{32})/?")

TICKET_SECONDS = 7 * 86400
# Recorded hits a day. At two store commands each that is at most ~60K a month,
# about an eighth of the Upstash free allowance rate limiting shares.
DAILY_CAP = 1000
_ALERTS_PER_DAY = 20
_LOG_KEEP = 1000
_LOG_SECONDS = 30 * 86400
_STATE_SECONDS = 6 * 3600
_SWITCH_SECONDS = 60
# Recording holds the function after the answer has gone, so it is cut short.
_RECORD_SECONDS = 1.0
_FLAG_SCORE = 8

_LOG_KEY = "eff:log"
CLOSED_KEY = "eff:closed"

# One command each on the shared store. The first counts the hit against the
# day's cap and reads the three score states; the second writes them back with
# the record and decides whether this is the client's one alert of the day.
READ_SCRIPT = """
local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('EXPIRE', KEYS[1], 172800) end
if n > tonumber(ARGV[1]) then return {n} end
return {n, redis.call('GET', KEYS[2]) or '', redis.call('GET', KEYS[3]) or '', redis.call('GET', KEYS[4]) or ''}
"""
WRITE_SCRIPT = """
for i = 1, 3 do redis.call('SET', KEYS[i], ARGV[i], 'EX', ARGV[5]) end
redis.call('ZADD', KEYS[4], ARGV[10], ARGV[4])
redis.call('ZREMRANGEBYSCORE', KEYS[4], '-inf', tonumber(ARGV[10]) - tonumber(ARGV[7]))
redis.call('ZREMRANGEBYRANK', KEYS[4], 0, -tonumber(ARGV[6]) - 1)
redis.call('EXPIRE', KEYS[4], ARGV[7])
if ARGV[8] == '1' and redis.call('SET', KEYS[5], '1', 'EX', 86400, 'NX') then
  local sent = redis.call('INCR', KEYS[6])
  if sent == 1 then redis.call('EXPIRE', KEYS[6], 172800) end
  if sent <= tonumber(ARGV[9]) then return 1 end
end
return 0
"""


class _Memory:
    """What this instance knows: the whole picture without Redis, and the
    local caps with it. Bounded everywhere."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.log: collections.deque = collections.deque(maxlen=_LOG_KEEP)
        self.states: collections.OrderedDict[str, str] = collections.OrderedDict()
        self.day = 0
        self.recorded = 0
        self.full = False  # the shared day cap is reached: stop asking
        self.alerted: set[str] = set()
        self.slow_until = 0.0  # the shared store was too slow to record in
        self.closed = False
        self.closed_checked = float("-inf")

    def roll(self, day: int) -> None:
        if day != self.day:
            self.day, self.recorded, self.full = day, 0, False
            self.alerted = set()


_memory = _Memory()


def reset() -> None:
    """A fresh instance (tests)."""
    global _memory
    _memory = _Memory()


# ── tickets ────────────────────────────────────────────────────────────────

def _sign(payload: bytes) -> bytes:
    key = decoy_pages.derive("decoys-v1 ticket")
    assert key is not None, "tickets need a usable secret"
    return hmac.new(key, payload, hashlib.sha256).digest()[:12]


def mint_ticket(fingerprint: str) -> tuple[str, str]:
    """(ticket, its nonce). 24 bytes, 32 url-safe characters."""
    nonce = secrets.token_bytes(5)
    payload = struct.pack(">I", int(time.time())) + nonce + bytes.fromhex(fingerprint)[:3]
    return base64.urlsafe_b64encode(payload + _sign(payload)).decode(), nonce.hex()


def read_ticket(ticket: str) -> str | None:
    """The nonce of a genuine, unexpired ticket. The caller's address plays no
    part, so a client rotating addresses is still one ticket."""
    try:
        raw = base64.urlsafe_b64decode(ticket)
    except ValueError:
        return None
    if len(raw) != 24 or not hmac.compare_digest(raw[12:], _sign(raw[:12])):
        return None
    age = time.time() - struct.unpack(">I", raw[:4])[0]
    return raw[4:9].hex() if -60 <= age <= TICKET_SECONDS else None


# ── what a request is ──────────────────────────────────────────────────────

def match(path: str, method: str):
    """("entrance", base) / ("ticket", base, ticket) / None."""
    if method not in ("GET", "HEAD", "POST"):
        return None
    base = path[:-1] if path.endswith("/") else path
    if base in ENTRANCES:
        return "entrance", base
    found = _TICKETED.fullmatch(path)
    return ("ticket", found[1], found[2]) if found else None


# Nothing a stranger typed is stored, alerted or shown: a password can be put in
# any header. What is kept is picked out of these fixed lists, and the rest of a
# user agent is only a keyed hash.
_AGENTS = ("Mozilla", "Chrome", "Firefox", "Safari", "Edg", "curl", "Wget", "python-requests",
           "python-httpx", "aiohttp", "Go-http-client", "Java", "okhttp", "Nikto", "sqlmap", "Nmap",
           "masscan", "zgrab", "Nuclei", "gobuster")
_TYPES = ("text/html", "application/json", "application/xml", "text/plain", "*/*")
_LANGUAGES = frozenset("en he es ru fr de ar pt it nl pl uk tr zh ja ko".split())
_FETCH_VALUES = frozenset("navigate cors no-cors same-origin same-site cross-site none document empty ?1".split())


def _agent_label(agent: str) -> str:
    if not agent:
        return "none"
    head = agent[:400].lower()
    names = [name for name in _AGENTS if name.lower() in head]
    return f"{'+'.join(names) or 'other'} #{keyed_hash(agent[:400], 8)}"


def _kept(headers: Headers) -> dict:
    kept = {}
    if "accept" in headers:
        accept = headers["accept"][:200]
        kept["accept"] = ",".join(t for t in _TYPES if t in accept) or "other"
    if "accept-language" in headers:
        tags = (part.strip()[:2].lower() for part in headers["accept-language"][:100].split(","))
        kept["accept-language"] = ",".join(dict.fromkeys(t for t in tags if t in _LANGUAGES)) or "other"
    for name in ("sec-fetch-dest", "sec-fetch-mode", "sec-fetch-site", "sec-fetch-user"):
        if name in headers:
            kept[name] = headers[name] if headers[name] in _FETCH_VALUES else "other"
    if "sec-ch-ua" in headers:
        kept["sec-ch-ua"] = "present"
    return kept


def _short_network(address: str) -> str:
    try:
        ip = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return ""
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return str(ipaddress.ip_network((ip, 24 if ip.version == 4 else 48), strict=False))


def _crawler_family(agent: str) -> str:
    """The named crawler this user agent claims to be, or ""."""
    found = crawler_policy.classify(agent)
    return found.family if found and found.tier is not crawler_policy.OTHER_BOT else ""


def _is_visitor(scope) -> bool:
    """A browser opening a page, or a named crawler."""
    headers = Headers(scope=scope)
    if headers.get("sec-fetch-mode") == "navigate":
        return True
    if "text/html" in headers.get("accept", "") and headers.get("accept-language"):
        return True
    return bool(_crawler_family(headers.get("user-agent", "")))


def _caller(scope) -> dict:
    headers = Headers(scope=scope)
    client = scope.get("client")
    address = _resolve_client_ip(headers, remote_addr=client[0] if client else None)
    agent = headers.get("user-agent", "")
    fingerprint = keyed_hash("|".join(
        (agent[:200], headers.get("accept", "")[:100], headers.get("accept-language", "")[:100])), 12)
    return {
        "ip": keyed_hash(address, 16),
        "net": _short_network(address),
        "ua": _agent_label(agent),
        "headers": _kept(headers),
        "fingerprint": fingerprint,
        "scripted": not (agent and "accept-language" in headers and "sec-fetch-mode" in headers),
    }


# ── scoring ────────────────────────────────────────────────────────────────

def _load(raw: str) -> dict:
    try:
        state = json.loads(raw) if raw else {}
    except ValueError:
        state = {}
    return state if isinstance(state, dict) else {}


def _score(state: dict, now: float, path: str, weight: int, form: bool, extra: dict) -> dict:
    """The client's state after this hit. The score halves about every hour."""
    score = state.get("s", 0) * 0.5 ** (max(0.0, now - state.get("t", now)) / 3600)
    paths = list(state.get("p", []))
    score += weight
    if path and path not in paths and len(paths) < 12:
        score += 2 if paths else 0
        paths.append(path)
    if form:
        score += 5
    done = dict(state.get("x", {}))
    for name, applies in extra.items():  # each +1 at most once per client
        if applies and not done.get(name):
            done[name] = 1
            score += 1
    return {"s": round(score, 3), "t": round(now, 1), "p": paths, "f": bool(state.get("f") or form), "x": done}


def _over(state: dict) -> bool:
    # Rounded: two probes a few seconds apart have already decayed a hair.
    return round(state["s"]) >= _FLAG_SCORE and (len(state["p"]) >= 2 or state["f"])


async def _record(scope, kind: str, base: str, nonce: str) -> tuple | None:
    """Stores and scores one hit. Returns the alert to send, if it earned one."""
    now = time.time()
    day = int(now // 86400)
    memory = _memory
    with memory.lock:
        memory.roll(day)
        if memory.full or memory.recorded >= DAILY_CAP:
            return None
        memory.recorded += 1

    caller = _caller(scope)
    keys = [f"eff:c:t:{nonce}", f"eff:c:i:{caller['ip']}",
            f"eff:c:n:{keyed_hash(caller['net'] + '|' + caller['fingerprint'], 16)}"]
    store = rate_limit.get_shared_store()
    remote = store.remote and now >= memory.slow_until
    raw = ["", "", ""]
    if remote:
        try:
            reply = await cast("rate_limit._RedisStore", store)._guarded(
                lambda c: c.eval(READ_SCRIPT, 4, f"eff:n:{day}", *keys, DAILY_CAP))
        except rate_limit._StoreUnavailable:
            remote = False
        else:
            if int(reply[0]) > DAILY_CAP:
                memory.full = True
                return None
            raw = list(reply[1:])
    if not remote:
        with memory.lock:
            raw = [memory.states.get(k, "") for k in keys]

    by_ticket, by_ip = _load(raw[0]), _load(raw[1])
    others = _load(raw[2]).get("ips", [])
    neighbours = any(ip != caller["ip"] for ip in others)
    others = (others if caller["ip"] in others else [*others, caller["ip"]])[-8:]

    form = kind == "form"
    weight = 0 if form else (1 if base in _GENERIC else 3)
    path = "" if form else base
    extra = {"scripted": caller["scripted"], "neighbours": neighbours}
    by_ticket = _score(by_ticket, now, path, weight, form, extra)
    by_ip = _score(by_ip, now, path, weight, form, extra)

    # The address is the steadier name for a client; the ticket catches one
    # that changes address.
    who = None
    if _over(by_ip):
        who = f"ip:{caller['ip']}"
    elif _over(by_ticket):
        who = f"ticket:{nonce}"
    record = {
        "t": int(now), "kind": kind, "path": base, "method": scope["method"],
        "ip": caller["ip"], "net": caller["net"], "ua": caller["ua"], "headers": caller["headers"],
        "nonce": nonce,
        "score": max(by_ip["s"], by_ticket["s"]), "flag": bool(who), "n": secrets.token_hex(3),
    }
    line = json.dumps(record, separators=(",", ":"))[:2000]
    states = [json.dumps(by_ticket), json.dumps(by_ip), json.dumps({"ips": others})]

    send = 0
    if remote:
        try:
            send = await cast("rate_limit._RedisStore", store)._guarded(lambda c: c.eval(
                WRITE_SCRIPT, 6, *keys, _LOG_KEY, f"eff:a:{who}", f"eff:alerts:{day}",
                *states, line, _STATE_SECONDS, _LOG_KEEP, _LOG_SECONDS, int(bool(who)),
                _ALERTS_PER_DAY, now))
        except rate_limit._StoreUnavailable:
            remote = False
    if not remote:
        with memory.lock:
            for key, state in zip(keys, states):
                memory.states[key] = state
                memory.states.move_to_end(key)
            while len(memory.states) > 3 * _LOG_KEEP:
                memory.states.popitem(last=False)
            memory.log.appendleft(line)
            if who and who not in memory.alerted and len(memory.alerted) < _ALERTS_PER_DAY:
                memory.alerted.add(who)
                send = 1

    if not (send and who):
        return None
    paths = ", ".join(by_ip["p"] if who.startswith("ip:") else by_ticket["p"])
    return ("address_probing_flagged",
            f"A client from {caller['net'] or 'an unknown network'} is probing unused addresses. "
            "See /admin/security.",
            {"paths": paths, "score": record["score"], "agent": caller["ua"]})


async def _record_quietly(scope, kind: str, base: str, nonce: str) -> None:
    try:
        try:
            alert = await asyncio.wait_for(_record(scope, kind, base, nonce), _RECORD_SECONDS)
        except asyncio.TimeoutError:
            _memory.slow_until = time.time() + 60  # this instance records locally for a while
            return
        if alert:  # at most a few a day, so not under the time limit
            await asyncio.to_thread(logging_setup._capture_backend_error, *alert)
    except Exception:  # recording must never turn into an error for anyone
        logger.warning("probe_record_failed", exc_info=True)


# ── switch ────────────────────────────────────────────────────────────────────

async def is_closed() -> bool:
    """The admin switch, read from the store at most once a minute."""
    memory = _memory
    now = time.time()
    if now - memory.closed_checked >= _SWITCH_SECONDS:
        memory.closed_checked = now
        try:
            memory.closed = await rate_limit.get_shared_store().get(CLOSED_KEY) == "1"
        except rate_limit._StoreUnavailable:
            pass  # keep the last answer
    return memory.closed


async def set_open(is_open: bool) -> None:
    await rate_limit.get_shared_store().setex(CLOSED_KEY, 10 * 365 * 86400, "0" if is_open else "1")
    _memory.closed, _memory.closed_checked = not is_open, time.time()


def switched_on() -> bool:
    """The env flag, read on every call: the master over the admin switch."""
    return env_bool("DECOYS_ENABLED", False)


_HTML = "text/html; charset=utf-8"


# ── answers ────────────────────────────────────────────────────────────────

async def _answer(send, status: int, body: bytes = b"", content_type: str = "text/plain; charset=utf-8",
                  location: str = "", head: bool = False) -> None:
    headers = {**SECURITY_RESPONSE_HEADERS, "Content-Type": content_type, "Content-Length": str(len(body)),
               "X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"}
    if location:
        headers["Location"] = location
    await send({"type": "http.response.start", "status": status,
                "headers": [(k.lower().encode(), v.encode("latin-1")) for k, v in headers.items()]})
    await send({"type": "http.response.body", "body": b"" if head else body})


def _json_body(base: str, link: str) -> bytes:
    if base == "/graphql":
        data: dict = {"errors": [{"message": "Sign in required", "extensions": {"signIn": link}}]}
    elif base == "/config.json":
        data = {"environment": "production", "adminUrl": link, "features": {"exports": True, "audit": True}}
    elif base == "/actuator/env":
        data = {"activeProfiles": ["production"], "_links": {"console": {"href": link}}}
    else:
        data = {"error": "sign_in_required", "signIn": link}
    return json.dumps(data).encode()


class DecoyMiddleware:
    """Pure ASGI, so it never reads a body it does not pass on. Everything that
    is not one of its own addresses goes straight through."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        found = None
        if scope["type"] == "http" and switched_on() and decoy_pages.secret() is not None:
            found = match(scope["path"], scope["method"])
        if found and _is_visitor(scope):
            found = None
        nonce = ""
        if found and found[0] == "ticket":
            nonce = read_ticket(found[2]) or ""
            if not nonce:  # forged, altered or expired: today's answer
                found = None
        if not found or await is_closed():
            await self.app(scope, receive, send)
        elif found[0] == "entrance":
            await self._entrance(scope, send, found[1])
        else:
            await self._ticketed(scope, send, found[1], found[2], nonce)

    async def _entrance(self, scope, send, base):
        ticket, nonce = mint_ticket(_caller(scope)["fingerprint"])
        link = f"{base}/{ticket}"
        head = scope["method"] == "HEAD"
        if base in JSON_ENTRANCES:
            await _answer(send, _JSON_STATUS[base], _json_body(base, link), "application/json", head=head)
        else:
            await _answer(send, 200, decoy_pages.login_page(link), _HTML, head=head)
        await _record_quietly(scope, "entrance", base, nonce)

    async def _ticketed(self, scope, send, base, ticket, nonce):
        if scope["method"] != "POST":
            await _answer(send, 200, decoy_pages.login_page(f"{base}/{ticket}"), _HTML,
                          head=scope["method"] == "HEAD")
            return
        # The body is never received: nothing typed here is read or kept.
        variant = int(nonce, 16) % decoy_pages.VARIANTS
        await _answer(send, 303, location=f"/static/r/welcome-{variant}.html")
        await _record_quietly(scope, "form", base, nonce)


# ── the admin page's data ──────────────────────────────────────────────────

async def digest() -> dict:
    """For /admin/security: newest hits first, and the clients flagged."""
    now = time.time()
    day = int(now // 86400)
    store = rate_limit.get_shared_store()
    lines, today, shared = [], 0, store.remote
    if shared:
        try:
            lines = await cast("rate_limit._RedisStore", store)._guarded(lambda c: c.zrevrange(_LOG_KEY, 0, _LOG_KEEP - 1))
            today = min(int(await store.get(f"eff:n:{day}") or 0), DAILY_CAP)
        except rate_limit._StoreUnavailable:
            shared = False
    if not shared:
        with _memory.lock:
            _memory.roll(day)
            lines, today = list(_memory.log), _memory.recorded

    hits = [hit for hit in map(_load, lines) if hit.get("t", 0) >= now - _LOG_SECONDS]
    flagged: dict[str, dict] = {}
    for hit in hits:
        if hit.get("flag"):
            entry = flagged.setdefault(hit["ip"], {**{k: hit[k] for k in ("t", "net", "ua", "score")}, "hits": 0})
            entry["hits"] += 1
            entry["score"] = max(entry["score"], hit["score"])
    _memory.closed_checked = float("-inf")  # the admin wants the current value
    return {
        "enabled": decoy_pages.enabled(),
        "open": not await is_closed(),
        "shared": shared,
        "today": today,
        "daily_cap": DAILY_CAP,
        "flagged": list(flagged.values()),
        "hits": hits,
    }
