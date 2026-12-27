"""
Devtools / diagnostics blueprint for Sh'elah.

Stats, health, reliability, and debugging routes extracted verbatim from
``app.py`` (Stage 2 blueprint split). Logic is unchanged; only the route
decorator target moved from ``@app.route`` to ``@routes_devtools.route`` and the
shared helpers/constants are now imported from ``app`` and ``backend``.
"""

import asyncio
import functools
import hmac
import json
import os
import time
from typing import Any

from flask import Blueprint, abort, jsonify, make_response, render_template, request, g

from backend import cost_meter, decoys, rate_limit
from backend.auth import CLERK_ENFORCE_AUTH, maybe_require_clerk_auth, require_admin, require_clerk_auth
from backend.helpers import _is_same_origin_request, _json_object_body
from backend.ip_hash import keyed_hash
from backend.logging_setup import hash_user_id

from app import (
    app,
    DEVTOOLS_STATS,
    CLERK_PUBLISHABLE_KEY,
    CLERK_JWT_ISSUER,
    SUPABASE_URL,
    SUPABASE_SECRET_KEY,
    SUPABASE_PUBLISHABLE_KEY,
    SUPABASE_PREFS_TABLE,
    SUPABASE_USER_MEMORIES_TABLE,
    SUPABASE_STUDY_BOOKMARKS_TABLE,
    SUPABASE_ASK_HISTORY_TABLE,
    SUPABASE_ANSWER_FEEDBACK_TABLE,
    STRICT_SUPABASE_RLS,
    api_health,
    _get_supabase_client,
    _get_request_supabase_client,
    _extract_supabase_access_token,
    _get_request_user_id,
    _extract_client_ip,
)
from backend.logging_setup import _capture_backend_error

routes_devtools = Blueprint("devtools", __name__)


@routes_devtools.route("/api/stack/health")
@require_clerk_auth
@require_admin
def stack_health():
    """Return runtime readiness for Bento stack components.

    Auth-gated (security audit P2): reveals rate-limit thresholds and
    Clerk/Supabase configuration state — unauthenticated reconnaissance
    value with no legitimate anonymous caller (not used by any frontend
    feature; scripts/verify_integrations.py, its one caller, treats a 401
    here as "the app is up and correctly protecting this route").
    """
    supabase_ready = bool(_get_supabase_client())
    # Reports the one real enforcement point (backend.rate_limit.RateLimitMiddleware).
    # This endpoint used to report Flask-Limiter's own numbers, which stopped
    # being the limiter actually enforcing production /ask traffic once asgi.py
    # grew its own independent one, so an operator reading it got a
    # confidently wrong answer.
    return jsonify({
        "flask": True,
        "vercel": True,
        "security": {
            "limiter_enabled": rate_limit.RATELIMIT_ENABLED,
            "limiter_store": "redis" if rate_limit.RATE_LIMIT_REDIS_URL else "in-memory (KNOWN GAP outside single-instance dev)",
            "policy": {
                cls: {"window_seconds": p.window_seconds, "max_requests": p.max_requests, "fail_open": p.fail_open}
                for cls, p in rate_limit._POLICIES.items()
            },
            "cost_breaker": (
                {"configured": True}
                if cost_meter._daily_budget_usd() > 0
                else {
                    "configured": False,
                    "note": "DAILY_BUDGET_USD unset -- global cost breaker and "
                    "budget-check cron are no-ops",
                }
            ),
        },
        "clerk": {
            "configured": bool(CLERK_PUBLISHABLE_KEY and CLERK_JWT_ISSUER),
            "enforced": CLERK_ENFORCE_AUTH,
        },
        "supabase": {
            "configured": bool(SUPABASE_URL and SUPABASE_SECRET_KEY),
            "publishable_configured": bool(SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY),
            "ready": supabase_ready,
            "prefs_table": SUPABASE_PREFS_TABLE,
        },
        "calendar": {
            "pyluach": True,
            "zmanim": True,
        },
        "external_apis": api_health.status_summary(),
        "reliability": DEVTOOLS_STATS,
    })


_FEEDBACK_DIGEST_DEFAULT_LIMIT = 50
_FEEDBACK_DIGEST_MAX_LIMIT = 200


def _feedback_digest_limit(raw):
    """Row limit for the feedback digest: the default for a missing, empty,
    non-numeric or non-positive value (a bad query string must not become a
    500), otherwise capped at _FEEDBACK_DIGEST_MAX_LIMIT."""
    try:
        requested = int(raw)
    except (TypeError, ValueError):
        return _FEEDBACK_DIGEST_DEFAULT_LIMIT
    if requested < 1:
        return _FEEDBACK_DIGEST_DEFAULT_LIMIT
    return min(requested, _FEEDBACK_DIGEST_MAX_LIMIT)


@routes_devtools.route("/admin/feedback", methods=["GET"])
def admin_feedback_page():
    """The feedback digest as a page. It holds no data itself: its script signs
    in with Clerk and calls the API with a Bearer header (a browser address-bar
    visit to the API cannot send one). Access is decided by the API, not here."""
    response = make_response(
        render_template(
            "admin_feedback.html",
            clerk_publishable_key=CLERK_PUBLISHABLE_KEY,
            clerk_enforce_auth=CLERK_ENFORCE_AUTH,
        )
    )
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "no-store"
    return response


def _only_when_on(view):
    """With the layer off these addresses do not exist, as before it."""
    @functools.wraps(view)
    def guarded(*args, **kwargs):
        if not decoys.switched_on():
            abort(404)
        return view(*args, **kwargs)
    return guarded


@routes_devtools.route("/admin/security", methods=["GET"])
@_only_when_on
def admin_security_page():
    """Probes of unused addresses (backend/decoys.py). A data-free shell, like
    /admin/feedback: the two APIs below decide access."""
    response = make_response(render_template(
        "admin_security.html",
        clerk_publishable_key=CLERK_PUBLISHABLE_KEY,
        clerk_enforce_auth=CLERK_ENFORCE_AUTH,
    ))
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "no-store"
    return response


@routes_devtools.route("/api/devtools/security-digest", methods=["GET"])
@_only_when_on
@require_clerk_auth
@require_admin
def security_digest():
    return jsonify(asyncio.run(decoys.digest()))


@routes_devtools.route("/api/devtools/security-switch", methods=["POST"])
@_only_when_on
@require_clerk_auth
@require_admin
def security_switch():
    """Closes or reopens the entrances. DECOYS_ENABLED stays the master."""
    is_open = _json_object_body().get("open")
    if not isinstance(is_open, bool):
        return jsonify({"error": "open must be true or false"}), 400
    try:
        asyncio.run(decoys.set_open(is_open))
    except rate_limit._StoreUnavailable:
        return jsonify({"error": "The shared store is unavailable"}), 503
    return jsonify({"open": is_open})


@routes_devtools.route("/api/devtools/feedback-digest", methods=["GET"])
@require_clerk_auth
@require_admin
def feedback_digest():
    """Recent answer-feedback rows, newest first.

    Two reads, each capped at ``limit``: what readers submitted (ratings and
    comment-only rows) and the AI's own one-line notes on its answers
    (verdict "ai_note", backend/ai_notes.py). They are fetched apart because
    the notes outnumber ratings by a lot -- one query would let them push every
    reader comment past the cap. Each row carries ``source`` ("reader"/"ai")
    once the AI-notes migration has run; the verdict is the reliable marker
    either way, and the helpful / not_helpful counts come from readers' rows
    only.

    Auth-gated like /api/stack/health: feedback comments are free-text
    supplied by readers (sanitized, but not meant for public display), so
    this has no legitimate anonymous caller.
    """
    limit = _feedback_digest_limit(request.args.get("limit"))
    supabase = _get_supabase_client()
    if not supabase:
        return jsonify({"error": "Supabase not configured"}), 503

    try:
        reader_rows = (
            supabase.table(SUPABASE_ANSWER_FEEDBACK_TABLE)
            .select("*")
            .neq("verdict", "ai_note")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        ).data or []
        ai_rows = (
            supabase.table(SUPABASE_ANSWER_FEEDBACK_TABLE)
            .select("*")
            .eq("verdict", "ai_note")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        ).data or []
    except Exception as e:
        _capture_backend_error("feedback_digest_query_failed", e, {})
        return jsonify({"error": "Could not load feedback"}), 500

    rows = sorted(
        [*reader_rows, *ai_rows],
        key=lambda r: str(r.get("created_at") or ""),
        reverse=True,
    )
    return jsonify({
        "count": len(rows),
        "helpful": sum(1 for r in reader_rows if r.get("verdict") == "helpful"),
        "not_helpful": sum(1 for r in reader_rows if r.get("verdict") == "not_helpful"),
        "comments": sum(1 for r in reader_rows if r.get("verdict") == "comment"),
        "ai_notes": len(ai_rows),
        "rows": rows,
    })


@routes_devtools.route("/api/devtools/heartbeat")
def devtools_heartbeat():
    """Low-noise diagnostics endpoint for inspector/devtools mode.

    Deliberately public/unauthenticated (security audit P2 note): unlike
    the other devtools/* routes, this one backs a real user-facing feature
    (templates/index.html's hidden devtools-inspector panel — Alt+Shift+I
    or shift-double-click the brand logo — reachable by any site visitor,
    not just logged-in ones). Configuration-presence booleans (is Clerk/
    Supabase configured) are computed for the internal `ok` rollup but
    deliberately excluded from the response body so this doesn't leak
    deployment configuration to an unauthenticated caller the way
    /api/stack/health used to.
    """
    started = time.time()

    checks: dict[str, Any] = {
        "clerk_configured": bool(CLERK_PUBLISHABLE_KEY and CLERK_JWT_ISSUER),
        "supabase_service_ready": bool(_get_supabase_client()),
        "supabase_publishable_ready": bool(SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY),
    }

    from backend.sefaria_library import get_popular_texts
    popular_started = time.time()
    popular = get_popular_texts()
    checks["library_popular_ready"] = bool(popular)
    checks["library_popular_ms"] = int((time.time() - popular_started) * 1000)

    ok = all(v for k, v in checks.items() if not k.endswith("_ms"))
    public_checks = {
        "library_popular_ready": checks["library_popular_ready"],
        "library_popular_ms": checks["library_popular_ms"],
    }

    return jsonify({
        "ok": ok,
        "ts": int(time.time()),
        "elapsed_ms": int((time.time() - started) * 1000),
        "checks": public_checks,
        "stats": DEVTOOLS_STATS,
    })


@routes_devtools.route("/api/devtools/reliability")
@require_clerk_auth
@require_admin
def devtools_reliability():
    """Auth-gated (security audit P2): not called by any frontend feature
    (the public devtools-inspector panel uses /api/devtools/heartbeat
    instead), so gating here is zero-regression."""
    return jsonify({
        "stats": DEVTOOLS_STATS,
        "ts": int(time.time()),
    })


# Which tables an owner-scoped RLS policy
# actually governs today. ask_history is deliberately excluded -- its
# policy was dropped 2026-08-31: routes_user.py's history
# endpoints only ever read it through the service-role client, so a
# per-user policy on it was dead weight, not a real second gate.
_RLS_OBSERVED_TABLES = {
    "user_preferences": lambda: SUPABASE_PREFS_TABLE,
    "user_memories": lambda: SUPABASE_USER_MEMORIES_TABLE,
    "study_bookmarks": lambda: SUPABASE_STUDY_BOOKMARKS_TABLE,
}


def _observe_rls_row_counts(user_id):
    """Compare a user-scoped-client row count against a service-role-client
    row count for the CALLER'S OWN rows, on each RLS-relevant table.

    This is the observed result of a real user-scoped query, not just policy
    presence. It catches a specific silent failure: if auth.uid() doesn't resolve,
    every RLS policy evaluates false and the user-scoped client returns
    zero rows for a user who actually has data -- not an error, not a 403,
    just an empty result indistinguishable from "no data yet" until you
    compare it against the service-role client's ground truth, which is
    exactly what this does. It does NOT test cross-user isolation (does
    RLS block OTHER users' rows) -- that needs a second real test user's
    token, which this endpoint (bound to the single caller's own session)
    can't produce; that half is scripts/verify_rls.py's job.
    """
    service_client = _get_supabase_client()
    scoped_client = _get_request_supabase_client()
    observed = {}
    for key, table_name_fn in _RLS_OBSERVED_TABLES.items():
        table_name = table_name_fn()
        if not service_client or not scoped_client:
            observed[key] = {"observed": False, "reason": "client_unavailable"}
            continue
        try:
            service_count = (
                service_client.table(table_name)
                .select("user_id", count="exact")
                .eq("user_id", user_id)
                .limit(1)
                .execute()
            ).count or 0
            scoped_count = (
                scoped_client.table(table_name)
                .select("user_id", count="exact")
                .eq("user_id", user_id)
                .limit(1)
                .execute()
            ).count or 0
            observed[key] = {
                "observed": True,
                "service_role_count": service_count,
                "user_scoped_count": scoped_count,
                "matches": service_count == scoped_count,
            }
        except Exception as e:
            _capture_backend_error(
                "rls_audit_observed_query_failed", e, {"table": table_name})
            observed[key] = {"observed": False, "reason": "query_failed"}
    return observed


@routes_devtools.route("/api/devtools/rls-audit")
@require_clerk_auth
@require_admin
def devtools_rls_audit():
    """Surface security posture for user-scoped Supabase table access.

    Auth-gated (security audit P2): this endpoint's whole purpose is
    introspecting the *caller's own* auth/RLS posture, so requiring the
    caller to actually be authenticated to see "am I authenticated" both
    matches the audit's fix and removes the unauthenticated-recon concern
    (RLS strict-mode flag, whether a Supabase token was present) entirely.
    """
    has_supabase_token = bool(_extract_supabase_access_token())
    user_id = _get_request_user_id()
    # Only attempt the observed-query comparison when
    # there's a real signed-in caller with a Supabase-bearing token -- an
    # anonymous or tokenless request has no "own rows" to compare.
    observed = _observe_rls_row_counts(
        user_id) if (has_supabase_token and user_id) else {}
    return jsonify({
        "strict_rls": STRICT_SUPABASE_RLS,
        "tables": {
            "user_preferences": SUPABASE_PREFS_TABLE,
            "user_memories": SUPABASE_USER_MEMORIES_TABLE,
            "study_bookmarks": SUPABASE_STUDY_BOOKMARKS_TABLE,
            # Service-role-only by design (since 2026-08-31)
            # -- no RLS policy governs this table's access anymore; listed
            # here for completeness, not as an RLS-coverage gap.
            "ask_history": SUPABASE_ASK_HISTORY_TABLE,
        },
        "user": {
            "authenticated": bool(user_id),
            "user_id": user_id or None,
        },
        "auth": {
            "supabase_access_token_present": has_supabase_token,
            "request_scoped_client_ready": bool(_get_request_supabase_client()),
        },
        "observed": observed,
        "requirement": "RLS policies should use auth.uid() = user_id for user tables.",
        "ts": int(time.time()),
    })


# Unauthenticated, unrate-limited, and (until this
# hardening) forwarding an attacker-controlled 8 KB stack straight to
# Sentry — ~5,000 forged POSTs blind error monitoring for the rest of the
# free-tier month. Cap kept well below the old 8000-char ceiling.
_CLIENT_ERROR_STACK_MAX_CHARS = 2000


@routes_devtools.route("/api/client-errors", methods=["POST"])
def client_errors():
    if not _is_same_origin_request():
        return jsonify({"error": "forbidden"}), 403

    payload = _json_object_body()
    context = {
        "url": str(payload.get("url") or "")[:400],
        "stack": str(payload.get("stack") or "")[:_CLIENT_ERROR_STACK_MAX_CHARS],
        "component": str(payload.get("component") or "")[:120],
        "user_agent": (request.headers.get("User-Agent") or "")[:320],
        # _extract_client_ip() is intentionally omitted even though the
        # spoofable CF-Connecting-IP issue is fixed: sending a raw IP to a
        # third-party error tracker is a separate privacy call (hash before
        # logging, never log raw), not something to flip on as a side effect
        # of the spoofing fix.
    }
    _capture_backend_error("client_error_boundary", payload.get(
        "message") or "client_error", context)
    return jsonify({"ok": True})


@routes_devtools.route("/api/devtools/segment-report", methods=["POST"])
@maybe_require_clerk_auth
def report_segment_issue():
    # Anonymous-reachable telemetry: same-origin only (like /api/client-errors)
    # and rate limited as the "telemetry" class (backend/rate_limit.py).
    if not _is_same_origin_request():
        return jsonify({"error": "forbidden"}), 403
    payload = _json_object_body()
    # Security-audit fix: a non-string JSON value for any of
    # these fields (e.g. {"kind": 1}) used to short-circuit the `or` fallback
    # and crash `.strip()` with an unhandled AttributeError -> 500. str()
    # first, matching the pattern client_errors() already uses above.
    report = {
        "ts": int(time.time()),
        "kind": str(payload.get("kind") or "segment").strip()[:60],
        "message": str(payload.get("message") or "").strip()[:2000],
        "segment": str(payload.get("segment") or "").strip()[:160],
        "ref": str(payload.get("ref") or "").strip()[:200],
        "view_type": str(payload.get("view_type") or "").strip()[:40],
        "view_value": str(payload.get("view_value") or "").strip()[:200],
        "client": {
            "ua": (request.headers.get("User-Agent") or "")[:300],
            # Keyed hash, never the raw address (backend/ip_hash.py).
            "ip_hash": keyed_hash(_extract_client_ip() or "", 16),
        },
    }
    claims = getattr(g, "clerk_claims", {}) or {}
    if claims.get("sub"):
        report["user_hash"] = hash_user_id(claims.get("sub"))

    app.logger.warning("SEGMENT_REPORT %s",
                       json.dumps(report, ensure_ascii=True))
    DEVTOOLS_STATS["segment_reports"] += 1
    return jsonify({"ok": True, "logged": True})


_PROMPT_RATE_FEEDBACK_LIMIT = 2000
_PROMPT_RATE_ID_CHUNK = 100


def _helpful_by_prompt_version(supabase):
    """Helpful rate per prompt version: reader ratings that point at a stored
    answer (``history_id``) joined to that answer's ``prompt_version``
    (ask_history, set on every stored answer). Ratings with no link, or whose
    answer has no version (older rows), are counted as ``unattributed``."""
    ratings = (
        supabase.table(SUPABASE_ANSWER_FEEDBACK_TABLE)
        .select("verdict,history_id")
        .in_("verdict", ["helpful", "not_helpful"])
        .order("created_at", desc=True)
        .limit(_PROMPT_RATE_FEEDBACK_LIMIT)
        .execute()
    ).data or []
    ids = sorted({str(r["history_id"]) for r in ratings if r.get("history_id")})
    versions = {}
    for start in range(0, len(ids), _PROMPT_RATE_ID_CHUNK):
        chunk = ids[start:start + _PROMPT_RATE_ID_CHUNK]
        rows = (
            supabase.table(SUPABASE_ASK_HISTORY_TABLE)
            .select("id,prompt_version")
            .in_("id", chunk)
            .execute()
        ).data or []
        versions.update({str(r.get("id")): r.get("prompt_version") for r in rows})
    tally: dict[str, dict[str, int]] = {}
    unattributed = 0
    for r in ratings:
        version = versions.get(str(r.get("history_id"))) if r.get("history_id") else None
        if not version:
            unattributed += 1
            continue
        entry = tally.setdefault(str(version), {"helpful": 0, "not_helpful": 0})
        entry[r["verdict"]] += 1
    out = []
    for version, c in sorted(tally.items(), reverse=True):
        rated = c["helpful"] + c["not_helpful"]
        out.append({
            "prompt_version": version,
            "helpful": c["helpful"],
            "not_helpful": c["not_helpful"],
            "rated": rated,
            "helpful_rate": (c["helpful"] / rated) if rated else None,
        })
    return out, unattributed


def _answers_stored_today(supabase):
    """Answers saved to ask_history since 00:00 UTC (the cache-share
    denominator), or None when it cannot be counted."""
    from datetime import datetime, timezone

    start = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
    result = (
        supabase.table(SUPABASE_ASK_HISTORY_TABLE)
        .select("id", count="exact")
        .gte("created_at", start)
        .limit(1)
        .execute()
    )
    count = getattr(result, "count", None)
    return count if isinstance(count, int) else None


@routes_devtools.route("/api/devtools/ai-costs", methods=["GET"])
@require_clerk_auth
@require_admin
def ai_costs():
    """The AI cost tiles and the helpful rate per prompt version for
    /admin/feedback. Every figure that cannot be worked out is null (the page
    shows "n/a"); a half-failed read degrades to nulls instead of a 500."""
    supabase = _get_supabase_client()
    if not supabase:
        return jsonify({"error": "Supabase not configured"}), 503

    try:
        rows = cost_meter._fetch_today_usage_rows()
    except Exception as e:
        _capture_backend_error("ai_costs_usage_failed", e, {})
        rows = []
    try:
        stored = _answers_stored_today(supabase)
    except Exception as e:
        _capture_backend_error("ai_costs_history_count_failed", e, {})
        stored = None
    try:
        versions, unattributed = _helpful_by_prompt_version(supabase)
    except Exception as e:
        _capture_backend_error("ai_costs_prompt_rate_failed", e, {})
        versions, unattributed = [], None
    return jsonify({
        "tiles": cost_meter.cost_tiles(rows, stored),
        "prompt_versions": versions,
        "unattributed_ratings": unattributed,
    })


# ─── Backward-compat route alias ──────────────────────────────────────────────
@routes_devtools.route("/api/health")
@require_clerk_auth
@require_admin
def api_health_alias():
    """/api/health → /api/stack/health (backward compat). Auth-gated to
    match stack_health() (security audit P2) — stated directly here too,
    not just inherited via the wrapped stack_health() call, so the gating
    is obvious to a reader without tracing the indirection."""
    return stack_health()


@routes_devtools.route("/api/devtools/budget-check", methods=["GET"])
def budget_check():
    """Daily AI-spend guardrail — intended to be triggered by Vercel Cron.

    Gated by CRON_SECRET, which must be configured for this route to run
    at all (security audit P3: fail closed, not open, if CRON_SECRET is
    simply unset — a misconfigured deployment must not silently drop to
    "anyone can trigger this"). Vercel automatically sends CRON_SECRET as a
    Bearer token on Cron-triggered requests once the env var is set on the
    project. No-op (configured=False) until an operator also sets
    DAILY_BUDGET_USD (see cost_meter.py).
    """
    cron_secret = (os.environ.get("CRON_SECRET") or "").strip()
    if not cron_secret:
        return jsonify({"error": "CRON_SECRET is not configured"}), 503

    provided = (request.headers.get("Authorization") or "").strip()
    expected = f"Bearer {cron_secret}"
    if not hmac.compare_digest(provided, expected):
        return jsonify({"error": "unauthorized"}), 401

    result = asyncio.run(cost_meter.check_daily_budget_and_alert())
    return jsonify(result)
