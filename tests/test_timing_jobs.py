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


if __name__ == "__main__":
    unittest.main()
