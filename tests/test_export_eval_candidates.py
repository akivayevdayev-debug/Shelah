"""The feedback exporter on the sample rows, and that live reads only select."""

import json
from pathlib import Path

import pytest

from scripts import eval_golden as g
from scripts import export_eval_candidates as ex

SAMPLE = Path(__file__).parent / "data" / "feedback_sample.json"


def test_dry_run_builds_reviewable_candidates(tmp_path, capsys):
    out = tmp_path / "c.json"
    assert ex.main(["--dry-run", "--sample", str(SAMPLE), "--out", str(out)]) == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["stats"] == {"not_helpful": 4, "unlinked": 1, "duplicate": 1, "no_question": 0, "candidates": 2}
    assert g.validate_cases(result) == []
    wool, choc = sorted(result["cases"], key=lambda c: c["lang"])
    assert wool["community"] == "Ashkenaz" and wool["status"] == "candidate"
    assert "[link]" in wool["notes"] and "[email]" in wool["notes"] and "example.com" not in wool["notes"]
    assert wool["observed_cited_sources"] == ["Leviticus 19:19"]
    assert choc["lang"] == "he" and choc["community"] == "Sefardic"


def test_candidates_are_skipped_by_default_runner(tmp_path):
    out = tmp_path / "c.json"
    ex.main(["--dry-run", "--sample", str(SAMPLE), "--out", str(out)])
    assert g.load_cases(out) == []
    assert len(g.load_cases(out, include_candidates=True)) == 2


def test_known_question_is_not_exported_again():
    feedback = [{"verdict": "not_helpful", "history_id": "h1", "created_at": "2026-12-01"}]
    history = [{"id": "h1", "question": "What does Genesis 1:1 say?", "language": "en", "community": "All"}]
    assert ex.build_candidates(feedback, history)["stats"]["duplicate"] == 1


def test_dry_run_needs_sample():
    with pytest.raises(SystemExit):
        ex.main(["--dry-run"])


def test_live_fetch_is_select_only():
    calls = []

    class Query:
        def __init__(self, table):
            self.table_name = table

        def __getattr__(self, name):
            def call(*args, **kwargs):
                calls.append(name)
                return self
            return call

        def execute(self):
            rows = [{"id": "f", "history_id": "h1"}] if self.table_name == "answer_feedback" else [{"id": "h1"}]
            return type("R", (), {"data": rows})()

    class Client:
        def table(self, name):
            calls.append("table")
            return Query(name)

    feedback, history = ex.fetch_live(Client(), 5)
    assert feedback and history
    assert not {"insert", "update", "delete", "upsert", "rpc"} & set(calls)
    assert {"select", "eq", "in_"} <= set(calls)
