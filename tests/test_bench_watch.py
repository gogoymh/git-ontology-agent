"""Tests for scripts/bench_watch.py: benchmark each new merge and compare with the previous result.

Each test builds its own throwaway git repository and state folder, so tests can run in parallel
and never touch this checkout. Run one group with, for example:

    python3 -m unittest tests.test_bench_watch.NewMergeTest
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import bench_watch  # noqa: E402


_env = mock.patch.dict(os.environ)


def setUpModule():
    """A session of the app names its own work branch in PRECONQUER_*: these repositories have another one."""
    _env.start()
    for name in [k for k in os.environ if k.startswith("PRECONQUER_")]:
        del os.environ[name]


def tearDownModule():
    _env.stop()


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def init_repo(path: Path) -> None:
    sh(path, "git", "init", "-q", "-b", "preconquer-someone-abc123")
    sh(path, "git", "config", "user.email", "bench@example.invalid")
    sh(path, "git", "config", "user.name", "bench")
    sh(path, "git", "config", "preconquer.workBranch", "preconquer-someone-abc123")
    sh(path, "git", "add", "-A")
    sh(path, "git", "commit", "-q", "-m", "init")


def merge_change(repo: Path, name: str, edit) -> None:
    """Make a change on a side branch and merge it with --no-ff, like a mission merge."""
    sh(repo, "git", "checkout", "-q", "-b", name)
    edit(repo)
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", f"[{name}] change")
    sh(repo, "git", "checkout", "-q", "preconquer-someone-abc123")
    sh(repo, "git", "merge", "-q", "--no-ff", "-m", f"[{name}] Merge mission", name)


def run(repo: Path, state: Path, *extra: str):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = bench_watch.main(["--repo", str(repo), "--state-dir", str(state), *extra])
    return code, out.getvalue()


class RealHarness(unittest.TestCase):
    """A copy of this repository's committed tree, benchmarked with the real harness (merge suite only)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="goa-bench-test.")
        self.repo = Path(self.tmp.name) / "repo"
        self.state = Path(self.tmp.name) / "state"
        self.repo.mkdir()
        archive = subprocess.Popen(["git", "archive", "HEAD", "goa", "scripts", "benchmarks"], cwd=ROOT,
                                   stdout=subprocess.PIPE)
        subprocess.run(["tar", "-x", "-C", str(self.repo)], stdin=archive.stdout, check=True)
        archive.stdout.close()
        archive.wait()
        # The working copy of the files under test, so uncommitted edits are tested too.
        for rel in ("scripts/benchmark.py", "scripts/bench_watch.py", "benchmarks/tasks.json"):
            (self.repo / rel).write_bytes((ROOT / rel).read_bytes())
        init_repo(self.repo)

    def tearDown(self):
        self.tmp.cleanup()


class NewMergeTest(RealHarness):
    def test_new_merge_is_benchmarked_off_tree_and_recorded(self):
        (self.repo / "scratch.txt").write_text("uncommitted\n")
        status_before = sh(self.repo, "git", "status", "--porcelain")
        worktrees_before = sh(self.repo, "git", "worktree", "list")
        code, out = run(self.repo, self.state, "--suite", "merge", "--iterations", "1")
        self.assertEqual(code, 0, out)
        head = sh(self.repo, "git", "rev-parse", "HEAD")
        self.assertIn("baseline.json", out)  # first run compares with the committed baseline
        rec = json.loads((self.state / "runs" / f"{head[:7]}.json").read_text())
        self.assertTrue(rec["passed"])
        self.assertEqual(rec["commit"], head)
        self.assertEqual(rec["summary"]["merge_accuracy"], 1.0)
        self.assertIn("merge_accuracy", rec["comparison"]["deltas"])
        self.assertEqual(json.loads((self.state / "last.json").read_text())["git"]["commit"], head)
        self.assertFalse((self.state / "regression.md").exists())
        # The run never touched the checkout, the index or the worktree list.
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), status_before)
        self.assertEqual(sh(self.repo, "git", "worktree", "list"), worktrees_before)

        # The next merge is compared with that result, not with the baseline.
        merge_change(self.repo, "GOA-99", lambda r: (r / "README.md").write_text("x\n"))
        code, out = run(self.repo, self.state, "--suite", "merge", "--iterations", "1")
        self.assertEqual(code, 0, out)
        new = sh(self.repo, "git", "rev-parse", "HEAD")
        rec = json.loads((self.state / "runs" / f"{new[:7]}.json").read_text())
        self.assertEqual(rec["previous_commit"], head)
        self.assertTrue(any("GOA-99" in m for m in rec["merges"]), rec["merges"])
        self.assertEqual(len((self.state / "history.jsonl").read_text().splitlines()), 2)


class NoNewMergeTest(RealHarness):
    def test_same_commit_exits_at_once_without_benchmarking(self):
        code, out = run(self.repo, self.state, "--suite", "merge", "--iterations", "1")
        self.assertEqual(code, 0, out)
        (self.state / "regression.md").write_text("stale\n")
        started = time.monotonic()
        code, out = run(self.repo, self.state, "--suite", "merge", "--iterations", "1")
        self.assertEqual(code, 0)
        self.assertIn("no new merge", out)
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertEqual(len((self.state / "history.jsonl").read_text().splitlines()), 1)
        self.assertFalse((self.state / "regression.md").exists(), "a stale report must not file a second issue")


class AccuracyRegressionTest(RealHarness):
    def test_score_drop_writes_report_with_suspects_and_repro(self):
        run(self.repo, self.state, "--suite", "merge", "--iterations", "1")

        def break_merge(r: Path):
            p = r / "goa" / "ontology.py"
            src = p.read_text()
            self.assertIn("def merge3(", src)
            p.write_text(src.replace("def merge3(", "def _real_merge3(", 1) + textwrap.dedent("""

                def merge3(base, ours, theirs, *args, **kwargs):
                    return _real_merge3(base, theirs, ours, *args, **kwargs)
                """))

        merge_change(self.repo, "GOA-98", break_merge)
        code, out = run(self.repo, self.state, "--suite", "merge", "--iterations", "1")
        self.assertEqual(code, 0, out)
        self.assertIn("REGRESSION", out)
        report = (self.state / "regression.md").read_text()
        self.assertIn("merge_accuracy", report)
        self.assertIn("goa/ontology.py", report)
        self.assertIn("python3 scripts/benchmark.py --suite merge --case", report)
        self.assertIn("GOA-98", report)
        before = self.state / "runs" / (sh(self.repo, "git", "rev-parse", "--short=7", "HEAD^1") + ".json")
        code, _ = run(self.repo, self.state, "--suite", "merge", "--iterations", "1", "--force",
                      "--fail-on-regression", "--previous", str(before))
        self.assertEqual(code, 1)


FAKE_HARNESS = """
import argparse, json, os, sys
from pathlib import Path
sys.path.insert(0, {real!r})
if __name__ != "__main__":  # bench_watch loads compare_results from here; a harness run never needs it (or goa)
    from benchmark import compare_results  # noqa: F401

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--suite"); p.add_argument("--iterations"); p.add_argument("--output")
    a = p.parse_args()
    ms = float(Path("latency.txt").read_text())
    # Machine load for this one run: [wall-clock factor, CPU-time factor], taken off a queue file.
    wall_x, cpu_x = 1.0, 1.0
    queue_path = os.environ.get("GOA_FAKE_LOAD")
    if queue_path:
        queue = json.loads(Path(queue_path).read_text())
        if queue:
            wall_x, cpu_x = queue.pop(0)
            Path(queue_path).write_text(json.dumps(queue))
    s = {{"overall_accuracy": 1.0, "total_cases": 1, "passed_cases": 1, "scenario_pass_rate": 1.0,
          "submit_ack_p50_ms": ms * wall_x, "tick_p50_ms": 10.0, "scenario_total_p50_ms": 100.0,
          "serve_roundtrip_p50_ms": 100.0}}
    if Path("cpu.txt").exists():  # a commit whose harness also reads CPU time
        s["submit_ack_cpu_p50_ms"] = float(Path("cpu.txt").read_text()) * cpu_x
        s.update({{"tick_cpu_p50_ms": 8.0, "scenario_total_cpu_p50_ms": 80.0, "serve_roundtrip_cpu_p50_ms": 80.0}})
    if Path("extra.json").exists():
        s.update(json.loads(Path("extra.json").read_text()))
    Path(a.output).write_text(json.dumps({{"summary": s, "suites": {{}}, "git": {{}}}}))
"""


class LatencyPairedTest(unittest.TestCase):
    """A fake harness reports the latency written in each commit's latency.txt."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="goa-bench-test.")
        self.repo = Path(self.tmp.name) / "repo"
        self.state = Path(self.tmp.name) / "state"
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "benchmarks").mkdir()
        (self.repo / "scripts" / "benchmark.py").write_text(FAKE_HARNESS.format(real=str(ROOT / "scripts")))
        (self.repo / "benchmarks" / "tasks.json").write_text("{}")
        (self.repo / "benchmarks" / "baseline.json").write_text(json.dumps({"summary": {"submit_ack_p50_ms": 100.0}}))
        (self.repo / "latency.txt").write_text("100")
        init_repo(self.repo)
        self.assertEqual(run(self.repo, self.state)[0], 0)

    def tearDown(self):
        self.tmp.cleanup()

    def _set_last_latency(self, ms):
        last = json.loads((self.state / "last.json").read_text())
        last["summary"]["submit_ack_p50_ms"] = ms
        (self.state / "last.json").write_text(json.dumps(last))

    def test_load_spike_is_not_filed(self):
        # The stored result was taken on a quiet machine; now everything runs slow.
        self._set_last_latency(20)
        merge_change(self.repo, "GOA-97", lambda r: (r / "note.txt").write_text("x"))
        code, out = run(self.repo, self.state)
        self.assertEqual(code, 0, out)
        self.assertIn("re-measuring", out)
        self.assertFalse((self.state / "regression.md").exists(), out)
        rec = json.loads((self.state / "runs" / f"{sh(self.repo, 'git', 'rev-parse', '--short=7', 'HEAD')}.json").read_text())
        self.assertEqual(rec["paired_latency"]["flagged"], ["submit_ack_p50_ms"])
        self.assertEqual(rec["paired_latency"]["confirmed"], [])
        self.assertEqual(rec["comparison"]["regressions"], [])
        self.assertTrue(rec["comparison"]["passed"])
        self.assertTrue(rec["passed"])
        # The dismissed sample must not read as a regression in the stored deltas.
        delta = rec["comparison"]["deltas"]["submit_ack_p50_ms"]
        self.assertEqual(delta["status"], "dismissed")
        best = rec["paired_latency"]["best_p50_ms"]
        self.assertEqual(delta["judged_on"]["previous_ms"], best["previous"]["submit_ack_p50_ms"])
        self.assertEqual(delta["judged_on"]["current_ms"], best["current"]["submit_ack_p50_ms"])
        self.assertEqual(delta["judged_on"]["current_ms"], rec["kept_latency"]["submit_ack_p50_ms"])
        self.assertNotIn("regression", [d.get("status") for d in rec["comparison"]["deltas"].values()])

    def test_confirmed_and_dismissed_latencies_sync_comparison(self):
        # Flag two latencies against last.json, confirm only submit_ack_p50_ms side by side.
        last = json.loads((self.state / "last.json").read_text())
        last["summary"]["scenario_total_p50_ms"] = 20.0
        (self.state / "last.json").write_text(json.dumps(last))
        merge_change(self.repo, "GOA-96a", lambda r: (r / "latency.txt").write_text("400"))
        code, out = run(self.repo, self.state)
        self.assertEqual(code, 0, out)
        rec = json.loads((self.state / "runs" / f"{sh(self.repo, 'git', 'rev-parse', '--short=7', 'HEAD')}.json").read_text())
        self.assertEqual(rec["paired_latency"]["flagged"], ["submit_ack_p50_ms", "scenario_total_p50_ms"])
        self.assertEqual(rec["paired_latency"]["confirmed"], ["submit_ack_p50_ms"])
        self.assertEqual([r["metric"] for r in rec["comparison"]["regressions"]], ["submit_ack_p50_ms"])
        deltas = rec["comparison"]["deltas"]
        self.assertEqual(deltas["submit_ack_p50_ms"]["status"], "regression")
        self.assertNotIn("judged_on", deltas["submit_ack_p50_ms"])
        self.assertEqual(deltas["scenario_total_p50_ms"]["status"], "dismissed")
        self.assertIn("judged_on", deltas["scenario_total_p50_ms"])
        self.assertFalse(rec["comparison"]["passed"])
        self.assertFalse(rec["passed"])

        # Accuracy drops while a flagged latency is dismissed side by side: accuracy stays, latency leaves.
        last = json.loads((self.state / "last.json").read_text())
        last["summary"]["scenario_total_p50_ms"] = 20.0
        (self.state / "last.json").write_text(json.dumps(last))
        merge_change(self.repo, "GOA-96b", lambda r: (
            (r / "latency.txt").write_text("400"),
            (r / "extra.json").write_text(json.dumps({"overall_accuracy": 0.5, "scenario_pass_rate": 0.5})),
        ))
        code, out = run(self.repo, self.state)
        self.assertEqual(code, 0, out)
        rec = json.loads((self.state / "runs" / f"{sh(self.repo, 'git', 'rev-parse', '--short=7', 'HEAD')}.json").read_text())
        self.assertEqual(rec["paired_latency"]["flagged"], ["scenario_total_p50_ms"])
        self.assertEqual(rec["paired_latency"]["confirmed"], [])
        self.assertTrue(rec["comparison"]["regressions"])
        self.assertTrue(all(r["kind"] == "accuracy" for r in rec["comparison"]["regressions"]))
        self.assertFalse(rec["comparison"]["passed"])
        self.assertFalse(rec["passed"])

    def test_real_slowdown_is_confirmed_side_by_side(self):
        merge_change(self.repo, "GOA-96", lambda r: (r / "latency.txt").write_text("400"))
        code, out = run(self.repo, self.state)
        self.assertEqual(code, 0, out)
        report = (self.state / "regression.md").read_text()
        self.assertIn("submit_ack_p50_ms: 100.0ms -> 400.0ms", report)
        self.assertIn("confirmed side by side", report)
        self.assertIn("GOA-96", report)

    def test_paired_latency_keeps_best_of_each_side(self):
        samples = {("previous", 0): 300.0, ("current", 0): 120.0, ("previous", 1): 110.0, ("current", 1): 500.0}
        best = bench_watch.paired_latency(lambda side, i: {"tick_p50_ms": samples[(side, i)], "other": 1.0}, 2)
        self.assertEqual(best, {"previous": {"tick_p50_ms": 110.0}, "current": {"tick_p50_ms": 120.0}})


class CpuJudgedTest(unittest.TestCase):
    """A fake harness reports wall-clock latency.txt and CPU-time cpu.txt, scaled by a queue of machine loads."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="goa-bench-test.")
        self.repo = Path(self.tmp.name) / "repo"
        self.state = Path(self.tmp.name) / "state"
        self.load = Path(self.tmp.name) / "load.json"
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "benchmarks").mkdir()
        (self.repo / "scripts" / "benchmark.py").write_text(FAKE_HARNESS.format(real=str(ROOT / "scripts")))
        (self.repo / "benchmarks" / "tasks.json").write_text("{}")
        (self.repo / "benchmarks" / "baseline.json").write_text(
            json.dumps({"summary": {"submit_ack_p50_ms": 100.0, "submit_ack_cpu_p50_ms": 80.0}}))
        (self.repo / "latency.txt").write_text("100")
        (self.repo / "cpu.txt").write_text("80")
        init_repo(self.repo)
        env = mock.patch.dict(os.environ, {"GOA_FAKE_LOAD": str(self.load)})
        env.start()
        self.addCleanup(env.stop)
        self._loads()
        self.assertEqual(run(self.repo, self.state)[0], 0)

    def tearDown(self):
        self.tmp.cleanup()

    def _loads(self, *factors):
        """Machine load for the next harness runs, in order: (wall-clock factor, CPU-time factor)."""
        self.load.write_text(json.dumps([list(f) for f in factors]))

    def _last(self):
        return json.loads((self.state / "last.json").read_text())["summary"]

    def _record(self):
        head = sh(self.repo, "git", "rev-parse", "--short=7", "HEAD")
        return json.loads((self.state / "runs" / f"{head}.json").read_text())

    def test_busy_machine_does_not_flag_when_cpu_time_holds(self):
        # The machine is busy: the wall clock triples, CPU time moves 10%.
        self._loads((3.0, 1.1))
        merge_change(self.repo, "GOA-95", lambda r: (r / "note.txt").write_text("x"))
        code, out = run(self.repo, self.state)
        self.assertEqual(code, 0, out)
        self.assertNotIn("re-measuring", out)  # no flag, so no side-by-side run either
        self.assertIn("machine load", out)
        self.assertFalse((self.state / "regression.md").exists(), out)
        rec = self._record()
        self.assertTrue(rec["passed"])
        self.assertIsNone(rec["paired_latency"])
        deltas = rec["comparison"]["deltas"]
        self.assertEqual((deltas["submit_ack_p50_ms"]["status"], deltas["submit_ack_p50_ms"]["judged"]), ("slower", False))
        self.assertEqual((deltas["submit_ack_cpu_p50_ms"]["status"], deltas["submit_ack_cpu_p50_ms"]["judged"]), ("ok", True))
        # Judged on the wall clock, as before this change, the same run is flagged.
        wall_only = lambda summary: {k: v for k, v in summary.items() if "_cpu_" not in k}  # noqa: E731
        compare = bench_watch.load_compare(ROOT)
        before = compare({"summary": wall_only({"submit_ack_p50_ms": 100.0})}, {"summary": wall_only(rec["summary"])})
        self.assertEqual([r["metric"] for r in before["regressions"]], ["submit_ack_p50_ms"])

    def test_dismissed_sample_does_not_become_the_next_baseline(self):
        # Load heavy enough to move CPU time too flags the first sample; side by side it is dismissed.
        self._loads((4.0, 3.0), (1.2, 1.2), (1.5, 1.5), (1.0, 1.0), (1.1, 1.05))
        merge_change(self.repo, "GOA-94", lambda r: (r / "note.txt").write_text("x"))
        code, out = run(self.repo, self.state)
        self.assertEqual(code, 0, out)
        self.assertIn("re-measuring", out)
        self.assertFalse((self.state / "regression.md").exists(), out)
        rec = self._record()
        self.assertEqual(rec["paired_latency"]["flagged"], ["submit_ack_cpu_p50_ms"])
        self.assertEqual(rec["paired_latency"]["confirmed"], [])
        self.assertEqual(rec["comparison"]["regressions"], [])
        self.assertTrue(rec["comparison"]["passed"])
        self.assertEqual(rec["summary"]["submit_ack_cpu_p50_ms"], 240.0)  # the record keeps what was measured first
        # last.json keeps the lowest measurement of this commit, not the dismissed 400 ms / 240 ms sample.
        self.assertAlmostEqual(self._last()["submit_ack_cpu_p50_ms"], 84.0)
        self.assertAlmostEqual(self._last()["submit_ack_p50_ms"], 110.0)
        self.assertAlmostEqual(rec["kept_latency"]["submit_ack_cpu_p50_ms"], 84.0)
        self.assertIn("side-by-side", json.loads((self.state / "last.json").read_text())["latency_source"])

        # So the next merge, twice as slow, is caught. Against the dismissed 240 ms it would have passed.
        self._loads()
        merge_change(self.repo, "GOA-93", lambda r: ((r / "cpu.txt").write_text("160"), (r / "latency.txt").write_text("200")))
        code, out = run(self.repo, self.state)
        self.assertEqual(code, 0, out)
        report = (self.state / "regression.md").read_text()
        self.assertIn("submit_ack_cpu_p50_ms: 80.0ms -> 160.0ms", report)
        self.assertIn("GOA-93", report)
        self.assertEqual(self._last()["submit_ack_cpu_p50_ms"], 160.0)  # a confirmed slowdown is the new baseline

    def test_result_without_cpu_time_is_rechecked_on_cpu_time(self):
        # last.json written before CPU time existed: flagged on the wall clock, confirmed on CPU time.
        last = json.loads((self.state / "last.json").read_text())
        last["summary"] = {k: v for k, v in last["summary"].items() if "_cpu_" not in k}
        (self.state / "last.json").write_text(json.dumps(last))
        merge_change(self.repo, "GOA-92", lambda r: ((r / "cpu.txt").write_text("320"), (r / "latency.txt").write_text("400")))
        code, out = run(self.repo, self.state)
        self.assertEqual(code, 0, out)
        rec = self._record()
        self.assertEqual(rec["paired_latency"]["flagged"], ["submit_ack_p50_ms"])
        self.assertEqual(rec["paired_latency"]["confirmed"], ["submit_ack_cpu_p50_ms"])
        self.assertEqual([r["metric"] for r in rec["comparison"]["regressions"]], ["submit_ack_p50_ms"])
        self.assertFalse(rec["comparison"]["passed"])
        self.assertFalse(rec["passed"])
        self.assertIn("submit_ack_cpu_p50_ms: 80.0ms -> 320.0ms", (self.state / "regression.md").read_text())

    def test_kept_summary_takes_the_lowest_latency(self):
        kept = bench_watch.kept_summary(
            {"overall_accuracy": 1.0, "tick_p50_ms": 192.3, "tick_cpu_p50_ms": 60.0},
            {"tick_p50_ms": 82.4, "tick_cpu_p50_ms": 71.0})
        self.assertEqual(kept, {"overall_accuracy": 1.0, "tick_p50_ms": 82.4, "tick_cpu_p50_ms": 60.0})
        self.assertEqual(bench_watch.kept_summary({"tick_p50_ms": 5.0}, None), {"tick_p50_ms": 5.0})


# Runs in a fresh interpreter, so goa is only loaded if the probe or the harness loads it.
LEAK_PROBE = """
import json, shutil, sys
from pathlib import Path
sys.path.insert(1, "scripts")
import bench_watch
tree, preload = Path(sys.argv[1]), sys.argv[2] == "preload"
if preload:
    import goa
def new_modules(before):
    # Modules without a file are built into the interpreter, which loads some lazily on first use
    # (sys.monitoring on 3.12+, an attribute of sys before it enters sys.modules): they hold no code from the exported tree, so they cannot leak it.
    return sorted(n for n in set(sys.modules) - set(before) if getattr(sys.modules[n], "__file__", None))
path, modules = list(sys.path), dict(sys.modules)
compare = bench_watch.load_compare(tree)
out = {
    "new_modules": new_modules(modules),
    "replaced_modules": sorted(n for n, m in modules.items() if sys.modules.get(n) is not m),
    "path_unchanged": sys.path == path,
    # Submodules dropped from sys.modules but still reachable through a package that stayed.
    "stale_attrs": sorted(
        f"{n}.{k}" for n, m in modules.items() for k, v in list(getattr(m, "__dict__", {}).items())
        if type(v) is type(sys) and v.__name__ == f"{n}.{k}" and v.__name__ not in sys.modules
        and getattr(v, "__file__", None)),
}
harness_goa = compare.__globals__["Agent"].__init__.__code__.co_filename
out["harness_goa_from_tree"] = tree.resolve() in Path(harness_goa).resolve().parents
shutil.rmtree(tree)
verdict = compare({"summary": {"overall_accuracy": 1.0}}, {"summary": {"overall_accuracy": 0.5}})
out["regressed"] = [r["metric"] for r in verdict["regressions"]]
import goa.cli
out["cli_file"] = str(Path(goa.cli.__file__).resolve())
before = dict(sys.modules)
import wave  # control: a stdlib module read from disk must still count as new
out["control_new_modules"] = new_modules(before)
print("RESULT " + json.dumps(out))
"""


class HarnessLeakTest(unittest.TestCase):
    """load_compare imports goa from an exported tree that is deleted right after."""

    def _probe(self, preload=False):
        with tempfile.TemporaryDirectory(prefix="goa-bench-test.") as tmp:
            tree = Path(tmp) / "current"
            shutil.copytree(ROOT / "goa", tree / "goa", ignore=shutil.ignore_patterns("__pycache__"))
            (tree / "scripts").mkdir()
            shutil.copy2(ROOT / "scripts" / "benchmark.py", tree / "scripts" / "benchmark.py")
            res = subprocess.run(
                [sys.executable, "-c", LEAK_PROBE, str(tree), "preload" if preload else "fresh"],
                cwd=ROOT, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout.split("RESULT ", 1)[1])

    def test_goa_cli_imports_after_the_tree_is_deleted(self):
        self.assertEqual(self._probe()["cli_file"], str(ROOT / "goa" / "cli.py"))

    def test_call_leaves_modules_and_path_as_they_were(self):
        for preload in (False, True):
            with self.subTest(preload=preload):
                out = self._probe(preload)
                self.assertEqual(out["new_modules"], [])
                self.assertEqual(out["replaced_modules"], [])
                self.assertEqual(out["stale_attrs"], [])
                self.assertTrue(out["path_unchanged"])

    def test_probe_still_counts_modules_loaded_from_disk(self):
        self.assertIn("wave", self._probe()["control_new_modules"])

    def test_compare_still_judges_after_the_tree_is_deleted(self):
        out = self._probe()
        self.assertTrue(out["harness_goa_from_tree"])
        self.assertEqual(out["regressed"], ["overall_accuracy"])


if __name__ == "__main__":
    unittest.main()
