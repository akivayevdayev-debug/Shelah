"""Turn "not helpful" answer feedback into candidate golden cases for review.

    .venv/bin/python scripts/export_eval_candidates.py --dry-run --sample tests/data/feedback_sample.json
    SHELAH_EXPORT_ALLOW_LIVE=1 .venv/bin/python scripts/export_eval_candidates.py --live --limit 50

Read-only. --dry-run reads a local JSON file ({"feedback": [...], "history": [...]},
the shape of the answer_feedback and ask_history rows) and never touches the
network. --live reads the real tables with the app's Supabase client (select
only) and needs SHELAH_EXPORT_ALLOW_LIVE=1 as well.

answer_feedback stores only a question hash; the question text comes from the
linked ask_history row (history_id). A feedback row with no link has no
question and is counted, not exported. Candidates are written with
status "candidate" and no expected sources: a reviewer fills those in, then
moves the case into evals/golden_questions.json. Emails and URLs in text are
redacted; nothing is written back to the database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts import eval_golden as golden  # noqa: E402

DEFAULT_OUT = ROOT / "build" / "eval" / "candidates.json"
LIVE_ENV_FLAG = "SHELAH_EXPORT_ALLOW_LIVE"
MAX_QUESTION_CHARS = 400
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL_RE = re.compile(r"https?://\S+")
_LANG_FROM_COMMUNITY = {k.casefold(): k for k in golden.COMMUNITY_KEYS}


def redact(text: Any, limit: int = MAX_QUESTION_CHARS) -> str:
    text = _URL_RE.sub("[link]", _EMAIL_RE.sub("[email]", str(text or "")))
    return " ".join(text.split())[:limit]


_ALIASES = {"ashkenazi": "Ashkenaz", "sephardi": "Sefardic", "sephardic": "Sefardic", "sefardi": "Sefardic",
            "mizrahi": "Iraqi", "yemeni": "Yemenite", "mountain-jewish-kavkazi": "Kavkazi"}


def _community(value: Any) -> str:
    key = str(value or "").strip().casefold()
    return _LANG_FROM_COMMUNITY.get(key) or _ALIASES.get(key, "All")


def _cited(history: dict[str, Any]) -> list[str]:
    cited = history.get("ai_cited_sources") or []
    return [redact(c, 120) for c in cited if isinstance(c, str) and c.strip()][:10]


def build_candidates(feedback: list[dict[str, Any]], history: list[dict[str, Any]]) -> dict[str, Any]:
    """Candidate cases from not_helpful rows, newest first, one per distinct question."""
    by_id = {h.get("id"): h for h in history if isinstance(h, dict) and h.get("id")}
    existing = {c["question"].casefold() for c in _existing_questions()}
    seen: set[str] = set(existing)
    cases: list[dict[str, Any]] = []
    stats = {"not_helpful": 0, "unlinked": 0, "duplicate": 0, "no_question": 0}
    rows = sorted((r for r in feedback if isinstance(r, dict) and r.get("verdict") == "not_helpful"),
                  key=lambda r: str(r.get("created_at") or ""), reverse=True)
    for row in rows:
        stats["not_helpful"] += 1
        record = by_id.get(row.get("history_id"))
        if not row.get("history_id") or record is None:
            stats["unlinked"] += 1
            continue
        question = redact(record.get("question"))
        if not question:
            stats["no_question"] += 1
            continue
        if question.casefold() in seen:
            stats["duplicate"] += 1
            continue
        seen.add(question.casefold())
        lang = str(record.get("language") or row.get("language") or "en")
        comment = redact(row.get("comment"), 300)
        cases.append({
            "id": f"cand-{hashlib.sha1(str(row['history_id']).encode(), usedforsecurity=False).hexdigest()[:8]}",
            "category": "flagged",
            "question": question,
            "lang": lang if lang in golden.LANGS else "en",
            "community": _community(record.get("community")),
            "behavior": "answer",
            "status": "candidate",
            "expected_sources": [],
            "must_include": [],
            "must_not_include": [],
            "rules": [],
            "observed_cited_sources": _cited(record),
            "source_feedback": str(row.get("created_at") or "")[:10],
            "notes": "Reader marked this answer not helpful." + (f" Comment: {comment}" if comment else "")
                     + " Fill in expected_sources, then move into evals/golden_questions.json.",
        })
    return {"version": 1, "stats": {**stats, "candidates": len(cases)}, "cases": cases}


def _existing_questions() -> list[dict[str, Any]]:
    try:
        return json.loads(golden.CASES_PATH.read_text(encoding="utf-8")).get("cases", [])
    except (OSError, ValueError):
        return []


def read_sample(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    data = json.loads(golden.inside_repo(path).read_text(encoding="utf-8"))
    return list(data.get("feedback") or []), list(data.get("history") or [])


def fetch_live(client: Any, limit: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select-only reads: not_helpful rows, then the linked ask_history rows."""
    feedback_table = os.environ.get("SUPABASE_ANSWER_FEEDBACK_TABLE", "answer_feedback").strip() or "answer_feedback"
    history_table = os.environ.get("SUPABASE_ASK_HISTORY_TABLE", "ask_history").strip() or "ask_history"
    feedback = (client.table(feedback_table).select("id,verdict,comment,language,history_id,created_at")
                .eq("verdict", "not_helpful").order("created_at", desc=True).limit(limit).execute()).data or []
    ids = sorted({r["history_id"] for r in feedback if r.get("history_id")})
    history: list[dict[str, Any]] = []
    if ids:
        history = (client.table(history_table).select("id,question,language,community,ai_cited_sources")
                   .in_("id", ids).execute()).data or []
    return feedback, history


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="read --sample, no network")
    mode.add_argument("--live", action="store_true", help=f"read Supabase, select only (needs {LIVE_ENV_FLAG}=1)")
    parser.add_argument("--sample", type=Path, help="local JSON with feedback and history rows")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    if args.dry_run:
        if not args.sample:
            parser.error("--dry-run needs --sample FILE")
        feedback, history = read_sample(args.sample)
    else:  # pragma: no cover - production read
        if os.environ.get(LIVE_ENV_FLAG) != "1":
            raise SystemExit(f"--live reads the production database. Set {LIVE_ENV_FLAG}=1 to confirm.")
        from app import _get_supabase_client
        client = _get_supabase_client()
        if client is None:
            raise SystemExit("Supabase is not configured")
        feedback, history = fetch_live(client, args.limit)
    result = build_candidates(feedback, history)
    golden.write_json(args.out, result)
    print(f"{result['stats']} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
