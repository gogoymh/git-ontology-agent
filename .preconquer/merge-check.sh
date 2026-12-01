#!/bin/sh
# Preconquer runs this before it merges a mission into preconquer-gogoymh (PRE-1977). The GitHub CI that ran
# scripts/test_timing.py was removed on 2026-12-01, after it had failed eight pushes in a row on new test modules
# with no CPU budget; this runs the same check before the merge instead of after it.
# A Mac under load runs these git-heavy tests about 5x slower than CI's runner, so the wall-clock limit here is
# 150 s per module (CI's 30 s x 5); the per-module CPU budgets in tests/time_budgets.json hold either way.
set -e
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
echo "[merge-check] scripts/test_timing.py --limit ${GOA_TIMING_LIMIT:-150}"
exec "$PY" scripts/test_timing.py --limit "${GOA_TIMING_LIMIT:-150}"
