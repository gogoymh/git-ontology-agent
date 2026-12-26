"""scripts/test_timing.py --jobs: each module in its own process, and no failure is lost on the way."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "test_timing.py"
CASE = "import os, time, unittest\nclass T(unittest.TestCase):\n    def test_it(self):\n        %s\n"


class JobsTest(unittest.TestCase):
    def run_with(self, budgets="", **bodies):
        with tempfile.TemporaryDirectory() as tmp:
            tests = Path(tmp, "tests")
            tests.mkdir()
            (tests / "__init__.py").write_text("")
            if budgets:
                (tests / "time_budgets.json").write_text(budgets)
            for name, body in bodies.items():
                (tests / f"test_{name}.py").write_text(body if body.startswith("import") else CASE % body)
            done = subprocess.run([sys.executable, str(SCRIPT), "--top", tmp, "--jobs", "3"], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, universal_newlines=True)
            return done.returncode, done.stderr

    def test_all_pass(self):
        code, err = self.run_with(a="pass", b="pass")
        self.assertEqual(code, 0, err)
        self.assertIn("2 tests in 2 modules", err)

    def test_a_failure_a_crash_and_an_import_error_are_named(self):
        code, err = self.run_with(good="pass", bad="self.fail('no')", dead="os._exit(0)", gone="import no_such_module\n")
        self.assertEqual(code, 1)
        last = err.strip().splitlines()[-1]
        for name in ("tests.test_bad.T.test_it", "tests.test_dead", "test_gone"):
            self.assertIn(name, last)
        self.assertNotIn("test_good", last)

    def test_the_budget_is_per_module(self):
        burn = "t = time.process_time()\n        while time.process_time() - t < 1.3: pass"
        code, err = self.run_with('{"tests.test_busy": 1, "tests.test_idle": 1}', busy=burn, idle="pass")
        self.assertEqual(code, 1)
        self.assertIn("1 module(s) over their cpu budget: tests.test_busy", err)
        self.assertEqual(err.count("tests.test_busy measured again alone"), 1)

    # The module is imported by discovery, then by each worker: the count of imports says which run this is.
    COUNTED = ("import os, time, unittest\nseen = __file__ + '.seen'\nopen(seen, 'a').write('x')\nrun = os.path.getsize(seen) - 1\n"
               "class T(unittest.TestCase):\n    def test_it(self):\n        t = time.process_time()\n"
               "        while run == 1 and time.process_time() - t < 1.3: pass\n        %s\n")

    def test_over_budget_only_among_others_is_measured_again_and_passes(self):
        code, err = self.run_with('{"tests.test_busy": 1, "tests.test_idle": 1}', busy=self.COUNTED % "pass", idle="pass")
        self.assertEqual(code, 0, err)
        self.assertRegex(err, r"tests\.test_busy measured again alone: cpu 1\.\d+s, then 0\.\d+s \(budget 1s\)")

    def test_a_failure_is_not_run_again(self):
        code, err = self.run_with('{"tests.test_busy": 1, "tests.test_idle": 1}', busy=self.COUNTED % "self.assertEqual(run, 2)", idle="pass")
        self.assertEqual(code, 1)
        self.assertNotIn("measured again", err)


if __name__ == "__main__":
    unittest.main()
