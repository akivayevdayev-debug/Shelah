#!/usr/bin/env bash
# vercel.json "ignoreCommand": exit 0 skips the deploy, anything else builds.
# (A script because the setting is limited to 256 characters.) Every excluded
# path is one neither the build nor the running site reads; uv.lock and
# requirements.txt are deliberately not excluded. A previous commit that is not
# in the clone makes git fail, which builds.
base="${VERCEL_GIT_PREVIOUS_SHA:-HEAD^}"
git diff --quiet "$base" HEAD -- . \
    ':(exclude)*.md' ':(exclude)docs/**' ':(exclude)tests/**' ':(exclude)tests_js/**' \
    ':(exclude).github/**' ':(exclude)graphify-out/**' ':(exclude).claude/**' ':(exclude).agents/**' \
    ':(exclude)scripts/**' ':(exclude)evals/**' ':(exclude)sentry-discord-relay/**' ':(exclude)package.json' ':(exclude)package-lock.json' \
    ':(exclude).pa11yci.json' ':(exclude).pre-commit-config.yaml' ':(exclude).gitleaks.toml' \
    ':(exclude)eslint.config.*' ':(exclude)tsconfig*.json' ':(exclude)sonar-project.properties' \
    ':(exclude)pytest.ini' ':(exclude)ruff.toml' ':(exclude)requirements.lock.txt' \
    && git diff --quiet "$base" HEAD -- scripts/vercel_build.py
