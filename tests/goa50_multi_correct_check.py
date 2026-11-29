"""Checks for GOA-50, several claims corrected in one request (mission criteria; not a unittest).

    python3 tests/goa50_multi_correct_check.py bench      # the two order cases exist, differ only in order, and pass
    python3 tests/goa50_multi_correct_check.py counts     # tasks.json, baseline.json and README agree on 57 cases
    python3 tests/goa50_multi_correct_check.py accuracy   # the whole benchmark passes, no accuracy drop vs baseline

Each one exits 0 only when it holds. They share no state, so they can run at the same time.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import benchmark as bench  # noqa: E402

CASES = ("inv_multi_correction_parent_first", "inv_multi_correction_child_first")
SUITE_KEYS = ("relation_cases", "invalidation_cases", "merge_cases", "scenario_cases")
TOTAL = 57


def fail(msg):
    sys.exit("goa50_multi_correct_check: " + msg)


def _tasks():
    return json.loads(bench.DEFAULT_TASKS_PATH.read_text(encoding="utf-8"))


def bench_cases():
    by_id = {c["id"]: c for c in _tasks()["invalidation_cases"]}
    missing = [i for i in CASES if i not in by_id]
    if missing:
        fail("missing benchmark cases: %s" % missing)
    first, second = (by_id[i] for i in CASES)
    ids = [[c["id"] for c in case["corrections"]] for case in (first, second)]
    if len(ids[0]) < 2 or ids[1] != ids[0][::-1]:
        fail("the two cases must correct the same claims in opposite order, got %s" % ids)
    same = [k for k in ("initial_claims", "expected_invalid", "expected_confirmed", "expected_values")
            if first.get(k) != second.get(k)]
    if same or sorted(first["expected_superseded_ids"]) != sorted(second["expected_superseded_ids"]):
        fail("the two cases expect different results: %s" % (same or ["expected_superseded_ids"]))
    if not set(ids[0]) <= set(first["expected_confirmed"]):
        fail("every corrected claim must be expected confirmed: %s" % first["expected_confirmed"])
    for cid in CASES:
        got = bench.run_benchmark(bench.DEFAULT_TASKS_PATH, ("invalidation",), 1, cid)["suites"]["invalidation"]["cases"]
        if len(got) != 1 or not got[0]["passed"]:
            fail("%s did not pass: %s" % (cid, json.dumps(got, ensure_ascii=False)))
    print("ok bench: %s corrected in both orders, invalid %s" % (" + ".join(ids[0]), first["expected_invalid"]))


def counts():
    tasks = _tasks()
    in_tasks = sum(len(tasks[k]) for k in SUITE_KEYS)
    base = json.loads(bench.DEFAULT_BASELINE_PATH.read_text(encoding="utf-8"))
    in_base = (base["summary"]["total_cases"], base["summary"]["passed_cases"],
               sum(len(s["cases"]) for s in base["suites"].values()), sum(s["total"] for s in base["suites"].values()))
    found = re.findall(r"(\d+) fixed cases", (ROOT / "README.md").read_text(encoding="utf-8"))
    if in_tasks != TOTAL or set(in_base) != {TOTAL} or found != [str(TOTAL)]:
        fail("case counts differ: tasks.json %d, baseline.json %s, README %s, want %d" % (in_tasks, in_base, found, TOTAL))
    recorded = {c["id"]: c["passed"] for c in base["suites"]["invalidation"]["cases"]}
    if not all(recorded.get(i) for i in CASES):
        fail("baseline.json does not record %s as passed" % list(CASES))
    print("ok counts: %d cases in tasks.json, baseline.json and README" % TOTAL)


def accuracy():
    base = json.loads(bench.DEFAULT_BASELINE_PATH.read_text(encoding="utf-8"))
    current = bench.run_benchmark(bench.DEFAULT_TASKS_PATH, bench.ALL_SUITES, 1, None)
    s = current["summary"]
    if (s["total_cases"], s["passed_cases"]) != (TOTAL, TOTAL):
        failed = [c["id"] for suite in current["suites"].values() for c in suite["cases"] if not c["passed"]]
        fail("%d/%d cases passed, failed: %s" % (s["passed_cases"], s["total_cases"], failed))
    # Latency is left to bench_watch, which re-measures it side by side on a quiet machine.
    cmp = bench.compare_results(base, current, baseline_path=str(bench.DEFAULT_BASELINE_PATH))
    drops = [r for r in cmp["regressions"] if r["kind"] == "accuracy"]
    if drops or "overall_accuracy" not in cmp["deltas"]:
        fail("accuracy regressions against %s: %s" % (cmp["baseline"]["commit"], json.dumps(drops, ensure_ascii=False)))
    print("ok accuracy: %d/%d cases, no accuracy drop against %s" % (TOTAL, TOTAL, cmp["baseline"]["commit"]))


if __name__ == "__main__":
    checks = {"bench": bench_cases, "counts": counts, "accuracy": accuracy}
    if len(sys.argv) != 2 or sys.argv[1] not in checks:
        sys.exit(__doc__)
    checks[sys.argv[1]]()
