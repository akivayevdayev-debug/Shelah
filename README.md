# Sh'elah

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.14](https://img.shields.io/badge/python-3.14-blue.svg)](.github/workflows/ci.yml)
[![Deployed on Vercel](https://img.shields.io/badge/deployed%20on-Vercel-black?logo=vercel&logoColor=white)](https://vercel.com)
[![CI](https://github.com/akivayevdayev-debug/Shelah/actions/workflows/ci.yml/badge.svg)](https://github.com/akivayevdayev-debug/Shelah/actions/workflows/ci.yml)
[![Quality gate status](https://sonarcloud.io/api/project_badges/measure?project=akivayevdayev-debug_Shelah_app&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=akivayevdayev-debug_Shelah_app)

[shelah.org](https://shelah.org) is a free website for Jewish learning. Sh'elah (שאלה) is Hebrew for "question."

It has three parts:

- A library of Jewish texts from Sefaria, with commentary, word translations, and customs listed by community.
- An AI assistant that answers questions about Jewish law, texts, history, and customs, and cites the sources it used.
- Daily tools: prayer times (zmanim) and candle lighting for your location, a Hebrew calendar with the weekly parasha, and a siddur.

Sh'elah is for learning. The AI is not a rabbi and does not give rulings, and every answer says to ask your own rabbi about a practical question.

I build and maintain the site on my own, with AI coding tools. If something is broken, email contact@shelah.org.

## Features

Library and prayer:

- Hebrew and English side by side, with commentary and tap-to-translate words
- Customs datasets for 13 communities, including Ashkenazi, Sephardi, Yemenite, Moroccan, Persian, Syrian, Bukharian, Iraqi, Ethiopian, and Georgian
- Prayer services by nusach
- Daily study schedules such as Daf Yomi and Mishna Yomit

AI assistant:

- Answers multi-part questions with numbered source citations
- Helps with related tasks, such as writing a d'var Torah or planning a seder
- Declines questions with no Jewish connection, and points medical, mental-health, and abuse questions to professional help
- Lets readers rate, comment on, and share answers

Calendar:

- Zmanim, candle lighting, and fast start and end times by location
- Holiday details with links into the texts
- A calendar feed you can subscribe to

Across the site:

- Interface in English, Hebrew, Spanish, Russian, French, German, and Arabic
- Light and dark themes, phone to desktop layouts, keyboard and screen-reader support
- A permanent link for every text, prayer, calendar day, and shared answer
- Installable as an app, with offline access to pages you have already opened
- Optional accounts for bookmarks, preferences, and conversations, with self-service data export and deletion

## How the AI works

A question to `POST /ask` goes through these steps:

1. The request passes the rate limit, guest limit, and daily budget checks.
2. `backend/rag.py` collects passages from Sefaria, matching community customs, and the reader's saved context if they are signed in.
3. A simple question goes to Gemini (`gemini-3.5-flash-lite`) and a harder one to Claude (`claude-haiku-5-5`). Each is the other's fallback, and both follow the same rules.
4. While answering, the model can call 22 read-only tools (`backend/ai_tools.py`) to look up texts, zmanim, and Hebrew dates. `AI_AGENTIC_TOOLS=false` turns this off.
5. The answer is checked and its citations are matched to the sources before it is shown.

The system prompt sets the order in which sources may be used:

1. Direct citations from Sefaria: Tanakh, Talmud, Mishneh Torah, Shulchan Aruch, and the major commentaries
2. Broader matches from Sefaria, HebrewBooks, and Halachipedia
3. Acharonim and modern poskim
4. The model's own knowledge, only when the first three are empty or contradict each other

Web search is a last resort for facts the texts can't settle, such as whether a product is kosher. It is limited to a short list of Orthodox sites and can't be the only basis for a halachic answer. Readers can turn it off.

Safety measures:

- Every answer carries a disclaimer that can't be dismissed, and the AI may not present itself as a rabbi.
- A classifier replaces answers about medical, self-harm, abuse, or dangerous topics with a referral to professional help.
- The minimum age is 13, or 16 in the EU and UK. Sensitive topics are answered in clinical, educational language. See the [age and safety policy](docs/AGE_AND_SAFETY_POLICY.md).
- Retrieved text is treated as untrusted to limit prompt injection, and links in answers are sanitized.
- Spending is capped per user and per day. A Turnstile bot check for anonymous questions is built but off by default (`TURNSTILE_ENABLED`).

The site's [AI disclosure](https://shelah.org/ai-disclosure) explains which AI services are used and how data is handled. [docs/AI_TOOLS.md](docs/AI_TOOLS.md) covers the tools.

## Architecture

FastAPI (`asgi.py`) handles `/ask` and the async health check. Every other route belongs to a Flask app (`app.py`) mounted inside it, mostly as blueprints in `backend/`.

```
Browser
  |
Vercel: static files from the CDN, everything else to asgi.py
  |
asgi.py (FastAPI)
  |-- /ask: limits -> retrieval and tools -> model -> response
  |-- app.py (Flask): pages and /api/* through backend/routes_*.py
        |
        |-- Supabase: preferences, bookmarks, conversations, history, usage log
        |-- Upstash Redis: rate limits and shared cache
        |-- Sefaria: texts, search, library
        |-- Hebcal: calendar and zmanim
        |-- Gemini and Claude: answers
        |-- MyMemory and Google Translate: translation fallback
```

Clerk handles sign-in. Errors go to Sentry and a Discord webhook. The frontend is plain HTML, CSS, and JavaScript modules with Tailwind, and has no framework.

| Path | Purpose |
|---|---|
| `backend/ask_pipeline.py`, `backend/claude.py` | The `/ask` flow, model calls, prompts, and safety classifier |
| `backend/rag.py`, `backend/ai_tools.py` | Context retrieval and the AI's tools |
| `backend/sefaria.py`, `backend/sefaria_library.py` | Sefaria client and library tree |
| `backend/calendar_service.py`, `backend/zmanim_engine.py` | Calendar and prayer times |
| `backend/customs.py`, `customs/` | Community customs code and data |
| `backend/auth.py` | Clerk token verification |
| `backend/rate_limit.py`, `backend/cost_gates.py`, `backend/cost_meter.py` | Rate limits, AI budgets, and usage records |
| `backend/cache.py`, `backend/cache_policy.py` | Shared cache and HTTP cache headers |
| `backend/health_check.py` | Circuit breakers for outside services |
| `templates/`, `static/` | Pages, scripts, styles, and the service worker |
| `locales/` | Interface translations |
| `scripts/` | Build and maintenance scripts, with SQL in `scripts/sql/` |
| `tests/`, `tests_js/` | Python and JavaScript tests |

[docs/SERVICE_ARCHITECTURE.md](docs/SERVICE_ARCHITECTURE.md) has the full description.

## Run it locally

You need Python 3.14, Node.js for the frontend build and tests, a Clerk project, a Supabase project, and a Gemini or Anthropic API key.

```bash
git clone https://github.com/akivayevdayev-debug/Shelah.git
cd Shelah

python3 -m venv .venv
source .venv/bin/activate      # on Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env           # then fill in your keys
uvicorn asgi:app --reload --port 5002
```

Set at least these in `.env`:

- `FLASK_SECRET_KEY`
- `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, or both
- `CLERK_PUBLISHABLE_KEY` and `CLERK_JWT_ISSUER`
- `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, and `SUPABASE_SECRET_KEY`

[docs/ENVIRONMENT.md](docs/ENVIRONMENT.md) lists every variable and its default. `python3 app.py` runs Flask alone on port 5001, without `/ask`.

## Tests

```bash
pip install -r requirements-dev.txt
npm install

pytest
npm test
```

The tests run offline with outside services mocked, so they need no real keys. The build fails if coverage of `backend/` drops below 85%.

`npm run finish` runs the asset builds, lint, and both test suites before a commit. `npm run probe` checks pages in a real browser. On GitHub, CI also runs secret and dependency scans, WCAG 2.1 AA checks in light and dark themes, and SonarCloud.

## Deploy

shelah.org runs on Vercel. Set the environment variables in the Vercel dashboard, then:

```bash
vercel link       # first time only
vercel deploy     # preview
vercel --prod     # production
```

To host it yourself:

```bash
uvicorn asgi:app --host 0.0.0.0 --port 8000 --workers 4
```

Before a public deploy:

- Decide on `CLERK_ENFORCE_AUTH`. `.env.example` sets it to `false` for local work. shelah.org also uses `false` so visitors can ask without an account; account features still require sign-in.
- Set `DAILY_BUDGET_USD`, the site-wide daily limit on AI spending. It is off when unset; the per-user limit defaults to $2.
- Set `CRON_SECRET`, which protects the daily budget and data-retention jobs in `vercel.json`.

## Documentation

| Doc | What's in it |
|---|---|
| [SERVICE_ARCHITECTURE.md](docs/SERVICE_ARCHITECTURE.md) | How the modules fit together and how a request flows through them |
| [API.md](docs/API.md) | Every route: method, path, params, auth, response |
| [ENVIRONMENT.md](docs/ENVIRONMENT.md) | Every environment variable |
| [AI_TOOLS.md](docs/AI_TOOLS.md) | The AI's tools and how they are used |
| [OBSERVABILITY.md](docs/OBSERVABILITY.md) | Logging, request IDs, Sentry, cost tracking, circuit breakers |
| [FRONTEND.md](docs/FRONTEND.md) | Templates, theming, motion rules, JS module map |
| [DATABASE.md](docs/DATABASE.md) | The Supabase schema and access rules |
| [DEVELOPER_NOTES.md](docs/DEVELOPER_NOTES.md) | A map of the code, local setup, and troubleshooting |
| [SECURITY.md](docs/SECURITY.md) | Security controls, open items, and how to report a vulnerability |
| [PRIVACY_OPERATIONS.md](docs/PRIVACY_OPERATIONS.md) | Account deletion flow, data retention, GDPR records, breach response |
| [DPIA.md](docs/DPIA.md) | Data Protection Impact Assessment for the AI |
| [RUNBOOKS.md](docs/RUNBOOKS.md) | Deploying, rolling back, incidents, backups, spend guardrails |
| [AGE_AND_SAFETY_POLICY.md](docs/AGE_AND_SAFETY_POLICY.md) | Age policy and the age-appropriate AI output layer |
| [LAUNCH_CHECKLIST.md](docs/LAUNCH_CHECKLIST.md) | Launch requirements and their status |
| [ACCESSIBILITY_AUDIT.md](docs/ACCESSIBILITY_AUDIT.md) | WCAG 2.1 AA color-contrast audit, light and dark |
| [CONTENT_QA.md](docs/CONTENT_QA.md) | How religious accuracy is reviewed |

The [changelog](CHANGELOG.md) lists changes over time.

## Contributing

Issues and small pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) covers setup, tests, and coding rules, and the [code of conduct](CODE_OF_CONDUCT.md) applies.

Please report security problems by email, not in a public issue. The address is in [docs/SECURITY.md](docs/SECURITY.md) under "Reporting a vulnerability."

## License

The code is [MIT licensed](LICENSE). The text, branding, and media on the Sh'elah site are © 2026, all rights reserved.

Third-party content keeps its own license, and the MIT license does not cover it. That includes texts from Sefaria (CC0, CC-BY, CC-BY-NC, or public domain, depending on the text), Hebcal, Wikipedia (CC-BY-SA), Halachipedia, HebrewBooks, and the fonts and libraries the site uses. See [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
