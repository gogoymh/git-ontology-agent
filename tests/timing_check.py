"""Checks scripts/test_timing.py, the per-module unit test time limit (mission criterion; not a unittest).

    python3 tests/timing_check.py slow       # a module over the limit, or a failing test, fails the run
    python3 tests/timing_check.py benchmark  # a full `--suite all` run put back in test_benchmark is caught
    python3 tests/timing_check.py ci         # CI's test job runs the unit tests through the script
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "test_timing.py"
CI_LIMIT = 30.0


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=str(cwd), capture_output=True, text=True)


def fail(msg, res=None):
    if res is not None:
        msg += "\n--- exit %s ---\n%s%s" % (res.returncode, res.stdout, res.stderr[-3000:])
    sys.exit("timing_check: " + msg)


def slow():
    tmp = Path(tempfile.mkdtemp(prefix="goa-timing-"))
    try:
        t = tmp / "tests"
        t.mkdir()
        (t / "__init__.py").write_text("")
        (t / "test_fast.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n")
        (t / "test_sleepy.py").write_text(
            "import time, unittest\nclass T(unittest.TestCase):\n"
            "    def test_a(self):\n        time.sleep(0.8)\n    def test_b(self):\n        time.sleep(0.8)\n")
        # Under the limit: passes.
        res = run("--top", str(tmp), "--limit", "30")
        if res.returncode != 0:
            fail("a fast suite under the limit did not pass", res)
        # Over the limit: fails and names the slow module (both tests count) but not the fast one.
        res = run("--top", str(tmp), "--limit", "1")
        if res.returncode == 0:
            fail("a module over the limit did not fail the run", res)
        m = re.search(r"over 1\.0s: (.+)", res.stderr)
        if not m or not re.search(r"tests\.test_sleepy 1\.[0-9]{2}s", m.group(1)) or "test_fast" in m.group(1):
            fail("the failure line does not name tests.test_sleepy with its seconds", res)
        # Module fixtures are torn down once: a second tearDownModule would raise KeyError.
        for name in ("test_fix_a", "test_fix_b"):
            (t / (name + ".py")).write_text(
                "import unittest\n_m = {}\ndef setUpModule():\n    _m['x'] = 1\n"
                "def tearDownModule():\n    _m.pop('x')\n"
                "class T(unittest.TestCase):\n    def test_a(self):\n        self.assertIn('x', _m)\n")
        res = run("--top", str(tmp), "--limit", "30")
        if res.returncode != 0:
            fail("module fixtures ran out of step across modules", res)
        # A failing test fails the run even when everything is fast.
        (t / "test_fast.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.fail('boom')\n")
        res = run("--top", str(tmp), "--limit", "30")
        if res.returncode == 0 or "boom" not in res.stderr:
            fail("a failing test did not fail the run", res)
        # An import error fails too.
        (t / "test_broken.py").write_text("import no_such_module_goa\n")
        (t / "test_fast.py").write_text("import unittest\n")
        res = run("--top", str(tmp), "--limit", "30")
        if res.returncode == 0 or "no_such_module_goa" not in res.stderr:
            fail("a module that cannot import did not fail the run", res)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


INJECTED = '''

class InjectedFullSuiteTest(unittest.TestCase):
    """GOA-36 check: the full measurement that GOA-35 moved out of the unit tests, put back on purpose."""

    def test_full_suite_measurement(self) -> None:
        res = _run_cli("--suite", "all", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
'''


def benchmark():
    tmp = Path(tempfile.mkdtemp(prefix="goa-timing-bench-"))
    try:
        for d in ("goa", "scripts", "tests", "benchmarks"):
            shutil.copytree(ROOT / d, tmp / d, ignore=shutil.ignore_patterns("__pycache__", "runs"))
        tb = tmp / "tests" / "test_benchmark.py"
        src = tb.read_text(encoding="utf-8")
        marker = "\nif __name__ == \"__main__\":"
        src = src.replace(marker, INJECTED + marker, 1) if marker in src else src + INJECTED
        tb.write_text(src, encoding="utf-8")
        # The unchanged module, timed now, sets the limit, so the check holds on a busy machine too.
        orig = run("--top", str(ROOT), "--module", "tests.test_benchmark", "--limit", "100000")
        m = re.search(r"([0-9.]+)s  tests\.test_benchmark ", orig.stderr)
        if orig.returncode != 0 or not m:
            fail("the unchanged tests.test_benchmark did not pass", orig)
        limit = max(CI_LIMIT, 2 * float(m.group(1)))
        res = run("--top", str(tmp), "--module", "tests.test_benchmark", "--limit", "%.1f" % limit, cwd=tmp)
        if res.returncode == 0:
            fail("test_benchmark with a full --suite all run stayed under %.1fs" % limit, res)
        if not re.search(r"over %.1fs: tests\.test_benchmark \d+\.\d{2}s" % limit, res.stderr):
            fail("the failure line does not name tests.test_benchmark with its seconds", res)
        print("unchanged %.2fs, limit %.1fs; %s" % (float(m.group(1)), limit, res.stderr.strip().splitlines()[-1]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ci():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    runs, job = [], None
    for line in text.splitlines():
        m = re.match(r"^  (\S[^:]*):\s*$", line)
        if m:
            job = m.group(1)
            continue
        m = re.match(r"^\s*- run:\s*(.+?)\s*$", line)
        if job == "test" and m:
            runs.append(m.group(1))
    if not any(re.match(r"python scripts/test_timing\.py --limit 30$", r) for r in runs):
        fail("CI test job does not run python scripts/test_timing.py: %s" % runs)
    if any("unittest discover" in r for r in runs):
        fail("CI test job still runs unittest discover without a time limit")


if __name__ == "__main__":
    {"slow": slow, "benchmark": benchmark, "ci": ci}[sys.argv[1]]()
    print("timing_check %s: ok" % sys.argv[1])
