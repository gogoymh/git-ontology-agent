#!/bin/sh
# Build the Ink UI into a private folder and run only the tests whose name matches $1.
# $2 picks the suite: `test` (FakeEngine, the default) or `e2e` (the real Python engine of this checkout).
# Safe to run in parallel: every call compiles into its own ui/build/check.* folder.
set -e
suite=${2:-test}
cd "$(dirname "$0")/../ui"
# a private build sits one folder deeper than dist, so the engine is pointed at this checkout here
PYTHONPATH="$(cd .. && pwd)${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONPATH
[ -d node_modules ] || npm ci --silent
mkdir -p build
out=$(mktemp -d build/check.XXXXXX)
trap 'rm -rf "$out"' EXIT
npx tsc -p . --outDir "$out"
node --test --test-name-pattern="$1" "$out/$suite"/*.test.js > "$out/report" 2>&1 || { cat "$out/report"; exit 1; }
cat "$out/report"
# a pattern that matches no test must not pass
grep -v "$out" "$out/report" | grep -Eq "^✔ .*($1)" || { echo "no test matched: $1"; exit 1; }
