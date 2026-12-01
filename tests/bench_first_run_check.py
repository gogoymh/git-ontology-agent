"""Checks the recorded first bench_watch run at a0d96a3 against baseline 52faeea (mission criterion; not a unittest).

    python3 tests/bench_first_run_check.py
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
path = ROOT / "benchmarks" / "runs" / "a0d96a3.json"
if not path.exists():
    sys.exit("bench_first_run_check: %s is missing" % path.relative_to(ROOT))
rec = json.loads(path.read_text(encoding="utf-8"))
base = json.loads((ROOT / "benchmarks" / "baseline.json").read_text(encoding="utf-8"))
base_commit = base["git"]["commit"]

assert rec["commit"].startswith("a0d96a3"), rec["commit"]
assert rec["previous_source"].endswith("benchmarks/baseline.json"), "first run must compare with the baseline"
assert rec["previous_commit"] == base_commit, "previous_commit %s != baseline %s" % (rec.get("previous_commit"), base_commit)
if rec.get("paired_latency") is not None:
    assert rec["paired_latency"]["previous_commit"] == base_commit, (
        "paired_latency.previous_commit %s != baseline %s" % (rec["paired_latency"].get("previous_commit"), base_commit)
    )
merges = rec["merges"]
assert any("[GOA-17]" in subject for subject in merges), "GOA-17 merge is not in the compared range: %s" % merges
history = subprocess.run(
    ["git", "log", "--merges", "--fixed-strings", "--grep=[GOA-14]", "-1", "--format=%H", rec["commit"]],
    cwd=ROOT, check=True, capture_output=True, text=True,
).stdout
assert history.strip(), "GOA-14 merge is not in %s history" % rec["commit"][:7]
deltas = rec["comparison"]["deltas"]
for metric in ("overall_accuracy", "relation_accuracy", "merge_accuracy", "scenario_pass_rate",
               "submit_ack_p50_ms", "serve_roundtrip_p50_ms"):
    assert metric in deltas, "no comparison for %s" % metric
assert isinstance(rec["passed"], bool) and rec["passed"] == (not rec["regressions"]), "regression verdict missing"
assert rec["comparison"]["passed"] == rec["passed"], "comparison.passed disagrees with passed"
if rec["passed"]:
    assert not rec["comparison"]["regressions"], "dismissed flags stayed in comparison.regressions"
    stale = [m for m, d in deltas.items() if d.get("status") == "regression"]
    assert not stale, "passed record still marks %s as regression in comparison.deltas" % stale
paired = rec.get("paired_latency") or {}
for metric in paired.get("flagged", []):
    if metric in paired.get("confirmed", []):
        continue
    delta = deltas[metric]
    assert delta["status"] == "dismissed", "%s was dismissed side by side but its status is %s" % (metric, delta["status"])
    judged = delta.get("judged_on") or {}
    for side in ("previous", "current"):
        assert judged.get(side + "_ms") == paired["best_p50_ms"][side][metric], (
            "%s judged_on.%s_ms %s != side-by-side %s" % (metric, side, judged.get(side + "_ms"),
                                                         paired["best_p50_ms"][side][metric]))
    assert judged["current_ms"] == rec["kept_latency"][metric], "%s judged value differs from kept_latency" % metric
print("ok first run a0d96a3: %s, accuracy %.4f, %d metrics compared" % (
    "no regression" if rec["passed"] else "regression in " + ", ".join(r["metric"] for r in rec["regressions"]),
    rec["summary"]["overall_accuracy"], len(deltas)))
