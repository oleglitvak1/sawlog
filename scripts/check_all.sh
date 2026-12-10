#!/usr/bin/env bash
# Run every check CI runs, in the order of cheapest first.  Stop at the first failure.
#
#   scripts/check_all.sh [BASE] [--quick]
#
# BASE is the branch the pull request targets (default origin/main).  --quick skips the two
# slow mutation checks (the catalogue, a few minutes; the generated sample, a few minutes).
# CI is the judge: this only saves a round trip.  Ruff is pinned like CI (see tests.yml).
set -euo pipefail
cd "$(dirname "$0")/.."

base=origin/main
quick=0
for arg in "$@"; do
  case "$arg" in
    --quick) quick=1 ;;
    *) base="$arg" ;;
  esac
done

step() { printf '\n== %s\n' "$*"; }

step "ruff"
if ! command -v ruff >/dev/null; then
  echo "ruff is not installed (CI uses ruff==0.16.9); install it or run the checks by hand" >&2
  exit 2
fi
ruff check python scripts

step "script tests"
python3 -m unittest discover -s scripts

step "repo rules against $base"
python3 scripts/check_rules.py "$base"

step "python suite"
(cd python && python3 -m unittest discover -s tests -t .)

if [ "$quick" = 1 ]; then
  echo; echo "check_all: quick checks OK (mutation checks skipped)"
  exit 0
fi

step "mutation catalogue"
(cd python && python3 -m tests.mutation_check)

step "generated mutants (a sample, as on pull requests; run the full check when code or tests changed)"
(cd python && python3 -m tests.generated_mutation_check --sample 250 --seed "${PR_NUMBER:-1}")

echo; echo "check_all: OK"
