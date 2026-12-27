#!/usr/bin/env bash
# The whole pytest suite as several processes at once, one coverage result.
# Every test file runs exactly once; the 85% floor on backend/ is the one in
# pytest.ini, applied to the combined result. Used by CI and scripts/finish.sh.
#
#   scripts/test_python.sh             pass/fail only
#   scripts/test_python.sh --coverage  also writes coverage.xml for SonarCloud
#   scripts/test_python.sh --no-cov    tests only, no coverage or floor
#   TEST_JOBS=2 scripts/test_python.sh fewer processes (default 4)
# Anything after that is passed on to pytest.
set -u
cd "$(dirname "$0")/.." || exit 1

PY=.venv/bin/python
[[ -x "$PY" ]] || PY=python
JOBS="${TEST_JOBS:-4}"
OUT="$(mktemp -d "${TMPDIR:-/tmp}/test_python.XXXXXX")"
trap 'rm -rf "$OUT"' EXIT

MODE=floor
COV=(--cov-report= --cov-fail-under=0)
case "${1:-}" in
    --coverage) MODE=xml; COV+=(--cov=app --cov=asgi --cov=api --cov=scripts); shift ;;
    --no-cov) MODE=none; COV=(--no-cov); shift ;;
esac

# Largest files first, dealt out in turn, so the groups finish close together.
# iCloud conflict copies ("test_x 2.py") are left out.
i=0
while IFS= read -r f; do
    echo "$f" >> "$OUT/group.$((i % JOBS))"
    i=$((i + 1))
done < <(find tests -name 'test_*.py' ! -name '* [0-9].py' -exec wc -c {} + | grep -v ' total$' | sort -rn | awk '{print $2}')
[[ "$i" -gt 0 ]] || { echo "no test files found" >&2; exit 1; }

pids=()
for g in "$OUT"/group.*; do
    n="${g##*.}"
    # shellcheck disable=SC2046  # test paths hold no spaces (filtered above)
    COVERAGE_FILE="$OUT/cov.$n" "$PY" -m pytest -q -p no:cacheprovider "${COV[@]}" "$@" \
        $(cat "$g") > "$OUT/log.$n" 2>&1 &
    pids+=("$!")
done

failed=0
n=0
for pid in "${pids[@]}"; do
    if wait "$pid"; then
        tail -1 "$OUT/log.$n"
    else
        failed=1
        echo "== group $n failed"
        tail -150 "$OUT/log.$n"
    fi
    n=$((n + 1))
done

[[ "$MODE" = none ]] && exit "$failed"
export COVERAGE_FILE="$OUT/cov"
"$PY" -m coverage combine -q "$OUT"/cov.[0-9]* || failed=1
floor="$(sed -n 's/.*--cov-fail-under=\([0-9]*\).*/\1/p' pytest.ini)"
"$PY" -m coverage report --include='backend/*' --fail-under="${floor:?no floor in pytest.ini}" | tail -1
[[ "${PIPESTATUS[0]}" -eq 0 ]] || { echo "backend/ coverage is under ${floor}%" >&2; failed=1; }
if [[ "$MODE" = xml ]]; then "$PY" -m coverage xml -q -o coverage.xml || failed=1; fi
exit "$failed"
