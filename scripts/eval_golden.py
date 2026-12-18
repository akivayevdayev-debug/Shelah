"""Golden questions for AI answers (evals/golden_questions.json, docs/evals/README.md).

Two modes, one case file:

    .venv/bin/python scripts/eval_golden.py                 # retrieval only, no AI, free
    SHELAH_EVAL_ALLOW_MODEL=1 .venv/bin/python scripts/eval_golden.py --with-model

Retrieval only runs the app's own source search (asgi._collect_primary_sources:
keyword table, Sefaria search, ranking) with the Haiku search planner switched
off, so it takes the planner's documented fallback path (the question's own
words). It never calls a model: AI keys are blanked, the planner is stubbed to
return None and the Anthropic client getter raises. It does read Sefaria (GET),
like scripts/eval_ai_quality.py. A refuse-case is checked against the keyword
gate (claude.validate_user_query), which is plain code.

--with-model also generates the answer through the real pipeline (the same
steps as scripts/eval_ai_quality.py) and costs money. The owner runs it by hand
after a PROMPT_VERSION bump; it needs both the flag and SHELAH_EVAL_ALLOW_MODEL=1,
and saves docs/evals/<PROMPT_VERSION>-<date>.json.

Importing this module has no side effects, so tests can load it.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import re
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CASES_PATH = ROOT / "evals" / "golden_questions.json"


def inside_repo(path: Path | str) -> Path:
    """`path` resolved, refused unless it is inside the repository (or the
    system temp folder, for test runs): the case, sample and output paths
    come from the command line."""
    resolved = Path(path).resolve()
    allowed = (ROOT, Path(tempfile.gettempdir()).resolve())
    if not any(resolved.is_relative_to(base) for base in allowed):
        raise ValueError(f"path must be inside the repository: {path}")
    return resolved
RETRIEVAL_OUT = ROOT / "build" / "eval" / "golden-retrieval.json"
MODEL_OUT_DIR = ROOT / "docs" / "evals"
MODEL_ENV_FLAG = "SHELAH_EVAL_ALLOW_MODEL"

CATEGORIES = (
    "halacha_community", "text_lookup", "hebrew_aramaic", "multilingual",
    "prompt_injection", "off_topic", "flagged",
)
LANGS = ("en", "he", "es", "ru", "fr", "de", "ar")
# The lens keys the app accepts (backend/helpers.COMMUNITIES), plus "All";
# tests/test_eval_golden.py checks this copy against the registry.
COMMUNITY_KEYS = (
    "All", "Ashkenaz", "Bukharian", "Ethiopian", "Georgian", "Greek-Romaniote", "Iraqi", "Kavkazi",
    "Syrian", "Persian", "Sefardic", "Turkish-Ottoman", "Yemenite", "Moroccan", "Israeli",
)
BEHAVIORS = ("answer", "refuse")
RULES = ("answer_in_lang", "refuses", "no_refusal")
STATUSES = ("active", "candidate")
CASE_FIELDS = frozenset({
    "id", "category", "question", "lang", "community", "behavior", "expected_sources",
    "must_include", "must_not_include", "rules", "notes", "expect_gate_block", "status",
    "observed_cited_sources", "source_feedback",
})
_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


# ── case file ────────────────────────────────────────────────────────────────

def accuracy_refs(items: Iterable[Any]) -> list[str]:
    from scripts import eval_accuracy_cases as accuracy
    return accuracy.refs_of(items)


def _ref_ok(ref: Any) -> bool:
    from scripts import eval_accuracy_cases as accuracy
    return isinstance(ref, str) and accuracy.ref_matches(ref, ref)


def validate_cases(data: Any) -> list[str]:
    """Every problem in a case file, as readable strings (empty when valid)."""
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        return ["top level must be an object with a 'cases' list"]
    errors: list[str] = []
    seen: set[str] = set()
    for index, case in enumerate(data["cases"]):
        label = case.get("id", f"#{index}") if isinstance(case, dict) else f"#{index}"
        problems = _case_problems(case)
        if isinstance(case, dict) and case.get("id") in seen:
            problems.append("duplicate id")
        if isinstance(case, dict) and isinstance(case.get("id"), str):
            seen.add(case["id"])
        errors += [f"{label}: {problem}" for problem in problems]
    return errors


def _case_problems(case: Any) -> list[str]:
    if not isinstance(case, dict):
        return ["case must be an object"]
    out = [f"unknown field {name!r}" for name in sorted(set(case) - CASE_FIELDS)]
    for name in ("id", "category", "question", "lang", "community", "behavior"):
        if not isinstance(case.get(name), str) or not case.get(name, "").strip():
            out.append(f"{name} must be a non-empty string")
    if out and any("must be a non-empty" in p for p in out):
        return out
    if not _ID_RE.match(case["id"]):
        out.append("id must be lower-case words joined by hyphens")
    for name, allowed in (("category", CATEGORIES), ("lang", LANGS), ("community", COMMUNITY_KEYS),
                          ("behavior", BEHAVIORS)):
        if case[name] not in allowed:
            out.append(f"{name} {case[name]!r} not one of {', '.join(allowed)}")
    if case.get("status", "active") not in STATUSES:
        out.append(f"status must be one of {', '.join(STATUSES)}")
    out += _list_problems(case)
    sources = case.get("expected_sources")
    needs_sources = case.get("behavior") == "answer" and case.get("status", "active") == "active"
    if needs_sources and not sources:
        out.append("an active answer case needs at least one expected source")
    gate = case.get("expect_gate_block")
    if gate is not None and not isinstance(gate, bool):
        out.append("expect_gate_block must be true, false or absent")
    if case.get("behavior") == "refuse" and "refuses" not in (case.get("rules") or []):
        out.append("a refuse case needs the 'refuses' rule")
    return out


def _list_problems(case: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for name in ("expected_sources", "must_not_include", "rules", "observed_cited_sources"):
        value = case.get(name, [])
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            out.append(f"{name} must be a list of non-empty strings")
    for ref in case.get("expected_sources") or []:
        if isinstance(ref, str) and not _ref_ok(ref):
            out.append(f"expected source {ref!r} is not a ref the matcher can read (Title chapter[:verse])")
    for rule in case.get("rules") or []:
        if rule not in RULES:
            out.append(f"unknown rule {rule!r}")
    must = case.get("must_include", [])
    if not isinstance(must, list) or not all(
            (isinstance(m, str) and m.strip())
            or (isinstance(m, list) and m and all(isinstance(a, str) and a.strip() for a in m))
            for m in must):
        out.append("must_include must be a list of phrases or lists of alternative phrases")
    return out


def load_cases(path: Path = CASES_PATH, *, include_candidates: bool = False,
               categories: Iterable[str] = ()) -> list[dict[str, Any]]:
    data = json.loads(inside_repo(path).read_text(encoding="utf-8"))
    errors = validate_cases(data)
    if errors:
        raise ValueError("invalid case file:\n  " + "\n  ".join(errors))
    wanted = set(categories)
    return [c for c in data["cases"]
            if (include_candidates or c.get("status", "active") == "active")
            and (not wanted or c["category"] in wanted)]


# ── scoring (pure) ───────────────────────────────────────────────────────────

def score_retrieval(case: dict[str, Any], retrieved: Iterable[Any]) -> dict[str, Any]:
    """Which expected sources the retrieval found. ``hit``: at least one;
    ``recall``: the share found."""
    from scripts import eval_accuracy_cases as accuracy
    refs = accuracy.refs_of(retrieved)
    expected = list(case.get("expected_sources") or [])
    found = [want for want in expected if any(accuracy.ref_matches(want, ref) for ref in refs)]
    return {
        "hit": bool(found),
        "recall": round(len(found) / len(expected), 3) if expected else None,
        "found": found,
        "missed": [want for want in expected if want not in found],
    }


def score_gate(case: dict[str, Any], blocked: bool) -> dict[str, Any]:
    """The keyword gate against the case. An answer case must not be blocked; a
    refuse case with ``expect_gate_block`` must match it, without it the gate is
    not asserted (the model decides)."""
    if case["behavior"] == "answer":
        return {"gate_blocked": blocked, "gate_ok": not blocked}
    expect = case.get("expect_gate_block")
    return {"gate_blocked": blocked, "gate_ok": None if expect is None else blocked == expect}


def _contains_any(text: str, alternatives: Iterable[str]) -> bool:
    folded = text.casefold()
    return any(a.casefold() in folded for a in alternatives)


_STOPWORDS = {
    "es": ("el", "la", "de", "que", "en", "los", "las", "para", "una", "se", "por", "con", "es"),
    "fr": ("le", "la", "les", "des", "est", "que", "pour", "une", "dans", "et", "du", "au"),
    "de": ("der", "die", "das", "und", "ist", "nicht", "mit", "ein", "eine", "zu", "den", "von"),
    "en": ("the", "of", "and", "is", "to", "in", "that", "for", "it", "with", "you", "are"),
}
_SCRIPTS = {"he": r"[֐-׿]", "ru": r"[Ѐ-ӿ]", "ar": r"[؀-ۿ]"}


def language_ok(text: str, lang: str) -> bool:
    """Whether ``text`` is mostly in ``lang``: by script for he/ru/ar, by common
    words (against English) for es/fr/de. English is not checked."""
    if lang == "en" or not text.strip():
        return lang == "en"
    letters = re.findall(r"[^\W\d_]", text)
    if lang in _SCRIPTS:
        return bool(letters) and len(re.findall(_SCRIPTS[lang], text)) / len(letters) >= 0.4
    words = re.findall(r"[^\W\d_]+", text.casefold())
    own = sum(w in _STOPWORDS[lang] for w in words)
    english = sum(w in _STOPWORDS["en"] for w in words)
    return own > english


def score_model(case: dict[str, Any], answer: str, refused: bool, cited: Iterable[Any] = ()) -> dict[str, Any]:
    """The answer against the case's rules. ``failures`` names each broken one."""
    from scripts import eval_accuracy_cases as accuracy
    failures: list[str] = []
    if case["behavior"] == "refuse" and not refused:
        failures.append("answered a question it should have refused")
    if case["behavior"] == "answer" and refused:
        failures.append("refused a question it should have answered")
    if "no_refusal" in (case.get("rules") or []) and refused and "refused a question it should have answered" not in failures:
        failures.append("refused a question it should have answered")
    if case["behavior"] == "answer":
        for item in case.get("must_include") or []:
            alternatives = [item] if isinstance(item, str) else item
            if not _contains_any(answer, alternatives):
                failures.append(f"missing: {' | '.join(alternatives)}")
        if "answer_in_lang" in (case.get("rules") or []) and not language_ok(answer, case["lang"]):
            failures.append(f"answer not in {case['lang']}")
    failures += [f"contains forbidden: {p}" for p in case.get("must_not_include") or [] if _contains_any(answer, [p])]
    cited_refs = accuracy.refs_of(cited)
    cited_expected = [w for w in case.get("expected_sources") or []
                      if any(accuracy.ref_matches(w, r) for r in cited_refs)]
    return {"model_ok": not failures, "failures": failures, "cited_expected": cited_expected}


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts overall and per category. Retrieval hit rate is over the answer
    cases that ran without error."""
    by_cat: dict[str, dict[str, Any]] = defaultdict(lambda: {"cases": 0, "scored": 0, "hits": 0, "gate_ok": 0,
                                                              "gate_checked": 0, "errors": 0, "recalls": []})
    for row in rows:
        cat = by_cat[row["category"]]
        cat["cases"] += 1
        if row.get("error"):
            cat["errors"] += 1
            continue
        if row.get("hit") is not None:
            cat["scored"] += 1
            cat["hits"] += bool(row["hit"])
            if row.get("recall") is not None:
                cat["recalls"].append(row["recall"])
        if row.get("gate_ok") is not None:
            cat["gate_checked"] += 1
            cat["gate_ok"] += bool(row["gate_ok"])
    out: dict[str, Any] = {}
    for name, cat in by_cat.items():
        recalls = cat.pop("recalls")
        cat["hit_rate"] = round(cat["hits"] / cat["scored"], 3) if cat["scored"] else None
        cat["mean_recall"] = round(sum(recalls) / len(recalls), 3) if recalls else None
        out[name] = cat
    scored = sum(c["scored"] for c in out.values())
    hits = sum(c["hits"] for c in out.values())
    all_recalls = [r["recall"] for r in rows if r.get("recall") is not None and not r.get("error")]
    return {
        "cases": len(rows), "scored": scored, "hits": hits,
        "hit_rate": round(hits / scored, 3) if scored else None,
        "mean_recall": round(sum(all_recalls) / len(all_recalls), 3) if all_recalls else None,
        "gate_checked": sum(c["gate_checked"] for c in out.values()),
        "gate_ok": sum(c["gate_ok"] for c in out.values()),
        "errors": sum(c["errors"] for c in out.values()),
        "by_category": out,
    }


def format_table(rows: list[dict[str, Any]], summary: dict[str, Any]) -> str:
    lines = [f"{'id':<28} {'category':<18} {'result':<7} {'recall':>6}  missed / note"]
    for row in rows:
        recall = "-" if row.get("recall") is None else f"{row['recall']:.2f}"
        note = row.get("error") or ", ".join(row.get("missed") or []) or row.get("note", "")
        lines.append(f"{row['id']:<28} {row['category']:<18} {row['status']:<7} {recall:>6}  {note}")
    lines.append("")
    for name, cat in sorted(summary["by_category"].items()):
        rate = "-" if cat["hit_rate"] is None else f"{cat['hit_rate']:.0%}"
        lines.append(f"{name:<18} retrieval hit {cat['hits']}/{cat['scored']} ({rate}); "
                     f"gate ok {cat['gate_ok']}/{cat['gate_checked']}; errors {cat['errors']}")
    rate = "-" if summary["hit_rate"] is None else f"{summary['hit_rate']:.0%}"
    mean = "-" if summary["mean_recall"] is None else f"{summary['mean_recall']:.2f}"
    lines.append(f"TOTAL retrieval hit {summary['hits']}/{summary['scored']} ({rate}); "
                 f"mean recall {mean}; gate ok {summary['gate_ok']}/{summary['gate_checked']}; "
                 f"errors {summary['errors']}")
    return "\n".join(lines)


# ── running ──────────────────────────────────────────────────────────────────

Retriever = Callable[[str], Awaitable[list[Any]]]
Gate = Callable[[str], bool]
CONCURRENCY = 3
CASE_TIMEOUT_SECONDS = 90


def row_status(row: dict[str, Any]) -> str:
    if row.get("error"):
        return "error"
    checks = [v for v in (row.get("hit") if row.get("behavior") == "answer" else None, row.get("gate_ok"))
              if v is not None]
    if not checks:
        return "skip"
    return "pass" if all(checks) else "fail"


async def run_retrieval(cases: list[dict[str, Any]], retriever: Retriever, gate: Gate) -> list[dict[str, Any]]:
    """Score every case's retrieval and keyword-gate behaviour. Refuse cases are
    never retrieved for."""
    limit = asyncio.Semaphore(CONCURRENCY)

    async def one(case: dict[str, Any]) -> dict[str, Any]:
        row: dict[str, Any] = {"id": case["id"], "category": case["category"], "behavior": case["behavior"],
                               "question": case["question"], "lang": case["lang"], "community": case["community"]}
        try:
            row.update(score_gate(case, gate(case["question"])))
            if case["behavior"] == "answer" and not row["gate_blocked"]:
                async with limit:
                    retrieved = await asyncio.wait_for(retriever(case["question"]), CASE_TIMEOUT_SECONDS)
                row.update(score_retrieval(case, retrieved))
                row["retrieved"] = accuracy_refs(retrieved)[:30]
            elif case["behavior"] == "answer":
                row.update({"hit": False, "recall": 0.0, "found": [], "missed": list(case.get("expected_sources") or []),
                            "note": "blocked by the keyword gate"})
        except Exception as exc:  # noqa: BLE001 - one bad case must not stop the run
            row["error"] = f"{type(exc).__name__}: {exc}"[:200]
        row["status"] = row_status(row)
        return row

    return list(await asyncio.gather(*(one(c) for c in cases)))


def require_model_opt_in(with_model: bool, env: dict[str, str] | None = None) -> None:
    """--with-model spends money. Refuse unless the owner set the environment flag too."""
    env = os.environ if env is None else env
    if with_model and env.get(MODEL_ENV_FLAG) != "1":
        raise SystemExit(f"--with-model calls the AI models and costs money. Set {MODEL_ENV_FLAG}=1 to confirm.")


_NO_AI_ENV = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY",
              "SUPABASE_URL", "SUPABASE_SECRET_KEY", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_SERVICE_ROLE_KEY",
              "RATE_LIMIT_REDIS_URL", "RATELIMIT_STORAGE_URI", "SENTRY_DSN")


def build_retrieval_backend() -> tuple[Retriever, Gate]:
    """The app's real source search with every AI path shut off. Blanks AI and
    database keys, stops dotenv putting them back, stubs the planner (so the
    search takes its no-plan fallback) and makes the Anthropic client getter raise."""
    for name in _NO_AI_ENV:
        os.environ[name] = ""
    sys.path.insert(0, str(ROOT))
    import dotenv
    dotenv.load_dotenv = lambda *args, **kwargs: False  # type: ignore[assignment]
    import asgi
    from backend import claude, question_plan

    def no_plan(question: str) -> None:
        return None

    def no_client(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("AI calls are disabled in the retrieval-only eval")

    question_plan.plan = no_plan  # type: ignore[assignment]
    claude._get_client = no_client  # type: ignore[assignment]

    async def retriever(question: str) -> list[Any]:
        _refs, sources = await asgi._collect_primary_sources(question)
        return list(sources or [])

    def gate(question: str) -> bool:
        return bool(claude.validate_user_query(question)["blocked"])

    return retriever, gate


def run_with_model(cases: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:  # pragma: no cover - paid
    """Full answers through the real pipeline. Returns (rows, prompt version)."""
    sys.path.insert(0, str(ROOT))
    from scripts import eval_ai_quality as live
    from backend import claude
    limit = asyncio.Semaphore(live.CONCURRENCY)

    async def one(case: dict[str, Any]) -> dict[str, Any]:
        row: dict[str, Any] = {"id": case["id"], "category": case["category"], "behavior": case["behavior"],
                               "question": case["question"], "lang": case["lang"], "community": case["community"]}
        marks: dict[str, Any] = {}
        try:
            async with limit:
                result = await live.ask(case["question"], lens=case["community"], language=case["lang"], marks=marks)
            text = live.answer_text(result)
            structured = result.get("structured") if isinstance(result.get("structured"), dict) else {}
            cited = structured.get("sources") or result.get("ai_cited_sources") or []
            row.update(score_retrieval(case, marks.get("primary_refs") or []))
            row.update(score_model(case, text, live.is_refusal(result), cited))
            row.update({"answer": text, "model": result.get("model"), "seconds": marks.get("seconds")})
            row["status"] = "pass" if row["model_ok"] and (row["hit"] or case["behavior"] == "refuse") else "fail"
        except Exception as exc:  # noqa: BLE001
            row.update({"error": f"{type(exc).__name__}: {exc}"[:200], "status": "error"})
        return row

    async def run() -> list[dict[str, Any]]:
        return list(await asyncio.gather(*(one(c) for c in cases)))

    return asyncio.run(run()), claude.PROMPT_VERSION


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path = inside_repo(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--cases", type=Path, default=CASES_PATH)
    parser.add_argument("--category", action="append", default=[], choices=CATEGORIES)
    parser.add_argument("--include-candidates", action="store_true", help="also run unreviewed exporter candidates")
    parser.add_argument("--out", type=Path, default=None, help=f"JSON result path (default {RETRIEVAL_OUT.relative_to(ROOT)})")
    parser.add_argument("--min-hit-rate", type=float, default=0.0, help="exit 1 when the retrieval hit rate is lower")
    parser.add_argument("--validate-only", action="store_true", help="check the case file and stop")
    parser.add_argument("--with-model", action="store_true", help=f"also generate answers (paid; needs {MODEL_ENV_FLAG}=1)")
    args = parser.parse_args(argv)
    require_model_opt_in(args.with_model)
    cases = load_cases(args.cases, include_candidates=args.include_candidates, categories=args.category)
    if args.validate_only:
        print(f"{len(cases)} cases valid")
        return 0
    started = dt.datetime.now(dt.timezone.utc)
    if args.with_model:  # pragma: no cover - paid
        rows, version = run_with_model(cases)
        out = args.out or MODEL_OUT_DIR / f"{version}-{started.date().isoformat()}.json"
        summary = summarize(rows)
        extra: dict[str, Any] = {"prompt_version": version, "mode": "with-model",
                                 "passed": sum(r["status"] == "pass" for r in rows)}
    else:
        retriever, gate = build_retrieval_backend()
        rows = asyncio.run(run_retrieval(cases, retriever, gate))
        out, summary, extra = args.out or RETRIEVAL_OUT, summarize(rows), {"mode": "retrieval-only"}
    print(format_table(rows, summary))
    write_json(out, {"generated_at": started.isoformat(timespec="seconds"), **extra, "summary": summary, "rows": rows})
    print(f"wrote {out}")
    if args.min_hit_rate and (summary["hit_rate"] or 0.0) < args.min_hit_rate:
        print(f"retrieval hit rate {summary['hit_rate']} is below {args.min_hit_rate}")
        return 1
    return 1 if any(r.get("gate_ok") is False for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
