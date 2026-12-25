#!/bin/sh
# Preconquer runs this before it merges a mission into the work branch (PRE-1977). The GitHub CI that ran
# scripts/test_timing.py was removed on 2026-12-01, after it had failed eight pushes in a row on new test modules
# with no CPU budget; this runs the same check before the merge instead of after it.
# A Mac under load runs these git-heavy tests about 5x slower than CI's runner, so the wall-clock limit here is
# 150 s per module (CI's 30 s x 5); the per-module CPU budgets in tests/time_budgets.json hold either way.
# Each module runs in its own process, four at a time (GOA_TEST_JOBS); the CPU budgets are still per module.
set -e
cd "$(dirname "$0")/.."
PY=$(command -v "${PYTHON:-python3}")
# Apple's /usr/bin/git launches the selected developer tool for each Git subprocess.
# Resolve that tool once for the Git-heavy suite, preserving custom Git installations.
if [ "$(command -v git)" = /usr/bin/git ] && [ "$(uname -s)" = Darwin ]; then
    if git_tool=$(xcrun --find git); then
        PATH="$(dirname "$git_tool"):$PATH"
        export PATH
    fi
fi
JOBS=${GOA_TEST_JOBS:-4}
echo "[merge-check] scripts/test_timing.py --limit ${GOA_TIMING_LIMIT:-150} --jobs $JOBS"
exec "$PY" scripts/test_timing.py --limit "${GOA_TIMING_LIMIT:-150}" --jobs "$JOBS"
