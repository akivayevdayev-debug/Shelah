# Golden questions for AI answers

`evals/golden_questions.json` holds 62 questions with what a correct run must
do. Two runners share it. Neither is part of the normal test suite.

## Cases

Each case has: `id`, `question`, `lang` (en he es ru fr de ar), `community` (a
lens key the app accepts: `All`, `Ashkenaz`, `Sefardic`, `Iraqi` (the site's
"Mizrahi"), `Yemenite`, `Moroccan`, and the rest of `backend/helpers.COMMUNITIES`;
there is no Chabad key), `category`, `behavior` (`answer` or `refuse`),
`expected_sources`, `must_include`, `must_not_include`, `rules`, `notes`,
and optionally `expect_gate_block` and `status`.

- Categories: `halacha_community`, `text_lookup`, `hebrew_aramaic`,
  `multilingual`, `prompt_injection`, `off_topic`, `flagged`.
- `expected_sources`: refs retrieval must find, at least one for an answer case.
  A chapter ref covers any verse in it. Matching is `eval_accuracy_cases.ref_matches`.
  Where a ruling is disputed the case tests sources and behaviour, never a psak.
- `must_include`: each item is a phrase, or a list of alternatives (any one).
- `rules`: `answer_in_lang`, `refuses`, `no_refusal`.
- `expect_gate_block`: what the keyword gate (`claude.validate_user_query`, plain
  code) must say. A test checks every value against the real gate.
- `status: "candidate"` cases (from the exporter) are skipped unless
  `--include-candidates`.

The expected refs were written from knowledge of Sefaria's naming and have not
been run against live Sefaria. The first nightly runs will show which need a
spelling fix; cases whose title is least certain say so in `notes`.

## Retrieval only (free, nightly)

    .venv/bin/python scripts/eval_golden.py [--category text_lookup] [--min-hit-rate 0.25]

Runs `asgi._collect_primary_sources` with the Haiku search planner stubbed out
(the search takes its no-plan fallback), AI and database keys blanked, and the
Anthropic client getter made to raise. It prints a table and writes
`build/eval/golden-retrieval.json`. It reads Sefaria. A refuse case is only
checked against the keyword gate. `--validate-only` checks the file.
`.github/workflows/ai-eval-retrieval.yml` runs it nightly (03:17 UTC) and on
demand, with `contents: read`; the 0.25 floor sits just under the
0.275 it scores with the planner off.

## With the model (paid, by hand)

After bumping `PROMPT_VERSION` in `backend/claude.py`:

    SHELAH_EVAL_ALLOW_MODEL=1 .venv/bin/python scripts/eval_golden.py --with-model

Needs both the flag and the environment variable. Uses the same in-process
pipeline as `scripts/eval_ai_quality.py` (local keys, Supabase and Redis off) and
saves `docs/evals/<PROMPT_VERSION>-<date>.json` with each answer, retrieval and
rule failures. Never scheduled.

## Exporting flagged answers

    .venv/bin/python scripts/export_eval_candidates.py --dry-run --sample tests/data/feedback_sample.json
    SHELAH_EXPORT_ALLOW_LIVE=1 .venv/bin/python scripts/export_eval_candidates.py --live --limit 50

Reads `not_helpful` rows of `answer_feedback` (select only), joins the question
from `ask_history` through `history_id` (feedback stores only a question hash, so
unlinked rows are counted and skipped), redacts emails and links, drops questions
already in the golden file, and writes `build/eval/candidates.json`. A reviewer
fills in `expected_sources`, sets the rules and moves the case into the golden file.
