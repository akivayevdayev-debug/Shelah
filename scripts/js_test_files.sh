#!/usr/bin/env bash
# The JavaScript test files to run: all of them, or with TEST_SHARD=n/4 the
# nth of four groups. Largest files first, each to the group with the least so
# far, so the groups finish close together. Every file is in exactly one group.
set -eu
cd "$(dirname "$0")/.."
IFS=/ read -r shard total <<< "${TEST_SHARD:-1/1}"
[[ "$shard" =~ ^[0-9]+$ && "$total" =~ ^[0-9]+$ && "$shard" -ge 1 && "$shard" -le "$total" ]] || {
    echo "TEST_SHARD must look like 1/4, not '${TEST_SHARD:-}'" >&2
    exit 1
}
wc -c tests_js/*.test.js | awk '$2 != "total" { print $1, $2 }' | LC_ALL=C sort -k1,1nr -k2,2 | awk -v shard="$shard" -v total="$total" '
    { least = 1; for (g = 2; g <= total; g++) if (size[g] + 0 < size[least] + 0) least = g
      size[least] += $1; if (least == shard) print $2 }'
