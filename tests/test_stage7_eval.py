"""Stage 7 tests: 36-task real-issue benchmark suite, independent grader, private eval input,
de-identified failure collection & regression replay, model version comparison, and fair
multi-backend comparison harness with zero unrequested paid API calls."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import eval_harness  # noqa: E402


class Stage7EvalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-stage7-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_suite_has_at_least_30_tasks_and_10_per_category(self):
        tasks = eval_harness.load_suite(eval_harness.DEFAULT_SUITE_PATH)
        self.assertGreaterEqual(len(tasks), 30)
        cats = {}
        for t in tasks:
            cats[t["category"]] = cats.get(t["category"], 0) + 1
        self.assertGreaterEqual(cats.get("single_request", 0), 10)
        self.assertGreaterEqual(cats.get("mid_task_correction", 0), 10)
        self.assertGreaterEqual(cats.get("cancel_and_restart", 0), 10)

    def test_private_suite_support_and_deidentified_failure_replay(self):
        priv_path = os.path.join(self.tmp, "private_eval.json")
        priv_task = {
            "id": "priv_01_custom",
            "category": "single_request",
            "lang": "en",
            "title": "priv_01",
            "prompt": "Fix private tenant export",
            "initial_claims": [],
            "steps": [{"id": "priv.done", "type": "Decision", "value": "ok", "depends_on": []}],
            "expected": {"main_claims": {"priv.done": "ok"}},
        }
        with open(priv_path, "w", encoding="utf-8") as f:
            json.dump({"tasks": [priv_task]}, f)
        tasks = eval_harness.load_suite(eval_harness.DEFAULT_SUITE_PATH, private_path=priv_path)
        self.assertTrue(any(t["id"] == "priv_01_custom" and t.get("private") for t in tasks))

        # De-identification strips emails, home paths, and API keys
        collector = eval_harness.FailureCollector()
        fake_key = "sk-proj-" + ("Z" * 24)
        anon = collector.anonymize({
            "user": "alice@corp.example.com",
            "path": "/Users/alice/secret-repo/app.py",
            "err": f"auth failed with {fake_key}",
        })
        dump = json.dumps(anon)
        self.assertNotIn("alice@corp.example.com", dump)
        self.assertNotIn("/Users/alice", dump)
        self.assertNotIn(fake_key, dump)

    def test_compare_runs_and_backend_matrix_no_paid_api(self):
        out_a = os.path.join(self.tmp, "run_a.json")
        out_b = os.path.join(self.tmp, "run_b.json")
        with open(out_a, "w", encoding="utf-8") as f:
            json.dump({"backend": "goa_codex", "limits": {"model": "m-v1"},
                       "measured": {"actual_completion_rate": 0.85, "false_completion_rate": 0.03}}, f)
        with open(out_b, "w", encoding="utf-8") as f:
            json.dump({"backend": "goa_codex", "limits": {"model": "m-v2"},
                       "measured": {"actual_completion_rate": 0.95, "false_completion_rate": 0.0}}, f)
        cmp = eval_harness.compare_runs(out_a, out_b)
        self.assertEqual(cmp["deltas"]["actual_completion_rate"], 0.1)
        self.assertEqual(cmp["deltas"]["false_completion_rate"], -0.03)

        # CLI run in simulated mode with invariants check
        p = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "eval_harness.py"),
             "--suite", str(eval_harness.DEFAULT_SUITE_PATH),
             "--mode", "simulated", "--verify-invariants",
             "--output", os.path.join(self.tmp, "sim.json")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(p.returncode, 0, msg=p.stdout + p.stderr)
        with open(os.path.join(self.tmp, "sim.json"), encoding="utf-8") as f:
            rep = json.load(f)
        self.assertEqual(rep["execution_mode"], "simulated")
        self.assertEqual(rep["measured"]["sample_count"], 36)
        self.assertEqual(rep["measured"]["actual_completion_rate"], 1.0)
        self.assertEqual(rep["measured"]["false_completion_rate"], 0.0)
        self.assertEqual(rep["measured"]["cancel_residue_rate"], 0.0)
        self.assertGreaterEqual(rep["measured"]["rework_cost_reduction_vs_full_rerun"], 0.70)
        # All live/paid backends explicitly marked not_run with reason
        for b in eval_harness.BACKENDS:
            self.assertEqual(rep["backends"][b]["execution_mode"], "not_run")
            self.assertTrue(rep["backends"][b]["reason"])


if __name__ == "__main__":
    unittest.main()
