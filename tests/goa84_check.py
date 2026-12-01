"""GOA-84 mission criteria: the busy-machine test runs on a recording, and every module has a CPU budget.

    python3 tests/goa84_check.py busy      # BusyMachineTest passes in under 1 s and starts no harness
    python3 tests/goa84_check.py mutation  # a starved recording whose CPU time grew fails that test
    python3 tests/goa84_check.py budgets   # every module has a budget; one over it fails with its name
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMING = ROOT / "scripts" / "test_timing.py"
BUSY = "tests.test_benchmark.BusyMachineTest"


def fail(msg, res=None):
    if res is not None:
        msg += "\n--- exit %s ---\n%s%s" % (res.returncode, res.stdout, res.stderr[-3000:])
    sys.exit("goa84_check: " + msg)


def busy():
    sys.path.insert(0, str(ROOT))
    import subprocess as sp
    started = []
    real_popen = sp.Popen

    def spy(*a, **k):
        started.append(a[0] if a else k.get("args"))
        return real_popen(*a, **k)

    suite = unittest.defaultTestLoader.loadTestsFromName(BUSY)
    sp.Popen = spy
    try:
        t0 = time.perf_counter()
        res = unittest.TextTestRunner(stream=sys.stderr, verbosity=0).run(suite)
        secs = time.perf_counter() - t0
    finally:
        sp.Popen = real_popen
    if not res.wasSuccessful() or res.testsRun < 2:
        fail("BusyMachineTest did not pass (%d run)" % res.testsRun)
    if started:
        fail("BusyMachineTest started processes: %s" % started)
    if secs >= 1.0:
        fail("BusyMachineTest took %.2fs" % secs)
    print("BusyMachineTest: %d tests in %.3fs, no processes" % (res.testsRun, secs))


def mutation():
    tmp = Path(tempfile.mkdtemp(prefix="goa84-mut-"))
    try:
        for d in ("goa", "scripts", "tests", "benchmarks"):
            shutil.copytree(ROOT / d, tmp / d, ignore=shutil.ignore_patterns("__pycache__", "runs"))
        fx = tmp / "benchmarks" / "busy_machine.json"
        rec = json.loads(fx.read_text(encoding="utf-8"))
        name = BUSY + ".test_starved_run_is_flagged_on_the_wall_clock_and_passes_on_cpu_time"
        cmd = [sys.executable, "-m", "unittest", name]
        res = subprocess.run(cmd, cwd=str(tmp), capture_output=True, text=True)
        if res.returncode != 0:
            fail("the unchanged recording does not pass in the copy", res)
        s = rec["starved"]["summary"]
        for k in list(s):
            if "_cpu_" in k:
                s[k] = round(s[k] * 3.0 + 120.0, 3)  # CPU time grew as much as the wall clock did
        fx.write_text(json.dumps(rec), encoding="utf-8")
        res = subprocess.run(cmd, cwd=str(tmp), capture_output=True, text=True)
        if res.returncode == 0 or "scenario_total_cpu_p50_ms" not in res.stderr:
            fail("a starved recording with grown CPU time still passed", res)
        print("mutation caught: %s" % res.stderr.strip().splitlines()[-1])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def budgets():
    sys.path.insert(0, str(ROOT))
    table = json.loads((ROOT / "tests" / "time_budgets.json").read_text(encoding="utf-8"))["modules"]
    sys.path.insert(0, str(ROOT / "scripts"))
    import test_timing
    found = set(test_timing.group_by_module(unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))))
    missing = sorted(found - set(table))
    if missing:
        fail("modules without a cpu budget: %s" % missing)
    stale = sorted(set(table) - found)
    if stale:
        fail("budgets for modules that no longer exist: %s" % stale)
    bad = {m: b for m, b in table.items() if not (isinstance(b, (int, float)) and b >= 1)}
    if bad:
        fail("budgets that are not positive seconds: %s" % bad)

    tmp = Path(tempfile.mkdtemp(prefix="goa84-budget-"))
    try:
        t = tmp / "tests"
        t.mkdir()
        (t / "__init__.py").write_text("")
        (t / "test_fast.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n")
        (t / "test_busy.py").write_text(
            "import time, unittest\nclass T(unittest.TestCase):\n    def test_spin(self):\n"
            "        end = time.process_time() + 1.2\n        while time.process_time() < end:\n            pass\n")

        def run(table):
            (t / "time_budgets.json").write_text(json.dumps({"modules": table}))
            return subprocess.run([sys.executable, str(TIMING), "--top", str(tmp), "--limit", "1000"],
                                  cwd=str(tmp), capture_output=True, text=True)

        res = run({"tests.test_fast": 1.0, "tests.test_busy": 5.0})
        if res.returncode != 0:
            fail("modules under their budgets did not pass", res)
        res = run({"tests.test_fast": 1.0, "tests.test_busy": 1.0})
        m = re.search(r"over their cpu budget: (.+)", res.stderr)
        if res.returncode == 0 or not m or not re.search(r"tests\.test_busy cpu 1\.\d{2}s > 1s", m.group(1)) \
                or "test_fast" in m.group(1):
            fail("a module over its cpu budget was not failed by name and seconds", res)
        res = run({"tests.test_fast": 1.0})
        if res.returncode == 0 or not re.search(r"no cpu budget in time_budgets\.json for: tests\.test_busy", res.stderr):
            fail("a module without a budget did not fail the run", res)
        print("budgets: %d modules covered, largest %.0fs; over-budget and missing modules fail by name"
              % (len(table), max(table.values())))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    {"busy": busy, "mutation": mutation, "budgets": budgets}[sys.argv[1]]()
    print("goa84_check %s: ok" % sys.argv[1])
