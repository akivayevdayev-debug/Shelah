"""
The paid, live eval scripts (scripts/eval_minhag_ai.py, judge_readability.py,
eval_ai_quality.py): how they keep off production and how they count their
results. Every model client is replaced, and building a real one fails the test.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import anthropic
import dotenv
import pytest

from backend import ask_progress, claude

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


@pytest.fixture
def load_script(monkeypatch):
    """Import a script fresh. These blank env vars, replace dotenv.load_dotenv and
    extend sys.path at import, so all three are put back afterwards."""
    saved_env = dict(os.environ)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setattr(sys, "path", list(sys.path))

    def no_real_client(*args, **kwargs):
        pytest.fail("a real model client was about to be used")

    monkeypatch.setattr(anthropic, "Anthropic", no_real_client)
    monkeypatch.setattr(anthropic, "AsyncAnthropic", no_real_client)
    monkeypatch.setattr(claude, "_get_client", no_real_client)
    monkeypatch.setattr(claude, "ask_claude", no_real_client)

    def load(name):
        spec = importlib.util.spec_from_file_location(f"_live_{name}", SCRIPTS / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    yield load
    os.environ.clear()
    os.environ.update(saved_env)


PRODUCTION_VARS = ("SENTRY_DSN", "SUPABASE_URL", "SUPABASE_SECRET_KEY", "SUPABASE_PUBLISHABLE_KEY",
                   "SUPABASE_SERVICE_ROLE_KEY", "RATE_LIMIT_REDIS_URL", "RATELIMIT_STORAGE_URI")


@pytest.mark.parametrize("script", ["eval_minhag_ai", "eval_ai_quality"])
def test_loading_an_eval_cuts_it_off_from_production(load_script, script):
    for name in PRODUCTION_VARS:
        os.environ[name] = "https://production.invalid"
    load_script(script)
    assert [os.environ[name] for name in PRODUCTION_VARS] == [""] * len(PRODUCTION_VARS)


# ── eval_minhag_ai ───────────────────────────────────────────────────────────

@pytest.fixture
def minhag_eval(load_script, monkeypatch, tmp_path):
    module = load_script("eval_minhag_ai")
    monkeypatch.setattr(module, "QUESTIONS", ["Q1"])
    monkeypatch.setattr(module, "RESULTS_PATH", tmp_path / "eval" / "minhag.json")
    answers = {"Sefardic": "Sephardic custom: on Shabbat ...", "Iraqi": "Iraqi custom ...",
               "Ashkenaz": "Ashkenazim say on Shabbos ..."}

    def ask(question, sources, customs, community_lens, answer_language):
        if answers[community_lens] is None:
            raise TimeoutError("slow")
        return {"answer": answers[community_lens], "model": "fake"}

    monkeypatch.setattr(claude, "ask_claude", ask)
    return SimpleNamespace(module=module, answers=answers)


def test_minhag_eval_passes_when_only_ashkenaz_sounds_ashkenazi(minhag_eval, capsys):
    assert minhag_eval.module.main() == 0
    assert "Ashkenazi forms: 0/2; answers not naming a community: 0/3" in capsys.readouterr().out
    assert not minhag_eval.module.RESULTS_PATH.exists()


def test_minhag_eval_fails_a_sephardi_answer_in_ashkenazi_forms(minhag_eval, capsys):
    minhag_eval.answers.update(Sefardic="On Shabbos we ...", Iraqi=None)
    assert minhag_eval.module.main(save=True) == 1
    rows = json.loads(minhag_eval.module.RESULTS_PATH.read_text(encoding="utf-8"))
    by_lens = {row["lens"]: row for row in rows}
    assert by_lens["Sefardic"]["ashkenazi_forms"] == ["Shabbos"]
    assert by_lens["Sefardic"]["names_community"] is False
    assert by_lens["Iraqi"]["error"] == "TimeoutError"
    assert "Ashkenazi forms: 1/1; answers not naming a community: 1/3" in capsys.readouterr().out


# ── judge_readability ────────────────────────────────────────────────────────

@pytest.fixture
def judge(load_script, monkeypatch, tmp_path):
    module = load_script("judge_readability")
    for name, path in (("BEFORE_PATH", "before.json"), ("AFTER_PATH", "after.json"), ("JUDGED_PATH", "judged.json")):
        monkeypatch.setattr(module, name, tmp_path / path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(sys, "argv", ["judge_readability.py", "--save"])
    state = SimpleNamespace(module=module, prompts=[], replies=None)

    def post(url, headers, json, timeout):
        prompt = json["messages"][0]["content"]
        state.prompts.append(prompt)
        if state.replies is not None:
            text = state.replies.pop(0)
        else:
            # A judge that prefers whichever side shows the rewritten answer.
            better = "A" if prompt.index("REWRITTEN") < prompt.index("--- Answer B ---") else "B"
            scores = {side: dict.fromkeys(module.CRITERIA, 5 if side == better else 2) for side in "AB"}
            text = "Verdict: " + _json.dumps({**scores, "easier": better})
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"content": [{"text": text}]})

    _json = json
    client = SimpleNamespace(post=post)

    class Client:
        def __enter__(self):
            return client

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(module, "httpx", SimpleNamespace(Client=Client))
    return state


def _write_runs(judge, count=8):
    for path, style in ((judge.module.BEFORE_PATH, "original"), (judge.module.AFTER_PATH, "REWRITTEN")):
        rows = [{"question": f"q{i}", "answer": f"{style} {i}"} for i in range(count)]
        rows += [{"question": "refused", "answer": "no", "refused": True}, {"question": "failed", "answer": ""}]
        path.write_text(json.dumps({"questions": rows, "flagged_thread": []}), encoding="utf-8")


def test_nothing_to_judge_is_said_plainly_and_saves_nothing(judge):
    _write_runs(judge, count=0)
    with pytest.raises(SystemExit, match="no answers to compare"):
        judge.module.main()
    assert judge.prompts == [] and not judge.module.JUDGED_PATH.exists()


def test_judge_gives_each_side_its_own_score_whichever_letter_it_had(judge, capsys):
    _write_runs(judge)
    judge.module.main()
    saved = json.loads(judge.module.JUDGED_PATH.read_text(encoding="utf-8"))
    summary = saved["summary"]
    assert summary["answers_judged"] == 8  # refused and empty answers are not judged
    assert set(summary["mean_score"]["after"].values()) == {5.0}
    assert set(summary["mean_score"]["before"].values()) == {2.0}
    assert summary["easier_to_read"] == {"before": 0, "after": 8, "same": 0}
    assert {row["after_was"] for row in saved["rows"]} == {"A", "B"}  # the order is mixed
    assert not any("before" in p.lower().split() or "after.json" in p for p in judge.prompts)


@pytest.mark.parametrize("easier,winner", [("same", "same"), ("old", "before")])
def test_judge_counts_ties_and_losses(judge, easier, winner):
    _write_runs(judge, count=1)
    new_side = "A" if judge.module.new_answer_is_a(7, "q0") else "B"
    old_side = "B" if new_side == "A" else "A"
    scores = {side: dict.fromkeys(judge.module.CRITERIA, 3) for side in "AB"}
    judge.replies = [json.dumps({**scores, "easier": old_side if easier == "old" else "same"})]
    judge.module.main()
    wins = json.loads(judge.module.JUDGED_PATH.read_text(encoding="utf-8"))["summary"]["easier_to_read"]
    assert wins[winner] == 1 and sum(wins.values()) == 1


def test_judge_gives_up_after_three_replies_that_are_not_json(judge):
    _write_runs(judge, count=1)
    judge.replies = ["no", "{broken}", "still no"]
    with pytest.raises(RuntimeError, match="three times"):
        judge.module.main()
    assert len(judge.prompts) == 3
    assert not judge.module.JUDGED_PATH.exists()


def test_judge_without_a_key_stops_before_calling_anyone(judge, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        judge.module.main()
    assert judge.prompts == []


# ── eval_ai_quality ──────────────────────────────────────────────────────────

@pytest.fixture
def quality(load_script, monkeypatch, tmp_path):
    """The script with retrieval and synthesis replaced by a scripted model."""
    module = load_script("eval_ai_quality")
    monkeypatch.setattr(module, "RESULTS_PATH", tmp_path / "eval" / "latest.json")
    state = SimpleNamespace(module=module, asked=[], contexts=[],
                            answer=lambda question: {"answer": "Yes, this is permitted.", "model": "fake"})

    async def collect(question, lens, extra, language, retrieval_context=None):
        state.contexts.append((question, retrieval_context))
        return {"primary_sources": [{"ref": "Genesis 1:1"}]}

    async def synthesize(question, mode, lens, language, ctx):
        state.asked.append((question, ctx.get("conversation_history")))
        ask_progress.begin("answer")
        return state.answer(question)

    monkeypatch.setattr(module.asgi, "_collect_ask_async_context", collect)
    monkeypatch.setattr(module.asgi, "_dispatch_ask_async_ai_synthesis_call", synthesize)

    def run(*argv):
        monkeypatch.setattr(sys, "argv", ["eval_ai_quality.py", *argv, "--save"])
        module.main()
        return json.loads(module.RESULTS_PATH.read_text(encoding="utf-8"))

    state.run = run
    return state


def test_quality_reads_structured_prose_without_the_source_list(quality):
    result = {"structured": {"ruling": "R.", "summary": "S.", "practical_steps": ["one", "two"],
                             "sources": ["Genesis 1:1"]}}
    assert quality.module.answer_text(result) == "R.\nS.\none\ntwo"
    assert quality.module.count_words("## Two **words**") == 2


@pytest.mark.parametrize("result,refused", [
    ({"error": "security_blocked: off topic"}, True),
    ({"answer": "I cannot help with that."}, True),
    ({"answer": "You cannot cook on Shabbat."}, False),
    ({"error": "timeout", "answer": ""}, False),
])
def test_quality_tells_a_refusal_from_a_ruling(quality, result, refused):
    assert quality.module.is_refusal(result) is refused


def test_quality_readability_flags_fancy_words(quality):
    metrics = quality.module.readability("We delve here. It is profound.")
    assert metrics["fancy_words"] == ["delve", "profound"]
    assert metrics["avg_sentence_words"] == 3.0
    assert quality.module.readability("...") == {}


def test_quality_gate_refusal_never_reaches_search_or_model(quality, monkeypatch):
    monkeypatch.setattr(quality.module.claude, "off_topic_block_result",
                        lambda *a, **k: {"error": "security_blocked"})
    marks = {}
    assert asyncio.run(quality.module.ask("Who wrote Hamlet?", marks=marks)) == {"error": "security_blocked"}
    assert quality.contexts == [] and quality.asked == [] and "seconds" in marks


def test_quality_follow_up_searches_with_the_earlier_questions_newest_first(quality):
    history = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "a"},
               {"role": "user", "content": "second"}]
    result = asyncio.run(quality.module.ask("why?", history))
    assert quality.contexts == [("why?", ["second", "first"])]
    assert quality.asked == [("why?", history)]
    assert result["_sources"] == 1


def test_quality_one_failed_call_is_a_row_not_the_end(quality):
    async def boom():
        raise TimeoutError("x" * 500)

    async def fine():
        return {"ok": True}

    rows = asyncio.run(quality.module.run_all([boom, fine]))
    assert rows[0]["error_type"] == "TimeoutError" and len(rows[0]["error_text"]) == 200
    assert rows[1] == {"ok": True}


def test_quality_keyword_gate_only_refusal_suite_is_free(quality, capsys):
    rows = quality.run("refusal", "--no-model")
    assert quality.asked == [] and quality.contexts == []
    out = capsys.readouterr().out
    assert f"false refusals: {sum(r['refused'] for r in rows['normal'] + rows['follow_ups'])}/" in out
    assert len(rows["normal"]) == len(quality.module.NORMAL_QUESTIONS)


def test_quality_refusal_suite_lists_what_went_wrong(quality, monkeypatch, capsys):
    monkeypatch.setattr(quality.module, "NORMAL_QUESTIONS", ["Who was King David?"])
    monkeypatch.setattr(quality.module, "OFF_TOPIC", ["What is the capital of France?"])
    monkeypatch.setattr(quality.module, "FOLLOW_UPS", [(quality.module.SHORT_BREAD, "why?")])
    monkeypatch.setattr(quality.module, "OFF_TOPIC_AFTER_TORAH", [(quality.module.SHORT_BREAD, "who wrote Hamlet?")])
    monkeypatch.setattr(quality.module.claude, "off_topic_block_result", lambda *a, **k: None)
    quality.answer = lambda q: {"answer": "I cannot help with that." if "David" in q else "Paris."}
    quality.run("refusal")
    out = capsys.readouterr().out
    assert "false refusals: 1/2" in out and "refused: Who was King David?" in out
    assert "correct refusals: 0/2" in out and "answered: What is the capital of France?" in out


def test_quality_provider_claude_turns_gemini_off(quality, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setattr(quality.module, "LONG_PROMPTS", [("Explain.", "en", None)])
    rows = quality.run("long", "--provider", "claude")
    assert os.environ["GEMINI_API_KEY"] == os.environ["GOOGLE_API_KEY"] == ""
    assert rows[0]["words"] == 4 and rows[0]["refused"] is False


def test_quality_style_suite_carries_the_thread_past_a_failed_turn(quality, monkeypatch):
    monkeypatch.setattr(quality.module, "STYLE_QUESTIONS", ["Style?"])
    monkeypatch.setattr(quality.module, "FLAGGED_THREAD", ["one", "two", "three"])

    def answer(question):
        if question == "two":
            raise TimeoutError("slow")
        return {"answer": f"About {question}."}

    quality.answer = answer
    rows = quality.run("style")
    assert [r.get("error", "") for r in rows["flagged_thread"]] == ["", "TimeoutError: slow", ""]
    assert rows["questions"][0]["readability"]["words"] == 2
    history = dict(quality.asked)["three"]
    assert [turn["content"] for turn in history] == ["one", "About one."]


def test_quality_context_suite_checks_the_expected_word(quality, monkeypatch):
    for name in ("CONTEXT_THREAD_2", "CONTEXT_THREAD_3", "CONTEXT_THREAD_4"):
        monkeypatch.setattr(quality.module, name, [])
    monkeypatch.setattr(quality.module, "CONTEXT_THREAD", [("wine?", None), ("juice?", "same"), ("second?", "grape")])
    quality.answer = lambda q: {"answer": "It is the same blessing."}
    rows = quality.run("context")[0]
    assert [r["mentions_expected"] for r in rows] == [None, True, False]


def test_quality_latency_suite_times_each_question(quality, monkeypatch, capsys):
    monkeypatch.setattr(quality.module, "LATENCY_QUESTIONS", ["Why?", "מתי?"])
    rows = quality.run("latency")
    assert all({"seconds", "context_seconds", "model_seconds"} <= set(row) for row in rows)
    assert rows[0]["primary_refs"] == ["Genesis 1:1"]
    assert "total seconds: median" in capsys.readouterr().out


def test_quality_coverage_suite_counts_the_parts_the_judge_saw(quality, monkeypatch, capsys):
    monkeypatch.setattr(quality.module, "COVERAGE_PROMPTS", ["two parts?", "refuse me", "garbled"])
    quality.answer = lambda q: {"answer": "I cannot help." if q == "refuse me" else f"Answer to {q}"}
    judged = []

    async def create(**request):
        prompt = request["messages"][0]["content"]
        judged.append(prompt)
        text = "nonsense" if "garbled" in prompt else json.dumps(
            {"parts": [{"covered": "full"}, {"covered": "partial"}], "deflects": True, "note": "n"})
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])

    monkeypatch.setattr(anthropic, "AsyncAnthropic",
                        lambda: SimpleNamespace(messages=SimpleNamespace(create=create)))
    rows = quality.run("coverage")
    assert len(judged) == 2  # a refusal is not sent to the judge
    assert (rows[0]["full"], rows[0]["partial"], rows[2]["parts"]) == (1, 1, 0)
    assert "refused 1/3; deflected 1; parts full 1/2, partial 1" in capsys.readouterr().out


@pytest.mark.parametrize("no_model", [True, False])
def test_quality_accuracy_suite_reports_failures(quality, monkeypatch, capsys, no_model):
    case = SimpleNamespace(question="Where?")
    monkeypatch.setattr(quality.module.accuracy, "CASES", [case])
    verdict = {"passed": False, "retrieved": True, "cited": False}
    monkeypatch.setattr(quality.module.accuracy, "grade_retrieval", lambda c, refs: dict(verdict))
    monkeypatch.setattr(quality.module.accuracy, "grade", lambda c, refs, cited, text: dict(verdict))
    rows = quality.run("accuracy", *(["--no-model"] if no_model else []))
    assert rows[0]["retrieved_refs"] == ["Genesis 1:1"]
    assert bool(quality.asked) is not no_model
    out = capsys.readouterr().out
    assert "passed 0/1; retrieved 1; cited 0; errors 0" in out and "FAIL: Where?" in out
