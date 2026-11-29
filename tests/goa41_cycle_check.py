"""Checks for GOA-41, the invalidation benchmark drop at 8974358 (mission criteria; not a unittest).

    python3 tests/goa41_cycle_check.py guard      # inv_cycle_guard passes; the changed claim stays confirmed
    python3 tests/goa41_cycle_check.py metrics    # the full benchmark scores 1.0 on the three dropped metrics
    python3 tests/goa41_cycle_check.py correct    # correcting a claim inside a cycle keeps the new value
    python3 tests/goa41_cycle_check.py baseline   # no accuracy regression against benchmarks/baseline.json

Each one exits 0 only when it holds. They share no state, so they can run at the same time.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import benchmark as bench  # noqa: E402
from goa.ontology import ASSUMPTION, CONFIRMED, DECISION, INVALID, SUPERSEDED, Claim, State  # noqa: E402

DROPPED = ("invalidation_exact_match", "invalidation_f1", "overall_accuracy")


def fail(msg):
    sys.exit("goa41_cycle_check: " + msg)


def guard():
    case = next(c for c in json.loads(bench.DEFAULT_TASKS_PATH.read_text(encoding="utf-8"))["invalidation_cases"]
                if c["id"] == "inv_cycle_guard")
    report = bench.run_benchmark(bench.DEFAULT_TASKS_PATH, ("invalidation",), 1, "inv_cycle_guard")
    got = report["suites"]["invalidation"]["cases"]
    if len(got) != 1 or not got[0]["passed"]:
        fail("inv_cycle_guard did not pass: %s" % json.dumps(got, ensure_ascii=False))
    # The same graph outside the harness: the changed claim keeps its status, the rest of the cycle is redone.
    state = bench._build_state(case["initial_claims"])
    invalid = state.invalidate(case["changed_ids"])
    status = {c.id: c.status for c in state}
    if invalid != ["c2", "c3"]:
        fail("invalidate(['c1']) returned %s, want ['c2', 'c3']" % invalid)
    if status != {"c1": CONFIRMED, "c2": INVALID, "c3": INVALID, "indep": CONFIRMED}:
        fail("statuses after the change: %s" % status)
    print("ok guard: inv_cycle_guard passes, invalid %s, c1 stays %s" % (invalid, status["c1"]))


def metrics():
    summary = bench.run_benchmark(bench.DEFAULT_TASKS_PATH, bench.ALL_SUITES, 1, None)["summary"]
    low = {m: summary.get(m) for m in DROPPED if summary.get(m) != 1.0}
    if low or summary["passed_cases"] != summary["total_cases"]:
        fail("metrics below 1.0: %s (%s/%s cases)" % (low, summary["passed_cases"], summary["total_cases"]))
    print("ok metrics: %s all 1.0 (%d/%d cases)" % (", ".join(DROPPED), summary["passed_cases"], summary["total_cases"]))


def correct():
    state = State([
        Claim("c1", ASSUMPTION, "1", "req.1", depends_on=["c2"]),
        Claim("c2", DECISION, "2", "req.1", depends_on=["c1"]),
        Claim("c3", DECISION, "3", "req.1", depends_on=["c2"]),
        Claim("indep", DECISION, "ok", "req.1"),
    ])
    old, invalid = state.correct(Claim("c1", ASSUMPTION, "9", "req.2", depends_on=["c2"]))
    c1 = state.get("c1")
    if old is None or old.value != "1":
        fail("correct() did not return the old claim: %s" % (old.to_dict() if old else None))
    if (c1.value, c1.status, c1.prev, c1.corrects) != ("9", CONFIRMED, "1", "req.1"):
        fail("corrected claim is %s" % c1.to_dict())
    if invalid != ["c2", "c3"]:
        fail("correct() invalidated %s, want ['c2', 'c3']" % invalid)
    rest = {i: state.get(i).status for i in ("c1#req.1", "c2", "c3", "indep")}
    if rest != {"c1#req.1": SUPERSEDED, "c2": INVALID, "c3": INVALID, "indep": CONFIRMED}:
        fail("statuses after the correction: %s" % rest)
    print("ok correct: c1 = 9 stays confirmed, %s invalid, old value kept as superseded" % invalid)


def baseline():
    base = json.loads(bench.DEFAULT_BASELINE_PATH.read_text(encoding="utf-8"))
    current = bench.run_benchmark(bench.DEFAULT_TASKS_PATH, bench.ALL_SUITES, 1, None)
    cmp = bench.compare_results(base, current, baseline_path=str(bench.DEFAULT_BASELINE_PATH))
    # Latency is left to bench_watch, which re-measures it side by side on a quiet machine.
    drops = [r for r in cmp["regressions"] if r["kind"] == "accuracy"]
    judged = [m for m in DROPPED if m in cmp["deltas"]]
    if drops or len(judged) != len(DROPPED):
        fail("accuracy regressions against %s: %s (compared %s)" % (
            cmp["baseline"]["commit"], json.dumps(drops, ensure_ascii=False), judged))
    print("ok baseline: no accuracy regression against %s (%s)" % (
        cmp["baseline"]["commit"], ", ".join("%s %.4f" % (m, cmp["deltas"][m]["current"]) for m in judged)))


if __name__ == "__main__":
    checks = {"guard": guard, "metrics": metrics, "correct": correct, "baseline": baseline}
    if len(sys.argv) != 2 or sys.argv[1] not in checks:
        sys.exit(__doc__)
    checks[sys.argv[1]]()
