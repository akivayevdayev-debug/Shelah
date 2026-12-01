"""GET /api/suggestions/daily: today's "questions to start with" for a signed-in
reader, drawn from what they asked before (backend/daily_suggestions.py).

Reads only question lines: conversation titles (a thread's first question) and
one-shot ask questions, newest first, a handful of each. An empty list means
"keep the built-in suggestions" and is never an error the page shows.
"""

from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from backend import daily_suggestions
from backend.auth import require_clerk_auth
from backend.logging_setup import _capture_backend_error, hash_user_id

routes_suggestions = Blueprint("suggestions", __name__)

_PER_SOURCE = daily_suggestions.MAX_INPUT_QUESTIONS


def _client():
    from app import STRICT_SUPABASE_RLS, _get_supabase_client, _get_user_scoped_supabase_client

    supabase = _get_user_scoped_supabase_client()
    if not supabase and not STRICT_SUPABASE_RLS:
        supabase = _get_supabase_client()
    return supabase


def _question_lines(user_id):
    """Recent conversation titles and asked questions, newest first."""
    from app import SUPABASE_ASK_HISTORY_TABLE, SUPABASE_CONVERSATIONS_TABLE

    supabase = _client()
    if not supabase:
        return []
    rows = []
    threads = (
        supabase.table(SUPABASE_CONVERSATIONS_TABLE)
        .select("title,updated_at")
        .eq("user_id", user_id)
        .is_("deleted_at", "null")
        .order("updated_at", desc=True)
        .limit(_PER_SOURCE)
        .execute()
    )
    rows += [(r.get("updated_at") or "", r.get("title")) for r in threads.data or []]
    asks = (
        supabase.table(SUPABASE_ASK_HISTORY_TABLE)
        .select("question,created_at")
        .eq("user_id", user_id)
        .order("created_at", desc=True)
        .limit(_PER_SOURCE)
        .execute()
    )
    rows += [(r.get("created_at") or "", r.get("question")) for r in asks.data or []]
    rows.sort(key=lambda row: row[0], reverse=True)
    return [text for _, text in rows]


@routes_suggestions.route("/api/suggestions/daily", methods=["GET"])
@require_clerk_auth
def daily():
    claims = getattr(g, "clerk_claims", {}) or {}
    user_id = str(claims.get("sub") or "").strip()
    if not user_id:
        return jsonify({"error": "Missing user identity"}), 401
    lang = daily_suggestions.normalize_language(request.args.get("lang"))
    try:
        items = daily_suggestions.for_reader(user_id, lang, lambda: _question_lines(user_id))
    except Exception as e:  # noqa: BLE001 - for_reader never raises; belt and braces
        _capture_backend_error("daily_suggestions_failed", e, {"user_id_hash": hash_user_id(user_id)})
        items = []
    response = jsonify({"items": items, "day": daily_suggestions.today_utc(), "lang": lang})
    response.headers["Cache-Control"] = "private, no-store"
    return response
