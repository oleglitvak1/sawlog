#!/usr/bin/env bash
# Run every check CI runs, in the order of cheapest first.  Stop at the first failure.
#
#   scripts/check_all.sh [BASE] [--quick]
#
# BASE is the branch the pull request targets (default origin/main).  --quick skips the three
# slow mutation checks (the catalogue, the generated sample, and the check_rules.py sample; a few
# minutes each).
# CI is the judge: this only saves a round trip.  Differences from CI: the python suite runs
# once, on whatever python3 is installed (CI uses 3.10 and 3.13); the generated sample uses the
# seed $PR_NUMBER (default 1), which CI sets to the pull request number; ruff must be exactly
# the version CI pins (RUFF_VERSION below, keep it equal to tests.yml).  The Rust checks are in
# scripts/check_rust.sh, which CI runs as it is.
set -euo pipefail
cd "$(dirname "$0")/.."

RUFF_VERSION=0.16.9
base=origin/main
quick=0
for arg in "$@"; do
  case "$arg" in
    --quick) quick=1 ;;
    -*) echo "check_all: unknown option $arg" >&2; exit 2 ;;
    *) base="$arg" ;;
  esac
done

step() { printf '\n== %s\n' "$*"; }

step "ruff"
if ! command -v ruff >/dev/null; then
  echo "ruff is not installed (CI uses ruff==0.16.9); install it or run the checks by hand" >&2
  exit 2
fi
have=$(ruff --version | awk '{print $2}')
if [ "$have" != "$RUFF_VERSION" ]; then
  echo "ruff $have found, CI pins $RUFF_VERSION: install that version so both agree" >&2
  exit 2
fi
ruff check python scripts

step "script tests"
python3 -m unittest discover -s scripts

step "repo rules against $base"
python3 scripts/check_rules.py "$base"

step "rust"
scripts/check_rust.sh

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

step "generated mutants of scripts/check_rules.py (a sample)"
(cd python && python3 -m tests.generated_mutation_check --target scripts --sample 80 --seed "${PR_NUMBER:-1}")

echo; echo "check_all: OK"
