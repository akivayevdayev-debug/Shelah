# Environment variables

Every variable the code actually reads, checked against the `os.environ.get(...)` / `os.getenv(...)` calls in `backend/`, `app.py`, and `asgi.py`. Start from [`.env.example`](../.env.example) for local dev, but don't copy its defaults to production wholesale: set `DAILY_BUDGET_USD` / `CRON_SECRET` explicitly, and treat `CLERK_ENFORCE_AUTH` as a deliberate choice (production sets it to `false` on purpose; see its row).

## Required

No working default in code; the app misbehaves (or a whole feature silently no-ops) without these.

| Variable | Description |
|---|---|
| `FLASK_SECRET_KEY` | Random secret for session signing. Generate one with `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `IP_HASH_SECRET` | Optional. Key for hashing caller IPs and account ids in rate-limit, Turnstile and budget keys (`backend/ip_hash.py`). Falls back to `FLASK_SECRET_KEY`. Changing either resets current rate-limit and anonymous-budget counters. |
| `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` | At least one AI provider. Gemini is checked first, and Anthropic is the fallback |
| `CLERK_PUBLISHABLE_KEY` | Clerk Dashboard → API Keys (accepts `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` as a fallback name) |
| `CLERK_JWT_ISSUER` | Clerk Dashboard → API Keys → "Frontend API URL", e.g. `https://xxx.clerk.accounts.dev` |
| `SUPABASE_URL` | Supabase project URL, e.g. `https://xyz.supabase.co` |
| `SUPABASE_PUBLISHABLE_KEY` | Supabase publishable key (`sb_publishable_...`, safe to expose in browser) |
| `SUPABASE_SECRET_KEY` | Supabase secret key (`sb_secret_...`). Never expose it to the client |

## Optional

Every value below already has a working default in code. Set one only to override it.

| Variable | Default | Description |
|---|---|---|
| `FLASK_ENV` | `development` | `development` or `production`. It also drives `CLERK_ENFORCE_AUTH`'s auto-default (below) and whether `VALIDATE_CUSTOMS_AT_STARTUP` runs by default |
| `FLASK_DEBUG` | `false` | Enables Flask's debug/reloader mode. It is only read in the `python3 app.py` direct-run path (`app.py`'s `__main__` block); has no effect under `uvicorn`/`gunicorn` |
| `PORT` | `5001` | Server port for plain Flask mode |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini model name override |
| `GEMINI_COOLDOWN_SECONDS` | `2700` | How long `/ask` uses Claude only after Gemini fails twice in a row with real errors (`backend/health_check.py`); clamped to 1800–3600. The first request after it tries Gemini again, and a failure starts another full cooldown |
| `GOOGLE_API_KEY` | — | Fallback for `GEMINI_API_KEY` (checked second); once resolved, both are normalized to the same value so the Gemini SDK doesn't warn about a mismatch |
| `AI_AGENTIC_TOOLS` | `true` | The AI's tool-use loop (`backend/ask_pipeline.py::run_agentic_ask`, 22 tools in `backend/ai_tools.py`): it can look things up while it answers. A failed, empty or slow loop (past `ask_pipeline.AI_AGENTIC_BUDGET_SECONDS`, 25 s) is answered on the plain path. `false` answers from the up-front retrieval context only. Each tool round is another metered model call. See [AI_TOOLS.md](AI_TOOLS.md) |
| `AI_WEB_SEARCH` | `1` | `0` turns the AI's last-resort web lookup off for everyone (see [AI_TOOLS.md](AI_TOOLS.md#last-resort-web-lookup)). Readers can also switch it off for themselves under Web search in the chat menu |
| `AI_WEB_SEARCH_TIMEOUT_SECONDS` | `20` | Time allowed for the one Claude web search on the Orthodox allow-list (minimum 5). A lookup also needs 25s of the overall AI budget left, otherwise the answer is written without it. Needs `ANTHROPIC_API_KEY`; web search must be enabled for the Anthropic organisation |
| `AI_FEEDBACK_NOTES` | `1` | `0` stops the server writing its own one-line `ai_note` feedback row for each answer |
| `AI_TOTAL_BUDGET_SECONDS` | `45` | Wall-clock budget (seconds) for a full `/ask` AI synthesis call, shared by the Flask and FastAPI transports. It must stay under `vercel.json`'s `functions.maxDuration` (90s) so the platform never kills the request before the graceful-fallback path can run |
| `PER_USER_DAILY_BUDGET_USD` | `2.00` | Per-caller daily AI-spend ceiling, enforced atomically before every `/ask` model call (`backend/cost_meter.py::check_user_budget_and_enforce`). Set to `"0"` to disable |
| `DAILY_BUDGET_USD` | unset (disabled) | Global daily AI-spend guardrail/alert threshold. Unset disables the check (and `/api/stack/health` then reports `security.cost_breaker.configured: false`). Production runs `10.00` |
| `BOOKMARK_DAILY_SUMMARIES` | `30` | AI summaries of saved bookmarks per account per UTC day; past it (or with the global breaker tripped) the bookmark is saved without one |
| `RATE_LIMIT_REDIS_URL` | unset (in-process fallback) | Shared store for the unified rate-limit middleware (`backend/rate_limit.py`). Per-process only until pointed at a shared store (e.g. Upstash Redis over `rediss://`), which matters on Vercel Fluid where several instances run at once. Production uses Upstash Redis (confirmed 2026-08-26); a malformed URL falls back to the in-process store with a CRITICAL log instead of failing boot |
| `RATELIMIT_ENABLED` | `true` | Kill switch for the whole rate-limit middleware; read once at import time |
| `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` | — | Fallback name for `CLERK_PUBLISHABLE_KEY` |
| `CLERK_AUDIENCE` | — | Audience claim expected in Clerk JWTs. Recommended for production; unset skips JWT audience verification entirely |
| `CLERK_ENFORCE_AUTH` | `true` when `VERCEL=1` or `FLASK_ENV=production`, else `false` | Explicitly force auth enforcement on protected `/api/*` routes, overriding the runtime-based auto-default. `.env.example` ships `false` for local development. On the production Vercel project it is set explicitly to `false` on purpose (operator-confirmed; checked 2026-10-03 with `vercel env run`), which overrides the `true` default there so anonymous visitors can use `/ask`. Removing the variable or setting it to `true` would make signed-out callers get `401` (`docs/SECURITY.md` §6) |
| `CLERK_SECRET_KEY` | — | Required for `/api/user/delete-account` to also delete the Clerk identity itself (not just Supabase rows) via Clerk's Backend API (`backend/routes_privacy.py`). Without it, account deletion still wipes Supabase data but reports `clerk_deleted=false` |
| `SEFARIA_API` / `SEFARIA_V3_API` | `https://www.sefaria.org.il/api` / `.../api/v3` | Sefaria API base URL overrides. Mainly used to point at a mock endpoint in CI/tests |
| `VALIDATE_CUSTOMS_AT_STARTUP` | unset (off in production runtime, on elsewhere) | Validates the customs corpus at startup; skip in production to avoid billing cold-start CPU |
| `LOG_LEVEL` | `INFO` | Root log level: `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `SENTRY_DSN` / `SENTRY_DSN_BROWSER` | — | Sentry error tracking (server / browser). It is a true no-op until set |
| `ERROR_LOG_WEBHOOK_URL` | — | Also POST backend error payloads to this URL |
| `CRON_SECRET` | — | Shared secret Vercel Cron sends as a Bearer token to `/api/devtools/budget-check` and `/api/devtools/retention-enforce` (see `vercel.json`); only needed on Vercel |
| `ADMIN_USER_IDS` | — (nobody) | Comma-separated Clerk user ids allowed to call the operator-only routes: `/api/devtools/feedback-digest` (the data behind the `/admin/feedback` page) and the other `/api/devtools/*` and `/api/stack/health` diagnostics. Fails closed: unset means 403 for every account |
| `DEPLOY_HASH` | unset (`static/service-worker.js`'s own `CACHE_VERSION`) | Service-worker cache version base. Every Vercel deploy already gets fresh caches (the commit is appended); set this only to force a change between deploys of the same commit |
| `VIEW_TRANSITIONS` | `false` | `true` animates moves between views (home, a text, a prayer, a community, history) with the View Transitions API, for every visitor; browsers without the API just swap. One browser can opt in or out alone with `localStorage.setItem("shelah.viewTransitions", "on" \| "off")` |
| `TEXT_SSR_ENABLED` | `1` | `0`, `false`, `no` or `off` turns the server-side render of text pages (`backend/text_ssr.py`) off without a deploy; the page then loads its text in the browser as before |
| `ASK_PRIMARY_SOURCE_LIMIT` | `4` | How many primary Sefaria sources `/ask` fetches per question; clamped to 1–8 (`app.py`) |
| `SUPABASE_CONVERSATIONS_TABLE`, `SUPABASE_MESSAGES_TABLE`, `SUPABASE_CITATIONS_TABLE`, `SUPABASE_ANSWER_FEEDBACK_TABLE` | `conversations`, `messages`, `citations`, `answer_feedback` | Supabase table names for the conversations feature and answer feedback; override only in a test project |
| `SHELAH_SOURCE_ASSETS` | unset | `1` makes the shell serve the source files under `static/` instead of the committed `static/min/` build (`backend/module_versions.py`); `scripts/build_critical_css.mjs` and the tests that read the sources set it |
| `SUPABASE_PREFS_TABLE`, `SUPABASE_COMMUNITY_KNOWLEDGE_TABLE`, `SUPABASE_USER_MEMORIES_TABLE`, `SUPABASE_STUDY_BOOKMARKS_TABLE`, `SUPABASE_ASK_HISTORY_TABLE` | `user_preferences`, `community_knowledge`, `user_memories`, `study_bookmarks`, `ask_history` | Supabase table-name overrides. Only needed if your tables are named differently from the defaults |
| `DECOYS_ENABLED` | `false` | Answers probes of unused addresses with static invented pages and records them at `/admin/security` (`docs/SECURITY.md` §5). Also read at build time, which writes the pages |
| `DECOY_SECRET` | `FLASK_SECRET_KEY` | Signs the links of those pages and seeds their text. With neither set (16+ characters) the feature stays off |
| `VERCEL`, `VERCEL_ENV`, `VERCEL_GIT_COMMIT_SHA` | — | Set automatically by the Vercel platform (production-runtime detection, Sentry environment/release tagging). Do not set these manually |

**Never commit real values for any of the above.** `.env` is gitignored; use `.env.example`'s blank placeholders as the template.

**Not actually environment variables** (documented here to prevent confusion, since these names surface in tests and older commit messages):
- `STRICT_SUPABASE_RLS` is a hardcoded `True` literal in `app.py`. RLS enforcement is treated as a fixed security posture, not per-deployment config, so setting an environment variable of this name has no effect. The name only appears in test monkeypatches (`tests/test_routes_user.py`, `tests/test_rag.py`).
- `RATE_LIMIT_ASK` and `RATE_LIMIT_DEFAULT` belonged to the removed Flask-Limiter and no longer exist. Rate-limit policy is one code table, `_POLICIES` in `backend/rate_limit.py` (for example `/ask` is 20 per minute anonymous, 40 per minute signed in, 200 per day), deliberately not environment-configurable: a policy change is a code change requiring a redeploy. `/api/stack/health` reports the live policy. The only runtime switches are `RATELIMIT_ENABLED` and `RATE_LIMIT_REDIS_URL` above.

