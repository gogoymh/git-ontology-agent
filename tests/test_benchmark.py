"""Tests for the fixed benchmark task suite, headless runner, baseline record, and regression comparator."""
from __future__ import annotations

import copy
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASKS_PATH = ROOT / "benchmarks" / "tasks.json"
BASELINE_PATH = ROOT / "benchmarks" / "baseline.json"
SCRIPT_PATH = ROOT / "scripts" / "benchmark.py"

if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import benchmark as bench  # noqa: E402
from tests.gitrepo import git_run  # noqa: E402


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
    env["GOA_ENV_FILE"] = os.devnull
    env["NO_COLOR"] = "1"
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        cwd=str(ROOT),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _wall_only(result: dict) -> dict:
    """The same result as a harness without CPU time recorded it."""
    out = copy.deepcopy(result)
    out["summary"] = {k: v for k, v in out["summary"].items() if "_cpu_" not in k}
    return out


class TaskSuiteTest(unittest.TestCase):
    def setUp(self) -> None:
        self.assertTrue(TASKS_PATH.is_file(), f"missing {TASKS_PATH}")
        self.tasks = json.loads(TASKS_PATH.read_text(encoding="utf-8"))

    def test_schema_and_unique_ids(self) -> None:
        self.assertEqual(self.tasks["schema_version"], 1)
        self.assertTrue(self.tasks["name"])
        all_ids = []
        for section in ("relation_cases", "invalidation_cases", "merge_cases", "scenario_cases"):
            items = self.tasks.get(section)
            self.assertIsInstance(items, list)
            self.assertGreater(len(items), 0, f"empty {section}")
            all_ids.extend(c["id"] for c in items)
        self.assertEqual(len(all_ids), len(set(all_ids)), "duplicate benchmark case ids")

    def test_relation_coverage(self) -> None:
        rels = {c["expected_relation"] for c in self.tasks["relation_cases"]}
        self.assertTrue({"k1", "k2", "k3", "k4", "k5", "clarify"}.issubset(rels))
        langs = {c["lang"] for c in self.tasks["relation_cases"]}
        self.assertEqual(langs, {"en", "ko"})
        self.assertTrue(any("expected_target_branch" in c for c in self.tasks["relation_cases"]))
        rel_ids = {c["id"] for c in self.tasks["relation_cases"]}
        self.assertTrue({
            "rel_k5_progress_mixed_ko_en",
            "rel_k5_progress_mixed_en_ko",
            "rel_k5_multi_target_trip_en",
            "rel_k4_multi_target_meeting_ko_on_en",
            "rel_k4_multi_target_meeting_en_on_ko",
            "rel_k5_multi_target_meeting_ko_on_en",
            "rel_k5_multi_target_meeting_en_on_ko",
        }.issubset(rel_ids))
        # preferences added to the open trip: Korean, English and mixed, with independent questions as controls
        prefs = [c for c in self.tasks["relation_cases"] if c["id"].startswith("rel_k1_pref_")]
        self.assertGreaterEqual(len(prefs), 3)
        self.assertTrue({"ko", "en", "mixed"}.issubset({t for c in prefs for t in c["tags"]}))
        self.assertTrue({"rel_k3_and_meeting_not_pref_ko", "rel_k3_btw_meeting_not_pref_en"}.issubset(rel_ids))
        # measured misroutes of 2026-12-18: a polite progress check, the travel party, and unrelated work
        self.assertTrue({"rel_k5_polite_progress_ko", "rel_k5_where_it_stands_en", "rel_k1_party_companions_ko",
                         "rel_k1_party_colleagues_en", "rel_k2_party_correction_ko", "rel_k3_unrelated_code_ko",
                         "rel_k3_unrelated_code_en", "rel_k3_unrelated_code_mixed"}.issubset(rel_ids))
        total_cases = sum(len(self.tasks[s]) for s in ("relation_cases", "invalidation_cases", "merge_cases", "scenario_cases"))
        self.assertEqual(total_cases, 91)

    def test_invalidation_merge_and_scenario_coverage(self) -> None:
        inv_modes = {c["mode"] for c in self.tasks["invalidation_cases"]}
        self.assertEqual(inv_modes, {"state_invalidate", "state_correct", "agent_flow"})

        merge_cases = self.tasks["merge_cases"]
        self.assertTrue(any(c["expected_conflict_count"] > 0 and c["expected_unresolved_count"] == 0 for c in merge_cases))
        self.assertTrue(any(c["expected_unresolved_count"] > 0 for c in merge_cases))

        sc_cases = self.tasks["scenario_cases"]
        self.assertTrue(any(c["mode"] == "agent" and not c.get("mock") for c in sc_cases))
        self.assertTrue(any(c["mode"] == "agent" and c.get("mock") for c in sc_cases))
        self.assertTrue(any(c["mode"] == "serve" for c in sc_cases))
        self.assertTrue(any(c["mode"] == "workspace" for c in sc_cases))
        sc_ids = {c["id"] for c in sc_cases}
        self.assertTrue({
            "e2e_serve_resume_pending_en",
            "e2e_workspace_worktree_conflict_apply_en",
            "e2e_workspace_worktree_conflict_keep_ko",
            "e2e_compound_cancel_and_new_en",
            "e2e_compound_supplement_and_independent_ko",
        }.issubset(sc_ids))
        serve_cmds = [
            cmd.get("type")
            for c in sc_cases
            if c["mode"] == "serve"
            for cmd in c.get("commands", [])
        ]
        self.assertIn("tune", serve_cmds)
        self.assertIn("clear", serve_cmds)


class HeadlessRunnerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="goa-test-bench-run-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_headless_json_run_and_output_file(self) -> None:
        out_file = self.tmp / "result.json"
        res = _run_cli(
            "--suite",
            "scenarios",
            "--case",
            "e2e_cancel_en_offline",
            "--iterations",
            "1",
            "--json",
            "--output",
            str(out_file),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data, json.loads(out_file.read_text(encoding="utf-8")))

        self.assertEqual(data["schema_version"], 1)
        self.assertTrue(data["benchmark_name"])
        self.assertTrue(data["recorded_at"])
        self.assertIn("git", data)
        self.assertRegex(data["git"]["commit"], r"^[0-9a-f]{40}$")  # read from this repository's real git
        self.assertTrue(data["git"]["commit"].startswith(data["git"]["short_commit"]))
        self.assertIn("environment", data)

        summary = data["summary"]
        for k in ("overall_accuracy", "scenario_pass_rate"):
            self.assertIn(k, summary)
            self.assertGreaterEqual(summary[k], 0.0)
            self.assertLessEqual(summary[k], 1.0)
        self.assertEqual(summary["total_cases"], 1)
        self.assertEqual(summary["passed_cases"], 1)

        for k in ("submit_ack_p50_ms", "tick_p50_ms", "scenario_total_p50_ms"):
            self.assertIn(k, summary)
            self.assertGreater(summary[k], 0.0)
        # A cancel scenario never opens `goa serve`, so it records no serve latency.
        self.assertEqual(summary["serve_roundtrip_p50_ms"], 0.0)
        # Every latency is also recorded in CPU time (this process plus its git children).
        for k in ("submit_ack_cpu_p50_ms", "tick_cpu_p50_ms", "scenario_total_cpu_p50_ms"):
            self.assertIn(k, summary)
            self.assertGreater(summary[k], 0.0)
        self.assertIn("serve_roundtrip_cpu_p50_ms", summary)
        self.assertGreater(data["latency"]["scenario_total_cpu_ms"]["p50"], 0.0)
        self.assertIn("e2e_cancel_en_offline", data["latency"]["by_scenario_cpu_ms"])
        self.assertGreater(data["suites"]["scenarios"]["cases"][0]["cpu_p50_ms"], 0.0)

        self.assertEqual(list(data["suites"].keys()), ["scenarios"])
        self.assertEqual(data["suites"]["scenarios"]["total"], 1)
        self.assertEqual(data["suites"]["scenarios"]["cases"][0]["id"], "e2e_cancel_en_offline")
        self.assertEqual(data["latency"]["iterations"], 1)
        self.assertIn("e2e_cancel_en_offline", data["latency"]["by_scenario_ms"])

    def test_invalidation_suite_json_shape(self) -> None:
        res = _run_cli("--suite", "invalidation", "--case", "inv_budget_wildcard", "--iterations", "1", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(list(data["suites"].keys()), ["invalidation"])
        summary = data["summary"]
        self.assertEqual((summary["total_cases"], summary["passed_cases"]), (1, 1))
        for k in ("invalidation_exact_match", "invalidation_f1"):
            self.assertIn(k, summary)
            self.assertGreaterEqual(summary[k], 0.0)
            self.assertLessEqual(summary[k], 1.0)

    def test_headless_serve_records_both_clocks(self) -> None:
        res = _run_cli(
            "--suite",
            "scenarios",
            "--case",
            "e2e_serve_jsonlines_offline",
            "--iterations",
            "1",
            "--json",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        summary = data["summary"]
        self.assertEqual(summary["scenario_pass_rate"], 1.0)
        self.assertGreater(summary["serve_roundtrip_p50_ms"], 0.0)
        self.assertGreater(summary["serve_roundtrip_cpu_p50_ms"], 0.0)
        self.assertGreater(data["latency"]["serve_roundtrip_ms"]["p50"], 0.0)
        self.assertGreater(data["latency"]["serve_roundtrip_cpu_ms"]["p50"], 0.0)
        self.assertGreater(data["latency"]["by_scenario_ms"]["e2e_serve_jsonlines_offline"]["p50"], 0.0)
        self.assertGreater(data["latency"]["by_scenario_cpu_ms"]["e2e_serve_jsonlines_offline"]["p50"], 0.0)
        case_rep = data["suites"]["scenarios"]["cases"][0]
        self.assertEqual(case_rep["id"], "e2e_serve_jsonlines_offline")
        self.assertGreater(case_rep["p50_ms"], 0.0)
        self.assertGreater(case_rep["cpu_p50_ms"], 0.0)

    def test_headless_serve_tune_and_clear_scenarios(self) -> None:
        for case_id in ("e2e_serve_tune_model_effort", "e2e_serve_clear_offline", "e2e_serve_resume_pending_en"):
            data = bench.run_benchmark(suites=("scenarios",), iterations=1, case_filter=case_id)
            summary = data["summary"]
            self.assertEqual(summary["scenario_pass_rate"], 1.0, data["suites"]["scenarios"]["cases"])
            self.assertGreater(summary["serve_roundtrip_p50_ms"], 0.0)
            self.assertGreater(summary["serve_roundtrip_cpu_p50_ms"], 0.0)
            self.assertEqual(data["suites"]["scenarios"]["cases"][0]["id"], case_id)

    def test_headless_workspace_worktree_conflict_scenarios(self) -> None:
        for case_id in (
            "e2e_workspace_worktree_conflict_apply_en",
            "e2e_workspace_worktree_conflict_keep_ko",
        ):
            with self.subTest(case_id=case_id):
                data = bench.run_benchmark(suites=("scenarios",), iterations=1, case_filter=case_id)
                summary = data["summary"]
                self.assertEqual(summary["scenario_pass_rate"], 1.0, data["suites"]["scenarios"]["cases"])
                self.assertEqual(summary["submit_ack_p50_ms"], 0.0)
                self.assertEqual(summary["tick_p50_ms"], 0.0)
                self.assertGreater(data["latency"]["by_scenario_ms"][case_id]["p50"], 0.0)
                self.assertGreater(data["latency"]["by_scenario_cpu_ms"][case_id]["p50"], 0.0)
                case_rep = data["suites"]["scenarios"]["cases"][0]
                self.assertEqual(case_rep["id"], case_id)
                self.assertEqual(case_rep["mode"], "workspace")
                self.assertTrue(case_rep["passed"], case_rep)

    def test_single_case_reproduction_filter(self) -> None:
        res = _run_cli("--suite", "relation", "--case", "rel_k1_budget_en", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(list(data["suites"].keys()), ["relation"])
        self.assertEqual(data["suites"]["relation"]["total"], 1)
        self.assertEqual(data["suites"]["relation"]["cases"][0]["id"], "rel_k1_budget_en")

    def test_mixed_progress_and_multi_target_relation_cases_pass(self) -> None:
        expected_targets = {
            "rel_k5_multi_target_trip_en": "req/1",
            "rel_k4_multi_target_meeting_ko_on_en": "req/2",
            "rel_k4_multi_target_meeting_en_on_ko": "req/2",
            "rel_k5_multi_target_meeting_ko_on_en": "req/2",
            "rel_k5_multi_target_meeting_en_on_ko": "req/2",
        }
        for case_id in (
            "rel_k5_progress_mixed_ko_en",
            "rel_k5_progress_mixed_en_ko",
            *expected_targets,
        ):
            with self.subTest(case_id=case_id):
                data = bench.run_benchmark(suites=("relation",), iterations=1, case_filter=case_id)
                self.assertEqual(data["summary"]["relation_accuracy"], 1.0, data["suites"]["relation"]["cases"])
                case_rep = data["suites"]["relation"]["cases"][0]
                self.assertTrue(case_rep["passed"], case_rep)
                if case_id in expected_targets:
                    self.assertEqual(case_rep["actual_target_branch"], expected_targets[case_id])

    def test_network_is_blocked_inside_isolated_env(self) -> None:
        with bench._isolated_env():
            with self.assertRaises(RuntimeError):
                urllib.request.urlopen("https://example.com")

    def test_git_metadata_base_commit_fallback_order(self) -> None:
        calls = []

        def fake_git(*args: str) -> str:
            calls.append(args)
            if args == ("log", "-1", "--no-show-signature", "--format=%H%n%h%n%D", "HEAD"):
                return "head111\nhead111\nHEAD, origin/x"
            if args == ("rev-parse", "--verify", "origin/preconquer-someone-abc123^{commit}"):
                return "orig222"
            return ""

        orig = bench._git_output
        bench._git_output = fake_git
        try:
            meta = bench._git_metadata("preconquer-someone-abc123")
        finally:
            bench._git_output = orig
        self.assertEqual(meta["base_commit"], "orig222")
        self.assertEqual((meta["commit"], meta["short_commit"], meta["branch"]), ("head111", "head111", "HEAD"))
        verify_refs = [c[2] for c in calls if len(c) == 3 and c[:2] == ("rev-parse", "--verify")]
        self.assertEqual(verify_refs, ["preconquer-someone-abc123^{commit}", "origin/preconquer-someone-abc123^{commit}"])

        calls.clear()

        def fake_git_head_only(*args: str) -> str:
            calls.append(args)
            if args == ("rev-parse", "--verify", "HEAD"):
                return "head111"
            if args == ("log", "-1", "--no-show-signature", "--format=%H%n%h%n%D", "HEAD"):
                return "head111\nhead111\nHEAD -> main, origin/main"
            return ""

        bench._git_output = fake_git_head_only
        try:
            meta = bench._git_metadata("preconquer-someone-abc123")
        finally:
            bench._git_output = orig
        self.assertEqual(meta["base_commit"], "head111")
        self.assertEqual(meta["branch"], "main")
        verify_refs = [c[2] for c in calls if len(c) == 3 and c[:2] == ("rev-parse", "--verify")]
        self.assertEqual(verify_refs, ["preconquer-someone-abc123^{commit}", "origin/preconquer-someone-abc123^{commit}", "HEAD"])


class BaselineRecordTest(unittest.TestCase):
    def test_baseline_file_metadata_and_schema(self) -> None:
        self.assertTrue(BASELINE_PATH.is_file(), f"missing {BASELINE_PATH}")
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        tasks = json.loads(TASKS_PATH.read_text(encoding="utf-8"))

        self.assertEqual(baseline["schema_version"], 1)
        self.assertEqual(baseline["benchmark_name"], tasks["name"])
        git_meta = baseline["git"]
        self.assertTrue(git_meta["base_branch"])
        self.assertTrue(git_meta["base_commit"])

        self.assertEqual(baseline["suites"]["relation"]["total"], len(tasks["relation_cases"]))
        self.assertEqual(baseline["suites"]["invalidation"]["total"], len(tasks["invalidation_cases"]))
        self.assertEqual(baseline["suites"]["merge"]["total"], len(tasks["merge_cases"]))
        self.assertEqual(baseline["suites"]["scenarios"]["total"], len(tasks["scenario_cases"]))
        # The baseline carries CPU time, so --compare judges latency on it out of the box.
        for name in bench.LATENCY_METRICS:
            self.assertGreater(baseline["summary"][f"{name}_cpu_p50_ms"], 0.0)

    def test_baseline_base_commit_is_in_history(self) -> None:
        git_meta = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))["git"]
        # One rev-parse: line 1 says whether the clone is shallow (printed even when the commit is missing),
        # its status says whether the recorded base commit exists in repository history.
        chk = git_run(ROOT, "rev-parse", "--is-shallow-repository", "--verify", f"{git_meta['base_commit']}^{{commit}}")
        if chk.stdout.splitlines()[:1] == ["true"]:
            self.skipTest("shallow clone: history needed to resolve base_commit")
        self.assertEqual(chk.returncode, 0, f"recorded base_commit not found: {git_meta['base_commit']}")

    def test_compare_against_baseline_passes_without_regression(self) -> None:
        # Full-suite measurement and latency comparison run in the GOA-18 Benchmark on merge
        # workflow; unit tests verify the --compare CLI path and output shape on a single case.
        res = _run_cli(
            "--suite",
            "relation",
            "--case",
            "rel_k1_budget_en",
            "--compare",
            str(BASELINE_PATH),
            "--accuracy-tol",
            "0.0",
            "--json",
        )
        self.assertEqual(res.returncode, 0, res.stdout + "\n" + res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["result"]["suites"]["relation"]["total"], 1)
        self.assertEqual(payload["result"]["suites"]["relation"]["cases"][0]["id"], "rel_k1_budget_en")
        self.assertTrue(payload["comparison"]["passed"], payload["comparison"]["regressions"])
        self.assertEqual(payload["comparison"]["regressions"], [])
        self.assertIn("relation_accuracy", payload["comparison"]["deltas"])
        self.assertIn("overall_accuracy", payload["comparison"]["deltas"])


class ComparisonTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="goa-test-bench-cmp-"))
        self.base = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, name: str, data: dict) -> Path:
        p = self.tmp / name
        p.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return p

    def test_compare_files_passes_when_equal_or_within_jitter(self) -> None:
        curr = copy.deepcopy(self.base)
        curr["summary"]["scenario_total_p50_ms"] += 5.0  # tiny jitter within tolerance
        curr["summary"]["scenario_total_cpu_p50_ms"] += 5.0
        p_base = self._write("base.json", self.base)
        p_curr = self._write("curr.json", curr)

        res = _run_cli("--compare-files", str(p_base), str(p_curr), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        cmp = json.loads(res.stdout)
        self.assertTrue(cmp["passed"])
        self.assertEqual(cmp["regressions"], [])

    def test_compare_files_detects_accuracy_regression_with_cause_and_repro(self) -> None:
        curr = copy.deepcopy(self.base)
        curr["summary"]["relation_accuracy"] = round(curr["summary"]["relation_accuracy"] - 0.1, 4)
        curr["summary"]["overall_accuracy"] = round(curr["summary"]["overall_accuracy"] - 0.05, 4)
        curr["suites"]["relation"]["cases"][0]["passed"] = False
        reg_case_id = curr["suites"]["relation"]["cases"][0]["id"]

        p_base = self._write("base.json", self.base)
        p_curr = self._write("curr.json", curr)

        res = _run_cli("--compare-files", str(p_base), str(p_curr), "--json")
        self.assertEqual(res.returncode, 1)
        cmp = json.loads(res.stdout)
        self.assertFalse(cmp["passed"])

        rel_reg = next(r for r in cmp["regressions"] if r["metric"] == "relation_accuracy")
        self.assertIn(reg_case_id, rel_reg["regressed_cases"])
        self.assertIn("goa/decision.py", rel_reg["suspect_modules"])
        self.assertIn(f"--suite relation --case {reg_case_id}", rel_reg["reproduce"])

        # Also verify human-readable text mode prints REGRESSION, suspect modules, and reproduce command
        res_txt = _run_cli("--compare-files", str(p_base), str(p_curr))
        self.assertEqual(res_txt.returncode, 1)
        self.assertIn("REGRESSION", res_txt.stdout)
        self.assertIn("suspect_modules", res_txt.stdout)
        self.assertIn("reproduce", res_txt.stdout)

    def test_compare_files_detects_latency_regression(self) -> None:
        curr = copy.deepcopy(self.base)
        curr["summary"]["scenario_total_cpu_p50_ms"] = round(curr["summary"]["scenario_total_cpu_p50_ms"] * 3.0 + 120.0, 3)

        p_base = self._write("base.json", self.base)
        p_curr = self._write("curr.json", curr)

        res = _run_cli("--compare-files", str(p_base), str(p_curr), "--json")
        self.assertEqual(res.returncode, 1)
        cmp = json.loads(res.stdout)
        self.assertFalse(cmp["passed"])
        lat_reg = next(r for r in cmp["regressions"] if r["metric"] == "scenario_total_cpu_p50_ms")
        self.assertEqual((lat_reg["kind"], lat_reg["clock"]), ("latency", "cpu"))
        self.assertIn("goa/gitstore.py", lat_reg["suspect_modules"])
        self.assertIn("--suite scenarios", lat_reg["reproduce"])

    def test_compare_files_passes_when_only_the_wall_clock_is_slower(self) -> None:
        # What a busy machine does: every wall-clock latency triples, CPU time stays put.
        curr = copy.deepcopy(self.base)
        for name in bench.LATENCY_METRICS:
            curr["summary"][f"{name}_p50_ms"] = round(curr["summary"][f"{name}_p50_ms"] * 3.0 + 120.0, 3)

        p_base = self._write("base.json", self.base)
        p_curr = self._write("curr.json", curr)

        res = _run_cli("--compare-files", str(p_base), str(p_curr), "--json")
        self.assertEqual(res.returncode, 0, res.stdout)
        cmp = json.loads(res.stdout)
        self.assertEqual(cmp["regressions"], [])
        for name in bench.LATENCY_METRICS:
            wall, cpu = cmp["deltas"][f"{name}_p50_ms"], cmp["deltas"][f"{name}_cpu_p50_ms"]
            self.assertEqual((wall["status"], wall["judged"], wall["clock"]), ("slower", False, "wall"))
            self.assertEqual((cpu["status"], cpu["judged"], cpu["clock"]), ("ok", True, "cpu"))
        self.assertIn("wall clock: not judged", _run_cli("--compare-files", str(p_base), str(p_curr)).stdout)

    def test_results_without_cpu_time_are_judged_on_the_wall_clock(self) -> None:
        # A result recorded before CPU time existed has only the wall clock to go by.
        old = _wall_only(self.base)
        curr = copy.deepcopy(self.base)
        curr["summary"]["tick_p50_ms"] = round(curr["summary"]["tick_p50_ms"] * 3.0 + 120.0, 3)
        cmp = bench.compare_results(old, curr)
        self.assertEqual([(r["metric"], r["clock"]) for r in cmp["regressions"]], [("tick_p50_ms", "wall")])
        self.assertNotIn("tick_cpu_p50_ms", cmp["deltas"])

    def test_live_compare_fails_on_synthetic_strict_baseline(self) -> None:
        fake_base = copy.deepcopy(self.base)
        fake_base["summary"]["scenario_total_cpu_p50_ms"] = 0.01
        p_fake = self._write("strict_base.json", fake_base)

        res = _run_cli(
            "--suite", "scenarios",
            "--case", "e2e_cancel_en_offline",
            "--iterations", "1",
            "--compare", str(p_fake),
            "--latency-tol-pct", "10.0",
            "--latency-tol-ms", "1.0",
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn("REGRESSION", res.stdout)
        self.assertIn("suspect_modules", res.stdout)
        self.assertIn("reproduce", res.stdout)


BUSY_FIXTURE = ROOT / "benchmarks" / "busy_machine.json"
BUSY_METRICS = [f"{n}{clock}_p50_ms" for n in bench.LATENCY_METRICS for clock in ("", "_cpu")]


def _busy_verdict(idle: dict, starved: dict) -> tuple:
    """The two judgements the busy-machine tests make: on the wall clock alone, and with CPU time."""
    wall = [r["metric"] for r in bench.compare_results(_wall_only(idle), _wall_only(starved))["regressions"]]
    cpu = [r["metric"] for r in bench.compare_results(idle, starved)["regressions"]]
    return wall, cpu


class BusyMachineTest(unittest.TestCase):
    """The comparator on two results the real harness recorded, idle and starved (benchmarks/busy_machine.json).

    Starving the harness live took about 5 s, a third of this module, so the runs are recorded once
    by BusyMachineLiveTest (GOA_BENCH_LIVE=1 GOA_BENCH_RECORD=1) and only the comparison runs here.
    """

    def setUp(self) -> None:
        self.rec = json.loads(BUSY_FIXTURE.read_text(encoding="utf-8"))

    def test_recording_comes_from_the_harness(self) -> None:
        self.assertEqual(self.rec["case"], BusyMachineLiveTest.CASE)
        for side in ("idle", "starved"):
            summary = self.rec[side]["summary"]
            self.assertEqual(summary["scenario_pass_rate"], 1.0)
            for m in BUSY_METRICS:  # the scenario case makes no serve round trips: 0 ms there
                self.assertGreaterEqual(summary[m], 0.0, f"{side} {m}")
            self.assertGreater(summary["scenario_total_cpu_p50_ms"], 0.0, side)

    def test_starved_run_is_flagged_on_the_wall_clock_and_passes_on_cpu_time(self) -> None:
        idle, starved = self.rec["idle"], self.rec["starved"]
        wall_flags, cpu_flags = _busy_verdict(idle, starved)
        note = f"idle {idle['summary']} starved {starved['summary']}"
        # Judged on the wall clock, as before, the starved run looks like a regression.
        self.assertIn("scenario_total_p50_ms", wall_flags, note)
        self.assertGreater(starved["summary"]["scenario_total_p50_ms"], 2.0 * idle["summary"]["scenario_total_p50_ms"], note)
        # Judged on CPU time, the same two runs pass: the false flags are gone.
        self.assertEqual(cpu_flags, [], note)


@unittest.skipUnless(os.environ.get("GOA_BENCH_LIVE") == "1", "live starvation run; set GOA_BENCH_LIVE=1")
@unittest.skipUnless(hasattr(os, "killpg") and hasattr(signal, "SIGSTOP"), "needs POSIX job control")
class BusyMachineLiveTest(unittest.TestCase):
    """The real harness on a machine that gives it the CPU only part of the time.

    A busy machine makes a process wait for its turn. The test does the same to the harness and
    its git children: it stops and resumes their process group in a duty cycle (as cpulimit
    does), which costs no CPU and does not slow the rest of the machine. With GOA_BENCH_RECORD=1
    it writes the best idle and starved results to benchmarks/busy_machine.json for BusyMachineTest.
    """

    CASE = "e2e_cancel_en_offline"
    RUN_S, STOP_S = 0.010, 0.030  # the harness runs about a quarter of the time
    ROUNDS = 3

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="goa-test-bench-busy-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _measure(self, name: str, starve: bool) -> dict:
        out, err = self.tmp / f"{name}.json", self.tmp / f"{name}.err"
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, NO_COLOR="1")
        with open(err, "w") as err_fh:
            proc = subprocess.Popen(
                [sys.executable, str(SCRIPT_PATH), "--suite", "scenarios", "--case", self.CASE,
                 "--iterations", "1", "--output", str(out)],
                cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err_fh,
                start_new_session=True,  # its own process group: the harness and its git children
            )
            try:
                while starve and proc.poll() is None:
                    time.sleep(self.RUN_S)
                    os.killpg(proc.pid, signal.SIGSTOP)
                    time.sleep(self.STOP_S)
                    os.killpg(proc.pid, signal.SIGCONT)
            except OSError:
                pass  # the group ended between the poll and the signal
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGCONT)  # never leave it stopped
                except OSError:
                    pass
                code = proc.wait()
        self.assertEqual(code, 0, err.read_text())
        return json.loads(out.read_text(encoding="utf-8"))

    def test_live_starved_run_is_flagged_on_the_wall_clock_and_passes_on_cpu_time(self) -> None:
        best: dict = {"idle": {}, "starved": {}}
        wall_flags = cpu_flags = None
        for i in range(self.ROUNDS):
            # Alternate and keep the lowest of each side, as the merge watch does, so that load
            # from the rest of the machine during one run does not decide the result.
            for side in ("idle", "starved"):
                summary = self._measure(f"{side}-{i}", starve=side == "starved")["summary"]
                self.assertEqual(summary["scenario_pass_rate"], 1.0)
                best[side]["scenario_pass_rate"] = 1.0
                for m in BUSY_METRICS:
                    best[side][m] = min(best[side].get(m, summary[m]), summary[m])
            wall_flags, cpu_flags = _busy_verdict({"summary": best["idle"]}, {"summary": best["starved"]})
            if (
                "scenario_total_p50_ms" in wall_flags
                and best["starved"]["scenario_total_p50_ms"] > 2.0 * best["idle"]["scenario_total_p50_ms"]
                and not cpu_flags
            ):
                break
        note = f"idle {best['idle']} starved {best['starved']}"
        self.assertIn("scenario_total_p50_ms", wall_flags, note)
        self.assertGreater(best["starved"]["scenario_total_p50_ms"], 2.0 * best["idle"]["scenario_total_p50_ms"], note)
        self.assertEqual(cpu_flags, [], note)
        if os.environ.get("GOA_BENCH_RECORD") == "1":
            rec = {
                "case": self.CASE,
                "duty_cycle": {"run_s": self.RUN_S, "stop_s": self.STOP_S},
                "note": "Lowest of up to %d alternating idle/starved harness runs; re-record with "
                        "GOA_BENCH_LIVE=1 GOA_BENCH_RECORD=1 python3 -m unittest tests.test_benchmark.BusyMachineLiveTest" % self.ROUNDS,
                "idle": {"summary": best["idle"]},
                "starved": {"summary": best["starved"]},
            }
            BUSY_FIXTURE.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
